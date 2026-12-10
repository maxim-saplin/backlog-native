"""Second QA round: user-scoped trust false OK, when + unproven, reply route, lock path, null ledger path."""
import json
import os
import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from fakes import ROSTER  # noqa: E402
from test_findings import Base  # noqa: E402


class Trust(Base):
    def ready(self, **env):
        self.assertEqual(self.sb.run_team("init", "--no-install").returncode, 0)
        import subprocess
        for source in ("npm:pi-intercom@0.19.0", "npm:@monotykamary/pi-retry@0.11.4"):
            subprocess.run([self.sb.env["TEAM_PI"], "install", "-l", source], cwd=self.sb.repo, env=self.sb.env, check=True)

    def test_user_scoped_intercom_does_not_hide_an_untrusted_project(self):
        self.ready()
        (self.sb.agent_dir / "trust.json").write_text("{}")  # project untrusted
        out = self.sb.run_team("check", env={"FAKE_PI_USER_PACKAGES": "npm:pi-intercom@0.19.0"}).stdout
        self.assertIn("[FAIL] pi project trust", out)
        self.assertIn("not trusted", out)
        self.assertIn("[  ok] pi extensions loaded", out)  # intercom still loads from user scope: that is the trap

    def test_trusted_project_with_user_scoped_intercom_is_ok(self):
        self.ready()
        out = self.sb.run_team("check", env={"FAKE_PI_USER_PACKAGES": "npm:pi-intercom@0.19.0"}).stdout
        self.assertIn("[  ok] pi project trust", out)


class WhenUnproven(Base):
    def test_busy_pi_target_ends_fired_unproven_not_failed(self):
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)
        self.sb.set_agent("pi-luna", agent_status="working")
        flag = self.sb.root / "evt"
        r = self.sb.run_team("when", f"file:{flag}", "pi/luna", "event", env={"FAKE_INTERCOM_MODE": "accept_only"})
        wid = re.search(r"armed (\w+):", r.stdout).group(1)
        flag.write_text("")
        path = self.sb.repo / ".team" / "wakes" / f"{wid}.json"
        end = time.time() + 20
        while time.time() < end and json.loads(path.read_text())["status"] == "armed":
            time.sleep(0.2)
        rec = json.loads(path.read_text())
        self.assertEqual(rec["status"], "fired")
        self.assertEqual(rec["last"]["result"], "unproven")
        self.assertEqual(rec["last"]["attempt"], 1)  # no retry, no false alarm
        self.assertEqual(self.alerts(), [])
        self.assertEqual(self.prompts(), [])


class WireAndLocks(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)

    def test_reply_route_is_in_the_wire_text(self):
        self.send("pi/luna", "question?", sender="claude/qa")
        text = self.intercom()[0]["text"]
        self.assertIn('(reply: team send claude/qa "...")', text)
        self.assertTrue(text.startswith("[team msg "))
        self.send("claude/qa", "from the human")
        self.assertNotIn("reply:", self.prompts()[0]["text"])

    def test_no_reply_hint_for_system_senders(self):
        from teamlib.send import wire_text
        self.assertNotIn("reply:", wire_text("every/ab12", "id1", "tick"))
        self.assertNotIn("reply:", wire_text("when/ab12", "id1", "tick"))

    def test_crontab_lock_lives_under_home_cache_not_tmpdir(self):
        self.sb.run_team("every", "5m", "claude/qa", "x", env={"TMPDIR": str(self.sb.root / "other-tmp")})
        self.assertTrue((self.sb.home / ".cache" / "team" / "crontab.lock").exists())

    def test_ledger_without_session_path_is_rechecked_against_the_live_file(self):
        session = self.claude_file()
        with open(session, "a") as h:
            h.write(json.dumps({"type": "user", "message": {"content": "[team msg nopath] from x: hi"}}) + "\n")
        (self.sb.repo / ".team" / "ledger.json").write_text(json.dumps({"nopath": {"status": "sending", "session_path": None, "offset": 0}}))
        from teamlib.herdr import Herdr
        from teamlib.roster import load
        from teamlib.send import deliver
        from teamlib.state import State
        with patch.dict(os.environ, self.sb.env):
            res = deliver(load(self.sb.repo), State(self.sb.repo), Herdr(), "claude/qa", "hi", sender="x", msg_id="nopath")
        self.assertEqual(res.code, 0)
        self.assertEqual(self.prompts(), [])


if __name__ == "__main__":
    unittest.main()


class OpenQuestion(Base):
    QUESTION = ("Which option?\n  ❯ 1. Yes, run them\n    2. No\n  Enter to select · ↑/↓ to navigate · Esc to cancel\n")

    def setUp(self):
        super().setUp()
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)

    def ask(self, name="claude-qa"):
        (self.sb.state / f"screen-{name}.txt").write_text(self.QUESTION)

    def test_send_treats_an_idle_pane_with_an_open_question_as_blocked(self):
        self.ask()
        self.assertEqual(self.sb.herdr()["agents"][-1]["agent_status"], "idle")  # herdr says idle
        r = self.send("claude/qa", "hello")
        self.assertEqual(r.returncode, 4, r.stdout)
        self.assertEqual(self.prompts(), [])
        self.assertEqual([a["kind"] for a in self.alerts()], ["blocked"])

    def test_every_tick_alerts_once_and_does_not_send_while_a_question_is_open(self):
        wid = self.arm("every", "5m", "claude/qa", "x")
        self.ask()
        for _ in range(3):
            self.cron_run(wid)
        self.assertEqual(self.prompts(), [])
        self.assertEqual([a["kind"] for a in self.alerts()], ["target-blocked"])
        (self.sb.state / "screen-claude-qa.txt").unlink()
        self.cron_run(wid)
        self.assertEqual(len(self.prompts()), 1)

    def test_pi_roles_are_not_screen_scanned(self):
        self.ask("pi-luna")
        self.assertEqual(self.send("pi/luna", "hi").returncode, 0)
