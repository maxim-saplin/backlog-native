"""Host facilities the wakes depend on: the cron daemon and the human-alert route (best effort per OS)."""
from __future__ import annotations

import os
import shutil

from .util import binary, run


def cron_running() -> tuple[bool | None, str]:
    """(True|False|None, detail). None means we could not tell."""
    pgrep = binary("pgrep")
    if not shutil.which(pgrep) and not os.path.isabs(pgrep):
        return None, "pgrep not found; cannot tell whether the cron daemon is running"
    for name in ("cron", "crond"):
        done = run([pgrep, "-x", name], timeout=10)
        if done.returncode == 0 and done.stdout.strip():
            return True, f"{name} running (pid {done.stdout.split()[0]})"
        if done.returncode == 127:
            return None, "pgrep not runnable; cannot tell whether the cron daemon is running"
    if os.uname().sysname == "Darwin":
        return None, "no cron process visible; on macOS cron is started on demand by launchd, so this may be fine"
    return False, "no cron or crond process found"


def alert_route() -> tuple[bool, str]:
    tool = "osascript" if os.uname().sysname == "Darwin" else "notify_send"
    path = binary(tool)
    found = shutil.which(path) or (path if os.path.isabs(path) and os.access(path, os.X_OK) else None)
    label = tool.replace("_", "-")
    return (True, f"{label} at {found}") if found else (False, f"{label} not found")
