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

Pi loads `.pi/settings.json` and `.pi/extensions/` only after the project is trusted. In RPC or print mode with no saved decision they are silently skipped. `team check` decides trust from what Pi really loads: it runs the extension probe below without `--approve`, and if pi-intercom is missing there but present with `--approve`, it fails with "project is not trusted". Trust it once by running `pi` in the repo and answering the prompt, or with `/trust`.

## Extensions loaded

`team check` starts `pi --mode rpc --no-session --offline` in the repo and sends `{"type":"get_commands"}`. It needs no model call. The intercom extension is loaded when a command named `intercom` has `source: "extension"` and a `sourceInfo.source` or path naming `pi-intercom`. A package configured in `pi list` but absent from loaded commands usually has its extension filtered out; check `pi config`.

## Intercom

Inside a Pi team, roles message each other with the intercom tool; `team send` is for other teams and wakes. Its herdr fallback never types over a draft in the editor. Names are host-wide, which is why roles are qualified and why `team check` fails if another repository's live session already holds one of your names. Sessions are named with `pi --name <team>/<role>`. `team send` calls the intercom CLI (`node …/pi-intercom/cli.mjs send --to <name> --name team-cli --text …`; the CLI always registers as `team-cli` because reusing a live session's name makes the target ambiguous, and the sender is already in the text), then proves delivery from the session file: only bytes written after the send are scanned. If the broker does not accept, it retries a bounded number of times and falls back to `herdr agent prompt`. If intercom accepted but the id has not appeared, it falls back only when the target is idle; a busy target exits 3 ("accepted, pending") and is never sent a second copy. `team check` tests that the broker socket accepts a connection, not just that the file exists. A delivery that had to use the herdr fallback raises one `rerouted` alert: once per wake while the outage lasts (cleared when the primary route delivers again), once per message for a plain `team send`. Do not restart the broker from a team command.

## Compaction

`pi/team-compaction.ts` is copied into `.pi/extensions/` by `team init`; `.team/compaction.json` records the version and hash. `team check` reports a match, an out-of-date copy, or a locally edited one; `team init --update-extension` replaces it (a new skill version means running that once). `team init` also writes `compaction.modelOverrides["<provider/model>"].reserveTokens` for each roster model, as the model's context window minus 400,000, so Pi's own threshold fires near 400k tokens. Plain `team init` on an existing roster re-writes the overrides without touching the roster, so fill in models, then rerun it; other keys in `.pi/settings.json` and overrides for models not in the roster are left alone. The extension never calls `ctx.compact()` (it would abort a running turn).

The summary prompt keeps standing policy, active authority, live jobs, armed wakes, delegations and the next step, and drops file inventories, tool output and finished-work narration. If the summary call errors, is truncated, calls a tool or comes back empty, the extension steps aside and Pi compacts with its own prompt.

Every compaction appends one JSON line to `.team/compaction.jsonl` (shared by all roles in the repo; only written when `.team/` exists): `role` (the session name), `session`, `model`, `tokensBefore`, `tokensAfterEstimate` (chars/4 over the new context's messages only, so it excludes the system prompt and tool definitions; null when unknown), `reason` (`manual`, `threshold` or `overflow`), `summary` (`custom` or `fallback`) and `fallback` (why). A failed compaction logs an `event: "compact_failed"` line. `TEAM_COMPACTION_LOG=<path>` moves the file and `TEAM_COMPACTION_LOG=off` turns it off. pi-context-compaction in `model-soft` mode (warning only, about 400k) coexists with it; an extension that also supplies summaries (pi-context-compaction in `auto-hard` or `model-hard` mode) would compete for them; Pi keeps the last one, and the log then says `fallback: other-extension`.

## Models

`team check` runs `pi --list-models` and fails when a roster model (`provider/id`) is not listed. Effort is passed as `--thinking <effort>`, so model ids containing a colon (`vendor/model:free`) stay intact.
