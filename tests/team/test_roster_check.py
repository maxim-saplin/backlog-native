import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "team" / "scripts"))
from fakes import ROSTER, Sandbox  # noqa: E402


class RosterTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)

    def test_qualified_names_and_multiple_teams(self):
        from teamlib.roster import load
        self.sb.write_roster(ROSTER)
        r = load(self.sb.repo)
        self.assertEqual([x.qualified for x in r.roles()], ["pi/r&d", "pi/luna", "claude/r&d", "claude/qa"])
        self.assertEqual(r.find("claude/r&d").harness, "claude")
        self.assertEqual(r.find("pi/r&d").agent_name, "pi-r-d")

    def test_rejects_bad_roster(self):
        from teamlib.roster import load
        from teamlib.util import TeamError
        self.sb.write_roster('[teams.x]\nharness = "tmux"\n')
        with self.assertRaises(TeamError):
            load(self.sb.repo)
        self.sb.write_roster('[teams.a]\nharness="pi"\nworkspace="w"\n[teams.a.roles.r]\n[teams.b]\nharness="pi"\nworkspace="w"\n[teams.b.roles.r]\n')
        with self.assertRaises(TeamError):
            load(self.sb.repo)

    def test_team_env_table_parsed_and_validated(self):
        from teamlib.roster import load
        from teamlib.util import TeamError
        self.sb.write_roster(ROSTER.replace('[teams.claude]\nharness = "claude"\nworkspace = "claude/repo"',
                                            '[teams.claude]\nharness = "claude"\nworkspace = "claude/repo"\nenv = { PATH = "${REPO}/bin:${PATH}", MARK = "x" }'))
        team = load(self.sb.repo).teams["claude"]
        self.assertEqual(team.env, {"PATH": "${REPO}/bin:${PATH}", "MARK": "x"})
        self.sb.write_roster(ROSTER.replace('[teams.claude]\nharness = "claude"', '[teams.claude]\nenv = { BAD = 1 }\nharness = "claude"'))
        with self.assertRaises(TeamError):
            load(self.sb.repo)

    def test_ambiguous_unqualified_name_refused(self):
        from teamlib.roster import load
        from teamlib.send import resolve
        from teamlib.util import TeamError
        self.sb.write_roster(ROSTER)
        r = load(self.sb.repo)
        with self.assertRaises(TeamError) as cm:
            resolve(r, "r&d")
        self.assertIn("ambiguous", str(cm.exception))
        self.assertEqual(resolve(r, "luna").qualified, "pi/luna")


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        self.sb.write_roster(ROSTER)

    def ready(self):
        """Make a fully-ready sandbox: baseline installed, trusted, compaction copied, broker up."""
        self.sb.start_broker()
        (self.sb.agent_dir / "trust.json").write_text(json.dumps({str(self.sb.repo): True}))
        r = self.sb.run_team("init", "--force")  # keeps roster, installs baseline
        self.assertIn("installed (project-local, pinned) npm:pi-intercom@0.19.0", r.stdout, r.stderr)

    def test_fresh_repo_fails_with_fixes_and_installs_nothing(self):
        r = self.sb.run_team("check")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("pi install -l npm:pi-intercom@0.19.0", r.stdout)
        self.assertIn("pi install -l npm:@monotykamary/pi-retry@0.11.4", r.stdout)
        self.assertFalse((self.sb.state / "pi-installs.log").exists())
        self.assertIn("no broker socket", r.stdout)

    def test_missing_recommended_only_warns(self):
        self.ready()
        s = json.loads((self.sb.repo / ".pi" / "settings.json").read_text())
        s["packages"] = [p for p in s["packages"] if "pine-of-glass" not in p]
        (self.sb.repo / ".pi" / "settings.json").write_text(json.dumps(s))
        r = self.sb.run_team("check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("[warn] pi package npm:pine-of-glass", r.stdout)

    def test_missing_must_have_fails(self):
        self.ready()
        s = json.loads((self.sb.repo / ".pi" / "settings.json").read_text())
        s["packages"] = [p for p in s["packages"] if "pi-retry" not in p]
        (self.sb.repo / ".pi" / "settings.json").write_text(json.dumps(s))
        r = self.sb.run_team("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("[FAIL] pi package npm:@monotykamary/pi-retry", r.stdout)

    def test_dead_broker_socket_file_is_not_alive(self):
        self.ready()
        self.sb.stop_broker()  # socket file stays, nobody listens
        r = self.sb.run_team("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("does not accept connections", r.stdout)

    def test_untrusted_project_fails(self):
        self.ready()
        (self.sb.agent_dir / "trust.json").write_text("{}")
        r = self.sb.run_team("check")
        self.assertIn("[FAIL] pi project trust", r.stdout)
        self.assertIn("not trusted", r.stdout)

    def test_retired_model_and_effort_keys_warn_once_and_do_not_fail(self):
        self.ready()
        self.sb.write_roster(ROSTER.replace('[teams.pi.roles.luna]\n', '[teams.pi.roles.luna]\nmodel = "fake/small-model"\neffort = "high"\n'))
        r = self.sb.run_team("check")
        self.assertEqual(r.stdout.count("roster model/effort ignored"), 1, r.stdout)
        self.assertIn("pi/luna", r.stdout)
        self.assertNotIn("[FAIL] pi model", r.stdout)
        self.sb.write_roster(ROSTER)
        self.assertNotIn("roster model/effort ignored", self.sb.run_team("check").stdout)

    def test_init_and_check_never_list_models(self):
        self.ready()
        self.sb.write_roster(ROSTER.replace('[teams.pi.roles.luna]\n', '[teams.pi.roles.luna]\nmodel = "fake/nope"\n'))
        self.assertEqual(self.sb.run_team("init", "--no-install").returncode, 0)
        r = self.sb.run_team("check")
        self.assertNotIn("pi model", r.stdout)
        self.assertFalse((self.sb.state / "list-models-called").exists())

    def test_extension_probe(self):
        self.ready()
        r = self.sb.run_team("check", env={"FAKE_PI_NO_INTERCOM": "1"})
        self.assertIn("[FAIL] pi extensions loaded", r.stdout)

    def test_compaction_extension_states(self):
        self.ready()
        version = (Path(__file__).resolve().parents[2] / "skills" / "team" / "pi" / "VERSION").read_text().strip()
        self.assertIn(f"matches skill version {version}", self.sb.run_team("check").stdout)
        ext = self.sb.repo / ".pi" / "extensions" / "team-compaction.ts"
        ext.write_text(ext.read_text() + "\n// local edit\n")
        self.assertIn("edited locally", self.sb.run_team("check").stdout)

    def test_clash_with_other_repo_live_team(self):
        self.ready()
        self.sb.set_intercom_sessions([{"name": "pi/r&d", "id": "1", "cwd": "/somewhere/else"}])
        r = self.sb.run_team("check")
        self.assertIn("[FAIL] intercom names", r.stdout)

    def test_ready_repo_passes(self):
        self.ready()
        r = self.sb.run_team("check")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("0 failure(s)", r.stdout)

    def test_claude_team_is_not_blocked_by_pi_setup(self):
        """Mac report: `team up claude` refused because the Pi team had no broker and no installed packages."""
        r = self.sb.run_team("check")  # fresh repo: Pi baseline missing, no broker
        self.assertEqual(r.returncode, 1, r.stdout)
        r = self.sb.run_team("check", "claude")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("pi package", r.stdout)
        self.assertNotIn("intercom broker", r.stdout)
        self.assertIn("[  ok] claude", r.stdout)
        r = self.sb.run_team("up", "claude")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("claude/r&d: started", r.stdout)
        self.assertNotIn("pi/", r.stdout)

    def test_broker_never_started_warns_but_blocked_broker_fails(self):
        self.ready()
        self.sb.stop_broker(leave_files=False)
        import shutil
        shutil.rmtree(self.sb.agent_dir / "intercom", ignore_errors=True)
        r = self.sb.run_team("check", "pi")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("[warn] intercom broker", r.stdout)
        self.assertIn("first Pi role started spawns it", r.stdout)
        (self.sb.agent_dir / "intercom").write_text("not a directory")  # the 7 Dec replay: nothing can create the socket
        r = self.sb.run_team("check", "pi")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("[FAIL] intercom broker", r.stdout)

    def test_missing_herdr_integration_fails_only_for_that_teams_harness(self):
        self.ready()
        env = {"FAKE_HERDR_NO_INTEGRATION": "claude"}
        r = self.sb.run_team("check", "claude", env=env)
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertIn("[FAIL] herdr claude integration", r.stdout)
        self.assertIn("herdr integration install claude", r.stdout)
        r = self.sb.run_team("check", "pi", env=env)  # another harness's integration does not count
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertNotIn("claude integration", r.stdout)
        r = self.sb.run_team("up", "claude", env=env)  # and `up` does not carry on without it
        self.assertNotEqual(r.returncode, 0, r.stdout)

    def test_herdr_down_fails(self):
        self.ready()
        r = self.sb.run_team("check", env={"FAKE_HERDR_DOWN": "1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("server not running", r.stdout)


if __name__ == "__main__":
    unittest.main()
