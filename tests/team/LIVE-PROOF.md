# Live proof for the `team` skill (real agents, 10 Dec 2026)

What the offline tests (fakes) cannot show, run on a real host: herdr 0.9.5, Pi 1.8.0, Claude Code 2.1.341, real `cron`.
Scratch repo with its own `.agents/skills/team` copy. Two teams, 3 roles:

| Role | Harness | Model |
|---|---|---|
| `tstpi/alpha`, `tstpi/beta` | Pi | `github-copilot/gpt-6-luna`, effort low |
| `tstclaude/gamma` | Claude Code | `claude-haiku-5-5` |

The Pi team ran with its own Pi config dir (`agent_dir` in the roster, so its own `trust.json` and its own intercom
broker). The user's real `~/.pi/agent` settings, trust file and broker were not touched. Message bodies were short
test strings; no private content is quoted.

## 1. `team init`, `team check`, trust

- `team init`: real `pi install -l --approve <pkg>@<version>` for all six baseline packages, written to the repo's
  `.pi/settings.json` pinned (`npm:pi-intercom@0.19.0`, `npm:@monotykamary/pi-retry@0.11.4`, ...), plus the compaction
  extension. (When this run was made, `team init` also wrote a `compaction.modelOverrides` reserve; EF #206 removed that.)
- `team check` before trust: `[FAIL] pi project trust: the project's packages are listed only with --approve: this
  project is not trusted`, `[FAIL] pi extensions loaded`, and `[FAIL] intercom broker` (no broker yet). The packages
  show as installed and pinned, so the failure is trust, not a missing package.
- Trust through Pi's own prompt in a herdr pane ("Trust project folder? -> Trust"); it wrote the repo into the scratch
  `trust.json`. `team check` afterwards: `0 failure(s)` (broker alive, trust ok, `pi-intercom loaded in a fresh
  session`, model listed, compaction extension matches skill version 1).
- Warnings seen on this host, and correct: `notify-send not found` (alerts still go to `.team/alerts.jsonl`).

## 2. `team up --all`

Pi roles started with the baseline loaded: `intercom list` showed `tstpi/alpha` and `tstpi/beta` on `gpt-6-luna`, with
the project-local `pi-intercom` (`.pi/npm/node_modules/pi-intercom/cli.mjs`). The Claude role stopped at Claude's own
first-run "Do you trust this folder?" prompt, and herdr reported `blocked during startup`; I answered it in the pane
and re-ran `team up` (idempotent: "already open"). This produced a clearer message (see Fixes found).

## 3. `team send`, with the id in the real session files

| Case | Result |
|---|---|
| human -> idle Pi `tstpi/alpha` | exit 0, `delivered via intercom: id in session file`; entry is `custom_message` / `intercom_message` and the role replied |
| human -> idle Claude `tstclaude/gamma` | exit 0, `delivered via herdr-prompt: id in session file`; `[team msg c01f4c573512] from human: ...` as a `user` entry |
| human -> busy Pi (`sleep 50` running) | exit 3, `accepted, pending: target is working and has not reached it`; no second copy sent. The id appeared once in the session file when the turn ended, and the role replied |
| human -> busy Claude (700-line answer running) | exit 0, `delivered ... (queued behind the running turn)`; the id is in a real `queue-operation` / `enqueue` entry |
| Pi `alpha` -> Claude `gamma`, run by the Pi agent itself with its own bash tool | exit 0; sender auto-detected from the pane as `tstpi/alpha`; `[team msg 8601596b870b] from tstpi/alpha: ... (reply: team send tstpi/alpha "...")` in gamma's transcript |
| Claude `gamma` -> Pi `alpha`, run by the Claude agent itself (after approving its permission prompt) | arrived as `intercom_message`: `[team msg 83a6e0f81bb5] from tstclaude/gamma: ack-from-pi` |
| human -> Claude pane waiting on a permission prompt | herdr reports `blocked`; exit 4, nothing sent, alert written |
| human -> Claude pane with an open `AskUserQuestion` | herdr reported `done` (not blocked); the screen check saw the open question: exit 4, nothing sent, alert written |

herdr's `completion_seq` is per agent: any agent, Pi or Claude, lacks it until its first completion (on this host most
panes had it by the time they were inspected). The code treats it as optional, and the fakes now drop it per agent.

