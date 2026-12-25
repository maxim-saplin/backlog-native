"""A sandbox with fake herdr, pi, node (intercom CLI), crontab, notify-send, claude and a real unix-socket broker.

Nothing here touches the real HOME, herdr, crontab or intercom broker.
"""
from __future__ import annotations

import json
import os
import socket
import stat
import sys
import tempfile
import threading
from pathlib import Path

SKILL = Path(__file__).resolve().parents[2] / "skills" / "team"
TEAM = SKILL / "scripts" / "team"

FAKE_HERDR = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
S = Path(os.environ["FAKE_STATE"]) / "herdr.json"
def load():
    return json.loads(S.read_text()) if S.exists() else {"n": 0, "workspaces": [], "tabs": [], "panes": [], "agents": [], "notifications": []}
def save(d): S.write_text(json.dumps(d))
def out(res): print(json.dumps({"id": "x", "result": res})); sys.exit(0)
def err(msg): print(msg, file=sys.stderr); sys.exit(1)
a = sys.argv[1:]
d = load()
def opt(name):
    return a[a.index(name) + 1] if name in a else None
def envs():
    return [a[i + 1] for i, x in enumerate(a) if x == "--env" and i + 1 < len(a)]
def nid(d): d["n"] += 1; return d["n"]
if a[:1] == ["--version"]: print("herdr 0.9.5"); sys.exit(0)
if a[:2] == ["status", "server"]:
    print("server:\n  status: running" if not os.environ.get("FAKE_HERDR_DOWN") else "server:\n  status: not running\n  hint: start herdr"); sys.exit(0)
if a[:2] == ["channel", "show"]: print("stable"); sys.exit(0)
if a[:2] == ["integration", "status"]:
    missing = os.environ.get("FAKE_HERDR_NO_INTEGRATION", "").split(",")
    print("\n".join(f"{k}: " + ("not installed" if k in missing else f"current ({v}) (/p)") for k, v in (("pi", "v9"), ("claude", "v11")))); sys.exit(0)
if os.environ.get("FAKE_HERDR_DOWN"): err("herdr server not running")
if a[:2] == ["workspace", "list"]: out({"workspaces": d["workspaces"]})
if a[:2] == ["workspace", "create"]:
    w = f"w{nid(d)}"; t = f"{w}:t1"; p = f"{w}:p1"
    d["workspaces"].append({"workspace_id": w, "label": opt("--label"), "env": envs()})
    d["tabs"].append({"tab_id": t, "workspace_id": w, "label": "1", "pane_count": 1, "env": envs()})
    d["panes"].append({"pane_id": p, "tab_id": t, "workspace_id": w, "cwd": opt("--cwd"), "fg": ["bash"]})
    save(d); out({"workspace": {"workspace_id": w}, "tab": {"tab_id": t}, "root_pane": {"pane_id": p}})
if a[:2] == ["tab", "list"]: out({"tabs": [t for t in d["tabs"] if t["workspace_id"] == opt("--workspace")]})
if a[:2] == ["tab", "create"]:
    w = opt("--workspace"); k = nid(d); t = f"{w}:t{k}"; p = f"{w}:p{k}"
    d["tabs"].append({"tab_id": t, "workspace_id": w, "label": opt("--label"), "pane_count": 1, "env": envs()})
    d["panes"].append({"pane_id": p, "tab_id": t, "workspace_id": w, "cwd": opt("--cwd"), "fg": ["bash"]})
    save(d); out({"tab": {"tab_id": t}, "root_pane": {"pane_id": p}})
if a[:2] == ["tab", "rename"]:
    for t in d["tabs"]:
        if t["tab_id"] == a[2]: t["label"] = a[3]
    save(d); out({})
if a[:2] == ["tab", "close"]:
    d["tabs"] = [t for t in d["tabs"] if t["tab_id"] != a[2]]
    gone = {p["pane_id"] for p in d["panes"] if p["tab_id"] == a[2]}
    d["panes"] = [p for p in d["panes"] if p["tab_id"] != a[2]]
    d["agents"] = [x for x in d["agents"] if x["pane_id"] not in gone]
    save(d); out({})
