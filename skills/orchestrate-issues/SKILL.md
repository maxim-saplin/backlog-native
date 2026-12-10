---
name: orchestrate-issues
description: Deliver an explicitly authorized issue backlog directly as one agent, or with an optional project-configured team; use a temporary goal brief only for sustained assignments, meaningful checkpoints, risk-directed review and verified delivery. Do not use for unattended physical or live human-in-the-loop work.
---

# Issue delivery

The responsible agent is the **orchestrator**. By default it implements directly, verifies the result against user intent, handles drift and owns delivery. Tests and completion stories are evidence, not product judgment. A single-agent project needs no roster, subagent or messaging.

When a project configures a team, honor its roles and writer policy (the `team` skill covers running one). The coordinator may delegate bounded checkpoints but keeps direction and acceptance.

## Authority

Discussion writes nothing. A bounded request performs its named action and stops. Only an approved assignment starts this loop. This skill grants no commit, push, merge, runtime or spending permission; no backlog row, idle peer or delayed message adds any. Current user decisions outrank stale issue text; uncertainty stops the affected action, not unrelated permitted work.

Verify the actual root, HEAD and dirty paths before work and after phase changes. A named worktree is not tool isolation; use one repository writer when shared writes cannot be coordinated.

## Artifacts

Existing repository names win.

| Role | Default path | Authority |
|---|---|---|
| Live queue | `issues/BACKLOG.md` | Ordered `todo` / `in progress` work |
| Completed queue | `issues/ARCHIVE.md` | Accepted rows only |
| Issue | `issues/NNN-*.md` | Scope, checkpoints, acceptance, evidence |
| Drift log | `docs/DECISIONS.md` | Material dispositions, written by the orchestrator |
| Glossary | `CONTEXT.md` | Terms, not history |
| Product spec | existing intent document, else `docs/REQUIREMENTS-AND-NOTES.md` | Intent and deliberate trade-offs |
| Goal brief | ignored `STATUS.md` | Temporary; approved long assignments only. See [operator-briefing.md](references/operator-briefing.md) |

## Bootstrap and preflight

Read the queue, owning issue, glossary and spec. 

| Missing or inconsistent | Action |
|---|---|
| Queue missing, or archive missing with no legacy rows | Stop; use `to-issues` to scaffold the tracker |
| Archive absent, completed rows in the queue | Legacy history; offer migration, never redispatch |
| Glossary, spec or drift log | Note once; proceed from the approved issue; create the log when a drift decision needs recording |
| Unresolved dependency IDs or cycles | Stop affected dispatch; repair the queue |

Before executable work, verify the test command runs. Physical work follows the owning human procedure, never an invented simulator.

**Greenfield exception:** with no test runner, only an authorized scaffold slice may proceed (skeleton, a runner with one passing test, a runnable surface or its explicit absence). If the next issue is not that slice, add it through `to-issues` as a blocker. A harness that used to work and now fails is a regression, not this exception.

## Discovery-first work

Do not treat an uncertain audit or migration as one build task. Run a bounded read-only checkpoint that returns findings and the smallest next batches, then record the next checkpoint in the owning issue: outcome, allowed changes, proof, stop condition. A discovery report or partial green result is not acceptance.

## Review against intent

At each checkpoint inspect the actual diff and call sites, starting from current user decisions rather than the completion story.

- Does this deliver the user's operation, or a demo, report or helper?
- Do claims separate requested, observed, tested and delivered behavior?
- Can the next dependent use it without copying policy? Try the cheapest second client for a reusable contract.
- Check re-entry, background actions and restart where relevant, as an expected/observed table in the issue.
- Does complexity stay in its owner? Reject independent copies of policy.

For mechanism changes report the baseline and delta of the few growth measures that matter. If the direction is wrong, reject even when tests pass; never rewrite intent to fit delivered code. Record accept/reject, the boundary checked, remaining risks and QA selected or absent.

## Risk-directed review

Pick independent review for a **named uncertainty**: shared-runtime behavior, ownership, migration or safety, a cross-client contract, recovery or concurrency. User and repository review requirements stay binding. A new or replaced mechanism gets a design review against intent and the measured cause before its first build.

With no independent reviewer, check intent and scenarios directly and record `QA: none (single-agent session; no independent reviewer available)`. Never label self-review independent or silently create a team. A required external review blocks acceptance until obtained; independent work may continue.

The reviewer is read-only and did not implement:

```text
Review checkpoint <issue/reference> read-only.
Goal/scenarios: <user intent and independent expected outcomes>
Changed paths: <diff/callers>. Proof so far: <results, unverified boundaries>
Named risk/prior findings: <risk and evidence>
Do not implement or change scope.
Return blocker / suggestion / hypothesis, each with behavior at risk, evidence
and smallest reproduction. Report intent/spec conflicts.
```

Triage: fix confirmed blockers, check material hypotheses narrowly, defer suggestions, reject findings with evidence. Missing review is not a PASS. Several fix rounds on one checkpoint signal a design problem: recheck against intent and the measured cause, then simplify.

## Delivery loop

Work only authorized `todo` rows or the approved checkpoint; never take over others' in-progress work or rerun archived work.

1. Claim per repository policy; create a brief only if the assignment warrants it.
2. Implement directly, or delegate (below). Inspect partial writes before retrying failed delegated work.
3. Review goal, scenarios, growth and the next dependency yourself.
4. Select independent review for named risks, or label its absence.
5. Triage findings and drift before dependent work.
6. Accept only with required evidence: move the row to the archive, make the authorized verified delivery, record the conclusion.
7. On rejection, keep the issue in progress and recheck the failed boundary and relevant regressions, not a broad sweep.

When the done condition is met, stop and disarm any goal or hook that would fire again. When one outcome blocks, keep independent authorized outcomes moving. A remote commit or a request to pull is not local handoff: integrate safely and verify contents, or name the obstacle.

## Verified commits and acceptance

With standing authorization, commit each accepted issue promptly. Stage explicit paths, inspect the whole index, preserve unrelated changes, and never commit failed relevant checks.

Acceptance requires:

- Relevant checks pass; Markdown gets structural and whitespace review, not invented tests or launches.
- Every required criterion is proved. `proof: runtime` and `proof: migration` need observation in the claimed environment, not a restated criterion or test name. Agreement with the system being replaced is not proof.
- Executable work follows the `tdd` per-slice check.
- Vocabulary and architecture fit intent; no hidden drift.
- Direct judgment supports acceptance; mandatory external review is satisfied. A checkpoint is judged against its assigned proof.

## Delegated handoff

Skip in single-agent work. Attach `tdd` by name only if available; otherwise require red-green-refactor inline for executable work.

```text
Work on <issue>, checkpoint <scope>, root/revision <absolute paths>.
Read <governing documents>. Allowed changes/resources: <explicit>.
Proof and stop condition: <bounded outcome>; later phases are not authorized.
Escalate material product or hard-to-reverse conflicts to the responsible
owner, not the user; continue independent work. Choose ordinary reversible
details yourself. Do not commit/push unless assigned or edit the queue, brief
or decision log; report drift. Check only criteria actually proved.
Return: result; criteria/proof with limits; exact checks/results; drift;
blocker/next action. Separate current observation from reused evidence.
```

Accept on readback of the actual work, not message delivery.

## Drift and regressions

Record material drift and patch the now-wrong sentence in the owning spec or issue. A trade-off records its rejected alternative. A later regression of accepted work is a **new** issue via `to-issues`, never a reopened archived row. Workers report drift; the coordinator records it.
