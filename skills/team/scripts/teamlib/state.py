"""Repo-local state folder `.team/`: sessions, sent-ledger, wake records, locks and the alert log."""
from __future__ import annotations

import fcntl
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

from .roster import STATE_REL
from .util import atomic_write, binary, read_json, run, write_json


class State:
    def __init__(self, repo: Path):
        self.repo = repo
        self.dir = repo / STATE_REL
        self.sessions_file = self.dir / "sessions.json"
        self.ledger_file = self.dir / "ledger.json"
        self.alerts_file = self.dir / "alerts.jsonl"
        self.wakes_dir = self.dir / "wakes"
        self.locks_dir = self.dir / "locks"

    # --- sessions (resume identity per qualified role) ---------------------------------------
    def sessions(self) -> dict:
        return read_json(self.sessions_file, {})

    def save_session(self, qualified: str, identity: dict) -> None:
        data = self.sessions()
        if data.get(qualified) != identity:
            data[qualified] = identity
            write_json(self.sessions_file, data)

    # --- sent-ledger: message id -> record --------------------------------------------------
    def ledger(self) -> dict:
        return read_json(self.ledger_file, {})

    def ledger_put(self, msg_id: str, record: dict) -> None:
        with self.lock("ledger", wait=True):
            data = self.ledger()
            data.setdefault(msg_id, {}).update(record)
            write_json(self.ledger_file, data)

    # --- locks -------------------------------------------------------------------------------
    @contextmanager
    def lock(self, name: str, wait: bool = False, remove: bool = False):
        """Exclusive advisory lock. Yields True when held, False when another holder has it (wait=False).
        With `remove`, the lock file is deleted by the holder when it finishes, so one-shot locks do not pile up."""
        self.locks_dir.mkdir(parents=True, exist_ok=True)
        path = self.locks_dir / f"{name}.lock"
        while True:
            handle = open(path, "w")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
                held = True
            except BlockingIOError:
                held = False
            # A holder that removes its file may have unlinked it between our open and our lock: retry on the new file.
            if held:
                try:
                    if os.stat(path).st_ino != os.fstat(handle.fileno()).st_ino:
                        handle.close()
                        continue
                except OSError:
                    handle.close()
                    continue
            break
        try:
            yield held
        finally:
            if held and remove:
                path.unlink(missing_ok=True)
            handle.close()

    def remove_lock(self, name: str) -> None:
        (self.locks_dir / f"{name}.lock").unlink(missing_ok=True)

    # --- alerts ------------------------------------------------------------------------------
    def alerts(self, unacknowledged_only: bool = True) -> list[dict]:
        out = []
        try:
            lines = self.alerts_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return out
        for line in lines:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        acked = {a["ack"] for a in out if "ack" in a}
        items = [a for a in out if "ack" not in a]
        return [a for a in items if a.get("id") not in acked] if unacknowledged_only else items

    def _alert_keys(self) -> dict:
        return read_json(self.dir / "alert-keys.json", {})

    def clear_alert_keys(self, prefix: str, keep_suffix: str | None = None) -> None:
        keys = self._alert_keys()
        kept = {k: v for k, v in keys.items() if not k.startswith(prefix) or (keep_suffix and k.endswith(keep_suffix))}
        if kept != keys:
            write_json(self.dir / "alert-keys.json", kept)

    def clear_alert_key(self, key: str) -> None:
        keys = self._alert_keys()
        if key in keys:
            del keys[key]
            write_json(self.dir / "alert-keys.json", keys)

    def alert(self, kind: str, message: str, key: str | None = None) -> dict | None:
        """Tell the human without depending on herdr or the broker: OS notification plus the alert log.

        With a `key`, one alert per (key, message) until `clear_alert_keys` sees the cause go away: a cron tick
        that fails every minute must not raise sixty alerts an hour."""
        if key is not None:
            keys = self._alert_keys()
            if keys.get(key) == message:
                return None
            keys[key] = message
            self.dir.mkdir(parents=True, exist_ok=True)
            write_json(self.dir / "alert-keys.json", keys)
        record = {"id": f"a{int(time.time() * 1000)}", "at": time.time(), "kind": kind, "message": message}
        self.alerts_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.alerts_file, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record) + "\n")
        title = f"team: {kind} ({self.repo.name})"
        if os.uname().sysname == "Darwin":
            script = f'display notification {json.dumps(message)} with title {json.dumps(title)}'
            run([binary("osascript"), "-e", script], timeout=10)
        else:
            run([binary("notify_send"), title, message], timeout=10)
        return record

    def acknowledge(self, alert_id: str | None = None) -> int:
        pending = self.alerts()
        count = 0
        for item in pending:
            if alert_id in (None, "all", item["id"]):
                with open(self.alerts_file, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"ack": item["id"], "at": time.time()}) + "\n")
                count += 1
        return count
