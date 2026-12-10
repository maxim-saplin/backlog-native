import json
import os
import re
import signal
import subprocess
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "skills" / "team" / "scripts"))
from fakes import ROSTER, Sandbox  # noqa: E402


def jl(path):
    return [json.loads(l) for l in path.read_text().splitlines()] if path.exists() else []


class WakeBase(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)
        self.sb.write_roster(ROSTER)
        self.sb.start_broker()
        self.assertEqual(self.sb.run_team("up", "--all", "--no-check").returncode, 0)
        self.procs = []
        self.addCleanup(lambda: [p.kill() for p in self.procs if p.poll() is None])

    def prompts(self):
        return jl(self.sb.state / "prompts.log")

    def arm_every(self, *extra, text="check the job", agent="claude/qa", interval="5m"):
        r = self.sb.run_team("every", interval, agent, text, *extra)
        self.assertEqual(r.returncode, 0, r.stderr)
        return re.search(r"armed (\w+):", r.stdout).group(1)

    def wake_id_line(self, wid):
        return [l for l in self.sb.crontab().splitlines() if f"id={wid} " in l][0]

    def run_cron_line(self, wid, env_i=True):
        """Run the crontab entry's command the way cron would: /bin/sh -c under an empty environment."""
        line = self.wake_id_line(wid)
        command = line.split(" ", 5)[5]
        env = ["env", "-i"] if env_i else []
        return subprocess.run([*env, "/bin/sh", "-c", command], text=True, capture_output=True, timeout=60)


class IntervalTests(unittest.TestCase):
    def test_cron_expressible_only(self):
        from teamlib.wakes import cron_expr
        from teamlib.util import TeamError
        self.assertEqual(cron_expr("5m"), "*/5 * * * *")
        self.assertEqual(cron_expr("1h"), "0 * * * *")
        self.assertEqual(cron_expr("2h"), "0 */2 * * *")
        for bad in ("7m", "90m", "5h", "10s", "abc", "0m"):
            with self.assertRaises(TeamError, msg=bad):
                cron_expr(bad)


class EveryTests(WakeBase):
    def test_arm_writes_tagged_cron_entry_and_record(self):
        wid = self.arm_every()
        line = self.wake_id_line(wid)
        self.assertTrue(line.startswith("*/5 * * * * "))
        self.assertIn(f"# team-wake id={wid} repo={self.sb.repo}", line)
        self.assertNotIn("check the job", line)  # text lives in the record, not the crontab
        rec = json.loads((self.sb.repo / ".team" / "wakes" / f"{wid}.json").read_text())
        self.assertEqual((rec["agent"], rec["status"]), ("claude/qa", "armed"))

    def test_rejects_bad_interval_without_touching_crontab(self):
        r = self.sb.run_team("every", "7m", "claude/qa", "x")
        self.assertEqual(r.returncode, 2)
        self.assertIn("cannot be expressed in cron", r.stderr)
        self.assertEqual(self.sb.crontab(), "")

    def test_tick_under_empty_env_delivers_with_clock_line_and_special_chars(self):
        wid = self.arm_every(text="R&D: 'quoted' $HOME `x` ; done", agent="claude/r&d")
        r = self.run_cron_line(wid)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        sent = self.prompts()
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["to"], "claude-r-d")
        self.assertRegex(sent[0]["text"], r"\[clock \d{4}-\d\d-\d\d \d\d:\d\d UTC; idle \S+; since last tick unknown\]")
        self.assertIn("R&D: 'quoted' $HOME `x` ; done", sent[0]["text"])
        self.assertIn("from every/", sent[0]["text"])
        # second tick reports time since the last one
        self.run_cron_line(wid)
        self.assertRegex(self.prompts()[1]["text"], r"since last tick \d+s")

    def test_tick_skips_busy_agent(self):
        wid = self.arm_every()
        self.sb.set_agent("claude-qa", agent_status="working")
        self.run_cron_line(wid)
        self.assertEqual(self.prompts(), [])
        self.assertIn("skipped", self.sb.run_team("wakes").stdout)

    def test_while_false_removes_wake(self):
        wid = self.arm_every("--while", "exit 1")
        self.run_cron_line(wid)
        self.assertEqual(self.prompts(), [])
        self.assertNotIn(wid, self.sb.crontab())
        self.assertIn("ended", self.sb.run_team("wakes").stdout)

    def test_while_true_keeps_and_sends(self):
        wid = self.arm_every("--while", "test -d .")
        self.run_cron_line(wid)
        self.assertEqual(len(self.prompts()), 1)
        self.assertIn(wid, self.sb.crontab())

    def test_while_error_does_not_remove_and_alerts(self):
        wid = self.arm_every("--while", "exit 7")
        self.run_cron_line(wid)
        self.assertIn(wid, self.sb.crontab())
        self.assertEqual(self.prompts(), [])
        self.assertIn("wake-error", (self.sb.repo / ".team" / "alerts.jsonl").read_text())

    def test_while_hang_times_out_and_keeps_wake(self):
        wid = self.arm_every("--while", "sleep 30")
        self.sb.env["TEAM_WHILE_TIMEOUT"] = "1"
        t0 = time.time()
        r = self.sb.run_team("tick", wid)
        self.assertLess(time.time() - t0, 15)
        self.assertEqual(r.returncode, 1)
        self.assertIn(wid, self.sb.crontab())
        self.assertIn("timed out", (self.sb.repo / ".team" / "wakes" / f"{wid}.json").read_text())

    def test_overlapping_tick_is_skipped_and_logged(self):
        from teamlib.state import State
        wid = self.arm_every()
        with State(self.sb.repo).lock(f"wake-{wid}") as held:
            self.assertTrue(held)
            r = self.sb.run_team("tick", wid)
        self.assertIn("skipped: previous tick still running", r.stdout)
        self.assertEqual(self.prompts(), [])

    def test_unarmed_record_removes_stale_crontab_line(self):
        wid = self.arm_every()
        self.sb.run_team("cancel", wid)
        self.assertNotIn(wid, self.sb.crontab())


