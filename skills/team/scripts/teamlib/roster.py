"""The repository roster `.agents/team.toml`: teams, roles and qualified names."""
from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .util import TeamError, USAGE

ROSTER_REL = Path(".agents") / "team.toml"
STATE_REL = Path(".team")
HARNESSES = ("pi", "claude")
NAME_RE = re.compile(r"^[^\s/]+$")


@dataclass(frozen=True)
class Role:
    team: str
    name: str
    harness: str
    workspace: str
    prompt: str = ""
    agent_dir: str = ""  # Pi only: a separate Pi config dir (own settings, auth, trust and intercom broker)
    permissions: str = ""  # "skip" => Claude --dangerously-skip-permissions; empty = harness default

    @property
    def qualified(self) -> str:
        return f"{self.team}/{self.name}"

    @property
    def agent_name(self) -> str:
        """Herdr agent name: qualified names contain `/` and `&`, so use a slug for the herdr handle."""
        return re.sub(r"[^A-Za-z0-9._-]+", "-", self.qualified).strip("-").lower() or "agent"


@dataclass
class Team:
    name: str
    harness: str
    workspace: str
    agent_dir: str = ""
    env: dict[str, str] = field(default_factory=dict)  # extra env for the team's herdr panes; ${REPO} and $VAR expand
    roles: list[Role] = field(default_factory=list)


@dataclass
class Roster:
    repo: Path
    teams: dict[str, Team]
    ignored: tuple[str, ...] = ()  # `<team>/<role>` entries that still carry the retired `model` or `effort` keys

    def roles(self) -> list[Role]:
        return [role for team in self.teams.values() for role in team.roles]

    def find(self, qualified: str) -> Role:
        team_name, sep, role_name = qualified.partition("/")
        team = self.teams.get(team_name)
        if not sep or not team:
            raise TeamError(f"Unknown team in {qualified!r}; use <team>/<role>. Teams: {', '.join(self.teams) or 'none'}.", USAGE)
        for role in team.roles:
            if role.name == role_name:
                return role
        raise TeamError(f"Unknown role in {qualified!r}. {team.name} roles: {', '.join(r.name for r in team.roles)}.", USAGE)

    def select(self, team: str | None, all_teams: bool = False) -> list[Team]:
        if all_teams:
            return list(self.teams.values())
        if team not in self.teams:
            raise TeamError(f"Unknown team {team!r}. Teams: {', '.join(self.teams) or 'none'}.", USAGE)
        return [self.teams[team]]


def _permissions(team: str, role: str, spec: dict, harness: str) -> str:
    value = str(spec.get("permissions", ""))
    if value and harness != "claude":
        raise TeamError(f"Role {team}/{role}: permissions only applies to Claude roles.", USAGE)
    if value not in ("", "skip"):
        raise TeamError(f"Role {team}/{role}: permissions must be \"skip\" or omitted, got {value!r}.", USAGE)
    return value


def find_repo(start: Path | None = None, *, must_have_roster: bool = True) -> Path:
    """TEAM_REPO wins; otherwise walk up from `start` looking for the roster (or a git root for init)."""
    env = os.environ.get("TEAM_REPO")
    if env:
        return Path(env).resolve()
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / ROSTER_REL).is_file():
            return candidate
    if must_have_roster:
        raise TeamError(f"No {ROSTER_REL} found from {here}. Run `team init` first.", USAGE)
    for candidate in (here, *here.parents):
        if (candidate / ".git").exists():
            return candidate
    return here


def load(repo: Path) -> Roster:
    path = repo / ROSTER_REL
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise TeamError(f"No roster at {path}. Run `team init`.", USAGE)
    return parse(text, repo, str(path))


def parse(text: str, repo: Path, label: str = "roster") -> Roster:
    path = label
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise TeamError(f"Roster {path} is not valid TOML: {exc}", USAGE)
    teams: dict[str, Team] = {}
    ignored: list[str] = []
    raw_teams = data.get("teams")
    if not isinstance(raw_teams, dict) or not raw_teams:
        raise TeamError(f"Roster {path} defines no [teams.<name>].", USAGE)
    for name, body in raw_teams.items():
        if not NAME_RE.match(name):
            raise TeamError(f"Team name {name!r} must not contain spaces or '/'.", USAGE)
        harness = body.get("harness")
        if harness not in HARNESSES:
            raise TeamError(f"Team {name!r}: harness must be one of {', '.join(HARNESSES)}, got {harness!r}.", USAGE)
        workspace = body.get("workspace") or f"{name}/{repo.name}"
        agent_dir = str(body.get("agent_dir", ""))
        if agent_dir and harness != "pi":
            raise TeamError(f"Team {name!r}: agent_dir only applies to Pi teams.", USAGE)
        env = body.get("env", {})
        if not isinstance(env, dict) or any(not isinstance(k, str) or not isinstance(v, str) for k, v in env.items()):
            raise TeamError(f"Team {name!r}: env must be a table of string values.", USAGE)
        team = Team(name, harness, workspace, agent_dir, dict(env))
        roles = body.get("roles")
        if not isinstance(roles, dict) or not roles:
            raise TeamError(f"Team {name!r} has no roles ([teams.{name}.roles.<role>]).", USAGE)
        for role_name, spec in roles.items():
            if not NAME_RE.match(role_name):
                raise TeamError(f"Role name {role_name!r} in team {name!r} must not contain spaces or '/'.", USAGE)
            if not isinstance(spec, dict):
                raise TeamError(f"Role {name}/{role_name} must be a table.", USAGE)
            if "model" in spec or "effort" in spec:
                ignored.append(f"{name}/{role_name}")
            team.roles.append(Role(name, role_name, harness, workspace, str(spec.get("prompt", "")),
                                   permissions=_permissions(name, role_name, spec, harness), agent_dir=agent_dir))
        teams[name] = team
    slugs: dict[str, str] = {}
    for team in teams.values():
        for role in team.roles:
            other = slugs.setdefault(role.agent_name, role.qualified)
            if other != role.qualified:
                raise TeamError(f"Roles {other!r} and {role.qualified!r} collide on the herdr handle {role.agent_name!r} "
                                "(case and punctuation are folded); rename one.", USAGE)
    workspaces = [t.workspace for t in teams.values()]
    if len(set(workspaces)) != len(workspaces):
        raise TeamError("Two teams share one herdr workspace label; give each team its own.", USAGE)
    return Roster(repo, teams, tuple(ignored))


def dump(teams: dict[str, dict]) -> str:
    """Write a roster. `teams` maps name -> {harness, workspace, roles: {role: {prompt, permissions}}}."""
    def q(value: str) -> str:
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    lines = ["# Agent team roster. Edit freely; run `team check` afterwards.", ""]
    for name, team in teams.items():
        lines += [f"[teams.{name}]", f"harness = {q(team['harness'])}", f"workspace = {q(team['workspace'])}"]
        if team.get("agent_dir"):
            lines.append(f"agent_dir = {q(team['agent_dir'])}")
        if team.get("env"):
            items = ", ".join(f"{q(k)} = {q(v)}" for k, v in team["env"].items())
            lines.append(f"env = {{ {items} }}")
        lines.append("")
        for role, spec in team["roles"].items():
            lines.append(f"[teams.{name}.roles.{q(role)}]")
            for key in ("prompt", "permissions"):
                if spec.get(key):
                    lines.append(f"{key} = {q(spec[key])}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
