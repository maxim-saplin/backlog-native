"""`team send`: waking, cross-team, cross-harness delivery with proof and no double-send."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import pi as pihost
from .harness import harness_for, has_draft, open_prompt
from .herdr import Herdr
from .roster import Role, Roster
from .state import State
from .util import BLOCKED, DEFERRED, FAIL, NO_TARGET, OK, SENT_UNPROVEN, USAGE, TeamError, binary, run

PRIMARY_ATTEMPTS = 3
CLI_NAME = "team-cli"  # fixed intercom identity: the sender is in the text, and a live session's name would clash
FORGED = re.compile(r"\[team msg [^\]]*\]", re.I)
IDLE = ("idle", "done")
READ_CAP = 16 * 1024 * 1024


@dataclass
class Result:
    code: int
    status: str
    msg_id: str
    route: str = ""
    detail: str = ""
    rerouted: bool = False  # delivered, but only by the fallback route after the primary failed


def confirm_timeout() -> float:
    return float(os.environ.get("TEAM_CONFIRM_TIMEOUT", "20"))


def resolve(roster: Roster, name: str) -> Role:
    """Qualified names resolve directly; an unqualified name must match exactly one role across teams."""
    if "/" in name:
        return roster.find(name)
    matches = [r for r in roster.roles() if r.name == name]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise TeamError(f"No role named {name!r}. Use <team>/<role>.", USAGE)
    raise TeamError(f"{name!r} is ambiguous ({', '.join(r.qualified for r in matches)}); use <team>/<role>.", USAGE)


def sender_name(roster: Roster, herdr: Herdr, explicit: str | None = None) -> str:
    if explicit:
        return explicit
    pane = os.environ.get("HERDR_PANE_ID")
    if pane:
        try:
            for agent in herdr.agents():
                if agent.get("pane_id") == pane:
                    for role in roster.roles():
                        if role.agent_name == agent.get("name"):
                            return role.qualified
        except TeamError:
            pass
    return os.environ.get("TEAM_TEST_SENDER") or "human"  # TEAM_TEST_SENDER exists for tests only


def wire_text(sender: str, msg_id: str, text: str) -> str:
    """The sender prefix and id are added here; any lookalike prefix inside the text is defanged."""
    body = FORGED.sub("[quoted team msg]", text)
    wire = f"[team msg {msg_id}] from {sender}: {body}"
    if "/" in sender and sender.split("/")[0] not in ("every", "when"):
        # intercom replies would go to the CLI's fixed name and be lost; point at the real route
        wire += f'\n(reply: team send {sender} "...")'
    return wire


# --- session-file proof, reading only bytes written after the send -------------------------------------
class SessionProbe:
    """Finds a message id in the bytes appended to the target's session file since `mark`. Real session files
    are hundreds of MB, so we never rescan: we remember an offset."""

    def __init__(self, harness, needle: str):
        self.harness, self.needle = harness, needle.encode()
        self.path: Path | None = None
        self.offset = 0
        self.carry = b""

    def mark(self, agent: dict | None, path: str | None = None, offset: int | None = None) -> None:
        self.path = Path(path) if path else self.harness.session_file(agent or {})
        if offset is not None:
            self.offset = offset
        else:
            try:
                self.offset = self.path.stat().st_size if self.path else 0
            except OSError:
                self.offset = 0

    def state(self) -> dict:
        return {"session_path": str(self.path) if self.path else None, "offset": self.offset}

    def resume_offset(self) -> int:
        """Where to read from next time: before any unfinished last line, so a line still being written is read whole."""
        return max(0, self.offset - len(self.carry))

    def poll(self, agent: dict | None = None) -> list[str]:
        current = self.harness.session_file(agent) if agent is not None else self.path
        if current and current != self.path:  # the session file changed (new session): read it from the start
            self.path, self.offset, self.carry = current, 0, b""
        if not self.path:
            return []
        hits: list[bytes] = []
        try:
            size = self.path.stat().st_size
            with open(self.path, "rb") as handle:
                handle.seek(self.offset)
                while self.offset < size:
                    chunk = handle.read(min(READ_CAP, size - self.offset))
                    if not chunk:
                        break
                    self.offset += len(chunk)
                    data = self.carry + chunk
                    *whole, self.carry = data.split(b"\n")
                    hits += [l for l in whole if self.needle in l]
            if self.needle in self.carry:
                hits.append(self.carry)
        except OSError:
            return []
        return [h.decode("utf-8", "replace") for h in hits]


def _entry_kind(line: str) -> str | None:
    """What a session-file line holding the id is: 'delivered' (a message entry the target received), 'queued' (a Claude
    queue-operation enqueue) or None. Tool calls, tool results, assistant text and unparseable lines are not delivery:
    a lead that reads `.team/` files puts the id into its own session without having been sent anything."""
    try:
        entry = json.loads(line)
    except json.JSONDecodeError:
        return None
    if not isinstance(entry, dict):
        return None
    kind = entry.get("type")
    if kind == "custom_message":  # Pi intercom
        return "delivered" if entry.get("customType") == "intercom_message" else None
    if kind == "queue-operation":  # Claude: queued behind the running turn
        return "queued" if entry.get("operation") == "enqueue" else None
    attachment = entry.get("attachment") if isinstance(entry.get("attachment"), dict) else {}
    if kind == "attachment" and attachment.get("type") == "queued_command":  # Claude: a queued message handed to the turn
        return "delivered" if attachment.get("commandMode", "prompt") == "prompt" else None
    message = entry.get("message") if isinstance(entry.get("message"), dict) else {}
    if kind in ("user", "message") and message.get("role", "user") == "user":  # Claude user turn; Pi typed prompt
        content = message.get("content")
        if entry.get("toolUseResult") is not None:
            return None
        if isinstance(content, list) and any(isinstance(b, dict) and b.get("type") in ("tool_result", "toolResult") for b in content):
            return None
        return "delivered"
    return None


def _classify(lines: list[str]) -> str | None:
    """'delivered' when a real delivery entry holds the id, 'queued' when only an enqueue does, None when neither."""
    kinds = {_entry_kind(line) for line in lines}
    return "delivered" if "delivered" in kinds else "queued" if "queued" in kinds else None


def effective_status(herdr: Herdr, role: Role, agent: dict | None) -> str | None:
    """herdr's status, except that a Claude pane showing an open question or permission prompt is `blocked`."""
    status = (agent or {}).get("agent_status")
    if agent and role.harness == "claude" and status in ("idle", "done", "unknown", None) and open_prompt(herdr.screen(role.agent_name)):
        return "blocked"
    return status