if a[:2] == ["pane", "list"]: out({"panes": [p for p in d["panes"] if p["workspace_id"] == opt("--workspace")]})
if a[:2] == ["pane", "process-info"]:
    p = [p for p in d["panes"] if p["pane_id"] == opt("--pane")][0]
    out({"process_info": {"foreground_processes": [{"name": n} for n in p["fg"]]}})
if a[:2] == ["agent", "list"]: out({"agents": d["agents"]})
if a[:2] == ["agent", "get"]:
    m = [x for x in d["agents"] if x["name"] == a[2] or x["pane_id"] == a[2]]
    if not m: err("agent_not_found")
    out({"agent": m[0], "type": "agent_info"})
if a[:2] == ["agent", "start"] and os.environ.get("FAKE_START_BLOCKED"):
    err('{"error":{"code":"agent_not_ready","message":"agent x is blocked during startup and is not ready for prompts"}}')
if a[:2] == ["agent", "start"]:
    name, kind, pane = a[2], opt("--kind"), opt("--pane")
    rest = a[a.index("--") + 1:]
    p = [p for p in d["panes"] if p["pane_id"] == pane][0]
    sid = rest[rest.index("--session-id") + 1] if "--session-id" in rest else (rest[rest.index("--resume") + 1] if "--resume" in rest else rest[rest.index("--session") + 1] if "--session" in rest else "sess-" + name)
    home = Path(os.environ["HOME"])
    if kind == "pi":
        path = sid if sid.endswith(".jsonl") else str(home / ".pi" / "agent" / "sessions" / "repo" / f"2026-01-01T00-00-00-000Z_{sid}.jsonl")
        sess = {"agent": "pi", "kind": "path", "value": path}
    else:
        path = str(home / ".claude" / "projects" / "repo" / f"{sid}.jsonl")
        sess = {"agent": "claude", "kind": "id", "value": sid}
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).touch()
    p["fg"] = [kind]
    d["agents"].append({"agent": kind, "name": name, "pane_id": pane, "tab_id": p["tab_id"], "workspace_id": p["workspace_id"],
                        "cwd": p["cwd"], "agent_status": "idle", "state_change_seq": 1, "agent_session": sess, "args": rest,
                        **({"completion_seq": 1} if os.environ.get("FAKE_COMPLETION_AT_START") else {})})  # any agent lacks it until its first completion
    save(d); out({"agent": {"name": name}})
if a[:2] == ["agent", "read"]:
    f = Path(os.environ["FAKE_STATE"]) / ("screen-" + a[2] + ".txt")
    print(f.read_text() if f.exists() else "some output\n❯ "); sys.exit(0)
if a[:2] == ["agent", "prompt"]:
    m = [x for x in d["agents"] if x["name"] == a[2]]
    if not m: err("agent_not_found")
    x = m[0]
    if x["agent_status"] == "blocked": err("agent_blocked")
    mode = os.environ.get("FAKE_PROMPT_MODE", "deliver")
    with open(os.environ["FAKE_STATE"] + "/prompts.log", "a") as h: h.write(json.dumps({"to": a[2], "text": a[3]}) + "\n")
    if mode == "fail": err("prompt failed")
    if mode == "counters_only":
        x["state_change_seq"] += 1
        if "completion_seq" in x: x["completion_seq"] += 1
        save(d)
    if mode in ("deliver", "queue"):
        sess = x["agent_session"]
        path = sess["value"] if sess["kind"] == "path" else str(Path(os.environ["HOME"]) / ".claude" / "projects" / "repo" / f"{sess['value']}.jsonl")
        ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        if x["agent"] == "pi":
            line = {"type": "message", "id": "u1", "timestamp": ts, "message": {"role": "user", "content": [{"type": "text", "text": a[3]}]}}
        elif mode == "queue":
            line = {"type": "queue-operation", "operation": "enqueue", "timestamp": ts, "sessionId": sess["value"], "content": a[3]}
        else:
            line = {"type": "user", "timestamp": ts, "sessionId": sess["value"], "message": {"role": "user", "content": a[3]}}
        with open(path, "a") as h: h.write(json.dumps(line) + "\n")
        x["state_change_seq"] += 1
        if x["agent_status"] != "working": x["completion_seq"] = x.get("completion_seq", 0) + 1
        save(d)
    out({})
