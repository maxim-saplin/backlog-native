"""Pi-specific host probes: packages, trust, loaded extensions, models and the intercom broker."""
from __future__ import annotations

import hashlib
import json
import os
import socket
from pathlib import Path

from .baseline import name_of
from .util import binary, run


def agent_dir() -> Path:
    configured = os.environ.get("PI_CODING_AGENT_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".pi" / "agent"


def intercom_cli() -> Path:
    override = os.environ.get("TEAM_INTERCOM_CLI")
    return Path(override) if override else agent_dir() / "npm" / "node_modules" / "pi-intercom" / "cli.mjs"


def configured_packages(repo: Path) -> tuple[dict[str, str], str | None]:
    """Map package name -> source as written (`npm:pi-intercom@0.19.0`) from `pi list` run in the repo."""
    done = run([binary("pi"), "list"], cwd=repo, timeout=30)
    if done.returncode != 0:
        return {}, (done.stderr or done.stdout).strip() or f"pi list exited {done.returncode}"
    found: dict[str, str] = {}
    for line in done.stdout.splitlines():
        if line.startswith("  ") and not line.startswith("   "):
            source = line.strip().removesuffix(" (filtered)")
            found[name_of(source)] = source
    return found, None


def project_settings(repo: Path) -> dict:
    try:
        return json.loads((repo / ".pi" / "settings.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def project_declared(repo: Path) -> dict[str, str]:
    out = {}
    for entry in project_settings(repo).get("packages", []):
        source = entry if isinstance(entry, str) else entry.get("source", "")
        if source:
            out[name_of(source)] = source
    return out


def is_trusted(repo: Path) -> tuple[bool, str]:
    """Pi loads `.pi/settings.json` and `.pi/extensions` only after trust; mirrors ~/.pi/agent/trust.json."""
    needs = (repo / ".pi" / "settings.json").exists() or (repo / ".pi" / "extensions").exists()
    if not needs:
        return True, "nothing project-local to trust"
    try:
        settings = json.loads((agent_dir() / "settings.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        settings = {}
    if settings.get("defaultProjectTrust") == "always":
        return True, "defaultProjectTrust is always"
    try:
        trust = json.loads((agent_dir() / "trust.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        trust = {}
    for candidate in (repo, *repo.parents):
        if str(candidate) in trust:
            return bool(trust[str(candidate)]), f"saved decision for {candidate}"
    return False, "no saved trust decision"


def loaded_commands(repo: Path) -> tuple[list[dict], str | None]:
    """Extension commands visible to a fresh RPC session in the repo, without a model call."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("PI_INTERCOM_SESSION_ID", "PI_SESSION_ID", "PI_SESSION_FILE") and not k.startswith("HERDR_")}
    done = run([binary("pi"), "--mode", "rpc", "--no-session", "--offline", "--approve"],
               input='{"id":"team-check","type":"get_commands"}\n', cwd=repo, env=env, timeout=45)
    if done.returncode != 0:
        return [], f"pi rpc exited {done.returncode}: {(done.stderr or '').strip()[:200]}"
    for line in done.stdout.splitlines():
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("id") == "team-check":
            if rec.get("success") is True and isinstance(rec.get("data", {}).get("commands"), list):
                return [c for c in rec["data"]["commands"] if isinstance(c, dict)], None
            break
    return [], "pi did not return a valid get_commands response"


def intercom_loaded(commands: list[dict]) -> bool:
    for command in commands:
        info = command.get("sourceInfo") or {}
        if command.get("name") == "intercom" and command.get("source") == "extension":
            source, path = str(info.get("source", "")), str(info.get("path", ""))
            if name_of(source) == "npm:pi-intercom" or "pi-intercom" in Path(path).parts:
                return True
    return False


def listed_models() -> set[str] | None:
    done = run([binary("pi"), "--list-models"], timeout=30)
    if done.returncode != 0:
        return None
    models = set()
    for line in done.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            models.add(f"{parts[0]}/{parts[1]}")
    return models


# --- intercom broker -----------------------------------------------------------------------------
def broker_paths() -> tuple[Path, Path]:
    base = agent_dir() / "intercom"
    return base / "broker.pid", base / "broker.sock"


def broker_status() -> tuple[bool, str]:
    """Alive means: pid file names a live process AND the socket accepts a connection (not just exists)."""
    pid_file, sock_file = broker_paths()
    if not sock_file.exists():
        return False, f"no broker socket at {sock_file}"
    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, 0)
    except (OSError, ValueError):
        return False, f"broker pid file {pid_file} is missing or names a dead process"
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    probe.settimeout(3)
    try:
        probe.connect(str(sock_file))
    except OSError as exc:
        return False, f"broker socket {sock_file} does not accept connections ({exc.strerror or exc})"
    finally:
        probe.close()
    return True, f"pid {pid}, socket accepts connections"


def intercom_sessions() -> tuple[list[dict] | None, str | None]:
    done = run([binary("node"), str(intercom_cli()), "list", "--json"], timeout=20)
    if done.returncode != 0:
        return None, (done.stderr or done.stdout).strip()[:200] or f"exit {done.returncode}"
    try:
        return json.loads(done.stdout).get("sessions", []), None
    except json.JSONDecodeError:
        return None, "intercom list returned invalid JSON"


def sha256(path: Path) -> str | None:
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None