def _seqs(agent: dict | None) -> tuple:
    agent = agent or {}
    return agent.get("completion_seq"), agent.get("state_change_seq")


def _advanced(before: tuple, after: tuple) -> bool:
    return any(a is not None and (b is None or a > b) for b, a in zip(before, after))


def _prove(herdr: Herdr, role: Role, probe: SessionProbe, before: tuple, timeout: float) -> tuple[str, str]:
    """('delivered'|'queued'|'unproven', detail). The id in the session file is the only proof; herdr's counters
    advancing is recorded in the detail but never counts."""
    deadline = time.monotonic() + timeout
    while True:
        agent = herdr.agent(role.agent_name)
        kind = _classify(probe.poll(agent))
        if kind:
            return kind, "id in session file" + (" (queued behind the running turn)" if kind == "queued" else "")
        if time.monotonic() >= deadline:
            moved = agent and _advanced(before, _seqs(agent))
            return "unproven", ("herdr counters advanced but the id is not in the session file" if moved
                                else "no sign of the id in the session file or herdr counters")
        time.sleep(0.25)


def _intercom_send(repo: Path, role: Role, wire: str) -> tuple[bool, str]:
    with pihost.using_agent_dir(repo, role.agent_dir):  # the team's own broker, not whichever one the caller's env names
        done = run([binary("node"), str(pihost.intercom_cli(repo)), "send", "--to", role.qualified,
                    "--name", CLI_NAME, "--text", wire, "--json"], timeout=30)
    return done.returncode == 0, (done.stderr or done.stdout).strip()[:300]


def drafting(herdr: Herdr, role: Role) -> bool:
    return has_draft(herdr.screen(role.agent_name), role.harness)


def native_hint(role: Role) -> str:
    if role.harness == "claude":
        return f"use SendMessage to {role.qualified!r} (Claude's own messaging)"
    return f"use the intercom tool to {role.qualified!r} (Pi's own messaging)"


def _prompt(herdr: Herdr, agent_name: str, wire: str) -> tuple[bool, str]:
    try:
        herdr.prompt(agent_name, wire)
        return True, ""
    except TeamError as exc:
        return False, str(exc)


