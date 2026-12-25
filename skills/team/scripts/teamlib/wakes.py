"""`team every`, `team when`, `team wakes`: scheduled jobs and detached waiters, reconciled with a repo record."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .harness import harness_for, last_entry_time
from .herdr import Herdr
from .launchd import Launchd
from .roster import Roster, load
from .send import Result, deliver, effective_status, recheck_late, resolve

DEFER_ALERT_TICKS = 3  # every-wake: alert once when a draft has blocked this many ticks
DEFER_ALERT_SECONDS = int(os.environ.get("TEAM_DEFER_ALERT_SECONDS", "1800"))  # when-wake: same, by time
DEFER_POLL = float(os.environ.get("TEAM_DEFER_POLL", "15"))
from .state import State
from .util import DEFERRED, SKILL_DIR, TeamError, USAGE, atomic_write, binary, read_json, run, write_json

TAG = "team-wake"
WHILE_TIMEOUT = 30.0
INTERVAL_RE = re.compile(r"^(\d+)([mh])$")
MINUTES_OK = {1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60}
HOURS_OK = {1, 2, 3, 4, 6, 8, 12, 24}


# --- scheduler interface -------------------------------------------------------------
def cron_expr(interval: str) -> str:
    m = INTERVAL_RE.match(interval.strip().lower())
    if not m:
        raise TeamError(f"Interval {interval!r} must look like 5m or 2h.", USAGE)
    n, unit = int(m.group(1)), m.group(2)
    if unit == "m":
        if n not in MINUTES_OK:
            raise TeamError(f"{interval} cannot be expressed in cron. Minutes must divide 60 ({sorted(MINUTES_OK)}); use hours for longer.", USAGE)
        return "* * * * *" if n == 1 else f"*/{n} * * * *"
    if n not in HOURS_OK:
        raise TeamError(f"{interval} cannot be expressed in cron. Whole hours must divide 24 ({sorted(HOURS_OK)}).", USAGE)
    return "0 * * * *" if n == 1 else f"0 */{n} * * *" if n < 24 else "0 0 * * *"


class Cron:
    """Reads and rewrites the user's crontab through the `crontab` binary (injectable as TEAM_CRONTAB).

    The crontab is the user's, shared with everything else on the host, so: an unreadable crontab is an error
    (never "empty"), every write is preceded by a backup, and read-modify-write holds a host-wide lock."""

    name = 'cron'
    NO_CRONTAB = re.compile(r"^(crontab: )?no crontab for \S+", re.I)

    def __init__(self, repo: Path | None = None):
        self.repo = repo

    def read(self) -> list[str]:
        done = run([binary("crontab"), "-l"], timeout=15)
        if done.returncode == 0:
            return done.stdout.splitlines()
        message = (done.stderr or done.stdout).strip()
        if done.returncode == 1 and self.NO_CRONTAB.match(message):
            return []
        raise TeamError(f"Cannot read your crontab (`crontab -l` exited {done.returncode}: {message or 'no output'}); "
                        "refusing to change it. Fix the crontab service, then retry.")

    def _backup(self, lines: list[str]) -> None:
        if self.repo is not None and lines:
            State(self.repo).dir.mkdir(parents=True, exist_ok=True)
            atomic_write(State(self.repo).dir / "crontab.bak", "\n".join(lines) + "\n", 0o600)

    def _write(self, lines: list[str]) -> None:
        text = "\n".join(lines) + ("\n" if lines else "")
        done = run([binary("crontab"), "-"], input=text, timeout=15)
        if done.returncode != 0:
            raise TeamError(f"crontab write failed: {done.stderr.strip() or done.returncode}")

    @contextmanager
    def _locked(self):
        cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "team"
        cache.mkdir(parents=True, exist_ok=True)
        with open(cache / "crontab.lock", "a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            yield

    def modify(self, change) -> None:
        """Atomically (under the lock) read the crontab, apply `change(lines) -> lines`, back up and write."""
        with self._locked():
            lines = self.read()
            updated = change(list(lines))
            if updated != lines:
                self._backup(lines)
                self._write(updated)

    @staticmethod
    def tag(repo: Path, wake_id: str) -> str:
        return f"# {TAG} id={wake_id} repo={repo}"

    def entries(self, repo: Path) -> dict[str, str]:
        out = {}
        for line in self.read():
            m = re.search(rf"# {TAG} id=(\S+) repo=(.*)$", line)
            if m and Path(m.group(2).strip()) == repo:
                out[m.group(1)] = line
        return out

    def add(self, repo: Path, wake_id: str, line: str) -> None:
        self.modify(lambda lines: [l for l in lines if f"# {TAG} id={wake_id} " not in l] + [line])

    def remove(self, repo: Path, wake_id: str) -> None:
        pattern = re.compile(rf"# {TAG} id={re.escape(wake_id)} repo={re.escape(str(repo))}$")
        self.modify(lambda lines: [l for l in lines if not pattern.search(l)])


def scheduler(repo: Path, rec: dict | None = None) -> Cron | Launchd:
    # Records from before 0.3 always refer to cron, even on a Mac.
    if rec is not None:
        native = rec.get('scheduler', 'cron') == 'launchd'
    else:
        native = sys.platform == 'darwin' and not os.environ.get('TEAM_CRONTAB')
    return Launchd() if native else Cron(repo)


def probe_scheduler(repo: Path) -> str:
    """Require an actual scheduled invocation, without sending an agent message."""
    driver, wid = scheduler(repo), new_id()
    script = script_path(repo, wid)
    flag = script.with_suffix('.probe')
    line = (driver.definition(repo, wid, 2) if isinstance(driver, Launchd) else
            f'* * * * * /bin/sh {shlex.quote(str(script))} {Cron.tag(repo, wid)}')
    atomic_write(script, f'#!/bin/sh\ncd {shlex.quote(str(repo))} || exit 1\n: > {shlex.quote(str(flag))}\n', 0o700)
    try:
        driver.add(repo, wid, line)
        try:
            deadline = time.monotonic() + (20 if isinstance(driver, Launchd) else 75)
            while not flag.exists():
                if time.monotonic() >= deadline:
                    raise TeamError(f'{driver.name} accepted a job but it did not execute in {repo}')
                time.sleep(.2)
        finally:
            driver.remove(repo, wid)
    finally:
        script.unlink(missing_ok=True)
        flag.unlink(missing_ok=True)
    return driver.name


def team_cmd() -> str:
    return f"{shlex.quote(sys.executable)} {shlex.quote(str(SKILL_DIR / 'scripts' / 'team'))}"


def script_path(repo: Path, wake_id: str) -> Path:
    return repo / ".team" / "wakes" / f"{wake_id}.sh"


def cron_line(repo: Path, wake_id: str, expr: str) -> tuple[str, list[str], str]:
    """(crontab line, paths it depends on, launcher sha).

    Cron runs with an empty environment, and real cron rejects lines over ~1000 characters, so the crontab line only
    names a small launcher script; the launcher carries the absolute interpreter, HOME, PATH, the resolved binaries
    and the herdr socket."""
    env = {"HOME": os.environ.get("HOME", str(Path.home())), "PATH": os.environ.get("PATH", "/usr/bin:/bin")}
    for key in ("HERDR_SOCKET_PATH", "PI_CODING_AGENT_DIR", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_RUNTIME_DIR"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    for name in ("herdr", "pi", "node", "claude", "crontab", "pgrep", "osascript"):
        if name == 'crontab' and isinstance(scheduler(repo), Launchd):
            continue
        override = os.environ.get(f"TEAM_{name.upper()}") or shutil.which(name)
        if override:
            env[f"TEAM_{name.upper()}"] = override
    assigns = " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items())
    log = repo / ".team" / "wakes" / f"{wake_id}.log"
    body = (f"#!/bin/sh\n# generated by `team every`; `team cancel {wake_id}` removes it with its scheduler entry\n"
            f"cd {shlex.quote(str(repo))} || exit 1\n"
            f"exec env {assigns} {team_cmd()} --repo {shlex.quote(str(repo))} tick {wake_id} >>{shlex.quote(str(log))} 2>&1\n")
    script = script_path(repo, wake_id)
    atomic_write(script, body, 0o700)
    line = f"{expr} /bin/sh {shlex.quote(str(script))} {Cron.tag(repo, wake_id)}"
    paths = [sys.executable, str(SKILL_DIR / "scripts" / "team"), *(v for k, v in env.items() if k.startswith("TEAM_"))]
    return line, paths, hashlib.sha256(body.encode()).hexdigest()


# --- process identity (pid reuse safety) ------------------------------------------------------------
def pid_start(pid: int) -> str | None:
    """A stable token for one incarnation of a pid: /proc starttime on Linux, `ps lstart` elsewhere."""
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[19]
    except (OSError, IndexError):
        pass
    done = run(["ps", "-o", "lstart=", "-p", str(pid)], timeout=5)
    return done.stdout.strip() or None if done.returncode == 0 else None


def pid_alive(pid: int, start: str | None) -> bool:
    now = pid_start(pid)
    if now is None:
        return False
    if os.path.exists(f"/proc/{pid}/stat"):
        try:
            if Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()[0] == "Z":
                return False
        except (OSError, IndexError):
            return False
    return start is None or now == start


# --- records -------------------------------------------------------------------------------------------
def record_path(state: State, wake_id: str) -> Path:
    return state.wakes_dir / f"{wake_id}.json"


def load_record(state: State, wake_id: str) -> dict | None:
    return read_json(record_path(state, wake_id), None)


def all_records(state: State) -> list[dict]:
    out = []
    for path in sorted(state.wakes_dir.glob("*.json")) if state.wakes_dir.is_dir() else []:
        rec = read_json(path, None)
        if isinstance(rec, dict) and rec.get("id"):
            out.append(rec)
    return out


def save_record(state: State, rec: dict) -> None:
    write_json(record_path(state, rec["id"]), rec)


def new_id() -> str:
    return uuid.uuid4().hex[:8]


# --- arming ---------------------------------------------------------------------------------------------
def arm_every(repo: Path, interval: str, agent: str, text: str, while_cmd: str | None, cron: Cron | None = None) -> dict:
    roster = load(repo)
    role = resolve(roster, agent)
    interval = interval.strip().lower()
    expr = cron_expr(interval)
    state, cron = State(repo), cron or scheduler(repo)
    rec = {"scheduler": cron.name, "id": new_id(), "type": "every", "agent": role.qualified, "text": text, "interval": interval, "cron": expr,
           "while": while_cmd, "created": time.time(), "status": "armed", "last_tick": None, "last": None,
           "line": None}
    rec["line"], rec["paths"], rec["script_sha"] = cron_line(repo, rec["id"], expr)
    if isinstance(cron, Launchd):
        seconds = int(interval[:-1]) * (60 if interval.endswith('m') else 3600)
        rec['line'] = cron.definition(repo, rec['id'], seconds)
    state.wakes_dir.mkdir(parents=True, exist_ok=True)
    save_record(state, rec)
    try:
        cron.add(repo, rec["id"], rec["line"])
    except (TeamError, OSError):
        record_path(state, rec["id"]).unlink(missing_ok=True)
        script_path(repo, rec["id"]).unlink(missing_ok=True)
        raise
    return rec


def parse_condition(condition: str) -> dict:
    kind, _, arg = condition.partition(":")
    if kind == "pid" and arg.isdigit():
        pid = int(arg)
        start = pid_start(pid)
        if start is None:
            raise TeamError(f"pid {pid} is not running; nothing to wait for.", USAGE)
        return {"kind": "pid", "pid": pid, "start": start}
    if kind == "file" and arg:
        return {"kind": "file", "path": str(Path(arg).expanduser().resolve())}
    if kind == "cmd" and arg:
        return {"kind": "cmd", "cmd": arg}
    raise TeamError("Condition must be pid:<n>, file:<path> or cmd:<shell command>.", USAGE)


def arm_when(repo: Path, condition: str, agent: str, text: str) -> dict:
    roster = load(repo)
    role = resolve(roster, agent)
    state = State(repo)
    rec = {"id": new_id(), "type": "when", "agent": role.qualified, "text": text, "condition": parse_condition(condition),
           "condition_text": condition, "created": time.time(), "status": "armed", "last": None}
    state.wakes_dir.mkdir(parents=True, exist_ok=True)
    save_record(state, rec)
    log = open(state.wakes_dir / f"{rec['id']}.log", "ab")
    env = dict(os.environ)
    proc = subprocess.Popen([sys.executable, str(SKILL_DIR / "scripts" / "team"), "--repo", str(repo), "_wait", rec["id"]],
                            stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True, env=env, cwd=repo)
    rec["waiter_pid"], rec["waiter_start"] = proc.pid, pid_start(proc.pid)
    save_record(state, rec)
    return rec


def cancel(repo: Path, wake_id: str, cron: Cron | None = None) -> bool:
    state = State(repo)
    rec = load_record(state, wake_id)
    if not rec or rec.get('type') == 'every':
        (cron or scheduler(repo, rec)).remove(repo, wake_id)
    script_path(repo, wake_id).unlink(missing_ok=True)
    if rec and rec.get("waiter_pid") and pid_alive(rec["waiter_pid"], rec.get("waiter_start")):
        try:
            os.kill(rec["waiter_pid"], 15)
        except OSError:
            pass
    if rec:
        rec["status"] = "cancelled"
        save_record(state, rec)
    state.remove_lock(f"wake-{wake_id}")
    return rec is not None


# --- running --------------------------------------------------------------------------------------------
def human_age(seconds: float | None) -> str:
    if seconds is None:
        return "unknown"
    seconds = int(max(0, seconds))
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m"
    return f"{seconds / 3600:.1f}h"


def clock_line(idle_s: float | None, since_tick_s: float | None) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return f"[clock {now}; idle {human_age(idle_s)}; since last tick {human_age(since_tick_s)}]"


def eval_while(cmd: str, repo: Path) -> tuple[str, str]:
    """('keep'|'stop'|'error', detail). Exit 0 keeps the wake, exit 1 ends it, anything else (or a hang) is an error."""
    done = run(["/bin/sh", "-c", cmd], timeout=float(os.environ.get("TEAM_WHILE_TIMEOUT", WHILE_TIMEOUT)), cwd=repo)
    if done.returncode == 0:
        return "keep", ""
    if done.returncode == 1:
        return "stop", "condition returned 1"
    why = "timed out" if done.returncode == 124 else f"exit {done.returncode}: {done.stderr.strip()[:160]}"
    return "error", f"--while command failed ({why})"


def tick(repo: Path, wake_id: str, herdr: Herdr | None = None, cron: Cron | None = None) -> int:
    """One scheduled tick. Never raises: any failure is recorded in the wake log and the record, and alerted once."""
    state = State(repo)
    try:
        return _tick(repo, state, wake_id, herdr or Herdr(), cron or scheduler(repo, load_record(state, wake_id)))
    except TeamError as exc:
        return _tick_failed(state, wake_id, str(exc))
    except Exception as exc:  # a cron job has no one watching its traceback
        return _tick_failed(state, wake_id, f"{type(exc).__name__}: {exc}")


def _tick_failed(state: State, wake_id: str, message: str) -> int:
    rec = load_record(state, wake_id) or {"id": wake_id}
    rec["last"] = {"at": time.time(), "result": f"error: {message}"}
    if rec.get("type"):
        save_record(state, rec)
    state.alert("wake-error", f"wake {wake_id}: {message}", key=f"{wake_id}:error")
    print(f"{_now()} tick {wake_id}: ERROR {message}")
    return 1


def _tick(repo: Path, state: State, wake_id: str, herdr: Herdr, cron: Cron | Launchd) -> int:
    rec = load_record(state, wake_id)
    if not rec or rec.get("status") != "armed":
        script_path(repo, wake_id).unlink(missing_ok=True)
        cron.remove(repo, wake_id)
        print(f"{_now()} tick {wake_id}: record missing or not armed; removed scheduler entry and launcher")
        return 0
    with state.lock(f"wake-{wake_id}") as held:
        if not held:
            _log(state, rec, "skipped: previous tick still running")
            return 0
        now = time.time()
        if rec.get("while"):
            verdict, detail = eval_while(rec["while"], repo)
            if verdict == "stop":
                script_path(repo, wake_id).unlink(missing_ok=True)
                rec.update(status="ended", last={"at": now, "result": "condition ended; wake removed"})
                save_record(state, rec)
                state.clear_alert_keys(f"{wake_id}:")
                state.remove_lock(f"wake-{wake_id}")
                cron.remove(repo, wake_id)
                print(f"{_now()} tick {wake_id}: --while ended; wake removed")
                return 0
            if verdict == "error":
                rec["last"] = {"at": now, "result": detail}
                save_record(state, rec)
                state.alert("wake-error", f"wake {wake_id} ({rec['agent']}): {detail}. The wake stays armed.", key=f"{wake_id}:while")
                print(f"{_now()} tick {wake_id}: {detail}")
                return 1
            state.clear_alert_keys(f"{wake_id}:while")
        roster = load(repo)
        role = resolve(roster, rec["agent"])
        agent = herdr.find_agent(role.agent_name)
        status = effective_status(herdr, role, agent)
        if agent and status not in ("idle", "done"):
            rec["last_tick"] = now
            if status == "working":
                rec["last"] = {"at": now, "result": "skipped: agent working"}
                state.clear_alert_keys(f"{wake_id}:")
            else:  # blocked or unknown is not a normal busy: tell the human, once
                rec["last"] = {"at": now, "result": f"skipped: agent {status}"}
                state.alert(f"target-{status}", f"wake {wake_id}: {role.qualified} is {status}; its wake is skipped until it clears.",
                            key=f"{wake_id}:target-{status}")
            save_record(state, rec)
            print(f"{_now()} tick {wake_id}: target is {status}; skipped")
            return 0
        sfile = harness_for(role).session_file(agent or {})
        last = last_entry_time(sfile)
        clock = clock_line(now - last if last else None, now - rec["last_tick"] if rec.get("last_tick") else None)
        result = deliver(roster, state, herdr, role.qualified, f"{clock} {rec['text']}", sender=f"every/{wake_id}",
                         alert_key=wake_id)
        if result.code == DEFERRED:
            rec["deferred"] = rec.get("deferred", 0) + 1
            if rec["deferred"] >= DEFER_ALERT_TICKS:
                state.alert("deferred", f"wake {wake_id}: text has sat in {role.qualified}'s input box for several ticks, "
                            "so the wake is not typed in. Send or clear the draft.",
                            key=f"{wake_id}:deferred")
        else:
            rec.pop("deferred", None)
        if result.code in (0, 3):
            # a rerouted success keeps its alert key (the primary route is still down); a primary delivery clears it
            state.clear_alert_keys(f"{wake_id}:", keep_suffix=":rerouted" if result.rerouted else None)
        rec["last_tick"], rec["last"] = now, {"at": now, "result": result.status, "code": result.code, "route": result.route,
                                               "detail": result.detail, "msg": result.msg_id}
        save_record(state, rec)
        print(f"{_now()} tick {wake_id}: {result.status} via {result.route or '-'} ({result.detail})")
        return 0 if result.code in (0, 3, DEFERRED) else result.code


def wait_loop(repo: Path, wake_id: str, herdr: Herdr | None = None) -> int:
    """The `when` waiter: poll the condition, fire exactly once, record the outcome."""
    state, herdr = State(repo), herdr or Herdr()
    rec = load_record(state, wake_id)
    if not rec or rec.get("status") != "armed":
        return 0
    cond, poll = rec["condition"], float(os.environ.get("TEAM_WAIT_POLL", "5"))
    detail = ""
    while True:
        rec = load_record(state, wake_id)
        if not rec or rec.get("status") != "armed":
            return 0
        met = False
        if cond["kind"] == "pid":
            met = not pid_alive(cond["pid"], cond["start"])
            detail = f"process {cond['pid']} exited"
        elif cond["kind"] == "file":
            met = Path(cond["path"]).exists()
            detail = f"file {cond['path']} appeared"
        else:
            done = run(["/bin/sh", "-c", cond["cmd"]], timeout=WHILE_TIMEOUT, cwd=repo)
            met, detail = done.returncode == 0, f"command succeeded: {cond['cmd']}"
        if met:
            break
        time.sleep(poll)
    attempts = int(os.environ.get("TEAM_WHEN_ATTEMPTS", "5"))
    backoff = float(os.environ.get("TEAM_WHEN_BACKOFF", "10"))
    msg_id = rec.get("msg_id") or uuid.uuid4().hex[:12]  # one id across retries: the ledger prevents a double send
    rec["msg_id"] = msg_id
    save_record(state, rec)
    result = None
    attempt, deferred_since = 0, None
    while attempt < attempts:
        try:
            roster = load(repo)
            result = deliver(roster, state, herdr, rec["agent"], f"{detail}. {rec['text']}", sender=f"when/{wake_id}",
                             msg_id=msg_id, alert_key=wake_id)
        except TeamError as exc:
            result = Result(1, "failed", msg_id, detail=str(exc))
        if result.code == DEFERRED:  # someone is typing: wait without spending an attempt; alert once if it lasts
            deferred_since = deferred_since or time.time()
            if time.time() - deferred_since > DEFER_ALERT_SECONDS:
                state.alert("deferred", f"when-wake {wake_id}: text has sat in {rec['agent']}'s input box for "
                            f"{DEFER_ALERT_SECONDS // 60} minutes, so the wake is not typed in. Send or clear the draft.",
                            key=f"{wake_id}:deferred")
            time.sleep(DEFER_POLL)
            continue
        deferred_since = None
        attempt += 1
        rec = load_record(state, wake_id) or rec
        rec["last"] = {"at": time.time(), "result": result.status, "code": result.code, "route": result.route,
                       "detail": result.detail, "msg": msg_id, "attempt": attempt}
        if result.code in (0, 3):  # 3 = accepted but not yet proven: not a failure, and never resent
            rec["status"] = "fired"
            save_record(state, rec)
            state.clear_alert_keys(f"{wake_id}:", keep_suffix=":rerouted" if result.rerouted else None)
            print(f"{_now()} when {wake_id}: {result.status} via {result.route or '-'} ({result.detail})")
            return 0
        save_record(state, rec)  # still armed: the waiter is the retry
        print(f"{_now()} when {wake_id}: attempt {attempt}/{attempts} {result.status} ({result.detail})")
        if attempt < attempts:
            time.sleep(min(backoff * 2 ** (attempt - 1), 300))
    rec["status"] = "failed"
    save_record(state, rec)
    state.alert("wake-failed", f"when-wake {wake_id} to {rec['agent']} gave up after {attempts} attempts: "
                f"{result.status} ({result.detail}). The event it waited for HAS happened; tell the target yourself.",
                key=f"{wake_id}:failed")
    return result.code


# --- reporting ------------------------------------------------------------------------------------------
def reconcile(repo: Path, cron: Cron | None = None) -> tuple[list[dict], int]:
    """Compare repo records with scheduled jobs and waiter processes."""
    state, cron = State(repo), cron or scheduler(repo)
    entries = cron.entries(repo)
    problems, armed = [], 0
    recs = {r["id"]: r for r in all_records(state)}
    if isinstance(cron, Launchd) and any(r['type'] == 'every' and r.get('status') == 'armed'
                                        and r.get('scheduler', 'cron') == 'cron' for r in recs.values()):
        entries.update(Cron(repo).entries(repo))
    for wid, rec in recs.items():
        if rec.get("status") != "armed":
            continue
        armed += 1
        if rec["type"] == "every":
            line = entries.get(wid)
            kind = 'LaunchAgent' if rec.get('scheduler') == 'launchd' else 'crontab entry'
            if line is None:
                problems.append({"id": wid, "problem": f"{kind} for every-wake to {rec['agent']} is missing",
                                 "fix": f"Re-arm: `team every {rec['interval']} {rec['agent']} ...` then `team cancel {wid}`."})
            elif line.strip() != rec["line"].strip():
                reason = line if line in ('not loaded', 'plist missing') else 'was edited and no longer matches the record'
                problems.append({"id": wid, "problem": f"{kind} {reason}",
                                 "fix": f"Inspect the {kind}; `team cancel {wid}` and re-arm."})
            else:
                script = script_path(repo, wid)
                try:
                    ok = hashlib.sha256(script.read_bytes()).hexdigest() == rec.get("script_sha")
                except OSError:
                    ok = False
                if not ok:
                    problems.append({"id": wid, "problem": f"launcher script {script} is missing or was edited",
                                     "fix": f"`team cancel {wid}` and re-arm."})
        elif not (rec.get("waiter_pid") and pid_alive(rec["waiter_pid"], rec.get("waiter_start"))):
            problems.append({"id": wid, "problem": f"waiter process for when-wake ({rec['condition_text']}) is not running",
                             "fix": f"Re-arm with `team when ...`, then `team cancel {wid}`."})
    for wid in entries:
        if wid not in recs or recs[wid].get("status") != "armed":
            problems.append({"id": wid, "problem": "orphan LaunchAgent with no armed record" if isinstance(cron, Launchd) else "orphan crontab entry with no armed record",
                             "fix": f"`team cancel {wid}` removes it."})
    return problems, armed


def refresh_late_proofs(repo: Path, state: State) -> None:
    """Look again at every send still `unproven` in the ledger (plain `team send` and wake ticks alike): a busy target
    reads its queue after the turn. Delivered ones are marked so, and wakes whose last delivery was that message
    follow. Only the bytes written since each send are read; a miss just moves the stored offset forward."""
    unproven = [m for m, e in state.ledger().items() if e.get("status") == "unproven"]
    wakes = [r for r in all_records(state) if (r.get("last") or {}).get("result") == "unproven" and r["last"].get("msg")]
    if not unproven and not wakes:
        return
    try:
        roster = load(repo)
    except TeamError:
        return
    for msg_id in unproven:
        recheck_late(roster, state, msg_id)
    ledger = state.ledger()
    for rec in wakes:
        entry = ledger.get(rec["last"]["msg"]) or {}
        if entry.get("status") != "delivered":
            continue
        fresh = load_record(state, rec["id"])  # re-read: a tick may have fired again since the list was taken
        if not fresh or (fresh.get("last") or {}).get("msg") != rec["last"]["msg"] or fresh["last"].get("result") != "unproven":
            continue
        detail = entry.get("proof") or "delivered after the proof window"
        fresh["last"] = {**fresh["last"], "result": "delivered", "code": 0, "detail": detail, "late": True}
        save_record(state, fresh)
        state.clear_alert_key(f"{fresh['id']}:unproven")
        try:
            with open(record_path(state, fresh["id"]).with_suffix(".log"), "a", encoding="utf-8") as handle:
                handle.write(f"{_now()} {fresh['id']}: late proof: {detail}\n")
        except OSError:
            pass


def render_wakes(repo: Path, cron: Cron | None = None) -> str:
    state = State(repo)
    refresh_late_proofs(repo, state)
    problems, armed = reconcile(repo, cron)
    bad = {p["id"]: p for p in problems}
    lines = [f"{armed} armed wake(s)."]
    for rec in all_records(state):
        last = rec.get("last") or {}
        what = f"every {rec['interval']} ({rec.get('scheduler', 'cron')})" if rec["type"] == "every" else f"when {rec['condition_text']}"
        stamp = last.get('at')
        when = datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec='seconds') if stamp else ''
        lines.append(f"  {rec['id']} [{rec['status']}] {what} -> {rec['agent']}; last: {last.get('result', 'never')}"
                     + (f' at {when}' if when else '')
                     + (f"  !! {bad[rec['id']]['problem']}" if rec["id"] in bad else ""))
    for wid, p in bad.items():
        if not any(r["id"] == wid for r in all_records(state)):
            lines.append(f"  {wid} [orphan] !! {p['problem']}")
    for alert in state.alerts():
        lines.append(f"  ALERT {alert['id']} {alert['kind']}: {alert['message']}")
    return "\n".join(lines)


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _log(state: State, rec: dict, message: str) -> None:
    print(f"{_now()} {rec['id']}: {message}")
