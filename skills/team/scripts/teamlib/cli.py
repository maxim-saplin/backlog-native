"""Argument parsing and dispatch for `team`."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import init as initmod
from . import wakes
from .check import FAIL, render, run_checks
from .herdr import Herdr
from .roster import find_repo, load
from .send import deliver, resolve, wire_text  # noqa: F401
from .state import State
from .up import restart, status, up
from .util import FAIL as EXIT_FAIL, OK, USAGE, TeamError


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="team", description=__doc__)
    p.add_argument("--repo", help="repository root (default: nearest parent with .agents/team.toml)")
    sub = p.add_subparsers(dest="cmd", required=True)

    i = sub.add_parser("init", help="write the roster and repo-local setup")
    i.add_argument("--team", action="append", default=[], metavar="NAME:HARNESS[:WORKSPACE]")
    i.add_argument("--role", action="append", default=[], metavar="NAME[,prompt=..][,permissions=..]")
    i.add_argument("--force", action="store_true", help="overwrite an existing roster")
    i.add_argument("--update-extension", action="store_true")
    i.add_argument("--skip-permissions", action="store_true", help="set permissions = \"skip\" on every Claude role (unattended; see references/claude-code.md)")
    i.add_argument("--no-install", action="store_true", help="skip `pi install -l` (offline)")

    c = sub.add_parser("check", help="verify the host and repo; prints fixes, installs nothing")
    c.add_argument("team", nargs="?", help="check only what this team needs")
    c.add_argument('--probe-scheduler', action='store_true', help='schedule and remove a disposable test job')
    u = sub.add_parser("up", help="start a team (or --all) in herdr")
    u.add_argument("team", nargs="?")
    u.add_argument("--all", action="store_true")
    u.add_argument("--no-check", action="store_true")
    sub.add_parser("status", help="show every role's state")
    r = sub.add_parser("restart", help="close and reopen one role, resuming its session")
    r.add_argument("role")
    r.add_argument("--force", action="store_true")

    s = sub.add_parser("send", help="deliver a waking message to <team>/<role>")
    s.add_argument("target")
    s.add_argument("text")
    e = sub.add_parser("every", help="recurring wake via launchd or cron")
    e.add_argument("interval")
    e.add_argument("agent")
    e.add_argument("text")
    e.add_argument("--while", dest="while_cmd", help="shell command: exit 0 keeps the wake, exit 1 removes it")
    w = sub.add_parser("when", help="one-shot wake on pid:<n> | file:<path> | cmd:<command>")
    w.add_argument("condition")
    w.add_argument("agent")
    w.add_argument("text")
    sub.add_parser("wakes", help="list armed wakes and last results")
    c = sub.add_parser("cancel", help="remove a wake by id")
    c.add_argument("id")
    a = sub.add_parser("ack", help="acknowledge alerts")
    a.add_argument("id", nargs="?", default="all")

    t = sub.add_parser("tick")  # internal: invoked by cron
    t.add_argument("id")
    wt = sub.add_parser("_wait")  # internal: detached `when` waiter
    wt.add_argument("id")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return dispatch(args)
    except TeamError as exc:
        print(f"team: {exc}", file=sys.stderr)
        return exc.code


def dispatch(args) -> int:
    cmd = args.cmd
    if cmd == "init":
        repo = Path(args.repo).resolve() if args.repo else find_repo(must_have_roster=False)
        teams = None
        if args.team:
            # keep argv order so each --role attaches to the --team before it
            order = [(i, v) for i, v in _positions(sys.argv[1:], "--team")][: len(args.team)]
            roles = [(i, v) for i, v in _positions(sys.argv[1:], "--role")][: len(args.role)]
            teams = initmod.parse_team_specs(order, roles, repo, args.skip_permissions)
        for line in initmod.init(repo, teams, force=args.force, update_extension=args.update_extension, skip_install=args.no_install):
            print(line)
        roster = load(repo)
        print()
        print(render(run_checks(repo, roster)))
        print()
        print("\n".join(initmod.host_notes(roster)))
        return OK
    repo = Path(args.repo).resolve() if args.repo else find_repo()
    if cmd == "tick":
        return wakes.tick(repo, args.id)
    if cmd == "_wait":
        return wakes.wait_loop(repo, args.id)
    herdr = Herdr()
    if cmd == "check":
        roster = load(repo) if args.team else None
        if args.probe_scheduler:
            print(f'[  ok] {wakes.probe_scheduler(repo)}: disposable job executed and removed')
        items = run_checks(repo, roster, herdr, roster.select(args.team) if roster else None)
        print(render(items))
        return EXIT_FAIL if any(i.level == FAIL for i in items) else OK
    roster = load(repo)
    if cmd == "up":
        if not args.all and not args.team:
            raise TeamError("Name a team or pass --all.", USAGE)
        for line in up(repo, roster, roster.select(args.team, args.all), herdr, skip_check=args.no_check):
            print(line)
        return OK
    if cmd == "status":
        print("\n".join(status(repo, roster, herdr)))
        return OK
    if cmd == "restart":
        print(restart(repo, roster, resolve(roster, args.role), herdr, args.force))
        return OK
    if cmd == "send":
        res = deliver(roster, State(repo), herdr, args.target, args.text)
        print(f"{res.status} {res.msg_id}" + (f" via {res.route}" if res.route else "") + (f": {res.detail}" if res.detail else ""))
        return res.code
    if cmd == "every":
        rec = wakes.arm_every(repo, args.interval, args.agent, args.text, args.while_cmd)
        print(f"armed {rec['id']}: every {rec['interval']} -> {rec['agent']} ({rec['scheduler']})")
        return OK
    if cmd == "when":
        rec = wakes.arm_when(repo, args.condition, args.agent, args.text)
        print(f"armed {rec['id']}: when {rec['condition_text']} -> {rec['agent']} (waiter pid {rec['waiter_pid']})")
        return OK
    if cmd == "wakes":
        print(wakes.render_wakes(repo))
        return OK
    if cmd == "cancel":
        print("cancelled" if wakes.cancel(repo, args.id) else f"no wake {args.id}")
        return OK
    if cmd == "ack":
        print(f"acknowledged {State(repo).acknowledge(args.id)} alert(s)")
        return OK
    return USAGE


def _positions(argv: list[str], flag: str):
    """Yield (argv index, value) for each occurrence of a repeatable flag, preserving order across flags."""
    for index, token in enumerate(argv):
        if token == flag and index + 1 < len(argv):
            yield index, argv[index + 1]
        elif token.startswith(flag + "="):
            yield index, token.split("=", 1)[1]