if a[:2] == ["notification", "show"]:
    d["notifications"].append(a[2]); save(d); out({})
err("fake herdr: unsupported " + " ".join(a))
'''

FAKE_PI = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
a = sys.argv[1:]
cwd = Path.cwd()
def settings():
    try: return json.loads((cwd / ".pi" / "settings.json").read_text())
    except Exception: return {}
def pkgs():
    return [(p if isinstance(p, str) else p["source"]) for p in settings().get("packages", [])]
if a[:1] == ["--version"]: print("1.8.0"); sys.exit(0)
def trusted():
    if "--approve" in a: return True
    try: t = json.loads((Path(os.environ.get("PI_CODING_AGENT_DIR", "/nonexistent")) / "trust.json").read_text())
    except Exception: t = {}
    return any(t.get(str(c)) is True for c in (cwd, *cwd.parents))
if a[:1] == ["list"]:
    shown = pkgs() if trusted() else []   # real pi reads project settings only after trust
    user = [u for u in os.environ.get("FAKE_PI_USER_PACKAGES", "").split(",") if u]
    if not shown and not user: print("No packages installed")
    if user:
        print("User packages:")
        for p in user: print(f"  {p}"); print(f"    /home/user/.pi/agent/npm/{p}")
    if shown:
        print("Project packages:")
        for p in shown: print(f"  {p}"); print(f"    {cwd}/.pi/npm/{p}")
    sys.exit(0)
if a[:1] == ["install"]:
    src = a[-1]
    if os.environ.get("FAKE_PI_INSTALL_FAIL"): print("network down", file=sys.stderr); sys.exit(1)
    with open(os.environ["FAKE_STATE"] + "/pi-installs.log", "a") as h: h.write(json.dumps({"args": a, "cwd": str(cwd)}) + "\n")
    s = settings(); s.setdefault("packages", []).append(src)
    (cwd / ".pi").mkdir(exist_ok=True); (cwd / ".pi" / "settings.json").write_text(json.dumps(s)); sys.exit(0)
if a[:1] == ["--list-models"]:  # no team command may depend on model listing any more
    with open(os.environ["FAKE_STATE"] + "/list-models-called", "a") as h: h.write("called\n")
    print("pi --list-models must not be called", file=sys.stderr); sys.exit(9)
if "--mode" in a:
    req = json.loads(sys.stdin.readline())
    cmds = []
    user = [u for u in os.environ.get("FAKE_PI_USER_PACKAGES", "").split(",") if u]
    for p in user + (pkgs() if trusted() else []):
        if p.startswith("npm:pi-intercom"):
            cmds.append({"name": "intercom", "source": "extension", "sourceInfo": {"source": p, "path": "/x/pi-intercom/index.ts", "scope": "user" if p in user else "project"}})
    if os.environ.get("FAKE_PI_NO_INTERCOM"): cmds = []
    print(json.dumps({"id": req["id"], "type": "response", "success": True, "data": {"commands": cmds}}))
    sys.exit(0)
sys.exit(2)
'''

