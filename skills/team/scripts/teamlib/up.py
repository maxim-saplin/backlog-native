"""`team up`, `team status`, `team restart`: roster-driven start of roles in herdr, resuming saved sessions."""
from __future__ import annotations

import os
from pathlib import Path

from .check import FAIL, render, run_checks
from .harness import harness_for, new_session_id
from .herdr import Herdr
from .roster import Role, Roster, Team
from .state import State
from .util import TeamError, USAGE


def _expanded_env(team: Team, repo: Path) -> dict[str, str]:
    """Team env values may reference ${REPO} and the caller's environment variables (e.g. ${PATH})."""
    return {key: os.path.expandvars(value.replace("${REPO}", str(repo))) for key, value in team.env.items()}


def _workspace(herdr: Herdr, team: Team, repo: Path, create: bool) -> tuple[str | None, dict | None]:
    matches = [w for w in herdr.workspaces() if w.get("label") == team.workspace]
    if len(matches) > 1:
        raise TeamError(f"More than one herdr workspace is labelled {team.workspace!r}; rename one first.")
    if matches:
        return str(matches[0]["workspace_id"]), None
    if not create:
        return None, None
    made = herdr.create_workspace(team.workspace, str(repo), env=_expanded_env(team, repo))
    ids = (made.get("workspace", {}).get("workspace_id"), made.get("tab", {}).get("tab_id"), made.get("root_pane", {}).get("pane_id"))
    if not all(ids):
        raise TeamError("herdr did not return workspace, tab and root pane ids.")
    return ids[0], {"tab_id": ids[1], "pane_id": ids[2]}


def _capture(state: State, roster: Roster, herdr: Herdr) -> None:
    """Remember the session identity of every live role so a later start resumes it."""
    for agent in herdr.agents():
        for role in roster.roles():
            if agent.get("name") == role.agent_name:
                identity = harness_for(role).identity(agent)
                if identity:
                    state.save_session(role.qualified, identity)


def _role_tab(herdr: Herdr, workspace_id: str, role: Role) -> tuple[dict | None, dict | None]:
    tabs = [t for t in herdr.tabs(workspace_id) if t.get("label") == role.qualified]
    if len(tabs) > 1:
        raise TeamError(f"Multiple herdr tabs are labelled {role.qualified!r} in workspace {role.workspace!r}.")
    if not tabs:
        return None, None
    panes = [p for p in herdr.panes(workspace_id) if p.get("tab_id") == tabs[0].get("tab_id")]
    return tabs[0], (panes[0] if panes else None)


def start_role(herdr: Herdr, state: State, repo: Path, workspace_id: str, role: Role, root: dict | None,
               env: dict[str, str] | None = None) -> str:
    live = herdr.find_agent(role.agent_name)
    if live:
        return f"already open ({live.get('agent_status', 'unknown')})"
    tab, pane = _role_tab(herdr, workspace_id, role)
    if tab and pane:
        pane_id, tab_id = pane["pane_id"], tab["tab_id"]
        if pane.get("cwd") != str(repo):
            raise TeamError(f"{role.qualified}: tab is not in {repo}; inspect it first.")
        if not herdr.shell_is_idle(pane_id):
            raise TeamError(f"{role.qualified}: tab is not at an available shell prompt; inspect it first.")
    elif root:
        pane_id, tab_id = root["pane_id"], root["tab_id"]
        herdr.rename_tab(tab_id, role.qualified)
    else:
        made = herdr.create_tab(workspace_id, role.qualified, str(repo), env=env)
        tab_id, pane_id = made.get("tab", {}).get("tab_id"), made.get("root_pane", {}).get("pane_id")
        if not tab_id or not pane_id:
            raise TeamError(f"herdr did not return a tab and root pane for {role.qualified}.")
    harness = harness_for(role)
    args, session = harness.start_args(role, state.sessions().get(role.qualified, {}), repo, new_session_id())
    state.save_session(role.qualified, session)
    try:
        herdr.start_agent(role.agent_name, harness.herdr_kind, pane_id, args)
    except TeamError as exc:
        if "blocked during startup" in str(exc):
            raise TeamError(f"{role.qualified} stopped at a first-run prompt in pane {pane_id} (tab {role.qualified!r}). "
                            "Answer it there (Claude: folder trust; Pi: project trust), then run `team up` again; "
                            "the pane and its session are kept.") from exc
        raise
    return f"started in {tab_id}" + (" (resumed)" if "--resume" in args or "--session" in args else "")


def up(repo: Path, roster: Roster, teams: list[Team], herdr: Herdr, skip_check: bool = False) -> list[str]:
    state, out = State(repo), []
    if not skip_check:
        items = run_checks(repo, roster, herdr, teams)
        failures = [i for i in items if i.level == FAIL]
        if failures:
            raise TeamError("Refusing to start; `team check` fails:\n" + render(items))
    _capture(state, roster, herdr)
    for team in teams:
        env = _expanded_env(team, repo)
        workspace_id, root = _workspace(herdr, team, repo, create=True)
        for role in team.roles:
            out.append(f"{role.qualified}: {start_role(herdr, state, repo, workspace_id, role, root if not _has_tab(herdr, workspace_id, role) else None, env)}")
            root = None
    _capture(state, roster, herdr)
    return out


def _has_tab(herdr: Herdr, workspace_id: str, role: Role) -> bool:
    return any(t.get("label") == role.qualified for t in herdr.tabs(workspace_id))


def status(repo: Path, roster: Roster, herdr: Herdr) -> list[str]:
    state, out = State(repo), []
    agents = {a.get("name"): a for a in herdr.agents()}
    saved = state.sessions()
    for team in roster.teams.values():
        workspace_id, _ = _workspace(herdr, team, repo, create=False)
        out.append(f"{team.name} ({team.harness}) workspace {team.workspace!r}: " + (workspace_id or "not open"))
        for role in team.roles:
            agent = agents.get(role.agent_name)
            if agent:
                out.append(f"  {role.qualified}: {agent.get('agent_status', 'unknown')}")
            elif role.qualified in saved:
                out.append(f"  {role.qualified}: closed; saved session")
            else:
                out.append(f"  {role.qualified}: missing; up will create a fresh session")
    return out


def restart(repo: Path, roster: Roster, role: Role, herdr: Herdr, force: bool = False) -> str:
    state = State(repo)
    team = roster.teams[role.team]
    agent = herdr.find_agent(role.agent_name)
    _capture(state, roster, herdr)
    if agent:
        if agent.get("pane_id") == os.environ.get("HERDR_PANE_ID"):
            raise TeamError(f"{role.qualified} is the calling pane; restart it from another role or a plain terminal.", USAGE)
        if agent.get("agent_status") not in ("idle", "done") and not force:
            raise TeamError(f"Refusing to close {role.qualified} while herdr reports {agent.get('agent_status')}; use --force to override.")
        herdr.close_tab(str(agent["tab_id"]))
    workspace_id, root = _workspace(herdr, team, repo, create=True)
    return f"{role.qualified}: {start_role(herdr, state, repo, workspace_id, role, root, _expanded_env(team, repo))}"
