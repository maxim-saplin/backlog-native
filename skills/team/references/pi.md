# Pi teams

## Baseline

`team init` writes these to the project's `.pi/settings.json` with `pi install -l`, pinned to the versions the skill was verified against (`scripts/teamlib/baseline.py`). It never touches `~/.pi`.

| Tier | Package | Why |
|---|---|---|
| Must have | `npm:pi-intercom` | Team messaging between sessions, host-wide names |
| Must have | `npm:@monotykamary/pi-retry` | Pi's own retry is weak |
| Recommended | `npm:pi-web-access`, `npm:pi-btw`, `npm:pi-model-sort`, `npm:pine-of-glass` | Convenience |

`team check` fails when a must-have is missing and warns on a missing recommended package or an unpinned one. `pi-goal` and pi-context-compaction are not part of the baseline: the team builds goal-like behaviour from `team every`/`when`.

## Project trust

Pi loads `.pi/settings.json` and `.pi/extensions/` only after the project is trusted. In RPC or print mode with no saved decision they are silently skipped. `team check` reads `~/.pi/agent/trust.json` (and `defaultProjectTrust`) and fails when the project is not trusted. Trust it once by running `pi` in the repo and answering the prompt, or with `/trust`. The check's own probe passes `--approve`, so it reports what a trusted session would load.

## Extensions loaded

`team check` starts `pi --mode rpc --no-session --offline --approve` in the repo and sends `{"type":"get_commands"}`. It needs no model call. The intercom extension is loaded when a command named `intercom` has `source: "extension"` and a `sourceInfo.source` or path naming `pi-intercom`. A package configured in `pi list` but absent from loaded commands usually has its extension filtered out; check `pi config`.

## Intercom

Names are host-wide, which is why roles are qualified and why `team check` fails if another repository's live session already holds one of your names. Sessions are named with `pi --name <team>/<role>`. `team send` calls the intercom CLI (`node …/pi-intercom/cli.mjs send --to <name> --name <sender> --text …`), then proves delivery from the session file. If the broker does not accept, it retries a bounded number of times and falls back to `herdr agent prompt` only when the message id is absent from the session file. `team check` tests that the broker socket accepts a connection, not just that the file exists. Do not restart the broker from a team command.

## Compaction

`pi/team-compaction.ts` is copied into `.pi/extensions/` by `team init`; `.team/compaction.json` records the version and hash. `team check` reports a match, an out-of-date copy, or a locally edited one; `team init --update-extension` replaces it. `team init` also writes `compaction.modelOverrides["<provider/model>"].reserveTokens` for each roster model, as the model's context window minus 400,000, so Pi's own threshold fires near 400k tokens. The extension never calls `ctx.compact()`.

## Models

`team check` runs `pi --list-models` and fails when a roster model (`provider/id`) is not listed. Effort is appended as `--model <id>:<effort>`.
