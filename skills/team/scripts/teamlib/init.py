"""`team init`: write the roster and repo-local setup. Never touches global Pi or Claude settings."""
from __future__ import annotations

import shutil
import time
from pathlib import Path

from . import pi as pihost
from .baseline import BASELINE, name_of
from .check import COMPACTION_RECORD, COMPACTION_TARGET, compaction_source, compaction_version
from .roster import ROSTER_REL, STATE_REL, dump, load, parse
from .state import State
from .util import TeamError, USAGE, atomic_write, binary, run, write_json


def parse_team_specs(specs: list[str], role_specs: list[tuple[int, str]], repo: Path, skip_permissions: bool = False) -> dict:
    """`--team name:harness[:workspace]` then `--role name[,prompt=..][,permissions=..]` for the preceding team."""
    teams: dict[str, dict] = {}
    names = []
    for _, spec in specs:
        parts = spec.split(":", 2)
        if len(parts) < 2:
            raise TeamError(f"--team {spec!r} must be name:harness[:workspace].", USAGE)
        name, harness = parts[0], parts[1]
        teams[name] = {"harness": harness, "workspace": parts[2] if len(parts) > 2 else f"{name}/{repo.name}", "roles": {}}
        names.append(name)
    for position, spec in role_specs:
        owner = [n for (p, _), n in zip(specs, names) if p < position]
        if not owner:
            raise TeamError("--role must follow a --team.", USAGE)
        head, *pairs = spec.split(",")
        role = {}
        for pair in pairs:
            key, _, value = pair.partition("=")
            if key in ("model", "effort"):
                raise TeamError(f"--role option {key!r} is not supported: pick the model and effort inside the session; "
                                "a restarted session keeps them.", USAGE)
            if key not in ("prompt", "permissions"):
                raise TeamError(f"--role option {key!r} must be prompt or permissions.", USAGE)
            role[key] = value
        if skip_permissions and teams[owner[-1]]["harness"] == "claude":
            role.setdefault("permissions", "skip")
        teams[owner[-1]]["roles"][head] = role
    for name, team in teams.items():
        if not team["roles"]:
            raise TeamError(f"--team {name} has no --role; add at least one.", USAGE)
    if skip_permissions and not any(t["harness"] == "claude" for t in teams.values()):
        raise TeamError("--skip-permissions applies to Claude roles, but no --team is a claude team.", USAGE)
    return teams


def init(repo: Path, teams: dict | None, *, force: bool = False, update_extension: bool = False,
         skip_install: bool = False) -> list[str]:
    log: list[str] = []
    path = repo / ROSTER_REL
    if path.exists() and not (force and teams):
        log.append(f"kept existing {ROSTER_REL}")
    elif teams:
        text = dump(teams)
        parse(text, repo, "the roster you described")  # validate before writing anything
        atomic_write(path, text)
        log.append(f"wrote {ROSTER_REL}")
    else:
        raise TeamError("No roster yet: pass --team/--role, or write .agents/team.toml first.", USAGE)
    roster = load(repo)

    state = State(repo)
    state.dir.mkdir(parents=True, exist_ok=True)
    gi = repo / ".gitignore"
    existing = gi.read_text(encoding="utf-8") if gi.exists() else ""
    have = {line.strip().rstrip("/") for line in existing.splitlines()}
    # .pi/npm/ is where Pi installs project-local packages; it must never be committed
    missing = [p for p in (str(STATE_REL), ".pi/npm") if p not in have]
    if missing:
        atomic_write(gi, existing + ("" if existing.endswith("\n") or not existing else "\n") + "".join(f"{p}/\n" for p in missing))
        log.append(f"added {', '.join(p + '/' for p in missing)} to .gitignore")

    pi_roles = [r for r in roster.roles() if r.harness == "pi"]
    for role in roster.roles():
        if role.prompt and not (repo / role.prompt).is_file():
            log.append(f"warning: prompt file {role.prompt} for {role.qualified} does not exist yet")
    if pi_roles:
        declared = pihost.project_declared(repo)
        for source, _tier in BASELINE:
            if name_of(source) in declared and declared[name_of(source)] == source:
                continue
            if skip_install:
                log.append(f"skipped (install): pi install -l {source}")
                continue
            done = run([binary("pi"), "install", "-l", "--approve", source], cwd=repo, timeout=300)
            if done.returncode != 0:
                raise TeamError(f"`pi install -l {source}` failed: {(done.stderr or done.stdout).strip()[:300]}")
            log.append(f"installed (project-local, pinned) {source}")
        log += _compaction(repo, state, update_extension)
    return log


def _compaction(repo: Path, state: State, update: bool) -> list[str]:
    """Copy the summary-prompt extension. When Pi compacts is Pi's own setting; `team init` never touches it."""
    log = []
    target, source = repo / COMPACTION_TARGET, compaction_source()
    if not target.exists() or update:
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        write_json(state.dir / COMPACTION_RECORD, {"version": compaction_version(), "sha256": pihost.sha256(target)})
        log.append(f"copied team compaction extension v{compaction_version()} to {COMPACTION_TARGET}")
    else:
        log.append(f"kept existing {COMPACTION_TARGET} (use --update-extension to replace)")
    return log


def host_notes(roster) -> list[str]:
    notes = ["Host-level items team never changes for you:"]
    for kind in sorted({t.harness for t in roster.teams.values()}):
        notes.append(f"  herdr integration install {kind}   # herdr integration, if `team check` warns")
    if any(t.harness == "pi" for t in roster.teams.values()):
        notes.append("  pi: answer the project-trust prompt once (or `/trust`) so .pi/settings.json and .pi/extensions load")
    notes.append("  `team every` uses launchd on macOS and cron on Linux; `team when` uses a detached waiter; `team wakes` lists them, `team cancel <id>` removes one")
    return notes
