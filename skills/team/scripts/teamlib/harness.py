"""Per-harness adapters: how to start a role, find its session and what a wake needs. Pi and Claude only."""
from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path

from .roster import Role
from .util import TeamError, run, binary

# Claude can sit on a question or permission prompt while herdr still reports it `idle`; these footer lines mark one.
OPEN_PROMPT = re.compile(r"(enter to select|esc to cancel|tab to amend|\(y/n\))", re.I)
FOOTER_LINES = 6


def open_prompt(screen: str) -> bool:
    """True when the bottom of the screen carries a question or permission footer. Only the last few non-blank,
    non-rule lines count, so a conversation that merely quotes a prompt higher up does not read as blocked."""
    lines = [l for l in screen.splitlines() if l.strip() and not set(l.strip()) <= set("─╌━-═ ")]
    return bool(OPEN_PROMPT.search("\n".join(lines[-FOOTER_LINES:])))


RULE_CHARS = set("─╌━-═ ")
CLAUDE_PLACEHOLDER = re.compile(r'^Try "')


def _is_rule(line: str) -> bool:
    """A box border: a run of rule characters, or a border with a title or status set into it
    (Pi draws `── ⠙ Auto-compacting... ──────` as the editor's top border)."""
    s = line.strip()
    if len(s) >= 3 and set(s) <= RULE_CHARS:
        return True
    return len(s) >= 6 and s[:2] in ("──", "━━") and s[-2:] in ("──", "━━")


def _blank(line: str) -> bool:
    return not line.replace("\u00a0", " ").strip()


def has_draft(screen: str, harness: str) -> bool:
    """True when the input box at the bottom of the pane holds text someone is typing. herdr's prompt types into
    that box and presses Enter, so typing over a draft would merge it with ours and send both."""
    lines = screen.splitlines()
    if harness == "claude":
        idx = max((i for i, l in enumerate(lines) if l.lstrip().startswith("❯")), default=None)
        if idx is None:
            return False
        first = lines[idx].lstrip()[1:].replace("\u00a0", " ").strip()
        if first and not CLAUDE_PLACEHOLDER.match(first):
            return True
        for line in lines[idx + 1:]:  # continuation lines of a multi-line draft, up to the box's bottom rule
            if _is_rule(line):
                break
            if not _blank(line):
                return True
        return False
    rules = [i for i, l in enumerate(lines) if _is_rule(l)]  # Pi: the editor sits between the last two rules
    if len(rules) < 2:
        return False
    return any(not _blank(l) for l in lines[rules[-2] + 1:rules[-1]])


PI_SESSION_FILE = re.compile(r"\d{4}-\d{2}-\d{2}T[\d-]+Z_([A-Za-z0-9][A-Za-z0-9._-]*)\.jsonl")


class Harness:
    kind = ""
    herdr_kind = ""

    def start_args(self, role: Role, session: dict, repo: Path, fresh_id: str) -> tuple[list[str], dict]:
        raise NotImplementedError

    def session_file(self, agent: dict) -> Path | None:
        sess = agent.get("agent_session") or {}
        if sess.get("kind") == "path" and sess.get("value"):
            return Path(sess["value"])
        return None

    def identity(self, agent: dict) -> dict | None:
        sess = agent.get("agent_session") or {}
        if not sess.get("value"):
            return None
        return {"session_file": sess["value"]} if sess.get("kind") == "path" else {"session_id": sess["value"]}


class PiHarness(Harness):
    kind = "pi"
    herdr_kind = "pi"

    def start_args(self, role, session, repo, fresh_id):
        args = ["--name", role.qualified]
        if role.agent_dir:
            args += ["--agent-dir", str((repo / role.agent_dir).resolve())]
        if role.model:
            args += ["--model", role.model]
        if role.effort:
            args += ["--thinking", role.effort]
        if role.prompt:
            args += ["--append-system-prompt", str(repo / role.prompt)]
        sess = dict(session)
        file_ = sess.get("session_file")
        if file_ and Path(file_).is_file():
            args += ["--session", file_]
        elif file_ and (m := PI_SESSION_FILE.fullmatch(Path(file_).name)):
            sess["session_id"] = m.group(1)
            args += ["--session-id", m.group(1)]
        elif sess.get("session_id"):
            args += ["--session-id", sess["session_id"]]
        else:
            sess = {"session_id": fresh_id}
            args += ["--session-id", fresh_id]
        return args, sess


class ClaudeHarness(Harness):
    kind = "claude"
    herdr_kind = "claude"

    def start_args(self, role, session, repo, fresh_id):
        args = ["--name", role.qualified]
        if role.permissions == "skip":
            args.append("--dangerously-skip-permissions")
        if role.model:
            args += ["--model", role.model]
        if role.effort:
            args += ["--effort", role.effort]
        if role.prompt:
            args += ["--append-system-prompt-file", str(repo / role.prompt)]
        sid = session.get("session_id")
        if sid and self.transcript(sid):
            args += ["--resume", sid]
            return args, session
        sid = fresh_id if not sid else sid
        args += ["--session-id", sid]
        return args, {"session_id": sid}

    @staticmethod
    def transcript(session_id: str) -> Path | None:
        root = Path.home() / ".claude" / "projects"
        for path in root.glob(f"*/{session_id}.jsonl"):
            return path
        return None

    def session_file(self, agent):
        sess = agent.get("agent_session") or {}
        if sess.get("kind") == "id" and sess.get("value"):
            return self.transcript(sess["value"])
        return super().session_file(agent)


HARNESSES = {"pi": PiHarness(), "claude": ClaudeHarness()}


def harness_for(role_or_kind) -> Harness:
    kind = role_or_kind if isinstance(role_or_kind, str) else role_or_kind.harness
    try:
        return HARNESSES[kind]
    except KeyError:
        raise TeamError(f"Unsupported harness {kind!r}.")


def new_session_id() -> str:
    return str(uuid.uuid4())


# --- session-file reading (delivery proof and idle time) -----------------------------------------
def file_contains(path: Path | None, needle: str) -> bool:
    if not path or not path.is_file():
        return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return needle in handle.read()
    except OSError:
        return False


def last_entry_time(path: Path | None) -> float | None:
    """Epoch seconds of the last timestamped entry; falls back to the file's mtime."""
    if not path or not path.is_file():
        return None
    try:
        size = path.stat().st_size
        with open(path, "rb") as handle:
            handle.seek(max(0, size - 65536))
            tail = handle.read().decode("utf-8", errors="replace").splitlines()
        for line in reversed(tail):
            try:
                stamp = json.loads(line).get("timestamp")
            except (json.JSONDecodeError, AttributeError):
                continue
            if isinstance(stamp, (int, float)):
                return stamp / 1000 if stamp > 1e11 else float(stamp)
            if isinstance(stamp, str):
                try:
                    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
                except ValueError:
                    continue
        return path.stat().st_mtime
    except OSError:
        return None
