"""The team compaction extension, run offline under Node with the Pi packages stubbed, and the rule that `team init` leaves compaction settings alone."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parents[1] / "skills" / "team"
EXT = SKILL / "pi" / "team-compaction.ts"
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(SKILL / "scripts"))
from fakes import Sandbox  # noqa: E402

TEXT = lambda s: {"stopReason": "stop", "content": [{"type": "text", "text": s}], "usage": {"input": 1}}  # noqa: E731


@unittest.skipUnless(shutil.which("node"), "node is needed to run the extension")
class ExtensionTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.repo = Path(self._tmp.name)
        (self.repo / ".team").mkdir()
        # Never write a real log: an inherited TEAM_COMPACTION_LOG (live roles set one) would receive the test lines.
        self.log_file = self.repo / ".team" / "compaction.jsonl"
        self.env = {**os.environ, "TEAM_COMPACTION_LOG": str(self.log_file)}

    def run_ext(self, _env=None, **scenario):
        scenario.setdefault("cwd", str(self.repo))
        scenario.setdefault("sessionName", "pi/dev")
        path = self.repo / "scenario.json"
        path.write_text(json.dumps(scenario))
        done = subprocess.run(["node", "--import", str(HERE / "compaction" / "register.mjs"), str(HERE / "compaction" / "run.mjs"),
                               str(EXT), str(path)], capture_output=True, text=True, timeout=60, env=_env or self.env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def log(self):
        p = self.log_file
        return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []

    def test_custom_prompt_keeps_policy_and_drops_inventories(self):
        out = self.run_ext(response=TEXT("## Live State\n- ok"), messages=[{"text": "we did X"}],
                           previousSummary="old summary", focus="mind the budget", afterMessages=[{"text": "a" * 400}])
        sent = out["calls"][0]["request"]["messages"][0]["content"][0]["text"]
        for want in ("<previous-summary>\nold summary", "we did X", "Standing policy", "Armed wakes", "Delegations", "Next step",
                     "File inventories", "Tool output", "narration of finished work".lower(), "mind the budget"):
            self.assertIn(want.lower(), sent.lower())
        self.assertIn("Do NOT call tools", out["calls"][0]["request"]["systemPrompt"])
        self.assertEqual(out["calls"][0]["options"]["cacheRetention"], "none")
        comp = out["before"]["compaction"]
        self.assertEqual((comp["summary"], comp["firstKeptEntryId"], comp["tokensBefore"]), ("## Live State\n- ok", "e1", 412345))
        self.assertEqual(comp["details"], {"policy": "team-v1"})
        (line,) = self.log()
        self.assertEqual({k: line[k] for k in ("event", "role", "session", "model", "tokensBefore", "tokensAfterEstimate",
                                               "reason", "summary", "fallback", "policy")},
                         {"event": "compact", "role": "pi/dev", "session": "sess-1", "model": "fake/model-1", "tokensBefore": 412345,
                          "tokensAfterEstimate": 100, "reason": "threshold", "summary": "custom", "fallback": None, "policy": "team-v1"})

    def test_split_turn_prefix_is_included(self):
        out = self.run_ext(response=TEXT("s"), prefix=[{"text": "half a turn"}])
        sent = out["calls"][0]["request"]["messages"][0]["content"][0]["text"]
        self.assertIn("<turn-prefix>\nhalf a turn", sent)
        self.assertIn("was split", sent)

    def test_fallbacks_return_nothing_and_log_why(self):
        cases = {
            "error": dict(response={"stopReason": "error", "content": []}),
            "length": dict(response={"stopReason": "length", "content": [{"type": "text", "text": "cut"}]}),
            "tool-call": dict(response={"stopReason": "stop", "content": [{"type": "toolCall"}]}),
            "empty": dict(response=TEXT("   ")),
            "exception": dict(throws="network down"),
            "no-first-kept-entry": dict(response=TEXT("x"), firstKept=None),
            "no-model": dict(response=TEXT("x"), model=None),
        }
        for why, scenario in cases.items():
            with self.subTest(why):
                self.log_file.unlink(missing_ok=True)
                out = self.run_ext(**scenario)
                self.assertIsNone(out["before"])
                (line,) = self.log()
                self.assertEqual((line["summary"], line["fallback"], line["policy"]), ("fallback", why, None))

    def test_summary_replaced_by_a_later_extension_is_not_logged_as_custom(self):
        self.run_ext(response=TEXT("ours"), entryDetails={"strategy": "other"})
        (line,) = self.log()
        self.assertEqual((line["summary"], line["fallback"], line["policy"]), ("fallback", "other-extension", None))

    def test_nothing_to_summarize_falls_back(self):
        out = self.run_ext(response=TEXT("x"), messages=[])
        self.assertIsNone(out["before"])
        self.assertEqual(out["calls"], [])  # no model call is spent
        (line,) = self.log()
        self.assertEqual((line["summary"], line["fallback"]), ("fallback", "nothing-to-summarize"))

    def test_abort_cancels_without_logging_a_compaction(self):
        out = self.run_ext(response={"stopReason": "aborted", "content": []}, after=False)
        self.assertEqual(out["before"], {"cancel": True})
        self.assertEqual(self.log(), [])

    def test_unknown_estimate_is_null_and_failures_are_logged(self):
        self.run_ext(response=TEXT("s"), projectionFails=True, failed=True)
        compact, failed = self.log()
        self.assertIsNone(compact["tokensAfterEstimate"])
        self.assertEqual((failed["event"], failed["reason"], failed["error"], failed["role"]), ("compact_failed", "manual", "nope", "pi/dev"))

    def test_log_is_optional(self):
        shutil.rmtree(self.repo / ".team")
        bare = {k: v for k, v in os.environ.items() if k != "TEAM_COMPACTION_LOG"}
        self.run_ext(_env=bare, response=TEXT("s"))
        self.assertFalse((self.repo / ".team").exists())  # no .team/ -> no log, nothing created
        explicit = self.repo / "elsewhere" / "log.jsonl"
        self.run_ext(_env={**bare, "TEAM_COMPACTION_LOG": str(explicit)}, response=TEXT("s"))
        self.assertEqual(len(explicit.read_text().splitlines()), 1)
        self.run_ext(_env={**bare, "TEAM_COMPACTION_LOG": "off"}, response=TEXT("s"))
        self.assertEqual(len(explicit.read_text().splitlines()), 1)  # off: nothing more written

    def test_the_test_model_never_reaches_a_real_log(self):
        """With no TEAM_COMPACTION_LOG and a temp cwd the log must land in the temp repo, never the real one.

        Live roles may append to a real log during a run, so count only lines holding our test-only model id."""
        marker = "fake/model-1"
        real = {HERE.parents[1] / ".team" / "compaction.jsonl", Path.cwd() / ".team" / "compaction.jsonl"}
        real |= {Path(os.environ["TEAM_COMPACTION_LOG"])} if os.environ.get("TEAM_COMPACTION_LOG", "off") not in ("", "off") else set()
        count = lambda: {p: p.read_text().count(marker) if p.exists() else 0 for p in real}  # noqa: E731
        before = count()
        bare = {k: v for k, v in os.environ.items() if k != "TEAM_COMPACTION_LOG"}
        self.run_ext(_env=bare, response=TEXT("s"))
        temp_log = self.repo / ".team" / "compaction.jsonl"
        self.assertEqual(temp_log.read_text().count(marker), 1)  # it went to the temp repo
        self.assertEqual(count(), before)  # and nothing reached a real log

    def test_extension_never_calls_compact_or_reads_ef_names(self):
        text = "\n".join(l for l in EXT.read_text().splitlines() if not l.lstrip().startswith(("*", "/*", "//")))
        self.assertNotRegex(text, r"\.compact\(")
        self.assertNotIn("Eval Foundry", text)


class InitLeavesCompactionSettingsAloneTests(unittest.TestCase):
    ROSTER = '[teams.pi]\nharness = "pi"\nworkspace = "pi/x"\n\n[teams.pi.roles."dev"]\n'

    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        self.sb.start_broker()
        self.env_log = self.sb.repo / ".team" / "compaction.jsonl"
        (self.sb.agent_dir / "trust.json").write_text(json.dumps({str(self.sb.repo): True}))
        self.roster = self.sb.repo / ".agents" / "team.toml"
        self.roster.parent.mkdir(parents=True, exist_ok=True)
        self.roster.write_text(self.ROSTER)
        self.settings = self.sb.repo / ".pi" / "settings.json"

    def test_init_writes_no_compaction_key(self):
        r = self.sb.run_team("init")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("compaction", json.loads(self.settings.read_text()) if self.settings.exists() else {})
        self.assertNotIn("reserveTokens", r.stdout)
        self.assertTrue((self.sb.repo / ".pi" / "extensions" / "team-compaction.ts").is_file())

    def test_a_hand_set_override_survives_byte_for_byte(self):
        self.sb.run_team("init")
        data = json.loads(self.settings.read_text())
        data["compaction"] = {"enabled": True, "modelOverrides": {"fake/big-model": {"reserveTokens": 970000}}}
        text = json.dumps(data, indent=4, sort_keys=True) + "\n\n"  # deliberately not the formatting init would choose
        self.settings.write_text(text)
        r = self.sb.run_team("init")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.settings.read_text(), text)

    def test_settings_without_compaction_are_not_reformatted(self):
        self.sb.run_team("init")
        data = json.loads(self.settings.read_text())
        text = json.dumps({**data, "theme": "dark"}, indent=1) + "\n"
        self.settings.write_text(text)
        self.sb.run_team("init")
        self.assertEqual(self.settings.read_text(), text)


if __name__ == "__main__":
    unittest.main()
