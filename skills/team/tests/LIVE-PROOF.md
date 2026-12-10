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
  extension and `compaction.modelOverrides["github-copilot/gpt-6-luna"].reserveTokens = 600000` (1M window - 400k).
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

Real herdr status values for Pi agents had no `completion_seq` before their first completion, and Claude agents never
have one; both are handled.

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

## 6. Broker outage (isolated scratch broker only)

- With no broker socket, `team check` fails: `[FAIL] intercom broker: no broker socket at .../pi-agent/intercom/...`.
  `kill -9` of the scratch broker followed by `team send`: delivered via intercom anyway, because the intercom CLI
  respawns the broker on demand and `team check` reported it alive again with a new pid. So a plain broker death
  heals; the herdr fallback is for when intercom cannot deliver at all.
- Intercom route made unusable (`TEAM_INTERCOM_CLI=/nonexistent`): `delivered ... via herdr-prompt: id in session file`,
  exit 0, exactly one copy of the id in the target's session file.
- Target role gone (tab closed): exit 5 and `ALERT undelivered: tstpi/beta is not running ... Run team up tstpi`
  in `team wakes` and in `.team/alerts.jsonl`; `team up tstpi` restored it with its session (`resumed`).
- NOT done: killing the user's real broker, and w6. Those were not covered by what the user confirmed to me.

## Fixes found by running it live (all in this branch, with tests)

1. Real cron rejected the first `every` line: `command too long` (Vixie cron's limit is about 1000 characters; the
   inlined environment exceeded it). The crontab line now names a small per-wake launcher script that carries the
   environment; `team wakes`/`check` flag a missing or edited launcher.
2. The intercom CLI path assumed a user-level install; with the project-local baseline it lives in
   `.pi/npm/node_modules/pi-intercom/cli.mjs`. It is now looked up there first.
3. A Pi team with its own config dir (`agent_dir`) must not reach another broker when a pane runs `team send`: every
   intercom call, check and tick now uses the team's own dir.
4. `team up` now says what to do when a role stops at a first-run prompt (Claude folder trust, Pi project trust).

## Cleanup

Closed the scratch herdr workspaces (`tst-trust`, `tstpi/live`, `tstclaude/live`); w1, w6 and w8 were not touched.
No wakes armed, no waiters running, real crontab empty again, scratch broker exited.
Left behind outside the scratch directory: Claude Code's own trust entry and session transcripts for the scratch
folder under `~/.claude` (written by Claude Code itself when I answered its folder prompt).

## Not proven

macOS; a long-running (hours) cron wake; a real outage of the shared broker; Pi `team send` while the Pi pane has an
open question (Pi has none to detect; the check is Claude-only).
