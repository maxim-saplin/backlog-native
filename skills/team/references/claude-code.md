# Claude Code teams

Claude roles start as `claude --name <team>/<role> --dangerously-skip-permissions [--model …] [--effort …] [--append-system-prompt-file <prompt>] --session-id <uuid>`, and later as `--resume <uuid>` when the transcript exists under `~/.claude/projects/*/<uuid>.jsonl`. The role runs in a herdr pane with the herdr Claude integration installed (`herdr integration install claude`; `team check` reports it). `--dangerously-skip-permissions` is the unattended-team setting that predates this skill; remove it from `scripts/teamlib/harness.py` if your repository does not want it.

## Messaging

Claude has no intercom. `team send` to a Claude role is `herdr agent prompt` once. If the role is mid-turn the prompt queues behind it. Delivery proof is the message id in the transcript. A send accepted by herdr without proof exits 3 and is not resent.

## Built-in waits and scheduling versus the primitives

Claude Code has its own in-session tools: background shell jobs and the Monitor tool, which wake the agent when a command prints or exits, and in-session scheduling (`ScheduleWakeup`, cron tools, `/loop`). They are cheap and good for a single session, but they live inside one session: they stop when the session is restarted or compacted away and cannot message other roles.

Use `team when`/`every` when the wake must survive a restart, target a different role or team, be visible in `team wakes`, or be created by a Pi role. Use the built-ins for short waits inside one Claude turn sequence. A Claude role may use both; the team primitives are the ones `team check` can verify.

## Not covered here

This skill is a plain skill plus a script. It does not ship a Claude Code plugin; nothing needs one yet.
