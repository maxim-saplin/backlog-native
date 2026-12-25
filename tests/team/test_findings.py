"""Regression tests for the QA findings on 2732d0f (numbered as in the review)."""
import json
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "team" / "scripts"))
from fakes import ROSTER, Sandbox  # noqa: E402


def jl(path):
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


class Base(unittest.TestCase):
    roster = ROSTER

    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        self.sb.write_roster(self.roster)
        self.sb.start_broker()
        (self.sb.agent_dir / "trust.json").write_text(json.dumps({str(self.sb.repo): True}))

    def up(self):
        r = self.sb.run_team("up", "--all", "--no-check")
        self.assertEqual(r.returncode, 0, r.stderr)

    def send(self, target, text, sender="human", **env):
        return self.sb.run_team("send", target, text, env={"TEAM_TEST_SENDER": sender, **env})

    def prompts(self):
        return jl(self.sb.state / "prompts.log")

    def intercom(self):
        return jl(self.sb.state / "intercom.log")

    def alerts(self):
        return jl(self.sb.repo / ".team" / "alerts.jsonl")

    def arm(self, *args):
        r = self.sb.run_team(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return re.search(r"armed (\w+):", r.stdout).group(1)

    def claude_file(self, name="claude-qa"):
        agent = [a for a in self.sb.herdr()["agents"] if a["name"] == name][0]
        return self.sb.home / ".claude" / "projects" / "repo" / f"{agent['agent_session']['value']}.jsonl"

    def cron_run(self, wid):
        line = [l for l in self.sb.crontab().splitlines() if f"id={wid} " in l][0]
        return subprocess.run(["env", "-i", "/bin/sh", "-c", line.split(" ", 5)[5]], text=True, capture_output=True, timeout=60)


class Crontab(Base):  # 1
    def test_unreadable_crontab_is_never_treated_as_empty(self):
        foreign = "0 3 * * * /usr/local/bin/backup  # not ours\n"
        (self.sb.state / "crontab").write_text(foreign)
        r = self.sb.run_team("every", "5m", "claude/qa", "x", env={"FAKE_CRONTAB_LIST_FAIL": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("Cannot read your crontab", r.stderr)
        self.assertEqual(self.sb.crontab(), foreign)  # untouched
        self.assertEqual(list((self.sb.repo / ".team" / "wakes").glob("*.json")), [])  # no half-armed record

    def test_genuinely_empty_crontab_is_fine_and_backup_precedes_each_write(self):
        self.up()
        self.arm("every", "5m", "claude/qa", "one")
        self.assertFalse((self.sb.repo / ".team" / "crontab.bak").exists())  # first write: nothing to back up
        before = self.sb.crontab()
        self.arm("every", "10m", "claude/qa", "two")
        self.assertEqual((self.sb.repo / ".team" / "crontab.bak").read_text(), before)

    def test_concurrent_arming_loses_no_entry(self):
        self.up()
        results = []

        def go(i):
            results.append(self.sb.run_team("every", "5m", "claude/qa", f"t{i}"))
        threads = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual([r.returncode for r in results], [0] * 8, [r.stderr for r in results])
        self.assertEqual(self.sb.crontab().count("team-wake id="), 8)


class Proof(Base):  # 2, 4, 7, 9
    def setUp(self):
        super().setUp()
        self.up()

    def test_counters_alone_are_not_proof(self):
        r = self.send("claude/qa", "hi", FAKE_PROMPT_MODE="counters_only")
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("counters advanced but the id is not in the session file", r.stdout)
        self.assertEqual(len(self.prompts()), 1)

    def test_claude_queue_operation_enqueue_counts_as_queued_delivery(self):
        r = self.send("claude/qa", "hi", FAKE_PROMPT_MODE="queue")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("queued", r.stdout)

    def test_agent_without_completion_seq_is_handled(self):
        agent = [a for a in self.sb.herdr()["agents"] if a["name"] == "claude-qa"][0]
        self.assertNotIn("completion_seq", agent)
        self.assertEqual(self.send("claude/qa", "hi").returncode, 0)

    def test_pi_session_uses_real_intercom_message_shape(self):
        self.assertEqual(self.send("pi/luna", "shape", sender="claude/qa").returncode, 0)
        agent = [a for a in self.sb.herdr()["agents"] if a["name"] == "pi-luna"][0]
        line = jl(Path(agent["agent_session"]["value"]))[-1]
        self.assertEqual((line["type"], line["customType"]), ("custom_message", "intercom_message"))

    def test_busy_pi_target_is_not_double_sent(self):
        self.sb.set_agent("pi-luna", agent_status="working")  # busy for longer than the confirm window
        r = self.send("pi/luna", "later", FAKE_INTERCOM_MODE="accept_only")
        self.assertEqual(r.returncode, 3, r.stdout)
        self.assertIn("accepted, pending", r.stdout)
        self.assertEqual(self.prompts(), [])
        # the next attempt with the same id only re-checks; it never resends
        ledger = json.loads((self.sb.repo / ".team" / "ledger.json").read_text())
        msg_id = next(iter(ledger))
        self.assertEqual(ledger[msg_id]["status"], "unproven")
        self.sb.set_agent("pi-luna", agent_status="idle")
        from teamlib.herdr import Herdr
        from teamlib.roster import load
        from teamlib.send import deliver
        from teamlib.state import State
        with patch.dict(os.environ, self.sb.env):
            again = deliver(load(self.sb.repo), State(self.sb.repo), Herdr(), "pi/luna", "later", sender="human", msg_id=msg_id)
        self.assertEqual(again.code, 3)  # re-checked the file; absent; still no resend
        self.assertEqual(self.prompts(), [])
        self.assertEqual(len(self.intercom()), 1)

    def test_crash_window_checks_session_file_before_resend(self):
        session = self.claude_file()
        offset = session.stat().st_size
        ledger = {"crash1": {"status": "sending", "target": "claude/qa", "session_path": str(session), "offset": offset}}
        (self.sb.repo / ".team" / "ledger.json").write_text(json.dumps(ledger))
        # the process died after the agent got the message: the id is in the file, so no resend
        with open(session, "a") as h:
            h.write(json.dumps({"type": "user", "timestamp": "2026-12-10T00:00:00.000Z", "message": {"role": "user", "content": "[team msg crash1] from x: hi"}}) + "\n")
        from teamlib.herdr import Herdr
        from teamlib.roster import load
        from teamlib.send import deliver
        from teamlib.state import State
        with patch.dict(os.environ, self.sb.env):
            res = deliver(load(self.sb.repo), State(self.sb.repo), Herdr(), "claude/qa", "hi", sender="x", msg_id="crash1")
        self.assertEqual(res.code, 0)
        self.assertEqual(self.prompts(), [])
        # absent id: the crash happened before anything was sent, so resending is allowed
        ledger = {"crash2": {"status": "sending", "target": "claude/qa", "session_path": str(session), "offset": session.stat().st_size}}
        (self.sb.repo / ".team" / "ledger.json").write_text(json.dumps(ledger))
        with patch.dict(os.environ, self.sb.env):
            res = deliver(load(self.sb.repo), State(self.sb.repo), Herdr(), "claude/qa", "hi", sender="x", msg_id="crash2")
        self.assertEqual(res.code, 0)
        self.assertEqual(len(self.prompts()), 1)

    def test_only_new_bytes_are_scanned(self):
        from teamlib.harness import ClaudeHarness
        from teamlib.send import SessionProbe
        agent = [a for a in self.sb.herdr()["agents"] if a["name"] == "claude-qa"][0]
        session = self.claude_file()
        with open(session, "wb") as h:  # 40 MB history that already mentions the id
            h.write(b'{"old":"[team msg dup1]"}\n' + b"x" * (40 * 1024 * 1024) + b"\n")
        probe = SessionProbe(ClaudeHarness(), "dup1")
        with patch.dict(os.environ, self.sb.env), patch("pathlib.Path.home", return_value=self.sb.home):
            probe.mark(agent)
            self._probe_checks(probe, agent, session)

    def _probe_checks(self, probe, agent, session):
        self.assertEqual(probe.offset, session.stat().st_size)
        self.assertEqual(probe.poll(agent), [])  # old mention does not count
        with open(session, "a") as h:
            h.write('{"type":"user","message":{"content":"[team msg dup1] hi"}}\n{"part')
        self.assertEqual(len(probe.poll(agent)), 1)
        with open(session, "a") as h:
            h.write('ial dup1"}\n')  # a line split across two reads is still found
        self.assertEqual(len(probe.poll(agent)), 1)
        self.assertEqual(probe.offset, session.stat().st_size)

    def test_old_mention_of_a_reused_id_is_not_proof(self):
        session = self.claude_file()
        session.write_text('{"old":"[team msg reused]"}\n')
        r = self.sb.run_team("send", "claude/qa", "again", env={"FAKE_PROMPT_MODE": "accept_only"})
        self.assertEqual(r.returncode, 3)


class Intercom(Base):  # 5
    def setUp(self):
        super().setUp()
        self.up()

    def test_cli_registers_under_fixed_name_even_when_sender_has_a_live_name(self):
        self.sb.set_intercom_sessions([{"name": "pi/r&d", "id": "1", "cwd": str(self.sb.repo)}])
        r = self.send("pi/r&d", "to myself-ish", sender="claude/qa")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(set((self.sb.state / "intercom-names.log").read_text().split()), {"team-cli"})
        self.assertIn("from claude/qa:", self.intercom()[0]["text"])

    def test_from_is_not_a_public_flag(self):
        r = self.sb.run_team("send", "pi/luna", "x", "--from", "pi/r&d")
        self.assertEqual(r.returncode, 2)

    def test_duplicate_target_names_fall_back_to_herdr(self):
        self.sb.set_intercom_sessions([{"name": "pi/luna"}, {"name": "pi/luna"}])
        r = self.send("pi/luna", "dup")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(len(self.prompts()), 1)


class Ticks(Base):  # 6, 10
    def setUp(self):
        super().setUp()
        self.up()

    def test_blocked_target_alerts_once_across_ticks_then_recovers(self):
        wid = self.arm("every", "5m", "claude/qa", "x")
        self.sb.set_agent("claude-qa", agent_status="blocked")
        for _ in range(3):
            self.cron_run(wid)
        self.assertEqual([a["kind"] for a in self.alerts()], ["target-blocked"])
        self.sb.set_agent("claude-qa", agent_status="idle")
        self.cron_run(wid)
        self.assertEqual(len(self.prompts()), 1)
        self.sb.set_agent("claude-qa", agent_status="blocked")
        self.cron_run(wid)
        self.assertEqual([a["kind"] for a in self.alerts()], ["target-blocked", "target-blocked"])  # cleared, then a new episode

    def test_unknown_status_alerts(self):
        wid = self.arm("every", "5m", "claude/qa", "x")
        self.sb.set_agent("claude-qa", agent_status="unknown")
        self.cron_run(wid)
        self.assertEqual([a["kind"] for a in self.alerts()], ["target-unknown"])

    def test_herdr_down_is_caught_alerted_logged_and_deduplicated(self):
        wid = self.arm("every", "5m", "claude/qa", "x")
        line = [l for l in self.sb.crontab().splitlines() if wid in l][0].split(" ", 5)[5]
        for _ in range(3):
            subprocess.run(["env", "-i", "FAKE_HERDR_DOWN=1", "/bin/sh", "-c", line], capture_output=True, timeout=60)
        log = (self.sb.repo / ".team" / "wakes" / f"{wid}.log").read_text()
        self.assertEqual(log.count("ERROR"), 3)  # every tick is logged ...
        self.assertNotIn("Traceback", log)
        errs = [a for a in self.alerts() if a["kind"] == "wake-error"]
        self.assertEqual(len(errs), 1)  # ... but the human is told once
        self.assertIn("error:", (self.sb.repo / ".team" / "wakes" / f"{wid}.json").read_text())

    def test_renamed_role_is_caught(self):
        wid = self.arm("every", "5m", "claude/qa", "x")
        self.sb.write_roster(ROSTER.replace("[teams.claude.roles.qa]", "[teams.claude.roles.qa2]"))
        r = self.cron_run(wid)
        self.assertEqual(r.returncode, 1)  # recorded in the wake log, not left as a traceback in cron mail
        log = (self.sb.repo / ".team" / "wakes" / f"{wid}.log").read_text()
        self.assertIn("ERROR", log)
        self.assertIn("Unknown role", log)
        self.assertEqual(len([a for a in self.alerts() if a["kind"] == "wake-error"]), 1)

    def test_hung_while_pipeline_is_killed_with_its_process_group(self):
        wid = self.arm("every", "5m", "claude/qa", "x", "--while", "sleep 37 | cat")
        t0 = time.time()
        r = self.sb.run_team("tick", wid, env={"TEAM_WHILE_TIMEOUT": "1"})
        self.assertLess(time.time() - t0, 10)
        self.assertEqual(r.returncode, 1)
        time.sleep(0.3)
        left = subprocess.run(["pgrep", "-f", "^sleep 37$"], capture_output=True, text=True)
        self.assertEqual(left.stdout.split(), [], "the sleep survived its timeout")
        self.assertIn(wid, self.sb.crontab())


class WhenRetry(Base):  # 3
    def setUp(self):
        super().setUp()
        self.up()

    def status(self, wid):
        return json.loads((self.sb.repo / ".team" / "wakes" / f"{wid}.json").read_text())

    def wait(self, wid, status, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if self.status(wid)["status"] == status:
                return self.status(wid)
            time.sleep(0.2)
        self.fail(self.status(wid))

    def test_failed_delivery_keeps_the_wake_armed_then_succeeds(self):
        flag = self.sb.root / "evt"
        self.sb.set_agent("claude-qa", agent_status="blocked")
        r = self.sb.run_team("when", f"file:{flag}", "claude/qa", "event happened", env={"TEAM_WHEN_ATTEMPTS": "8", "TEAM_WHEN_BACKOFF": "0.3"})
        wid = re.search(r"armed (\w+):", r.stdout).group(1)
        flag.write_text("")
        time.sleep(0.6)
        self.assertEqual(self.status(wid)["status"], "armed")  # first attempts hit a blocked target and did not consume it
        self.sb.set_agent("claude-qa", agent_status="idle")
        rec = self.wait(wid, "fired")
        self.assertEqual(rec["last"]["result"], "delivered")
        self.assertGreater(rec["last"]["attempt"], 1)
        self.assertEqual(len(self.prompts()), 1)  # delivered exactly once

    def test_gives_up_after_n_attempts_marks_failed_and_alerts(self):
        flag = self.sb.root / "evt"
        self.sb.set_agent("claude-qa", agent_status="blocked")
        r = self.sb.run_team("when", f"file:{flag}", "claude/qa", "x")
        wid = re.search(r"armed (\w+):", r.stdout).group(1)
        flag.write_text("")
        rec = self.wait(wid, "failed")
        self.assertEqual(rec["last"]["attempt"], 3)
        self.assertIn("wake-failed", (self.sb.repo / ".team" / "alerts.jsonl").read_text())
        self.assertIn("HAS happened", (self.sb.repo / ".team" / "alerts.jsonl").read_text())


class Roster(Base):  # 12, 14, 15
    def load(self, text):
        from teamlib.roster import parse
        return parse(text, self.sb.repo)

    def test_handle_collisions_refused(self):
        from teamlib.util import TeamError
        for a, b in (("r&d", "r-d"), ("R&D", "r&d"), ("a.b", "a-b")):
            if a == "a.b":
                continue  # '.' is a legal handle character, so not a collision
            text = f'[teams.t]\nharness="pi"\nworkspace="w"\n[teams.t.roles."{a}"]\n[teams.t.roles."{b}"]\n'
            with self.assertRaises(TeamError, msg=(a, b)) as cm:
                self.load(text)
            self.assertIn("collide", str(cm.exception))

    def test_permissions_rejected_on_pi_role(self):
        from teamlib.util import TeamError
        with self.assertRaises(TeamError) as cm:
            self.load('[teams.t]\nharness="pi"\nworkspace="w"\n[teams.t.roles.x]\npermissions="skip"\n')
        self.assertIn("only applies to Claude", str(cm.exception))

    def test_init_flag_consistency(self):
        (self.sb.repo / ".agents" / "team.toml").unlink()
        r = self.sb.run_team("init", "--skip-permissions", "--team", "pi:pi", "--role", "a", "--no-install")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no --team is a claude team", r.stderr)
        r = self.sb.run_team("init", "--skip-permissions", "--team", "claude:claude", "--no-install")
        self.assertEqual(r.returncode, 2)
        self.assertIn("has no --role", r.stderr)
        r = self.sb.run_team("init", "--team", "pi:pi", "--role", "a,permissions=skip", "--no-install")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((self.sb.repo / ".agents" / "team.toml").exists())  # nothing written when invalid

    def test_an_old_roster_with_model_and_effort_starts_without_them(self):
        text = ('[teams.p]\nharness="pi"\nworkspace="w"\n[teams.p.roles.x]\nmodel="fake/vendor-model:free"\neffort="high"\n'
                '[teams.c]\nharness="claude"\nworkspace="v"\n[teams.c.roles.y]\nmodel="opus"\neffort="max"\n')
        self.sb.write_roster(text)
        self.assertEqual(self.sb.run_team("init", "--no-install").returncode, 0)
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)
        agents = {a["name"]: a for a in self.sb.herdr()["agents"]}
        for name in ("p-x", "c-y"):
            for flag in ("--model", "--thinking", "--effort"):
                self.assertNotIn(flag, agents[name]["args"], name)

    def test_restart_keeps_the_session_and_passes_no_model_flags(self):
        self.sb.write_roster('[teams.p]\nharness="pi"\nworkspace="w"\n[teams.p.roles.x]\n[teams.c]\nharness="claude"\nworkspace="v"\n[teams.c.roles.y]\n')
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)
        for role in ("p/x", "c/y"):
            self.assertEqual(self.sb.run_team("restart", role).returncode, 0)
        for agent in self.sb.herdr()["agents"]:
            for flag in ("--model", "--thinking", "--effort"):
                self.assertNotIn(flag, agent["args"], agent["name"])

    def test_init_refuses_model_and_effort_role_options(self):
        for option in ("model=x", "effort=high"):
            r = self.sb.run_team("init", "--team", "pi:pi", "--role", f"a,{option}", "--no-install")
            self.assertEqual(r.returncode, 2)
            self.assertIn("not supported", r.stderr)


class CheckAdditions(Base):  # 8, 11, 13, 15
    def ready(self):
        self.assertEqual(self.sb.run_team("init", "--no-install").returncode, 0)
        for source in ("npm:pi-intercom@0.19.0", "npm:@monotykamary/pi-retry@0.11.4"):
            subprocess.run([self.sb.env["TEAM_PI"], "install", "-l", source], cwd=self.sb.repo, env=self.sb.env, check=True)

    def test_untrusted_project_detected_from_real_load_behaviour(self):
        self.ready()
        self.assertIn("[  ok] pi project trust", self.sb.run_team("check").stdout)
        (self.sb.agent_dir / "trust.json").write_text("{}")
        out = self.sb.run_team("check").stdout
        self.assertIn("[FAIL] pi project trust: the project's packages are listed only with --approve", out)
        self.assertNotIn("[FAIL] pi package npm:pi-intercom", out)  # still seen as declared, just not trusted

    def test_server_status_matches_exact_line(self):
        self.ready()
        out = self.sb.run_team("check", env={"FAKE_HERDR_DOWN": "1"}).stdout
        self.assertIn("[FAIL] herdr", out)
        self.assertIn("server not running", out)

    def test_cron_daemon_and_alert_route_and_interpreter_path(self):
        self.ready()
        self.up_roles()
        out = self.sb.run_team("check", env={"FAKE_NO_CRON": "1"}).stdout
        self.assertIn("[warn] cron daemon", out)  # no every-wakes armed yet: a warning only
        wid = self.arm("every", "5m", "claude/qa", "x")
        out = self.sb.run_team("check", env={"FAKE_NO_CRON": "1"}).stdout
        # This sandbox explicitly injects cron. macOS can start it on demand.
        self.assertIn("[warn] cron daemon" if sys.platform == 'darwin' else "[FAIL] cron daemon", out)
        out = self.sb.run_team("check", env={"TEAM_NOTIFY_SEND": "/nonexistent/notify-send",
                                                "TEAM_OSASCRIPT": "/nonexistent/osascript"}).stdout
        self.assertIn("[warn] alert route", out)
        rec_path = self.sb.repo / ".team" / "wakes" / f"{wid}.json"
        rec = json.loads(rec_path.read_text())
        rec["paths"][0] = "/nonexistent/python3"
        rec_path.write_text(json.dumps(rec))
        out = self.sb.run_team("check").stdout
        self.assertIn(f"[FAIL] wake {wid}: cron line uses /nonexistent/python3", out)

    def up_roles(self):
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)

    def test_skip_permissions_warns(self):
        self.ready()
        self.sb.write_roster(ROSTER.replace("[teams.claude.roles.qa]", '[teams.claude.roles.qa]\npermissions = "skip"'))
        out = self.sb.run_team("check").stdout
        self.assertIn("[warn] permissions skipped: claude/qa", out)


if __name__ == "__main__":
    unittest.main()
