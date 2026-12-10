"""Shared helpers: subprocess wrappers, injectable binaries, repository paths and error types."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

# Exit codes shared by every command.
OK, FAIL, USAGE = 0, 1, 2
# `team send` additionally distinguishes outcomes (see send.py).
SENT_UNPROVEN, BLOCKED, NO_TARGET = 3, 4, 5

SKILL_DIR = Path(__file__).resolve().parents[2]


class TeamError(RuntimeError):
    """A user-facing failure: message printed, exit code `code`."""

    def __init__(self, message: str, code: int = FAIL):
        super().__init__(message)
        self.code = code


def binary(name: str) -> str:
    """Executable for a dependency. TEAM_<NAME> overrides it, which is how tests inject fakes."""
    return os.environ.get(f"TEAM_{name.upper()}", name)


def run(cmd: list[str], *, timeout: float = 30, input: str | None = None,
        cwd: Path | str | None = None, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """Run a command and never raise on failure: a missing binary or timeout becomes returncode 127/124."""
    try:
        return subprocess.run(cmd, text=True, capture_output=True, timeout=timeout, input=input,
                              cwd=cwd, env=env, check=False)
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(cmd, 127, "", str(exc))
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 124, "", f"timed out after {timeout}s")


def atomic_write(path: Path, text: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, data: Any) -> None:
    atomic_write(path, json.dumps(data, indent=2, sort_keys=True) + "\n", 0o600)
