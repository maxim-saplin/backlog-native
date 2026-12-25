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


def run_checks(repo: Path, roster: Roster | None = None, herdr: Herdr | None = None, teams: list | None = None) -> list[Item]:
    """Check the host and repo. With `teams`, check only what those teams need: `team up claude` must not fail on Pi."""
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
    selected = list(teams) if teams else list(roster.teams.values())
    harnesses = {t.harness for t in selected}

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
            add(OK if status.startswith("current") else FAIL, f"herdr {kind} integration", status,
                "" if status.startswith("current") else f"Run `herdr integration install {kind}` (host-level; team never does it).")

    # Claude binary
    if "claude" in harnesses:
        done = run([binary("claude"), "--version"], timeout=15)
        add(OK if done.returncode == 0 else FAIL, "claude", done.stdout.strip() or "not found",
            "" if done.returncode == 0 else "Install Claude Code and make `claude` available on PATH.")

    groups: dict[str, list] = {}
    for team in selected:
        if team.harness == "pi":
            groups.setdefault(team.agent_dir, []).append(team)
    for agent_dir, teams in groups.items():
        with pihost.using_agent_dir(repo, agent_dir):
            _check_pi(repo, teams, state, add)

    stale = [q for q in roster.ignored if q.partition("/")[0] in {t.name for t in selected}]
    if stale:
        add(WARN, "roster model/effort ignored", ", ".join(stale),
            "`model` and `effort` in .agents/team.toml are ignored; pick them inside each session. Delete the lines.")
    skipped = [r.qualified for t in selected for r in t.roles if r.permissions == "skip"]
    if skipped:
        add(WARN, "permissions skipped", ", ".join(skipped) + " run with --dangerously-skip-permissions",
            "Intentional? Remove `permissions = \"skip\"` from .agents/team.toml and `team restart` the role.")
    _check_wakes(repo, state, add)
    unacked = state.alerts()
    if unacked:
        add(WARN, "alerts", f"{len(unacked)} unacknowledged: " + "; ".join(a["message"] for a in unacked[-3:]),
            "Read .team/alerts.jsonl, then run `team ack`.")
    return items


def _check_pi(repo: Path, teams: list, state: State, add) -> None:
    alive, detail = pihost.broker_status()
    if alive:
        add(OK, "intercom broker", detail)
    elif pihost.broker_not_started():
        # Normal on a host where no Pi session runs yet: the first Pi role started spawns the broker.
        add(WARN, "intercom broker", detail + " (no Pi session has started it yet)",
            "Nothing to do before `team up`: the first Pi role started spawns it. Until then `team send` to Pi roles uses herdr.")
    else:
        add(FAIL, "intercom broker", detail,
            "Start any Pi session with pi-intercom loaded (it spawns the broker); team never restarts a broker.")

    declared = pihost.project_declared(repo)
    configured, project_listed, error = pihost.configured_packages(repo)
    configured = {**declared, **configured}  # an untrusted project's packages are hidden from `pi list`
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

    # Trust, decided from Pi's real behaviour and from PROJECT-scoped items only: user-scoped packages (often the same
    # pi-intercom) load either way and would give a false OK.
    if declared:
        hidden = [n for n in declared if n not in project_listed]
        if hidden:
            _, approved_project, _err = pihost.configured_packages(repo, approve=True)
            if all(n in approved_project for n in hidden):
                add(FAIL, "pi project trust", "the project's packages are listed only with --approve: this project is not trusted",
                    f"Trust it once: run `pi` in {repo} and answer the prompt, or `/trust`. "
                    "Until then Pi silently skips .pi/settings.json and .pi/extensions.")
            else:
                add(FAIL, "pi project trust", "Pi does not list the project's declared packages even with --approve",
                    "Check .pi/settings.json is valid JSON and `pi list --approve` in the repo.")
        else:
            add(OK, "pi project trust", "project-scoped packages are listed without --approve")
    else:
        add(WARN, "pi project trust", "no project-scoped packages declared, so trust cannot be judged", "Run `team init`.")

    loaded, err = pihost.loaded_commands(repo, approve=False)
    if err:
        add(FAIL, "pi extensions loaded", err, "Run `pi --mode rpc` manually in the repo to see the failure.")
    elif pihost.intercom_loaded(loaded):
        add(OK, "pi extensions loaded", "pi-intercom loaded in a fresh session")
    else:
        add(FAIL, "pi extensions loaded", "pi-intercom is not loaded in a fresh session in this repo",
            "Check the baseline above, project trust, and enable pi-intercom/index.ts in `pi config`.")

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
        sessions, err = pihost.intercom_sessions(repo)
        if sessions is None:
            add(WARN, "intercom names", f"could not list sessions: {err}")
        else:
            mine_names = {r.qualified for t in teams for r in t.roles}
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
    from .host import alert_route
    records = [r for r in wakes.all_records(state) if r.get("status") == "armed"]
    every = [r for r in records if r["type"] == "every"]
    driver = wakes.scheduler(repo)
    if isinstance(driver, wakes.Launchd):
        try:
            driver.ctl('print', driver.domain)
            add(OK, 'launchd', f'{driver.domain} available; use --probe-scheduler to verify execution')
        except TeamError as exc:
            add(FAIL, 'launchd', str(exc), 'Run from a logged-in macOS GUI session.')
    else:
        from .host import cron_running
        running, detail = cron_running()
        if running is False:
            add(FAIL if every else WARN, "cron daemon", detail, "Start cron (e.g. `sudo systemctl enable --now cron`); every-wakes need it.")
        elif running is None:
            add(WARN, "cron daemon", detail)
        else:
            add(OK, "cron daemon", detail)
    ok, route = alert_route()
    add(OK if ok else WARN, "alert route", route,
        "" if ok else "Install notify-send (libnotify-bin) or run on macOS; alerts still land in .team/alerts.jsonl.")
    for rec in every:
        for path in rec.get("paths", []):
            if not Path(path).exists():
                source = 'LaunchAgent' if rec.get('scheduler') == 'launchd' else 'cron line'
                add(FAIL, f"wake {rec['id']}", f"{source} uses {path}, which no longer exists",
                    f"`team cancel {rec['id']}` and re-arm from the current install.")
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