FAKE_NODE = r'''#!/usr/bin/env python3
import json, os, sys, time
from pathlib import Path
a = sys.argv[2:]   # argv[1] is the cli path
st = Path(os.environ["FAKE_STATE"])
def opt(n): return a[a.index(n) + 1] if n in a else None
if a[0] == "list":
    sessions = json.loads((st / "intercom-sessions.json").read_text()) if (st / "intercom-sessions.json").exists() else []
    print(json.dumps({"ok": True, "sessions": sessions})); sys.exit(0)
if a[0] == "send":
    mode = os.environ.get("FAKE_INTERCOM_MODE", "deliver")
    with open(st / "intercom.log", "a") as h: h.write(json.dumps({"to": opt("--to"), "text": opt("--text"), "agent_dir": os.environ.get("PI_CODING_AGENT_DIR")}) + "\n")
    names = [s["name"] for s in (json.loads((st / "intercom-sessions.json").read_text()) if (st / "intercom-sessions.json").exists() else [])] + [opt("--name")]
    if names.count(opt("--to")) > 1: print("E_AMBIGUOUS_TARGET: more than one session is named " + opt("--to"), file=sys.stderr); sys.exit(1)
    with open(st / "intercom-names.log", "a") as h: h.write(opt("--name") + "\n")
    if mode == "fail": print("broker unreachable", file=sys.stderr); sys.exit(1)
    if mode == "deliver":
        d = json.loads((st / "herdr.json").read_text())
        slug = lambda q: __import__("re").sub(r"[^A-Za-z0-9._-]+", "-", q).strip("-").lower()
        for x in d["agents"]:
            if x["name"] == slug(opt("--to")):
                ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
                body = f"**From {opt('--name')}** (/somewhere)\n\n_id 0a1b2c · seq 1 · sent {ts} · injected {ts}_\n\n" + opt("--text")
                with open(x["agent_session"]["value"], "a") as h: h.write(json.dumps({"type": "custom_message", "customType": "intercom_message", "content": body, "display": True, "timestamp": ts}) + "\n")
                x["state_change_seq"] += 1; (st / "herdr.json").write_text(json.dumps(d))
    print(json.dumps({"ok": True})); sys.exit(0)
sys.exit(2)
'''

FAKE_CRONTAB = r'''#!/usr/bin/env python3
import os, sys
from pathlib import Path
f = Path(os.environ["FAKE_STATE"]) / "crontab"
if sys.argv[1:] == ["-l"]:
    if os.environ.get("FAKE_CRONTAB_LIST_FAIL"): print("crontab: error: cannot open crontab spool (transient)", file=sys.stderr); sys.exit(1)
    if not f.exists(): print("no crontab for user", file=sys.stderr); sys.exit(1)
    sys.stdout.write(f.read_text()); sys.exit(0)
if sys.argv[1:] == ["-"]:
    f.write_text(sys.stdin.read()); sys.exit(0)
sys.exit(2)
'''

FAKE_PGREP = r'''#!/bin/sh
[ -n "$FAKE_NO_CRON" ] && exit 1
echo 4242
'''

FAKE_NOTIFY = r'''#!/bin/sh
echo "$@" >> "$FAKE_STATE/notify.log"
'''

FAKE_CLAUDE = r'''#!/bin/sh
echo "claude 9.9.9 (fake)"
'''


