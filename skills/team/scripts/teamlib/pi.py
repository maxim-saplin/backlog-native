"""Pi-specific host probes: packages, trust, loaded extensions, models and the intercom broker."""
from __future__ import annotations

import hashlib
import json
import os
import socket
from contextlib import contextmanager
from pathlib import Path

from .baseline import name_of
from .util import binary, run


def agent_dir() -> Path:
    configured = os.environ.get("PI_CODING_AGENT_DIR", "").strip()
    return Path(configured).expanduser() if configured else Path.home() / ".pi" / "agent"


@contextmanager
def using_agent_dir(repo: Path, rel: str):
    """Point Pi and the intercom CLI at a team's own Pi config dir (its own broker) for the duration."""
    if not rel:
        yield
        return
    old = os.environ.get("PI_CODING_AGENT_DIR")
    os.environ["PI_CODING_AGENT_DIR"] = str((repo / rel).resolve())
    try:
        yield
    finally:
        if old is None:
            os.environ.pop("PI_CODING_AGENT_DIR", None)
        else:
            os.environ["PI_CODING_AGENT_DIR"] = old


def intercom_cli(repo: Path | None = None) -> Path:
    """The pi-intercom CLI: a project-local install (`pi install -l`, what the baseline uses) wins over the user's."""
    override = os.environ.get("TEAM_INTERCOM_CLI")
    if override:
        return Path(override)
    user = agent_dir() / "npm" / "node_modules" / "pi-intercom" / "cli.mjs"
    if repo is not None:
        local = repo / ".pi" / "npm" / "node_modules" / "pi-intercom" / "cli.mjs"
        if local.is_file():
            return local
    return user


def configured_packages(repo: Path, approve: bool = False) -> tuple[dict[str, str], dict[str, str], str | None]:
    """(all, project_only, error): package name -> source as written, from `pi list` run in the repo.

    Without `approve` this is what Pi really shows for the repo today. A project's packages are hidden until the
    project is trusted, while user-scoped ones (often the same pi-intercom) always show, so trust must be judged
    from the project section alone."""
    done = run([binary("pi"), "list", *(["--approve"] if approve else [])], cwd=repo, timeout=30)
    if done.returncode != 0:
        return {}, {}, (done.stderr or done.stdout).strip() or f"pi list exited {done.returncode}"
    found: dict[str, str] = {}
    project: dict[str, str] = {}
    scope = ""
    for line in done.stdout.splitlines():
        if line and not line.startswith(" "):
            scope = "project" if line.lower().startswith("project") else "user"
        elif line.startswith("  ") and not line.startswith("   "):
            source = line.strip().removesuffix(" (filtered)")
            found[name_of(source)] = source
            if scope == "project":
                project[name_of(source)] = source
    return found, project, None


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


def loaded_commands(repo: Path, approve: bool) -> tuple[list[dict], str | None]:
    """Extension commands visible to a fresh RPC session in the repo, without a model call.

    Without `approve` this is what Pi really loads for this repo today (saved trust decision or none); with it,
    what a trusted session would load. The difference is how we detect an untrusted project."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("PI_INTERCOM_SESSION_ID", "PI_SESSION_ID", "PI_SESSION_FILE") and not k.startswith("HERDR_")}
    # Not --offline: a real Pi start installs missing project packages (a fresh clone has no .pi/npm), and so must
    # this probe, or it reports pi-intercom missing until something else happens to install it.
    done = run([binary("pi"), "--mode", "rpc", "--no-session", *(["--approve"] if approve else [])],
               input='{"id":"team-check","type":"get_commands"}\n', cwd=repo, env=env, timeout=180)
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


def broker_not_started() -> bool:
    """No socket and nothing in the way of creating one: the broker simply has not been spawned on this host yet."""
    pid_file, sock_file = broker_paths()
    base = sock_file.parent
    if sock_file.exists() or sock_file.is_symlink():
        return False
    if base.exists():
        return base.is_dir() and os.access(base, os.W_OK | os.X_OK)
    parent = next((p for p in base.parents if p.exists()), None)
    return parent is not None and parent.is_dir() and os.access(parent, os.W_OK | os.X_OK)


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


def intercom_sessions(repo: Path | None = None) -> tuple[list[dict] | None, str | None]:
    done = run([binary("node"), str(intercom_cli(repo)), "list", "--json"], timeout=20)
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
