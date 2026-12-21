"""The single herdr adapter: every herdr CLI call in the skill goes through here."""
from __future__ import annotations

import json
from typing import Any

from .util import TeamError, binary, run

SHELL_NAMES = {"bash", "zsh", "fish", "sh", "dash"}


class Herdr:
    def __init__(self, timeout: float = 30):
        self.timeout = timeout

    def _call(self, *args: str, timeout: float | None = None) -> dict[str, Any]:
        done = run([binary("herdr"), *args], timeout=timeout or self.timeout)
        if done.returncode != 0:
            raise TeamError(f"herdr {' '.join(args[:3])} failed: {(done.stderr or done.stdout).strip() or done.returncode}")
        try:
            payload = json.loads(done.stdout)
        except json.JSONDecodeError:
            raise TeamError(f"herdr {' '.join(args[:3])} did not return JSON")
        result = payload.get("result", payload) if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            raise TeamError(f"herdr {' '.join(args[:3])} returned no result object")
        return result

    # --- reads -------------------------------------------------------------------------------
    def version(self) -> str | None:
        done = run([binary("herdr"), "--version"], timeout=10)
        return done.stdout.strip() if done.returncode == 0 else None

    def server_running(self) -> bool:
        done = run([binary("herdr"), "status", "server"], timeout=10)
        return any(line.strip() == "status: running" for line in done.stdout.splitlines()) and done.returncode == 0

    def channel(self) -> str | None:
        done = run([binary("herdr"), "channel", "show"], timeout=10)
        return done.stdout.strip() or None if done.returncode == 0 else None

    def integrations(self) -> dict[str, str]:
        """Map integration name -> status line, e.g. {'pi': 'current (v9)'}."""
        done = run([binary("herdr"), "integration", "status"], timeout=15)
        out: dict[str, str] = {}
        for line in done.stdout.splitlines():
            name, _, rest = line.partition(":")
            if rest:
                out[name.strip().split(" ")[0]] = rest.strip().split(" (/")[0]
        return out

    def workspaces(self) -> list[dict]:
        return self._call("workspace", "list").get("workspaces", [])

    def tabs(self, workspace_id: str) -> list[dict]:
        return self._call("tab", "list", "--workspace", workspace_id).get("tabs", [])

    def panes(self, workspace_id: str) -> list[dict]:
        return self._call("pane", "list", "--workspace", workspace_id).get("panes", [])

    def agents(self) -> list[dict]:
        return self._call("agent", "list").get("agents", [])

    def agent(self, target: str) -> dict | None:
        try:
            return self._call("agent", "get", target).get("agent")
        except TeamError:
            return None

    def find_agent(self, name: str) -> dict | None:
        for agent in self.agents():
            if agent.get("name") == name:
                return agent
        return None

    def screen(self, target: str, lines: int = 30) -> str:
        """The bottom of an agent's visible terminal, as plain text ('' if unreadable)."""
        done = run([binary("herdr"), "agent", "read", target, "--source", "visible", "--lines", str(lines)], timeout=self.timeout)
        return done.stdout if done.returncode == 0 else ""

    def shell_is_idle(self, pane_id: str) -> bool:
        info = self._call("pane", "process-info", "--pane", pane_id).get("process_info", {})
        procs = info.get("foreground_processes", [])
        return bool(procs) and all((p.get("name") or "").lower() in SHELL_NAMES for p in procs)

    # --- writes ------------------------------------------------------------------------------
    @staticmethod
    def _env_args(env: dict[str, str] | None) -> list[str]:
        args: list[str] = []
        for key, value in (env or {}).items():
            args += ["--env", f"{key}={value}"]
        return args

    def create_workspace(self, label: str, cwd: str, env: dict[str, str] | None = None) -> dict:
        return self._call("workspace", "create", "--cwd", cwd, "--label", label, "--no-focus", *self._env_args(env))

    def create_tab(self, workspace_id: str, label: str, cwd: str, env: dict[str, str] | None = None) -> dict:
        return self._call("tab", "create", "--workspace", workspace_id, "--cwd", cwd, "--label", label, "--no-focus", *self._env_args(env))

    def rename_tab(self, tab_id: str, label: str) -> None:
        self._call("tab", "rename", tab_id, label)

    def close_tab(self, tab_id: str) -> None:
        self._call("tab", "close", tab_id)

    def start_agent(self, name: str, kind: str, pane_id: str, args: list[str], timeout_ms: int = 120_000) -> dict:
        return self._call("agent", "start", name, "--kind", kind, "--pane", pane_id,
                          "--timeout", str(timeout_ms), "--", *args, timeout=timeout_ms / 1000 + 30)

    def prompt(self, target: str, text: str) -> dict:
        return self._call("agent", "prompt", target, text)

    def notify(self, title: str, body: str = "") -> bool:
        cmd = [binary("herdr"), "notification", "show", title]
        if body:
            cmd += ["--body", body]
        return run(cmd + ["--sound", "request"], timeout=10).returncode == 0