def deliver(roster: Roster, state: State, herdr: Herdr, target: str, text: str, *,
            sender: str | None = None, msg_id: str | None = None, alert_on_fail: bool = True,
            alert_key: str | None = None) -> Result:
    role = resolve(roster, target)
    sender = sender_name(roster, herdr, sender)
    same_team = [r for r in roster.roles() if r.qualified == sender and r.team == role.team]
    if same_team:
        # Inside a team the harness's own async messaging is the route; `team send` is for other teams and wakes.
        raise TeamError(f"{sender} and {role.qualified} are on the same team: {native_hint(role)}. "
                        "`team send` is for messages between teams and for wakes.", USAGE)
    msg_id = msg_id or uuid.uuid4().hex[:12]
    with state.lock(f"msg-{msg_id}", remove=True) as held:
        if not held:
            return Result(SENT_UNPROVEN, "unproven", msg_id, detail="another send of this id is in flight")
        return _deliver(roster, state, herdr, role, sender, msg_id, text, alert_on_fail, alert_key)


def _alert(state: State, alert_on_fail: bool, kind: str, message: str, key: str | None) -> None:
    # A plain `team send` (no key) alerts once per message; wake ticks pass a key so a repeating cause alerts once.
    if alert_on_fail:
        state.alert(kind, message, key=f"{key}:{kind}" if key else None)


def _deliver(roster, state, herdr, role, sender, msg_id, text, alert_on_fail, alert_key) -> Result:
    harness = harness_for(role)
    prior = state.ledger().get(msg_id) or {}
    if prior.get("status") == "delivered":
        return Result(OK, "delivered", msg_id, prior.get("route", ""), "already sent; ledger prevents a second send")
    if prior.get("status") in ("sending", "accepted", "unproven"):
        # A crash or an earlier unproven send: look for the id in what was written since, before any resend.
        probe = SessionProbe(harness, msg_id)
        if prior.get("session_path"):
            probe.mark(None, prior["session_path"], prior.get("offset", 0))
        else:  # the path was unknown when we sent: re-resolve it and scan only the tail
            live = herdr.find_agent(role.agent_name)
            probe.mark(live)
            probe.offset = max(0, probe.offset - READ_CAP)
        kind = _classify(probe.poll())
        if kind:
            return _done(state, msg_id, OK, "delivered", role, prior.get("route", ""),
                         f"id found in session file on re-check ({kind})")
        if prior["status"] in ("accepted", "unproven"):
            return Result(SENT_UNPROVEN, "unproven", msg_id, prior.get("route", ""),
                          "accepted earlier, still not in the session file; not resent")
    wire = wire_text(sender, msg_id, text)
    agent = herdr.find_agent(role.agent_name)
    if not agent:
        return _fail(state, msg_id, NO_TARGET, "no-target", role,
                     f"{role.qualified} is not running (no herdr agent {role.agent_name!r}). Run `team up {role.team}`.",
                     alert_on_fail, alert_key)
    if effective_status(herdr, role, agent) == "blocked":
        state.ledger_put(msg_id, {"status": "blocked", "target": role.qualified, "at": time.time()})
        _alert(state, alert_on_fail, "blocked",
               f"{role.qualified} is blocked on a prompt; message {msg_id} from {sender} was not sent.", alert_key)
        return Result(BLOCKED, "blocked", msg_id, detail="target is blocked; human alerted")
    if role.harness == "claude" and drafting(herdr, role):
        state.ledger_put(msg_id, {"status": "deferred", "target": role.qualified, "from": sender, "at": time.time()})
        return Result(DEFERRED, "deferred", msg_id, detail=f"someone is typing in {role.qualified}'s input box; not sent")
    before = _seqs(agent)
    probe = SessionProbe(harness, msg_id)
    probe.mark(agent)
    timeout = confirm_timeout()
    state.ledger_put(msg_id, {"status": "sending", "target": role.qualified, "from": sender, "at": time.time(), **probe.state()})

    accepted, route, last_error = False, "", ""
    for attempt in range(PRIMARY_ATTEMPTS):
        route = "intercom" if role.harness == "pi" else "herdr-prompt"
        if role.harness == "pi":
            accepted, last_error = _intercom_send(state.repo, role, wire)
        else:
            accepted, last_error = _prompt(herdr, role.agent_name, wire)
        if accepted:
            break
        time.sleep(min(1.0, 0.2 * (attempt + 1)))

    if accepted:
        state.ledger_put(msg_id, {"status": "accepted", "route": route})
        kind, how = _prove(herdr, role, probe, before, timeout)
        if kind != "unproven":
            return _done(state, msg_id, OK, "delivered", role, route, how)
        if role.harness != "pi":
            return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, route, f"{how}; accepted, not resent")
        # Pi: fall back only when the target is idle and the id is still absent. A busy target may simply not have
        # reached the message yet; a second copy would be a double send.
        now = herdr.agent(role.agent_name) or {}
        if _classify(probe.poll(now)):
            return _done(state, msg_id, OK, "delivered", role, route, "id in session file")
        if now.get("agent_status") not in IDLE:
            return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, route,
                         f"accepted, pending: target is {now.get('agent_status', 'unknown')} and has not reached it ({how})")
        if drafting(herdr, role):
            return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, route,
                         f"accepted, pending; herdr fallback skipped: someone is typing in {role.qualified}'s input box")
        ok, err = _prompt(herdr, role.agent_name, wire)
        if not ok:
            return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, route, f"intercom accepted; fallback failed: {err}")
        kind, how2 = _prove(herdr, role, probe, before, timeout)
        if kind != "unproven":
            return _done(state, msg_id, OK, "delivered", role, "intercom+herdr-prompt", how2)
        _alert(state, alert_on_fail, "unproven",
               f"message {msg_id} to {role.qualified} was accepted by intercom and herdr but not proven delivered", alert_key)
        return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, "intercom+herdr-prompt", how2)

    if role.harness == "pi":  # nothing was accepted, so the fallback cannot double-send
        if drafting(herdr, role):
            state.ledger_put(msg_id, {"status": "deferred"})
            return Result(DEFERRED, "deferred", msg_id, detail=f"intercom failed ({last_error[:120]}) and someone is "
                          f"typing in {role.qualified}'s input box; not sent")
        ok, err = _prompt(herdr, role.agent_name, wire)
        if ok:
            kind, how = _prove(herdr, role, probe, before, timeout)
            if kind != "unproven":
                # Fixed text, so the per-wake dedup holds; the error itself goes in the ledger and the detail (wake log).
                _alert(state, alert_on_fail, "rerouted",
                       f"intercom could not deliver to {role.qualified}; sent by herdr prompt instead. "
                       "Check the intercom broker (`team check`).", alert_key)
                res = _done(state, msg_id, OK, "delivered", role, "herdr-prompt", f"{how}; intercom failed: {last_error[:200]}")
                res.rerouted = True
                return res
            _alert(state, alert_on_fail, "unproven",
                   f"message {msg_id} to {role.qualified} was accepted by herdr but not proven delivered", alert_key)
            return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, "herdr-prompt", f"{how}; accepted, not resent")
        last_error = f"{last_error}; fallback: {err}"
    return _fail(state, msg_id, FAIL, "failed", role, f"could not deliver to {role.qualified}: {last_error}",
                 alert_on_fail, alert_key)


