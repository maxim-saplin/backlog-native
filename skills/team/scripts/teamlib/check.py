"""`team check`: verify the host and repository are ready; print the fix for each failure; install nothing."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from . import pi as pihost
from .baseline import BASELINE, name_of
from .harness import harness_for
from .herdr import Herdr
from .roster import Roster, ROSTER_REL, load
from .state import State
from .util import SKILL_DIR, TeamError, binary, read_json, run

OK, WARN, FAIL = "ok", "warn", "FAIL"
COMPACTION_TARGET = Path(".pi") / "extensions" / "team-compaction.ts"
COMPACTION_RECORD = "compaction.json"


@dataclass
class Item:
    level: str
    label: str
    detail: str = ""
    fix: str = ""


def compaction_source() -> Path:
    return SKILL_DIR / "pi" / "team-compaction.ts"


def compaction_version() -> str:
    try:
        return (SKILL_DIR / "pi" / "VERSION").read_text().strip()
    except OSError:
        return "?"


def run_checks(repo: Path, roster: Roster | None = None, herdr: Herdr | None = None) -> list[Item]:
    items: list[Item] = []
    add = lambda level, label, detail="", fix="": items.append(Item(level, label, detail, fix))  # noqa: E731

    # Python
    ok = sys.version_info >= (3, 11)
    add(OK if ok else FAIL, "python", sys.version.split()[0], "" if ok else "Install Python 3.11 or newer and use it to run team.")

    # Roster
    if roster is None:
        try:
            roster = load(repo)
            add(OK, "roster", f"{ROSTER_REL}: {len(roster.teams)} team(s), {len(roster.roles())} role(s)")
        except TeamError as exc:
            add(FAIL, "roster", str(exc), "Run `team init`.")
            return items
    herdr = herdr or Herdr()
    state = State(repo)
    harnesses = {t.harness for t in roster.teams.values()}

    # herdr
    version = herdr.version()
    if not version:
        add(FAIL, "herdr", "herdr is not installed or not on PATH", "Install herdr (https://herdr.dev) and run it once.")
    else:
        running = herdr.server_running()
        add(OK if running else FAIL, "herdr", f"{version}; server {'running' if running else 'not running'}",
            "" if running else "Start herdr in a terminal (run `herdr`) so its server is up.")
        channel = herdr.channel() or ""
        if "stable" not in channel:
            add(WARN, "herdr channel", channel or "unknown", "Pin the stable channel: `herdr channel set stable`.")
        integrations = herdr.integrations()
        for kind in sorted(harnesses):
            status = integrations.get(kind, "unknown")
            add(OK if status.startswith("current") else WARN, f"herdr {kind} integration", status,
                "" if status.startswith("current") else f"Run `herdr integration install {kind}` (host-level; team never does it).")

    # Claude binary
    if "claude" in harnesses:
        done = run([binary("claude"), "--version"], timeout=15)
        add(OK if done.returncode == 0 else FAIL, "claude", done.stdout.strip() or "not found",
            "" if done.returncode == 0 else "Install Claude Code and make `claude` available on PATH.")

    pi_teams = [t for t in roster.teams.values() if t.harness == "pi"]
    if pi_teams:
        _check_pi(repo, roster, state, add)

    _check_wakes(repo, state, add)
    unacked = state.alerts()
    if unacked:
        add(WARN, "alerts", f"{len(unacked)} unacknowledged: " + "; ".join(a["message"] for a in unacked[-3:]),
            "Read .team/alerts.jsonl, then run `team ack`.")
    return items


def _check_pi(repo: Path, roster: Roster, state: State, add) -> None:
    alive, detail = pihost.broker_status()
    add(OK if alive else FAIL, "intercom broker", detail,
        "" if alive else "Start any Pi session with pi-intercom loaded (it spawns the broker); team never restarts a broker.")

    declared = pihost.project_declared(repo)
    configured, error = pihost.configured_packages(repo)
    if error:
        add(FAIL, "pi packages", error, "Check that `pi` runs: `pi --version`.")
    for source, tier in BASELINE:
        name = name_of(source)
        have = configured.get(name)
        local = name in declared
        if not have:
            level = FAIL if tier == "must" else WARN
            add(level, f"pi package {name}", f"missing ({tier})", f"pi install -l {source}")
        elif "@" not in have.removeprefix("npm:").lstrip("@"):
            add(WARN, f"pi package {name}", f"configured but not pinned: {have}", f"pi install -l {source}")
        else:
            add(OK, f"pi package {name}", have + ("" if local else " (user scope; project does not pin it)"))

    trusted, why = pihost.is_trusted(repo)
    add(OK if trusted else FAIL, "pi project trust", why,
        "" if trusted else f"Trust this project once: run `pi` in {repo} and answer the prompt, or `/trust`. "
        "Until then Pi silently skips .pi/settings.json and .pi/extensions.")

    commands, err = pihost.loaded_commands(repo)
    if err:
        add(FAIL, "pi extensions loaded", err, "Run `pi --mode rpc` manually in the repo to see the failure.")
    elif pihost.intercom_loaded(commands):
        add(OK, "pi extensions loaded", "pi-intercom loaded in a fresh session")
    else:
        add(FAIL, "pi extensions loaded", "pi-intercom is not loaded in a fresh session in this repo",
            "Enable pi-intercom/index.ts in `pi config`, or check project trust above.")

    # Models
    models = pihost.listed_models()
    wanted = sorted({r.model for t in roster.teams.values() if t.harness == "pi" for r in t.roles if r.model})
    if models is None:
        add(WARN, "pi models", "could not run `pi --list-models`", "Check `pi --list-models`.")
    else:
        for model in wanted:
            base = model.split(":")[0]
            add(OK if base in models else FAIL, f"pi model {base}", "listed" if base in models else "not listed",
                "" if base in models else "Pick a model from `pi --list-models` or log in: `pi auth login <provider>`.")

    # Compaction extension
    target = repo / COMPACTION_TARGET
    record = read_json(state.dir / COMPACTION_RECORD, {})
    mine, source = pihost.sha256(target), pihost.sha256(compaction_source())
    if mine is None:
        add(WARN, "team compaction extension", "not installed in .pi/extensions", "Run `team init` (copies it).")
    elif mine == source:
        add(OK, "team compaction extension", f"matches skill version {compaction_version()}")
    elif record.get("sha256") == mine:
        add(WARN, "team compaction extension", f"installed copy is skill version {record.get('version')}; skill has {compaction_version()}",
            "Run `team init --update-extension`.")
    else:
        add(WARN, "team compaction extension", "edited locally (differs from the pinned skill copy)",
            "Keep your edit, or restore with `team init --update-extension`.")

    # Name clash with another repository's live team (names are host-wide)
    if alive:
        sessions, err = pihost.intercom_sessions()
        if sessions is None:
            add(WARN, "intercom names", f"could not list sessions: {err}")
        else:
            mine_names = {r.qualified for t in pi_teams_of(roster) for r in t.roles}
            clash = [s for s in sessions if s.get("name") in mine_names and Path(s.get("cwd", "")).resolve() != repo]
            if clash:
                add(FAIL, "intercom names", "; ".join(f"{s['name']} is live in {s.get('cwd')}" for s in clash),
                    "Rename the team or role in .agents/team.toml; Pi intercom names are host-wide.")
            else:
                add(OK, "intercom names", "no clash with other repositories")


def pi_teams_of(roster: Roster):
    return [t for t in roster.teams.values() if t.harness == "pi"]


def _check_wakes(repo: Path, state: State, add) -> None:
    from . import wakes
    problems, armed = wakes.reconcile(repo)
    if problems:
        for p in problems:
            add(FAIL, f"wake {p['id']}", p["problem"], p["fix"])
    else:
        add(OK, "armed wakes", f"{armed} armed, all present")


def render(items: list[Item]) -> str:
    lines = []
    for item in items:
        lines.append(f"[{item.level:>4}] {item.label}" + (f": {item.detail}" if item.detail else ""))
        if item.fix and item.level != OK:
            lines.append(f"       fix: {item.fix}")
    failed = sum(1 for i in items if i.level == FAIL)
    warned = sum(1 for i in items if i.level == WARN)
    lines.append(f"{failed} failure(s), {warned} warning(s).")
    return "\n".join(lines)
