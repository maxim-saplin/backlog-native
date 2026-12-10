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

`team init` is run by the user, or by you after interviewing them. Ask for: the teams (harness `pi` or `claude`, one herdr workspace each); each role's name, model, effort and an optional prompt file; whether a cheap watcher is wanted. It writes `.agents/team.toml`, and for Pi teams adds the pinned baseline to the project's `.pi/settings.json` and the compaction extension to `.pi/extensions/`, then ignores `.team/` and runs `team check`. It never edits global settings; it prints host-level commands for the user.

`team check [<team>]` exits non-zero on any failure and prints each fix; it installs nothing. `team up <team>|--all` runs it for the teams it starts; rerun after anything odd. `team status` shows every role; `team restart <team>/<role>` closes and reopens one role on its saved session.

## Roles

- **Lead** owns the goal, the plan and delivery. Judges delivered work against the brief; no engine does this for the team.
- **Worker** takes a bounded brief and reports evidence.
- **Watcher** is a cheap model that supervises long jobs (below).
- **Independent reviewer** gets the code and the brief, not the author's conclusion. Use for high-risk or hard-to-reverse work.

## Primitives

All names are qualified: `<team>/<role>` (`pi/r&d`, `claude/r&d`). An unqualified name is accepted only if exactly one role has it. Quote names containing `&`.

| Command | Use |
|---|---|
| `team send <team>/<role> <text>` | Message a role on another team; refused inside your own team. Prefixes your name and a message id. Exit 0 delivered and proven; 3 accepted, unproven (not resent); 4 target blocked; 5 not running; 6 deferred, someone is typing there; 1 failed. Failures alert the human. |
| `team every <interval> <agent> <text> [--while <cmd>]` | Recurring cron wake while the agent is idle. `--while` exits 0 to continue, 1 to end the wake; any other result is an error and the wake stays. Intervals: minutes dividing 60, or hours dividing 24. |
| `team when pid:<n>\|file:<path>\|cmd:<shell> <agent> <text>` | One-shot wake when a process exits, a file appears or a command succeeds. |
| `team wakes` | Armed wakes, last results, missing or edited crontab entries, dead waiters, unacknowledged alerts. |
| `team cancel <id>`, `team ack` | Remove a wake; acknowledge alerts. |

Nothing re-arms itself. A tick that fails is retried by the next tick, boundedly, and a failure ends in an alert (OS notification plus `.team/alerts.jsonl`), never silence. Build loops from these: arm an `every` while work runs, end it when done.

## Watcher pattern

Give long jobs to a watcher on a cheap model. It starts the job, records its pid, arms `team when pid:<n> <owner> …` and an `every` check-in with `--while` on the job, and sends the owner a message on material events only: completion, failure, budget or host trouble, a decision needed. It reports facts and does not decide spending, retries or scope. When the job ends it disarms its wakes (`team wakes`, `team cancel`).

## Messages

- Say what you need and what done looks like; reference files, never paste them.
- Inside your team, use your harness's own messaging: `SendMessage` (Claude), the intercom tool (Pi). Between teams, `team send`, replies included. It reaches Claude roles by typing into their pane, so it never types over a draft.
- Never send a message twice to be safe; trust the exit code. A repeated message id is the same message: act once.
- A blocked role needs a human; alerts wait for `team ack`.
- After a restart or compaction, re-read the roster and `team wakes`; re-arm only what is missing and still needed.
- Report harness faults (a role that never wakes, a silent wake, a broker or herdr fault) to the lead or human with `team check` output; never work around them silently.

## References

- `references/claude-code.md`: Claude Code's built-in waits and scheduling and how they relate.
- `references/pi.md`: the Pi baseline, trust, compaction and intercom.
- `references/herdr.md`: the herdr adapter, workspaces, delivery proof.