class WhenTests(WakeBase):
    def wait_status(self, wid, status, timeout=15):
        path = self.sb.repo / ".team" / "wakes" / f"{wid}.json"
        end = time.time() + timeout
        while time.time() < end:
            rec = json.loads(path.read_text())
            if rec["status"] == status:
                return rec
            time.sleep(0.2)
        self.fail(f"wake {wid} never reached {status}: {path.read_text()}")

    def test_file_condition_fires_once(self):
        target = self.sb.root / "done.flag"
        r = self.sb.run_team("when", f"file:{target}", "claude/qa", "the file appeared")
        wid = re.search(r"armed (\w+):", r.stdout).group(1)
        time.sleep(0.5)
        self.assertEqual(self.prompts(), [])
        target.write_text("x")
        rec = self.wait_status(wid, "fired")
        self.assertEqual(rec["last"]["result"], "delivered")
        self.assertEqual(len(self.prompts()), 1)
        self.assertIn("the file appeared", self.prompts()[0]["text"])

    def test_pid_exit_condition_and_cmd_condition(self):
        job = subprocess.Popen(["sleep", "60"])
        self.procs.append(job)
        r = self.sb.run_team("when", f"pid:{job.pid}", "pi/luna", "job ended")
        wid = re.search(r"armed (\w+):", r.stdout).group(1)
        job.kill()
        job.wait()
        self.wait_status(wid, "fired")
        flag = self.sb.root / "ok"
        r = self.sb.run_team("when", f"cmd:test -e {flag}", "claude/qa", "cmd ok")
        wid2 = re.search(r"armed (\w+):", r.stdout).group(1)
        flag.write_text("")
        self.wait_status(wid2, "fired")

    def test_pid_reuse_is_not_mistaken_for_the_same_process(self):
        from teamlib.wakes import pid_alive, pid_start
        self.assertTrue(pid_alive(os.getpid(), pid_start(os.getpid())))
        self.assertFalse(pid_alive(os.getpid(), "1"))  # same pid number, different start time => a different process

    def test_replay_7_dec_broker_down_falls_back_to_herdr_prompt(self):
        job = subprocess.Popen(["sleep", "60"])
        self.procs.append(job)
        self.sb.env["FAKE_INTERCOM_MODE"] = "fail"
        r = self.sb.run_team("when", f"pid:{job.pid}", "pi/r&d", "the long job ended; verify and report")
        wid = re.search(r"armed (\w+):", r.stdout).group(1)
        time.sleep(0.5)
        job.kill()
        job.wait()
        rec = self.wait_status(wid, "fired")
        self.assertEqual(rec["last"]["result"], "delivered")
        self.assertEqual(self.prompts()[0]["to"], "pi-r-d")

    def test_replay_7_dec_everything_down_alerts_human(self):
        flag = self.sb.root / "end"
        self.sb.env.update({"FAKE_INTERCOM_MODE": "fail", "FAKE_PROMPT_MODE": "fail"})
        r = self.sb.run_team("when", f"file:{flag}", "pi/r&d", "job ended")
        wid = re.search(r"armed (\w+):", r.stdout).group(1)
        flag.write_text("")
        rec = self.wait_status(wid, "failed")
        self.assertEqual(rec["last"]["result"], "failed")
        self.assertEqual(rec["status"], "failed")  # bounded retries, then marked failed
        self.assertIn("wake-failed", (self.sb.repo / ".team" / "alerts.jsonl").read_text())
        self.assertIn("undelivered", (self.sb.repo / ".team" / "alerts.jsonl").read_text())
        self.assertIn("undelivered", (self.sb.state / "notify.log").read_text())
        self.assertIn("ALERT", self.sb.run_team("wakes").stdout)