Why the two busy cases differ. Proof is the message id in the target's session file. A busy Claude pane writes the
prompt into its transcript at once as a `queue-operation` / `enqueue` entry, so the id is there immediately and the
send counts as delivered-and-queued (exit 0, "queued behind the running turn"); that is proof the message is in the
agent's queue, not that the agent has read it. A busy Pi pane receives an intercom message only when its current turn
ends, so the id is not in the file yet: the send exits 3 ("accepted, pending"), is never resent, and the id showed up
once, when the turn ended.

## 4. `team when`, `team every`, real cron

The user's real crontab was empty (`no crontab for user`) before and after.

- `team when pid:<n>`: the job exited; wake went `fired`, delivered to `tstpi/beta`.
- `team when file:<path>`: file created; wake `fired`, delivered to `tstclaude/gamma`.
- `team every 1m ... --while "test ! -e stop.flag"`: one real crontab line,
  `* * * * * /bin/sh .../.team/wakes/<id>.sh # team-wake id=<id> repo=<path>` (176 characters). Real cron ticked at
  12:02, 12:03 and 12:04 UTC; the ticks ran under cron's empty environment and delivered via intercom. The message in
  the Pi session file: `[clock 2026-12-10 12:03 UTC; idle 55s; since last tick 60s] ...`. After `touch stop.flag`
  the next tick logged `--while ended; wake removed`, and the crontab entry and launcher script were gone.
- Crontab entry removed behind our back: `team wakes` shows `!! crontab entry for every-wake ... is missing`;
  `team check` shows `[FAIL] wake <id>`.
- Waiter killed with `kill -9`: `team wakes` shows `!! waiter process ... is not running`; `team check` fails.

## 5. `team restart`

`team restart tstpi/alpha` and `team restart tstclaude/gamma`: same session file (Pi) and same session id (Claude)
after the restart, started with `--session` / `--resume`. Asked after the restart what it had last been told to reply,
gamma answered from the earlier conversation ("ack-file").

## 6. Route failure, and a broker that cannot respawn (isolated scratch broker only)

Plain broker death is not an outage: with a socket-less moment after `kill -9` of the scratch broker, `team check`
failed ("no broker socket"), but a `team send` right afterwards still went by intercom, because the live scratch Pi
sessions had already respawned the broker (only the Pi extension respawns it, on reconnect; the intercom CLI does not).
So that heal depended on the sessions reconnecting.

The 7 Dec shape needs a broker that cannot come back. `chmod 500` on the intercom directory is not enough (Pi's own
code re-chmods it), so in the scratch agent dir I killed the broker, moved the `intercom` directory aside and put a
regular read-only file at that path. Then, with both live scratch Pi roles idle:

- `team check`: `[FAIL] intercom broker: no broker socket at .../pi-agent/intercom/broker.sock`.
- `team when file:<path> tstpi/beta "..."`, then the file was created. Wake log:
  `when a4370425: delivered via herdr-prompt (id in session file)`; the id appears exactly once in the target's
  session file, and the role replied.
- The alert, in `.team/alerts.jsonl`: `rerouted | intercom could not deliver to tstpi/beta ({"ok":false,"error":
  "cannot reach the local intercom broker: connect ENOTDIR ...); sent by herdr prompt instead. Check the intercom
  broker (`team check`).`
- Restore: removed the file, moved the directory back. Within seconds the sessions reconnected and a broker was running
  again: `team check` ok, and the next `team send` went by intercom (`delivered via intercom`).

Other routes, also live: intercom route unusable (`TEAM_INTERCOM_CLI=/nonexistent`) gave `delivered via herdr-prompt`
with one copy of the id; a target role that is gone (tab closed) gave exit 5 plus `ALERT undelivered`, and `team up`
restored it resumed.

NOT done: killing the user's real shared broker, and w6.

## Fixes found by running it live (all in this branch, with tests)

1. Real cron rejected the first `every` line: `command too long` (Vixie cron's limit is about 1000 characters; the
   inlined environment exceeded it). The crontab line now names a small per-wake launcher script that carries the
   environment; `team wakes`/`check` flag a missing or edited launcher.
2. The intercom CLI path assumed a user-level install; with the project-local baseline it lives in
   `.pi/npm/node_modules/pi-intercom/cli.mjs`. It is now looked up there first.
3. A Pi team with its own config dir (`agent_dir`) must not reach another broker when a pane runs `team send`: every
   intercom call, check and tick now uses the team's own dir.
