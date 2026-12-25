# Changelog

## 0.3.0

- `team every` uses per-user launchd jobs on macOS and retains cron on Linux. Existing recurring wakes keep their original scheduler. `team wakes` checks both the installed plist and the loaded job. `team check --probe-scheduler` verifies actual execution with a disposable job.

- `team`: an optional `env` table on a team sets environment variables (for example `PATH`) on its herdr workspace and role tabs; `${REPO}` and existing environment variables expand, and the values are applied on `up` and `restart`.

- README brought up to 0.2.0: title and version, five skills (the diagram and layout include `team`), a tag-pinned install line, `team` requirements, a fixed credits heading. No skill changes, so no new release.

## 0.2.0

- `team init` no longer writes or rewrites compaction settings: the `compaction.modelOverrides[model].reserveTokens` (context window minus 400k) override, `model_context_windows()` and the `--list-models` lookup that fed it are gone, and `.pi/settings.json` is not reformatted. The team compaction extension (v3) only changes what a summary keeps; when Pi compacts is Pi's or the repository's setting. Log lines lose the always-null `strategy` field. Repositories that relied on `team init` for overrides now keep or remove them themselves; existing overrides are left as they are. Compaction tests set `TEAM_COMPACTION_LOG` to a temp file so they never write a real log (EF #206).
- `team` no longer reads or writes a model or effort anywhere (EF #212): `model` and `effort` are gone from roles in `.agents/team.toml`, from `team init --role`, and from the `--model`/`--thinking`/`--effort` flags passed at `up`/`restart`; a session keeps whatever you pick inside it. `team check` warns once if an old roster still carries the keys (they are ignored), and no longer validates models, so `pi --list-models` is never called. Tests fail if `init` or `check` call it.
- Late proof for wakes: a wake or send to a busy Pi target was marked `unproven` when the target only read the message after its turn, though the message id did arrive. `team wakes` now re-checks every `unproven` send in the ledger (plain `team send` as well as wake ticks), reading only session bytes after the recorded offset and storing the advanced offset after a miss, and marks arrivals `delivered` ("queued" for a Claude enqueue) with a detail saying it arrived after the proof window; the wake's `unproven` alert is cleared with it. Only a real delivery entry counts (Pi `intercom_message`, Claude user turn or enqueue); the id inside a tool call, tool result or assistant text, for example a lead reading `.team/wakes/<id>.json`, is not delivery. Reproduced from the EF `.team/wakes/8dae85f0` and `baa1a789` records before the fix.
- Per-message and per-wake lock files are removed when the send ends or the wake is cancelled or has ended; a live `every` wake keeps its tick lock.
- `team init` adds `.pi/npm/` to `.gitignore` along with `.team/`.
- `team check <team>` fails (was a warning) when the herdr integration for that team's harness is missing; other harnesses do not count.
- One test command runs everything: `tests/team/__init__.py` lets `python3 -m unittest discover -s tests` include the offline `team` suite, so CI cannot skip it. The compaction test that the test model never reaches a real log can now fail (it runs with `TEAM_COMPACTION_LOG` unset in a temp directory). Dropped a stale sentence from `tests/team/LIVE-PROOF.md`.

## 0.1.1

- `team`: a status set into Pi's editor border (`── ⠙ Auto-compacting… ──`) is no longer read as a draft, which had wrongly blocked the herdr fallback.

## 0.1.0

- `team`: inside a team, roles use their harness's own messaging (Claude `SendMessage`, Pi's intercom tool); `team send` refuses same-team targets and is for other teams and wakes. herdr typing never goes over a draft: a send exits 6 (deferred) while the target's input box holds text, wakes retry on the next tick, and a lasting draft alerts once.
- Trim `grill-me`, `to-issues`, `tdd` and `orchestrate-issues` (2,595 → 1,298 words) to generic practice: no `STATUS.md` or team rules (they point to `team`; the brief lifecycle lives in `operator-briefing.md`) and no single-incident procedures. `docs/SKILL-TRIM-DISPOSITION.md` lists where every removed rule went. Add `tests/test_skill_size.py` (word ceilings per skill, `team` at 800), the README admission rule, and a minimal root `plugin.json` (name, version).

- Add the optional `team` skill: a roster in `.agents/team.toml` for any number of Pi and Claude Code teams in herdr (TUI); `team init` (roster, pinned project-local Pi baseline, compaction extension), `team check` (never installs), `up`/`status`/`restart`; and primitives `send` (cross-team, proof by message id in the target's session file, never double-sent), `every` and `when` (cron and waiters recorded in `.team/`, reconciled by `wakes`, failures end in an OS alert). Python 3.11+ standard library only; no task runner. Offline tests (in `tests/team/`, outside the skill) use fakes for herdr, pi, intercom and crontab; `tests/team/LIVE-PROOF.md` records the run on real agents and real cron.

- Team compaction extension v2: a purpose-fit summary prompt for long-lived Pi roles (keeps policy, authority, live jobs, armed wakes, delegations and next step; drops file inventories, tool output and finished-work narration; falls back to Pi's own summary on error), and an optional per-role JSONL log (`.team/compaction.jsonl`: role, model, tokens before and estimated after, reason, custom or fallback). Re-run `team init --update-extension` to pick it up; plain `team init` re-writes the 400k `reserveTokens` overrides for an existing roster. Offline tests in `tests/team/test_compaction.py`.

- Check a design against the measured cause before filing issues: `grill-me` ends a mechanism change with one sentence on how the design stops the cause, shown to the user; `to-issues` does not slice without it. Slice a replacement as build → measure on the real target → switch, with no equivalence machinery (dual replay, shadow, fallback) unless asked. One goal per breakdown. `orchestrate-issues` reviews a new mechanism's design before the first build, treats repeated fix rounds as a design signal, does not accept agreement with the replaced system as proof, and stops (disarms hooks) when done. From a field sprint where a change-driven design could not stop a 1 Hz cause.

- Put human attention first in `STATUS.md`: a numbered **Needs you** section directly under the goal lists every open decision, approval or human-only action, including questions asked in chat and still unanswered, each with a recommendation and what waits on it. Answered items leave the brief and are recorded in their issue; `Needs you: nothing.` when none.

- Keep `STATUS.md` in place until a human reviews and acknowledges the disposition of the whole sprint or assignment. A timer expiring, a lane closing or an agent handoff is not approval to remove it; show actual paused, blocked or review-pending states.

- Keep the explicit goal, done condition and short outcome bullets when adding a compact issue-status table. Report waiting, staged and active work accurately, and keep sprint updates out of the durable queue.

- Keep the full approved sprint or batch visible in the temporary goal brief. A blocker narrows the current step, not the goal; distinguish delivered, independent and queued outcomes, and continue unblocked authorized work without creating busywork.

- Make direct single-agent delivery the default; explicitly configured teams and independent review remain optional unless repository/user policy requires them. Preserve bounded discovery, checkpoint review, useful test evidence and verified local delivery.
- Refine ignored `STATUS.md` into a temporary goal brief for sustained approved work, not a permanent dashboard: goal, observable done condition, 3–5 outcomes with one NOW, normally 100–150 words, one timestamp and only actionable blockers/choices. No brief for quick actions/discussion; retire on completion/cancellation/long-term deferral. Keep one publisher, durable decisions elsewhere and quiet batched updates; no authority or extra work comes from the brief.
- Preserve isolated remote issue reservation/local handoff as a conditional repository policy, not a prerequisite for local/offline projects. Keep queue/issue records authoritative and populated briefings out of git.