class LockCleanupTests(WakeBase):
    def locks(self):
        return sorted(p.name for p in (self.sb.repo / ".team" / "locks").glob("*.lock"))

    def test_a_finished_send_leaves_no_message_lock(self):
        r = self.sb.run_team("send", "claude/qa", "hello", env={"TEAM_TEST_SENDER": "pi/luna"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([n for n in self.locks() if n.startswith("msg-")], [])
        self.assertIn("ledger.lock", self.locks())  # the ledger lock stays

    def test_a_fired_every_tick_that_ends_and_a_cancelled_wake_leave_no_wake_lock(self):
        ended = self.arm_every("--while", "exit 1")
        self.run_cron_line(ended)
        kept = self.arm_every("--while", "test -d .")
        self.run_cron_line(kept)
        self.assertIn(f"wake-{kept}.lock", self.locks())  # a live every-wake keeps its tick lock
        self.assertNotIn(f"wake-{ended}.lock", self.locks())
        self.sb.run_team("cancel", kept)
        self.assertEqual([n for n in self.locks() if n.startswith("wake-")], [])

    def test_a_lock_removed_while_another_process_waits_is_retaken_not_shared(self):
        from teamlib.state import State
        state = State(self.sb.repo)
        with state.lock("msg-race", remove=True) as first:
            self.assertTrue(first)
            with state.lock("msg-race") as second:
                self.assertFalse(second)  # held: the other holder is refused, as before
        with state.lock("msg-race") as again:
            self.assertTrue(again)  # the file was removed and a fresh one is locked normally


class LateDeliveryTests(WakeBase):
    """The 198 dogfood: a process-end wake reached a busy lead after the proof window, yet `team wakes` kept saying `unproven`."""

    def fire_busy(self):
        self.sb.set_agent("pi-luna", agent_status="working")  # busy: Pi's intercom queues the message until the turn ends
        self.sb.env["FAKE_INTERCOM_MODE"] = "accept_only"
        job = subprocess.Popen(["sleep", "60"])
        self.procs.append(job)
        r = self.sb.run_team("when", f"pid:{job.pid}", "pi/luna", "the job ended")
        wid = re.search(r"armed (\w+):", r.stdout).group(1)
        time.sleep(0.5)
        job.kill()
        job.wait()
        rec = self.wait_status(wid, "fired")
        self.assertEqual(rec["last"]["result"], "unproven")  # nothing in the session file inside the proof window
        return wid, rec

    def agent_session(self, name="pi-luna"):
        agent = [a for a in self.sb.herdr()["agents"] if a["name"] == name][0]
        return Path(agent["agent_session"]["value"])

    def ledger(self):
        return json.loads((self.sb.repo / ".team" / "ledger.json").read_text())

    def unproven_send(self, target, name, **env):
        """A plain `team send` accepted by a busy target and not yet in its session file."""
        self.sb.set_agent(name, agent_status="working")
        self.sb.env.update(env)
        r = self.sb.run_team("send", target, "please look")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        (msg_id,) = [m for m, e in self.ledger().items() if e["status"] == "unproven"]
        return msg_id

    def append(self, path, entry):
        with open(path, "a") as handle:
            handle.write(json.dumps(entry) + "\n")

    def wait_status(self, wid, status):
        path = self.sb.repo / ".team" / "wakes" / f"{wid}.json"
        for _ in range(100):
            rec = json.loads(path.read_text()) if path.exists() else {}
            if rec.get("status") == status:
                return rec
            time.sleep(0.2)
        self.fail(f"wake {wid} never reached {status}")

    def test_a_message_the_busy_target_reads_later_is_reported_delivered(self):
        wid, rec = self.fire_busy()
        out = self.sb.run_team("wakes").stdout
        self.assertIn("unproven", out)  # still absent: no false proof
        # the lead finishes its turn and Pi delivers the queued intercom message
        with open(self.agent_session(), "a") as handle:
            handle.write(json.dumps({"type": "custom_message", "customType": "intercom_message",
                                     "content": f"[team msg {rec['msg_id']}] the job ended"}) + "\n")
        out = self.sb.run_team("wakes").stdout
        self.assertRegex(out, rf"{wid} \[fired\].*last: delivered")
        self.assertNotIn("unproven", out)
        saved = json.loads((self.sb.repo / ".team" / "wakes" / f"{wid}.json").read_text())
        self.assertEqual(saved["last"]["result"], "delivered")
        self.assertIn("re-check", saved["last"]["detail"])
        ledger = json.loads((self.sb.repo / ".team" / "ledger.json").read_text())
        self.assertEqual(ledger[rec["msg_id"]]["status"], "delivered")
        self.assertEqual(self.prompts(), [])  # re-checking never sends a second copy

    def test_a_message_still_absent_stays_unproven(self):
        wid, rec = self.fire_busy()
        for _ in range(2):
            self.assertIn("last: unproven", self.sb.run_team("wakes").stdout)


    def test_the_id_inside_a_tool_result_is_not_delivery(self):
        """A lead that reads .team/wakes/<id>.json or ledger.json puts the id into its own session."""
        wid, rec = self.fire_busy()
        session = self.agent_session()
        mid = rec["msg_id"]
        self.append(session, {"type": "message", "message": {"role": "toolResult", "toolName": "read", "content": [{"type": "text", "text": f'{{"msg": "{mid}"}}'}]}})
        self.append(session, {"type": "message", "message": {"role": "assistant", "content": [{"type": "toolCall", "name": "bash", "arguments": {"command": f"grep {mid} ledger.json"}}]}})
        self.append(session, {"type": "custom_message", "customType": "something_else", "content": mid})
        out = self.sb.run_team("wakes").stdout
        self.assertIn("last: unproven", out)
        self.assertEqual(self.ledger()[mid]["status"], "unproven")
        self.append(session, {"type": "custom_message", "customType": "intercom_message", "content": f"[team msg {mid}] the job ended"})
        self.assertIn("last: delivered", self.sb.run_team("wakes").stdout)

    def test_the_id_in_a_claude_tool_result_is_not_delivery_but_an_enqueue_is(self):
        mid = self.unproven_send("claude/qa", "claude-qa", FAKE_PROMPT_MODE="accept_only")
        session = Path(self.ledger()[mid]["session_path"])
        self.append(session, {"type": "user", "toolUseResult": {"stdout": mid}, "message": {"role": "user", "content": [{"type": "tool_result", "content": mid}]}})
        self.append(session, {"type": "assistant", "message": {"role": "assistant", "content": [{"type": "text", "text": mid}]}})
        self.sb.run_team("wakes")
        self.assertEqual(self.ledger()[mid]["status"], "unproven")
        self.append(session, {"type": "queue-operation", "operation": "enqueue", "content": f"[team msg {mid}] from x: please look"})
        self.sb.run_team("wakes")
        entry = self.ledger()[mid]
        self.assertEqual(entry["status"], "delivered")
        self.assertIn("(queued)", entry["proof"])

    def test_a_plain_send_that_arrives_late_is_marked_delivered(self):
        mid = self.unproven_send("pi/luna", "pi-luna", FAKE_INTERCOM_MODE="accept_only")
        self.sb.run_team("wakes")
        self.assertEqual(self.ledger()[mid]["status"], "unproven")
        self.append(self.agent_session(), {"type": "custom_message", "customType": "intercom_message", "content": f"[team msg {mid}] please look"})
        self.sb.run_team("wakes")
        self.assertEqual(self.ledger()[mid]["status"], "delivered")
        self.assertEqual(self.prompts(), [])

    def test_a_miss_moves_the_stored_offset_and_keeps_an_unfinished_line(self):
        mid = self.unproven_send("pi/luna", "pi-luna", FAKE_INTERCOM_MODE="accept_only")
        session = self.agent_session()
        start = self.ledger()[mid]["offset"]
        self.append(session, {"type": "message", "message": {"role": "assistant", "content": "unrelated " * 20}})
        done = json.dumps({"type": "custom_message", "customType": "intercom_message", "content": f"[team msg {mid}] please look"}) + "\n"
        with open(session, "a") as handle:
            handle.write(done[:30])  # the target is mid-write
        self.sb.run_team("wakes")
        entry = self.ledger()[mid]
        self.assertGreater(entry["offset"], start)  # later checks do not start over
        self.assertEqual(entry["status"], "unproven")
        with open(session, "a") as handle:
            handle.write(done[30:])
        self.sb.run_team("wakes")
        self.assertEqual(self.ledger()[mid]["status"], "delivered")

    def test_late_proof_clears_only_the_unproven_alert(self):
        wid, rec = self.fire_busy()
        keys = self.sb.repo / ".team" / "alert-keys.json"
        keys.write_text(json.dumps({f"{wid}:unproven": "not proven", f"{wid}:target-blocked": "something else still wrong"}))
        self.append(self.agent_session(), {"type": "custom_message", "customType": "intercom_message", "content": f"[team msg {rec['msg_id']}] x"})
        self.sb.run_team("wakes")
        after = json.loads(keys.read_text())
        self.assertNotIn(f"{wid}:unproven", after)
        self.assertIn(f"{wid}:target-blocked", after)


class ReconcileTests(WakeBase):
    def test_removed_crontab_entry_shows_in_wakes_and_check(self):
        wid = self.arm_every()
        (self.sb.state / "crontab").write_text("")
        out = self.sb.run_team("wakes").stdout
        self.assertIn(f"{wid} [armed]", out)
        self.assertIn("crontab entry", out)
        chk = self.sb.run_team("check").stdout
        self.assertIn(f"[FAIL] wake {wid}", chk)

    def test_edited_and_orphan_entries_flagged(self):
        wid = self.arm_every()
        tab = self.sb.crontab().replace("*/5 * * * *", "*/10 * * * *")
        (self.sb.state / "crontab").write_text(tab + f"0 * * * * true # team-wake id=zzzz repo={self.sb.repo}\n"
                                               "0 * * * * true # team-wake id=other repo=/another/repo\n")
        out = self.sb.run_team("wakes").stdout
        self.assertIn("edited", out)
        self.assertIn("[orphan]", out)
        self.assertNotIn("other", out)  # another repository's entry is not ours to report

    def test_killed_waiter_shows_in_wakes_and_check(self):
        flag = self.sb.root / "never"
        r = self.sb.run_team("when", f"file:{flag}", "claude/qa", "x")
        wid = re.search(r"armed (\w+): .*pid (\d+)", r.stdout)
        pid = int(re.search(r"waiter pid (\d+)", r.stdout).group(1))
        os.kill(pid, signal.SIGKILL)
        time.sleep(0.3)
        self.assertIn("waiter process", self.sb.run_team("wakes").stdout)
        self.assertIn("[FAIL] wake", self.sb.run_team("check").stdout)

    def test_other_repo_entries_are_left_alone_on_cancel(self):
        wid = self.arm_every()
        other = "0 * * * * true # team-wake id=keep repo=/another/repo"
        (self.sb.state / "crontab").write_text(self.sb.crontab() + other + "\n# unrelated user line\n")
        self.sb.run_team("cancel", wid)
        tab = self.sb.crontab()
        self.assertIn(other, tab)
        self.assertIn("# unrelated user line", tab)
        self.assertNotIn(wid, tab)


if __name__ == "__main__":
    unittest.main()
