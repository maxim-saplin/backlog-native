# Skill trim: where each removed rule went

Every rule removed from `grill-me`, `to-issues`, `tdd` and `orchestrate-issues` (word counts: orchestrate-issues 2,595 → 1,298, grill-me 1,112 → 968, tdd 1,390 → 1,291, to-issues 2,017 → 1,905). Dispositions:

- **Moved**: the rule now lives in the named place.
- **Merged**: kept in the same skill in shorter wording.
- **Dropped**: current models do it unprompted, or it was a one-incident rule.

No hard safety boundary is dropped. Rules that bound permission, spending, runtime access, review gates, shared writers and live resources are kept (see the last section).

## orchestrate-issues

| Removed rule | Disposition |
|---|---|
| Single-agent needs no roster, subagent, messaging or self-dispatch; do not provision agents because roles are described | Dropped: the `team` skill's "When to use a team" says to use a team only when work needs one, and repository policy wins |
| Goal-brief paragraph: when to create it, 100–150 words, goal and done condition kept beside an issue table, active vs staged work, backlog is not a sprint report, a blocker changes the step not the goal | Moved: `references/operator-briefing.md` (already holds each rule) |
| Brief kept until a human acknowledges the whole assignment; one publisher; no brief for discussion | Moved: `references/operator-briefing.md`, "When it exists" and "Update without creating noise" |
| Keep scope, root and proof in the issue or handoff, not in `STATUS.md` | Merged: handoff template carries root, scope and proof; `operator-briefing.md` keeps details in the owning issue |
| Repeated drift needs a fresh context, reassignment or simplification, not rebriefing | Dropped: single-incident rule |
| Run permission bound to the checkpoint and artifact; reject a queued command for an older candidate | Merged: "Authority" |
| A patch that applies is not a patch in the right place; compare owned functions with the reviewed candidate; run the full module | Dropped: single-incident rule |
| Create output directories first; stop a batch when `cd` fails | Dropped: current models do it |
| Export a validation copy from an immutable commit ID, not `HEAD` | Dropped: single-incident rule. Eval Foundry may keep it in its own docs |
| Supervise a runtime check at its failure boundary; stop dependent retries until triage; a missing process does not prove restored state | Dropped: single-incident rule |
| Reconcile `STATUS.md` with the issue and observations; its absence is normal; reconstruct only if needed | Moved: `operator-briefing.md`, "On resume" |
| Discover an existing intent document before the greenfield name; do not turn `AGENTS.md` into a spec | Moved: `grill-me` "File structure" |
| Bootstrap rows for glossary, spec, drift log and briefing | Merged: one row; the briefing row moved to `operator-briefing.md` |
| Recheck before later executable work after the scaffold slice; do not invent an ID | Dropped: current models do it |
| After rejection do not repeat a broad run for a rejected formatter | Merged: delivery-loop step 7 ("recheck the failed boundary and relevant regressions, not a broad sweep") |
| Preserve results; distinguish reporting errors from execution | Dropped: current models do it |
| Discovery-first steps 1–5 (read-only checkpoint, review gates, record in the owning issue, split scope, issue stays open) | Merged: "Discovery-first work"; review gates and "reviewer cannot authorize coverage loss" kept |
| Separate independent scope into issues, not a ticket per edit | Dropped: `to-issues` slicing rules cover it |
| Form your own judgment before selecting QA | Dropped: current models do it |
| Identify request origins; do not treat every write as user intent | Dropped: single-incident rule |
| Reject copies of policy; parity tests do not justify duplicates; generated bindings are not copies | Merged: "Reject independent copies of policy" |
| Project remaining scope and startup cost before scaling an expensive mechanism; reasoned checkpoint budget; proportional disconfirming checks; reuse unchanged evidence | Dropped: single-incident rule |
| Reviewer does not set priorities; a failed review does not authorize all repairs; recheck approved fixes only | Merged: triage paragraph and delivery-loop step 7 |
| Move accepted rows to the archive, never batch them in the live queue | Merged: step 6 moves the row; the never-batch rule lives in `to-issues` "Queue hygiene" |
| `STATUS.md` kept until the whole assignment is acknowledged; a cancelled or deferred brief shows actual state | Moved: `operator-briefing.md` |
| Follow the repository's branch policy | Dropped: repository policy wins by default |
| Verify integrated operations, recovery and local entry points after scope completes | Merged: remote commit is not local handoff |
| Commit rules: honor one-writer and live-resource boundaries; never commit broken syntax or an incomplete cross-file contract; shrink the batch | Merged: "Authority" ("Protect shared writers and live runtime resources") and "Verified commits and acceptance" (broken syntax, incomplete contract, shrink the batch) |
| Sequence dependent work and protect shared writers or runtime resources | Merged: "Authority" |
| A new phase supersedes old task-specific permission; do not invent approval; no backlog row, idle peer, tool or delayed message grants permission | Merged: "Authority" (the "idle peer" example is dropped) |
| Unresolved safety faults, required behavior or proof block acceptance | Merged: reviewer triage paragraph |
| Acceptance: `tdd` audit details | Moved: `tdd` "Per-slice check" |
| Read test bodies and fixtures; test count or green status is not value | Dropped: current models do it |
| If no runnable surface exists, say so once | Dropped: current models do it |
| A fresh context is not independent judgment | Dropped: current models do it |
| Do not ask the user from delegated work | Merged: handoff template |
| Non-goals: no new CLI, tracker, scheduler or approval agent | Dropped: the skill never suggests them |
| `STATUS.md` is not a dashboard or ledger; no active goal means no file; create a brief only if the assignment warrants it (delivery step 1) | Moved: `operator-briefing.md`; the Artifacts row still points to it |
| Do not author a new glossary or spec as incidental delivery work; do not preempt unrelated work or turn discussion into implementation | Merged: bootstrap row ("proceed from the approved issue"), `to-issues` ("do not author them here") and "Authority" |

## grill-me, to-issues, tdd

| Removed rule | Disposition |
|---|---|
| `STATUS.md` paragraph (goal, done condition, 3–5 outcomes, 100–150 words, one publisher, retire on delivery) in all three | Moved: `orchestrate-issues/references/operator-briefing.md`; each skill now points to `team` once |
| Conversation isolation is not workspace or tool isolation (grill-me, tdd) | Dropped: current models do it |
| A direct request to a team member must respect their obligations and shared writers (grill-me, tdd) | Merged: tdd "Scope and interaction"; grill-me points to `team` |
| Trivial questions need no ticket, status row or approval round (grill-me) | Dropped: current models do it |
| These skills work with one agent and no team (to-issues, grill-me) | Dropped: stated by each skill's scope |
| Batch outcomes, not cycles or test counts; no-op checks may end silently (tdd) | Dropped: brief rules in `operator-briefing.md` |

## Boundaries kept

Grilling writes only agreed glossary and spec decisions. Filing issues authorizes only those artifacts. `tdd` keeps its scope gate, no live commissioning and runtime permission from the owning procedure. `orchestrate-issues` keeps: no commit, push, merge, runtime or spending permission from the skill; a bounded request stops at its action; run permission bound to the checkpoint; a new phase supersedes old permission; user review gates; one repository writer and protected live resources; unresolved safety faults block acceptance; missing review is not a PASS.
