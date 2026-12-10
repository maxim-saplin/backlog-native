"""Inside a team, the harness's own messaging; between teams and for wakes, `team send`, never typed over a draft."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "team" / "scripts"))
from fakes import ROSTER, Sandbox  # noqa: E402
from test_up_send import lines  # noqa: E402

CLAUDE_EMPTY = "reply\n────────────\n❯  \n────────────\n  Haiku 5.5 | ctx 3%\n"
CLAUDE_DRAFT = "reply\n────────────\n❯ I was typing this\n────────────\n  Haiku 5.5 | ctx 3%\n"
CLAUDE_MULTILINE = "reply\n────────────\n❯ \n  second line of a draft\n────────────\n  footer\n"
CLAUDE_PLACEHOLDER = 'reply\n────────────\n❯ Try "fix the failing test"\n────────────\n  footer\n'
PI_EMPTY = "output\n────────────\n\n────────────\n~/repo (main) • pi/luna\n"
PI_STATUS_BORDER = ("output\n────────────\n Update Available\n────────────\n\n"
                    "── ⠙ Auto-compacting... (escape to cancel) ──────────\n\n────────────\n~/repo (main) • pi/r&d\n")
PI_DRAFT = "output\n────────────\nhalf a thought\n────────────\n~/repo (main) • pi/luna\n"


class DraftDetection(unittest.TestCase):
    def test_screens(self):
        from teamlib.harness import has_draft
        self.assertFalse(has_draft(CLAUDE_EMPTY, "claude"))
        self.assertTrue(has_draft(CLAUDE_DRAFT, "claude"))
        self.assertTrue(has_draft(CLAUDE_MULTILINE, "claude"))
        self.assertFalse(has_draft(CLAUDE_PLACEHOLDER, "claude"))
        self.assertFalse(has_draft(PI_EMPTY, "pi"))
        self.assertTrue(has_draft(PI_DRAFT, "pi"))
        self.assertFalse(has_draft(PI_STATUS_BORDER, "pi"))  # live 10 Dec: a status in the border is not a draft
        self.assertFalse(has_draft("", "claude"))


class Messaging(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        self.sb.write_roster(ROSTER)
        self.sb.start_broker()
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)

    def send(self, target, text, sender="human", **env):
        return self.sb.run_team("send", target, text, env={"TEAM_TEST_SENDER": sender, **env})

    def prompts(self):
        return lines(self.sb.state / "prompts.log")

    def screen(self, name, text):
        (self.sb.state / f"screen-{name}.txt").write_text(text)

    def test_same_team_send_is_refused_with_the_native_route(self):
        r = self.send("claude/qa", "hi", sender="claude/r&d")
        self.assertEqual(r.returncode, 2)
        self.assertIn("SendMessage", r.stderr)
        r = self.send("pi/luna", "hi", sender="pi/r&d")
        self.assertEqual(r.returncode, 2)
        self.assertIn("intercom tool", r.stderr)
        self.assertEqual(self.prompts(), [])

    def test_cross_team_and_human_sends_still_work(self):
        self.assertEqual(self.send("claude/qa", "from pi", sender="pi/r&d").returncode, 0)
        self.assertEqual(self.send("pi/luna", "from claude", sender="claude/qa").returncode, 0)
        self.assertEqual(self.send("claude/qa", "from the human").returncode, 0)

    def test_never_types_over_a_claude_draft(self):
        self.screen("claude-qa", CLAUDE_DRAFT)
        r = self.send("claude/qa", "ping", sender="pi/r&d")
        self.assertEqual(r.returncode, 6, r.stdout)
        self.assertIn("deferred", r.stdout)
        self.assertEqual(self.prompts(), [])
        self.screen("claude-qa", CLAUDE_EMPTY)  # the draft was sent; the same message can go now
        self.assertEqual(self.send("claude/qa", "ping", sender="pi/r&d").returncode, 0)
        self.assertEqual(len(self.prompts()), 1)

    def test_pi_fallback_does_not_type_over_a_draft(self):
        self.screen("pi-luna", PI_DRAFT)
        r = self.send("pi/luna", "x", FAKE_INTERCOM_MODE="fail")
        self.assertEqual(r.returncode, 6, r.stdout)
        self.assertEqual(self.prompts(), [])

    def test_every_wake_defers_then_alerts_once_on_an_abandoned_draft(self):
        r = self.sb.run_team("every", "30m", "claude/qa", "check in")
        wid = r.stdout.split()[1].rstrip(":")
        self.screen("claude-qa", CLAUDE_DRAFT)
        for _ in range(4):
            self.assertEqual(self.sb.run_team("tick", wid).returncode, 0)
        self.assertEqual(self.prompts(), [])
        alerts = [a for a in lines(self.sb.repo / ".team" / "alerts.jsonl") if a.get("kind") == "deferred"]
        self.assertEqual(len(alerts), 1, alerts)
        self.screen("claude-qa", CLAUDE_EMPTY)
        self.assertEqual(self.sb.run_team("tick", wid).returncode, 0)
        self.assertEqual(len(self.prompts()), 1)


if __name__ == "__main__":
    unittest.main()