def recheck_late(roster: Roster, state: State, msg_id: str) -> str | None:
    """A message that was accepted but not yet in the target's session file (a busy target reads its queue after the
    turn) stays `unproven` in the ledger. Look again, reading only the bytes written since the send. Returns the proof
    text when the id has arrived (and marks the ledger delivered), else None. Never sends anything."""
    prior = state.ledger().get(msg_id) or {}
    if prior.get("status") != "unproven" or not prior.get("session_path"):
        return None
    try:
        role = resolve(roster, prior["target"])
    except TeamError:
        return None
    probe = SessionProbe(harness_for(role), msg_id)
    probe.mark(None, prior["session_path"], prior.get("offset", 0))
    kind = _classify(probe.poll())
    if not kind:  # keep the offset moving so a long-unproven message is never re-read from the start
        if probe.resume_offset() != prior.get("offset", 0):
            state.ledger_put(msg_id, {"offset": probe.resume_offset()})
        return None
    detail = f"id found in session file on re-check, after the proof window ({kind})"
    _done(state, msg_id, OK, "delivered", role, prior.get("route", ""), detail)
    return detail


def _done(state, msg_id, code, status, role, route, detail) -> Result:
    state.ledger_put(msg_id, {"status": status, "route": route, "target": role.qualified, "proof": detail, "at": time.time()})
    return Result(code, status, msg_id, route, detail)


def _fail(state, msg_id, code, status, role, detail, alert_on_fail, alert_key) -> Result:
    state.ledger_put(msg_id, {"status": status, "target": role.qualified, "error": detail, "at": time.time()})
    _alert(state, alert_on_fail, "undelivered", detail, alert_key)
    return Result(code, status, msg_id, detail=detail)
