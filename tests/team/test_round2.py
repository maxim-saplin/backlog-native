"""Second QA round: user-scoped trust false OK, when + unproven, reply route, lock path, null ledger path."""
import json
import subprocess
import os
import re
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "team" / "scripts"))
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


class AgentDir(Base):
    def test_team_agent_dir_becomes_pi_agent_dir_arg(self):
        self.sb.write_roster('[teams.p]\nharness="pi"\nworkspace="w"\nagent_dir=".pi-agent"\n[teams.p.roles.x]\nmodel="fake/small-model"\n')
        self.assertEqual(self.sb.run_team("up", "p", "--no-check").returncode, 0)
        args = self.sb.herdr()["agents"][0]["args"]
        self.assertEqual(args[args.index("--agent-dir") + 1], str(self.sb.repo / ".pi-agent"))

    def test_agent_dir_rejected_on_claude_team(self):
        from teamlib.roster import parse
        from teamlib.util import TeamError
        with self.assertRaises(TeamError):
            parse('[teams.c]\nharness="claude"\nworkspace="w"\nagent_dir="x"\n[teams.c.roles.r]\n', self.sb.repo)


class IntercomCliPath(Base):
    def test_project_local_install_is_preferred(self):
        from teamlib.pi import intercom_cli
        local = self.sb.repo / ".pi" / "npm" / "node_modules" / "pi-intercom" / "cli.mjs"
        local.parent.mkdir(parents=True)
        local.write_text("")
        env = {k: v for k, v in self.sb.env.items() if k != "TEAM_INTERCOM_CLI"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(intercom_cli(self.sb.repo), local)
            self.assertEqual(intercom_cli(None), self.sb.agent_dir / "npm" / "node_modules" / "pi-intercom" / "cli.mjs")


class TeamBrokerAndStartup(Base):
    def test_intercom_calls_use_the_teams_own_agent_dir(self):
        self.sb.write_roster('[teams.p]\nharness="pi"\nworkspace="w"\nagent_dir="own-agent"\n[teams.p.roles.x]\nmodel="fake/small-model"\n')
        self.assertEqual(self.sb.run_team("up", "p", "--no-check").returncode, 0)
        # the caller's env names a different (e.g. the real) agent dir; the team's roster must win
        r = self.sb.run_team("send", "p/x", "hi", env={"PI_CODING_AGENT_DIR": "/the/real/agent"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.intercom()[0]["agent_dir"], str(self.sb.repo / "own-agent"))

    def test_first_run_prompt_at_startup_gives_a_clear_message(self):
        r = self.sb.run_team("up", "claude", "--no-check", env={"FAKE_START_BLOCKED": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("first-run prompt", r.stderr)
        self.assertIn("run `team up` again", r.stderr)


class CronLineLimits(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)

    def test_crontab_line_stays_short_however_long_the_environment(self):
        long_path = ":".join(["/very/long/path/segment/number/%d" % i for i in range(200)]) + ":" + self.sb.env["PATH"]
        r = self.sb.run_team("every", "5m", "claude/qa", "x", env={"PATH": long_path})
        self.assertEqual(r.returncode, 0, r.stderr)
        for line in self.sb.crontab().splitlines():
            self.assertLess(len(line), 400)  # real cron rejects lines over ~1000 characters

    def test_missing_or_edited_launcher_is_flagged(self):
        wid = self.arm("every", "5m", "claude/qa", "x")
        script = self.sb.repo / ".team" / "wakes" / f"{wid}.sh"
        self.assertTrue(script.exists())
        script.write_text(script.read_text() + "# edited\n")
        self.assertIn("launcher script", self.sb.run_team("wakes").stdout)
        script.unlink()
        self.assertIn("missing or was edited", self.sb.run_team("wakes").stdout)
        self.sb.run_team("cancel", wid)
        self.assertNotIn(wid, self.sb.crontab())


class Pass3(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)

    def test_quoted_prompt_text_higher_up_the_screen_is_not_blocked(self):
        quoted = ("Earlier you asked: Do you want to proceed?\n  ❯ 1. Yes\n  2. No\nEnter to select · Esc to cancel\n"
                  + "\n".join(f"reply line {i}" for i in range(12)) + "\n────\n❯ \n────\n  Haiku 5.5 | ctx 3%\n  ⏸ manual mode on\n")
        (self.sb.state / "screen-claude-qa.txt").write_text(quoted)
        self.assertEqual(self.send("claude/qa", "hello").returncode, 0)

    def test_real_footers_still_count(self):
        from teamlib.harness import open_prompt
        perm = " Do you want to proceed?\n ❯ 1. Yes\n   2. Yes, and don’t ask again\n   4. No\n tab to amend · ctrl+x r to report · esc to cancel\n"
        ask = "  Which colour?\n  ❯ 1. Red\n       Choose red\n    2. Blue\n       Choose blue\n    3. Type something else\n  ↑/↓ to navigate · enter to select · esc to cancel\n"
        self.assertTrue(open_prompt(perm))
        self.assertTrue(open_prompt(ask))
        self.assertFalse(open_prompt("some answer\n────\n❯ \n────\n  Haiku\n"))

    def test_stale_record_tick_removes_crontab_entry_and_launcher(self):
        wid = self.arm("every", "5m", "claude/qa", "x")
        script = self.sb.repo / ".team" / "wakes" / f"{wid}.sh"
        (self.sb.repo / ".team" / "wakes" / f"{wid}.json").unlink()
        self.sb.run_team("tick", wid)
        self.assertNotIn(wid, self.sb.crontab())
        self.assertFalse(script.exists())

    def test_completion_seq_is_per_agent_not_per_harness(self):
        before = {a["name"]: "completion_seq" in a for a in self.sb.herdr()["agents"]}
        self.assertEqual(set(before.values()), {False})  # nobody has completed anything yet
        self.assertEqual(self.send("claude/qa", "one").returncode, 0)
        after = {a["name"]: "completion_seq" in a for a in self.sb.herdr()["agents"]}
        self.assertTrue(after["claude-qa"])  # appears after that agent's first completion
        self.assertFalse(after["claude-r-d"])


class ReroutedDedup(Base):
    def setUp(self):
        super().setUp()
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)

    def rerouted(self):
        return [a for a in self.alerts() if a["kind"] == "rerouted"]

    def test_two_consecutive_ticks_during_an_outage_alert_once_and_clear_on_recovery(self):
        wid = self.arm("every", "5m", "pi/luna", "tick")
        env = {"FAKE_INTERCOM_MODE": "fail"}
        line = [l for l in self.sb.crontab().splitlines() if wid in l][0].split(" ", 5)[5]
        for _ in range(3):
            subprocess.run(["env", "-i", "FAKE_INTERCOM_MODE=fail", "/bin/sh", "-c", line], capture_output=True, timeout=60)
        self.assertEqual(len(self.prompts()), 3)  # every tick was delivered by the fallback
        self.assertEqual(len(self.rerouted()), 1)  # but the human was told once
        self.assertNotIn("unreachable", self.rerouted()[0]["message"])  # fixed text: the error is in the log/ledger
        self.assertIn("intercom failed", (self.sb.repo / ".team" / "wakes" / f"{wid}.json").read_text())
        # the primary route recovers: the key clears, so a later outage is a new episode
        self.cron_run(wid)
        self.assertEqual(len(self.rerouted()), 1)
        subprocess.run(["env", "-i", "FAKE_INTERCOM_MODE=fail", "/bin/sh", "-c", line], capture_output=True, timeout=60)
        self.assertEqual(len(self.rerouted()), 2)

    def test_plain_send_alerts_once_per_message(self):
        self.send("pi/luna", "a", FAKE_INTERCOM_MODE="fail")
        self.send("pi/luna", "b", FAKE_INTERCOM_MODE="fail")
        self.assertEqual(len(self.rerouted()), 2)
