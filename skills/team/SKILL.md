---
name: team
description: Run persistent agent teams (Pi and Claude Code, mixed) side by side in herdr, declared in the repo, with onboarding, preflight checks, cross-team messaging and wake primitives that cannot silently stop. Use when work outlasts one session, needs a lead with workers, a cheap watcher over long jobs, or independent review. Optional; direct single-agent work stays the default.
compatibility: Python 3.11+ (standard library only), herdr TUI, cron (macOS or Linux), bash or zsh. Pi teams need Pi with pi-intercom; Claude teams need Claude Code.
---

# Team

Run `.agents/skills/team/scripts/team <command>`. Detail per harness is in `references/`.

## When to use a team

Use one when work spans hours or sessions, a long job needs supervision, or a reviewer should not share the author's context. Otherwise don't. User or repository policy beats this skill.

## Onboard

`team init` is run by the user, or by you after interviewing them. Ask for: the teams (harness `pi` or `claude`, one herdr workspace each); each role's name, model, effort and an optional prompt file; whether a cheap watcher is wanted. It writes `.agents/team.toml`, and for Pi teams adds the pinned baseline to the project's `.pi/settings.json` and the compaction extension to `.pi/extensions/`, then ignores `.team/` and runs `team check`. It never edits global Pi or Claude settings; it prints the host-level commands for the user.

`team check [<team>]` exits non-zero on any failure and prints the fix for each; it installs nothing. `team up` checks only the teams it starts. Run it before `team up <team>|--all`, and after anything odd. `team status` shows every role; `team restart <team>/<role>` closes and reopens one role on its saved session.

## Roles

- **Lead** owns the goal, the plan and delivery. Judges delivered work against the brief; no engine does this for the team.
- **Worker** takes a bounded brief and reports evidence.
- **Watcher** is a cheap model that supervises long jobs (below).
- **Independent reviewer** gets the code and the brief, not the author's conclusion. Use for high-risk or hard-to-reverse work.

## Primitives

All names are qualified: `<team>/<role>` (`pi/r&d`, `claude/r&d`). An unqualified name is accepted only if exactly one role has it.

| Command | Use |
|---|---|
| `team send <team>/<role> <text>` | Wake any role, in any team or harness. Prefixes your name and a message id. Exit 0 delivered and proven; 3 accepted but unproven (not resent); 4 target blocked (human alerted); 5 target not running; 1 failed (human alerted). |
| `team every <interval> <agent> <text> [--while <cmd>]` | Recurring cron wake while the agent is idle. `--while` exits 0 to continue, 1 to end the wake; any other result is an error and the wake stays. Intervals: minutes dividing 60, or hours dividing 24. |
| `team when pid:<n>\|file:<path>\|cmd:<shell> <agent> <text>` | One-shot wake when a process exits, a file appears or a command succeeds. |
| `team wakes` | Armed wakes, last results, missing or edited crontab entries, dead waiters, unacknowledged alerts. |
| `team cancel <id>`, `team ack` | Remove a wake; acknowledge alerts. |

Nothing re-arms itself. A tick that fails is retried by the next tick, boundedly, and a failure ends in an alert (OS notification plus `.team/alerts.jsonl`), never silence. Build loop- or goal-like behaviour from these with your own judgement: arm an `every` while work runs, end it when done.

## Watcher pattern

Give long jobs to a watcher on a cheap model. It starts the job, records its pid, arms `team when pid:<n> <owner> …` and an `every` check-in with `--while` on the job, and sends the owner a message on material events only: completion, failure, budget or host trouble, a decision needed. It reports facts and does not decide spending, retries or scope. When the job ends it disarms its wakes (`team wakes`, `team cancel`).

## Messages

- Say what you need and what done looks like; reference files rather than pasting them.
- Cross-team messages come from Claude, Pi or the human, with the sender's qualified name or `human`. Reply with `team send`, not in your own pane.
- Never send a message twice to be safe; trust the exit code. A repeated message id is the same message: act once.
- A blocked role needs a human; alerts wait for `team ack`.
- After a restart or compaction, re-read the roster and `team wakes`; re-arm only what is missing and still needed.
- Report harness problems (a role that never wakes, a wake that silently stopped, a broker or herdr fault) to the lead or human with the `team check` output. Do not work around them silently.

## References

- `references/claude-code.md`: Claude Code's built-in waits and scheduling and how they relate.
- `references/pi.md`: the Pi baseline, trust, compaction and intercom.
- `references/herdr.md`: the herdr adapter, workspaces, delivery proof.
