# herdr

The skill drives the herdr TUI through one adapter, `scripts/teamlib/herdr.py`. Every herdr call goes through it; there is no tmux adapter. Pin herdr to the stable channel (`herdr channel set stable`); `team check` warns otherwise and reports the version and each harness integration (`herdr integration status`).

## Layout

One herdr workspace per team (label from `workspace` in the roster, default `<team>/<repo>`), one tab per role labelled with its qualified name (`pi/r&d`). A team's optional `env` table sets variables (for example `PATH`) on its workspace and role tabs; `${REPO}` and existing variables expand. Each role is started with `herdr agent start <handle> --kind pi|claude --pane <id> -- <harness args>`. The herdr handle is a slug of the qualified name (`pi/r&d` becomes `pi-r-d`) because `/` and `&` are awkward on a command line; the harness itself is named with the qualified name. `team up` never touches workspaces or tabs it did not label, and never closes anything. `team restart` closes only the one role's tab, and only when herdr reports it `idle` or `done` (`--force` overrides).

## State

`team` keeps repo-local state in `.team/` (gitignored): `sessions.json` (resume identity per role), `ledger.json` (message ids and outcomes), `wakes/` (one record, and a log, per wake), `alerts.jsonl`, `locks/`. Session identity is captured from `herdr agent list` at `up` and `restart`, so a restarted role resumes its own conversation.

## Delivery proof

herdr reports each agent's `agent_status` (`idle`, `working`, `blocked`, `done`, `unknown`), a `completion_seq` and a `state_change_seq`, and its `agent_session` (a transcript path for Pi; a session id for Claude, whose transcript is `~/.claude/projects/*/<id>.jsonl`).

- **Primary proof:** the message id (`[team msg <id>]`) appears in the target's session file.
- **Corroboration:** `completion_seq` or `state_change_seq` advanced after the send.
- `working` is never proof: a busy agent already reads `working`.
- `blocked` targets get nothing sent; the human is alerted.
- `herdr agent prompt` submits text as a user turn. If the agent is blocked it is rejected before any input is sent.

## Human alerts

`notify-send` (Linux) or `osascript` (macOS), plus an append to `.team/alerts.jsonl`. This route depends on neither herdr nor the intercom broker. `team check` and `team wakes` list alerts until `team ack`.

## Recurring wake schedulers

`team every` uses a user LaunchAgent on macOS (`~/Library/LaunchAgents/org.backlog-native.team.*.plist`, logged-in GUI session) and a tagged crontab entry on Linux. Existing cron wakes stay on cron until cancelled and armed again. LaunchAgent intervals run from registration, not wall-clock minute boundaries. Sleep can skip ticks. Neither scheduler starts a missing agent or wakes the computer. `team when` uses a detached waiter on both systems.

Run `team check --probe-scheduler` for execution proof. It schedules a disposable marker in this repository, waits up to 20 seconds on macOS or 75 seconds on Linux, and removes the job. It sends no message. Ordinary `check` inspects availability and registrations, not execution. `team wakes` shows the scheduler and last result. Each job uses a launcher with the absolute interpreter, `HOME`, `PATH`, resolved tools and `HERDR_SOCKET_PATH` when set. Re-arm after moving binaries.
