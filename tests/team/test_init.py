import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "team" / "scripts"))
from fakes import Sandbox  # noqa: E402

ARGS = ["init", "--team", "pi:pi", "--role", "r&d,prompt=.agents/lead.md",
        "--role", "luna", "--team", "claude:claude:claude/custom", "--role", "qa"]


class InitTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        (self.sb.repo / ".gitignore").write_text("node_modules/")  # no trailing newline on purpose
        self.sb.start_broker()
        (self.sb.agent_dir / "trust.json").write_text(json.dumps({str(self.sb.repo): True}))

    def test_init_writes_everything_repo_local(self):
        before = self.sb.snapshot_home()
        r = self.sb.run_team(*ARGS)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        from teamlib.roster import load
        roster = load(self.sb.repo)
        self.assertEqual([x.qualified for x in roster.roles()], ["pi/r&d", "pi/luna", "claude/qa"])
        self.assertEqual(roster.find("pi/r&d").prompt, ".agents/lead.md")
        self.assertEqual(roster.teams["claude"].workspace, "claude/custom")
        self.assertEqual((self.sb.repo / ".gitignore").read_text(), "node_modules/\n.team/\n.pi/npm/\n")
        # pinned, project-local baseline
        installs = [json.loads(l) for l in (self.sb.state / "pi-installs.log").read_text().splitlines()]
        self.assertEqual(len(installs), 6)
        for i in installs:
            self.assertIn("-l", i["args"])
            self.assertRegex(i["args"][-1], r"@\d+\.\d+\.\d+$")
            self.assertEqual(i["cwd"], str(self.sb.repo))
        settings = json.loads((self.sb.repo / ".pi" / "settings.json").read_text())
        self.assertIn("npm:pi-intercom@0.19.0", settings["packages"])
        # when Pi compacts is not the skill's business: init writes no compaction settings
        self.assertNotIn("compaction", settings)
        # compaction extension copied and recorded
        self.assertTrue((self.sb.repo / ".pi" / "extensions" / "team-compaction.ts").is_file())
        self.assertTrue((self.sb.repo / ".team" / "compaction.json").is_file())
        # check ran at the end; host-level items printed, not done
        self.assertIn("failure(s)", r.stdout)
        self.assertIn("herdr integration install", r.stdout)
        # global Pi and Claude config untouched, byte for byte
        self.assertEqual(self.sb.snapshot_home(), before | {str(self.sb.agent_dir / "trust.json"): self.sb.snapshot_home()[str(self.sb.agent_dir / "trust.json")]})
        self.assertFalse((self.sb.home / ".claude").exists())

    def test_init_ignores_pi_package_folder_once(self):
        gi = self.sb.repo / ".gitignore"
        gi.write_text(".pi/npm/\n")  # already there: only .team/ is added
        self.sb.run_team(*ARGS)
        self.assertEqual(gi.read_text(), ".pi/npm/\n.team/\n")
        self.sb.run_team("init")
        self.assertEqual(gi.read_text(), ".pi/npm/\n.team/\n")

    def test_init_is_idempotent_and_keeps_roster_and_edits(self):
        self.sb.run_team(*ARGS)
        roster_text = (self.sb.repo / ".agents" / "team.toml").read_text()
        ext = self.sb.repo / ".pi" / "extensions" / "team-compaction.ts"
        ext.write_text(ext.read_text() + "// mine\n")
        (self.sb.state / "pi-installs.log").unlink()
        r = self.sb.run_team("init")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.sb.repo / ".agents" / "team.toml").read_text(), roster_text)
        self.assertFalse((self.sb.state / "pi-installs.log").exists())  # nothing re-installed
        self.assertIn("// mine", ext.read_text())
        self.assertEqual((self.sb.repo / ".gitignore").read_text().count(".team/"), 1)
        self.sb.run_team("init", "--update-extension")
        self.assertNotIn("// mine", ext.read_text())

    def test_claude_only_repo_gets_no_pi_files(self):
        r = self.sb.run_team("init", "--team", "claude:claude", "--role", "dev")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.sb.repo / ".pi").exists())
        self.assertFalse((self.sb.state / "pi-installs.log").exists())

    def test_claude_permissions_are_opt_in(self):
        r = self.sb.run_team("init", "--team", "claude:claude", "--role", "dev", "--role", "qa,permissions=skip", "--no-install")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sb.run_team("up", "claude", "--no-check").returncode, 0)
        args = {a["name"]: a["args"] for a in self.sb.herdr()["agents"]}
        self.assertNotIn("--dangerously-skip-permissions", args["claude-dev"])
        self.assertIn("--dangerously-skip-permissions", args["claude-qa"])

    def test_init_skip_permissions_flag_and_bad_value(self):
        sb2 = Sandbox()
        self.addCleanup(sb2.cleanup)
        r = sb2.run_team("init", "--skip-permissions", "--team", "claude:claude", "--role", "dev", "--no-install")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('permissions = "skip"', (sb2.repo / ".agents" / "team.toml").read_text())
        sb2.write_roster('[teams.c]\nharness="claude"\nworkspace="w"\n[teams.c.roles.x]\npermissions="yes"\n')
        self.assertNotEqual(sb2.run_team("check").returncode, 0)

    def test_install_failure_is_reported(self):
        r = self.sb.run_team(*ARGS, env={"FAKE_PI_INSTALL_FAIL": "1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("pi install -l", r.stderr)

    def test_init_then_up_all_in_scratch_repo_end_to_end(self):
        self.assertEqual(self.sb.run_team(*ARGS).returncode, 0)
        r = self.sb.run_team("up", "--all")  # real check against fakes must pass
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self.sb.herdr()["agents"]), 3)
        a = self.sb.run_team("send", "claude/qa", "hi from pi", env={"TEAM_TEST_SENDER": "pi/r&d"})
        b = self.sb.run_team("send", "pi/r&d", "hi from claude", env={"TEAM_TEST_SENDER": "claude/qa"})
        self.assertEqual((a.returncode, b.returncode), (0, 0), a.stdout + b.stdout)


if __name__ == "__main__":
    unittest.main()