4. `team up` now says what to do when a role stops at a first-run prompt (Claude folder trust, Pi project trust).
5. A delivery that had to fall back to the herdr prompt now raises a `rerouted` alert, so a degraded broker is reported, not only repaired quietly.

## Compaction extension v2 (EF #203)

Scratch repo, isolated Pi agent dir, `github-copilot/gpt-6-luna` (1M window), real calls. At the time `team init --no-install` wrote
`reserveTokens: 600000` (no longer: EF #206 removed that, and the threshold is Pi's or the repository's own setting); I set
`970000` by hand (threshold about 30k). Driving `pi --mode rpc` with prompts that
read slices of a 190 KB file, Pi fired two `threshold` compactions, both through the custom prompt (`details.policy`
`team-v1`, `fromHook` true). Log lines in `.team/compaction.jsonl`:

```
{"event":"compact","role":"pi/proof","model":"github-copilot/gpt-6-luna","tokensBefore":36376,"tokensAfterEstimate":13463,"reason":"threshold","summary":"custom","fallback":null,"policy":"team-v1"}
{"event":"compact","role":"pi/proof","model":"github-copilot/gpt-6-luna","tokensBefore":35086,"tokensAfterEstimate":13511,"reason":"threshold","summary":"custom","fallback":null,"policy":"team-v1"}
```

The summary used the new layout (Live State, Standing Policy and Active Authority, Key Decisions, Finished) and carried the
repository's standing rules; no file inventories. Fallbacks are proven offline only (stubbed model). A 503 from the
provider mid-run was retried by Pi's own retry and did not affect compaction. Note: the second compaction came right after
the first because a 30k threshold with 20k kept-recent leaves little headroom.

## Cleanup

Closed the scratch herdr workspaces (`tst-trust`, `tstpi/live`, `tstclaude/live`); w1, w6 and w8 were not touched.
No wakes armed, no waiters running, real crontab empty again, scratch broker exited.
Left behind outside the scratch directory: Claude Code's own trust entry and session transcripts for the scratch
folder under `~/.claude` (written by Claude Code itself when I answered its folder prompt).

## Not proven

macOS; a long-running (hours) cron wake; a real outage of the shared broker; Pi `team send` while the Pi pane has an
open question (Pi has none to detect; the check is Claude-only).

## 0.3.0 macOS scheduler proof (25 Dec 2026)

- `team check --probe-scheduler` executed the disposable script via the logged-in user's real launchd and removed it. No cron write or elevated permission.
- In a scratch repo, real `team every 1m` delivered one message to the test harness's simulated Claude role on the first scheduled tick. The second tick saw `--while` exit 1 and removed the LaunchAgent and launcher. `team wakes` reported `ended`; no duplicate message. This tests the scheduler and normal tick path, not a real Claude session.
- Manually unloading a different 5m job left its plist in place. `team wakes` diagnosed `LaunchAgent not loaded`; `team cancel` removed the stale file. No logout or sleep test.

## 0.2.0 runtime proof (11 Dec 2026, scratch repo, commit f752f0f)

- `team init --team proofpi:pi:proof/pi --role lead --team proofcl:claude:proof/cl --role worker`: the roster has no `model` or `effort`, `.pi/settings.json` has the baseline packages and no `compaction` key, and `.gitignore` has `.team/` and `.pi/npm/`. `team check proofpi` passed once the scratch path was trusted.
- Pi threshold compaction with the team prompt. A hand-set override for `openrouter/openai/gpt-6-luna` (window 1,050,000): `reserveTokens` 1,035,000 and `keepRecentTokens` 3,000. Without the second key, Pi's default of keeping the last 20,000 tokens left nothing to summarize, so no compaction was attempted and none was logged. Logged: `reason: threshold`, `summary: custom`, `tokensBefore` 18,503 → about 4,900.
- Re-running `team init` left that hand-written (4-space indented) `.pi/settings.json` byte-identical (`sha256sum -c`).
- In-session choice survives restart. In the Pi pane: `/model github-copilot/mai-code-2-flash`, `/thinking low`, then `team restart proofpi/lead`. It resumed on `mai-code-2-flash • low`. A role whose session had no messages yet has no session file, so there is nothing to resume.
- The Claude role launched as `claude --name proofcl/worker --dangerously-skip-permissions --session-id …`, with no `--model` or `--effort`. No in-session switch was tried for Claude, because `/effort` saves a user-wide default.
- Cost: under one US cent (Luna via OpenRouter).
