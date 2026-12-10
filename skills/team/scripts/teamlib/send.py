"""`team send`: waking, cross-team, cross-harness delivery with proof and no double-send."""
from __future__ import annotations

import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from . import pi as pihost
from .harness import file_contains, harness_for
from .herdr import Herdr
from .roster import Role, Roster
from .state import State
from .util import BLOCKED, FAIL, NO_TARGET, OK, SENT_UNPROVEN, USAGE, TeamError, binary, run

PRIMARY_ATTEMPTS = 3
FORGED = re.compile(r"\[team msg [^\]]*\]", re.I)


@dataclass
class Result:
    code: int
    status: str
    msg_id: str
    route: str = ""
    detail: str = ""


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
    if os.environ.get("TEAM_SELF"):
        return os.environ["TEAM_SELF"]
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
    return "human"


def wire_text(sender: str, msg_id: str, text: str) -> str:
    """The sender prefix and id are added here; any lookalike prefix inside the text is defanged."""
    body = FORGED.sub("[quoted team msg]", text)
    return f"[team msg {msg_id}] from {sender}: {body}"


def _seqs(agent: dict | None) -> tuple:
    agent = agent or {}
    return agent.get("completion_seq"), agent.get("state_change_seq")


def _advanced(before: tuple, after: tuple) -> bool:
    return any(b is not None and a is not None and a > b or (b is None and a is not None) for b, a in zip(before, after))


def _intercom_send(role: Role, sender: str, wire: str) -> tuple[bool, str]:
    done = run([binary("node"), str(pihost.intercom_cli()), "send", "--to", role.qualified,
                "--name", sender, "--text", wire, "--json"], timeout=30)
    return done.returncode == 0, (done.stderr or done.stdout).strip()[:300]


def _prompt(herdr: Herdr, agent_name: str, wire: str) -> tuple[bool, str]:
    try:
        herdr.prompt(agent_name, wire)
        return True, ""
    except TeamError as exc:
        return False, str(exc)


def _proved(herdr: Herdr, agent_name: str, harness, before: tuple, msg_id: str, timeout: float) -> tuple[bool, str]:
    """Primary proof: the id in the session file. Corroboration: herdr's sequence counters advanced."""
    deadline = time.monotonic() + timeout
    while True:
        agent = herdr.agent(agent_name)
        if file_contains(harness.session_file(agent or {}), msg_id):
            return True, "id in session file"
        if agent and _advanced(before, _seqs(agent)):
            return True, "herdr sequence advanced (corroborated, id not yet in file)"
        if time.monotonic() >= deadline:
            return False, "no proof within timeout"
        time.sleep(0.25)


def deliver(roster: Roster, state: State, herdr: Herdr, target: str, text: str, *,
            sender: str | None = None, msg_id: str | None = None, alert_on_fail: bool = True) -> Result:
    role = resolve(roster, target)
    sender = sender_name(roster, herdr, sender)
    msg_id = msg_id or uuid.uuid4().hex[:12]
    prior = state.ledger().get(msg_id)
    if prior and prior.get("status") in ("delivered", "unproven"):
        return Result(OK if prior["status"] == "delivered" else SENT_UNPROVEN, prior["status"], msg_id,
                      prior.get("route", ""), "already sent; ledger prevents a second send")
    wire = wire_text(sender, msg_id, text)
    harness = harness_for(role)
    agent = herdr.find_agent(role.agent_name)
    if not agent:
        return _fail(state, msg_id, NO_TARGET, "no-target", role, f"{role.qualified} is not running (no herdr agent {role.agent_name!r}). Run `team up {role.team}`.", alert_on_fail)
    if agent.get("agent_status") == "blocked":
        state.ledger_put(msg_id, {"status": "blocked", "target": role.qualified, "at": time.time()})
        state.alert("blocked", f"{role.qualified} is blocked on a prompt; message {msg_id} from {sender} was not sent.")
        return Result(BLOCKED, "blocked", msg_id, detail="target is blocked; human alerted")
    before = _seqs(agent)
    sfile = harness.session_file(agent)
    timeout = confirm_timeout()
    state.ledger_put(msg_id, {"status": "sending", "target": role.qualified, "from": sender, "at": time.time()})

    accepted, route, last_error = False, "", ""
    for attempt in range(PRIMARY_ATTEMPTS):
        if role.harness == "pi":
            route = "intercom"
            accepted, last_error = _intercom_send(role, sender, wire)
        else:
            route = "herdr-prompt"
            accepted, last_error = _prompt(herdr, role.agent_name, wire)
        if accepted:
            break
        time.sleep(min(1.0, 0.2 * (attempt + 1)))
    if accepted:
        ok, how = _proved(herdr, role.agent_name, harness, before, msg_id, timeout)
        if ok:
            return _done(state, msg_id, OK, "delivered", role, route, how)
        # Unconfirmed. Fall back only if the id is also absent from the session file (checked above) and the
        # primary route could have left the message unwoken (Pi). Claude's single route is never resent.
        if role.harness == "pi" and not file_contains(sfile or harness.session_file(herdr.agent(role.agent_name) or {}), msg_id):
            ok2, err = _prompt(herdr, role.agent_name, wire)
            if ok2:
                ok3, how3 = _proved(herdr, role.agent_name, harness, before, msg_id, timeout)
                if ok3:
                    return _done(state, msg_id, OK, "delivered", role, "intercom+herdr-prompt", how3)
                return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, "intercom+herdr-prompt",
                             "both routes accepted the message but no proof appeared", alert=alert_on_fail)
            last_error = err
        elif file_contains(harness.session_file(herdr.agent(role.agent_name) or {}), msg_id):
            return _done(state, msg_id, OK, "delivered", role, route, "id in session file")
        else:
            return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, route, "accepted but not yet proven; not resent")
    elif role.harness == "pi":
        ok2, err = _prompt(herdr, role.agent_name, wire)  # primary never accepted; nothing was sent, safe to use the fallback
        if ok2:
            ok3, how3 = _proved(herdr, role.agent_name, harness, before, msg_id, timeout)
            if ok3:
                return _done(state, msg_id, OK, "delivered", role, "herdr-prompt", how3)
            return _done(state, msg_id, SENT_UNPROVEN, "unproven", role, "herdr-prompt", "fallback accepted but not proven; not resent",
                         alert=alert_on_fail)
        last_error = f"{last_error}; fallback: {err}"
    return _fail(state, msg_id, FAIL, "failed", role, f"could not deliver to {role.qualified}: {last_error}", alert_on_fail)


def _done(state, msg_id, code, status, role, route, detail, alert=None) -> Result:
    state.ledger_put(msg_id, {"status": status, "route": route, "target": role.qualified, "proof": detail, "at": time.time()})
    if alert:
        state.alert("unproven", f"message {msg_id} to {role.qualified} was accepted via {route} but not proven delivered")
    return Result(code, status, msg_id, route, detail)


def _fail(state, msg_id, code, status, role, detail, alert_on_fail) -> Result:
    state.ledger_put(msg_id, {"status": status, "target": role.qualified, "error": detail, "at": time.time()})
    if alert_on_fail:
        state.alert("undelivered", detail)
    return Result(code, status, msg_id, detail=detail)