class Sandbox:
    """A temp world: HOME, bin dir with fakes, a repo, and an isolated intercom broker socket."""

    def __init__(self):
        # macOS TMPDIR plus the nested broker path exceeds sockaddr_un.sun_path.
        self._tmp = tempfile.TemporaryDirectory(prefix="team-test-", dir="/tmp")
        root = Path(self._tmp.name).resolve()
        self.root = root
        self.home = root / "home"
        self.state = root / "fake-state"
        self.bin = root / "bin"
        self.repo = root / "repo"
        for p in (self.home, self.state, self.bin, self.repo):
            p.mkdir(parents=True)
        self.agent_dir = self.home / ".pi" / "agent"
        for name, body in (("herdr", FAKE_HERDR), ("pi", FAKE_PI), ("node", FAKE_NODE), ("crontab", FAKE_CRONTAB),
                           ("notify-send", FAKE_NOTIFY), ("claude", FAKE_CLAUDE), ("pgrep", FAKE_PGREP)):
            path = self.bin / name
            body = body.replace('os.environ["FAKE_STATE"]', f'os.environ.get("FAKE_STATE", {str(self.state)!r})')
            body = body.replace('$FAKE_STATE', str(self.state))  # cron runs with an empty environment
            path.write_text(body)
            path.chmod(path.stat().st_mode | stat.S_IEXEC)
        self.env = {
            "HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "FAKE_STATE": str(self.state),
            "TEAM_HERDR": str(self.bin / "herdr"), "TEAM_PI": str(self.bin / "pi"), "TEAM_NODE": str(self.bin / "node"),
            "TEAM_CRONTAB": str(self.bin / "crontab"), "TEAM_NOTIFY_SEND": str(self.bin / "notify-send"),
            "TEAM_OSASCRIPT": str(self.bin / "notify-send"),
            "TEAM_CLAUDE": str(self.bin / "claude"), "TEAM_PGREP": str(self.bin / "pgrep"), "TEAM_INTERCOM_CLI": str(self.root / "cli.mjs"),
            "PI_CODING_AGENT_DIR": str(self.agent_dir), "TEAM_CONFIRM_TIMEOUT": "1", "TEAM_WAIT_POLL": "0.2", "TEAM_WHEN_BACKOFF": "0.1", "TEAM_WHEN_ATTEMPTS": "3",
            "LANG": "C.UTF-8",
        }
        self._broker = None

    # --- broker -------------------------------------------------------------------------------
    def start_broker(self):
        d = self.agent_dir / "intercom"
        d.mkdir(parents=True, exist_ok=True)
        sock_path = d / "broker.sock"
        sock_path.unlink(missing_ok=True)
        (d / "broker.pid").write_text(str(os.getpid()))
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_path))
        srv.listen(8)
        self._broker = srv

        def loop():
            while True:
                try:
                    conn, _ = srv.accept()
                    conn.close()
                except OSError:
                    return
        threading.Thread(target=loop, daemon=True).start()

    def stop_broker(self, leave_files=True):
        if self._broker:
            try:
                self._broker.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            self._broker.close()
            self._broker = None

    def set_intercom_sessions(self, sessions):
        (self.state / "intercom-sessions.json").write_text(json.dumps(sessions))

    # --- helpers ------------------------------------------------------------------------------
    def run_team(self, *argv, env=None, input=None, timeout=60, clean_env=False):
        import subprocess
        full = dict(self.env if not clean_env else {"PATH": "/usr/bin:/bin", "HOME": str(self.home)})
        full.update(env or {})
        return subprocess.run([sys.executable, str(TEAM), "--repo", str(self.repo), *argv], text=True, capture_output=True,
                              env=full, input=input, timeout=timeout, cwd=self.repo)

    def herdr(self):
        p = self.state / "herdr.json"
        return json.loads(p.read_text()) if p.exists() else {"agents": [], "workspaces": [], "tabs": [], "panes": [], "notifications": []}

    def set_agent(self, name, **fields):
        p = self.state / "herdr.json"
        d = self.herdr()
        for a in d["agents"]:
            if a["name"] == name:
                a.update(fields)
        p.write_text(json.dumps(d))

    def crontab(self):
        f = self.state / "crontab"
        return f.read_text() if f.exists() else ""

    def snapshot_home(self):
        """Path -> (size, mtime-free hash) for every file under ~/.pi and ~/.claude."""
        import hashlib
        out = {}
        for sub in (".pi", ".claude"):
            for p in sorted((self.home / sub).rglob("*")) if (self.home / sub).exists() else []:
                if p.is_file() and "sessions" not in p.parts and "projects" not in p.parts and "intercom" not in p.parts:
                    out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    def write_roster(self, text):
        (self.repo / ".agents").mkdir(exist_ok=True)
        (self.repo / ".agents" / "team.toml").write_text(text)

    def cleanup(self):
        self.stop_broker()
        self._tmp.cleanup()


ROSTER = '''
[teams.pi]
harness = "pi"
workspace = "pi/repo"
[teams.pi.roles."r&d"]
[teams.pi.roles.luna]

[teams.claude]
harness = "claude"
workspace = "claude/repo"
[teams.claude.roles."r&d"]
[teams.claude.roles.qa]
'''
