/**
 * Team compaction for persistent Pi roles: a purpose-fit summary prompt and an optional per-role log.
 *
 * Installed by `team init` into `.pi/extensions/` (auto-discovered by interactive Pi sessions).
 *
 * - When it fires is Pi's own business: `team init` writes `compaction.modelOverrides[model].reserveTokens`
 *   so the threshold sits near 400k tokens. This extension NEVER calls `ctx.compact()`, which would abort a
 *   running turn.
 * - What the summary keeps: standing policy, active authority, live jobs, armed wakes, delegations and the
 *   next step. What it drops: file inventories, tool output and finished-work narration.
 * - On error, truncation, a tool call or empty output it returns nothing and Pi compacts with its own prompt.
 * - Log: one JSON line per compaction in a shared file (see `logPath`). Off when there is no `.team/`
 *   directory; `TEAM_COMPACTION_LOG=<path>` overrides the location and `TEAM_COMPACTION_LOG=off` disables it.
 */

import { appendFileSync, existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { uuidv7 } from "@earendil-works/pi-ai";
import type { ExtensionAPI, SessionBeforeCompactEvent } from "@earendil-works/pi-coding-agent";
import { convertToLlm, estimateTokens, serializeConversation } from "@earendil-works/pi-coding-agent";

export const POLICY = "team-v1";

export const SYSTEM_PROMPT = `You are a working-memory compaction assistant for a long-lived team role.
Read the serialized conversation (and any <previous-summary>) and write a clean, reconciled working-memory checkpoint that lets the role continue exactly where it is.

Do NOT continue the conversation. Do NOT answer questions in it. Do NOT call tools. Output ONLY the markdown checkpoint.`;

export const INSTRUCTIONS = `Write working memory, not a history. Keep only what the role needs to carry on; everything else is in git, files or the team's records.

KEEP:
1. **Standing policy and rules** (verbatim): safety, privacy, credential, Git/index and operating constraints that still apply. Never meet a size target by dropping an applicable rule.
2. **Active authority** (verbatim, with scope and expiry): permissions, budgets, ceilings, frozen conditions and approvals currently in force, and who gave them. When one is finished or closed, replace its block with one line saying it is closed and authorizes nothing new.
3. **Live jobs**: running or pending jobs, processes, branches, deployments or reviews, each with its id, owner and how to check it.
4. **Armed wakes and timers**: every wake or timer armed for this role (ids from \`team wakes\`, what it does, when), and whether it must be re-armed.
5. **Delegations**: what was asked of whom, when, and what is still owed back. Who is waiting on this role, and for what.
6. **Next step**: the immediate next action, what gates it, and open blockers or questions.

DROP:
- File inventories, read/edited file lists, directory listings and \`<read-files>\` / \`<modified-files>\` blocks. Keep a path only if it is being edited next or gates delivery.
- Tool output, logs, diffs, stack traces and command transcripts. Keep a conclusion, not its evidence.
- Narration of finished work and resolved troubleshooting. Collapse each finished item to at most one line: \`- [x] <topic>: <outcome and key limitation> (<commit or path>)\`.
- Anything superseded by a newer instruction or fact: replace it, do not stack updates.

Use this EXACT layout:

## Live State
- **Status**: [idle / working on X / waiting for Y]
- **Live jobs**: [id, owner, how to check, or "none"]
- **Armed wakes**: [id, what, when, or "none"]
- **Delegations**: [asked of whom, what is owed back, or "none"]
- **Next step**: [the next action and what gates it]
- **Open blockers and questions**: [or "none"]

## Standing Policy and Active Authority
- [verbatim rules and bindings; closed authority as one line]

## Key Decisions
- **[still-governing decision]**: [one-line reason]

## Finished (pointers only)
- [x] [one line per item]`;

export const SPLIT_TURN_NOTE = `Note: the active turn exceeded the recent-message budget and was split.
<turn-prefix> holds the earlier part of the ongoing turn; later messages of the turn stay verbatim after your summary.
Make **Live State** say what the ongoing turn was asked to do and what it already completed in <turn-prefix>, without inventing outcomes from the unseen tail.`;

export function buildCompactionPrompt(event: Pick<SessionBeforeCompactEvent, "preparation" | "customInstructions">): string | undefined {
	const { messagesToSummarize, turnPrefixMessages, isSplitTurn, previousSummary } = event.preparation;
	const historyText = messagesToSummarize.length > 0 ? serializeConversation(convertToLlm(messagesToSummarize)) : "";
	const prefixText = isSplitTurn && turnPrefixMessages.length > 0 ? serializeConversation(convertToLlm(turnPrefixMessages)) : "";
	if (!historyText && !prefixText) return undefined;

	const parts: string[] = [];
	if (previousSummary?.trim()) parts.push(`<previous-summary>\n${previousSummary.trim()}\n</previous-summary>`);
	if (historyText) parts.push(`<conversation>\n${historyText}\n</conversation>`);
	if (prefixText) parts.push(`<turn-prefix>\n${prefixText}\n</turn-prefix>`);
	parts.push(INSTRUCTIONS);
	if (prefixText) parts.push(SPLIT_TURN_NOTE);
	if (event.customInstructions?.trim()) parts.push(`Additional focus for this compaction:\n${event.customInstructions.trim()}`);
	return parts.join("\n\n");
}

/** Where the shared log goes, or undefined when logging is off. */
export function logPath(cwd: string, env: Record<string, string | undefined> = process.env): string | undefined {
	const configured = env.TEAM_COMPACTION_LOG?.trim();
	if (configured === "off") return undefined;
	if (configured) return configured;
	return existsSync(join(cwd, ".team")) ? join(cwd, ".team", "compaction.jsonl") : undefined;
}

export function writeLog(path: string | undefined, line: Record<string, unknown>): void {
	if (!path) return;
	try {
		mkdirSync(dirname(path), { recursive: true });
		appendFileSync(path, `${JSON.stringify(line)}\n`, { flag: "a" });
	} catch {
		// The log is optional: a full disk or a read-only folder must never break compaction.
	}
}

/** Why the custom summary was not used; set by session_before_compact, read by session_compact. */
let lastFallback: string | null = null;

export default function teamCompaction(pi: ExtensionAPI) {
	const fallback = (why: string) => {
		lastFallback = why;
		return undefined;
	};

	pi.on("session_before_compact", async (event, ctx) => {
		lastFallback = null;
		const model = ctx.model;
		if (!model) return fallback("no-model");
		const promptText = buildCompactionPrompt(event);
		if (!promptText) return fallback("nothing-to-summarize");
		const { preparation, signal } = event;
		const { firstKeptEntryId, tokensBefore } = preparation;
		if (!firstKeptEntryId) return fallback("no-first-kept-entry");

		const level = ctx.thinkingLevel;
		const reasoning = model.reasoning && level && level !== "off" ? level : undefined;
		try {
			const response = await ctx.modelRegistry
				.streamSimple(
					model,
					{
						systemPrompt: SYSTEM_PROMPT,
						messages: [{ role: "user", content: [{ type: "text", text: promptText }], timestamp: Date.now() }],
					},
					{
						...(model.maxTokens > 0 ? { maxTokens: model.maxTokens } : {}),
						...(reasoning ? { reasoning } : {}),
						signal,
						cacheRetention: "none",
						sessionId: uuidv7(),
					},
				)
				.result();

			if (signal.aborted || response.stopReason === "aborted") return { cancel: true };
			// Never keep a truncated, errored or tool-calling response as working memory: let Pi summarize instead.
			if (response.stopReason === "error" || response.stopReason === "length") {
				if (ctx.hasUI) ctx.ui.notify(`Team compaction skipped (${response.stopReason}); using Pi's own summary`, "warning");
				return fallback(response.stopReason);
			}
			if (response.content.some((block) => block.type === "toolCall")) return fallback("tool-call");

			const summary = response.content
				.filter((block): block is { type: "text"; text: string } => block.type === "text")
				.map((block) => block.text)
				.join("\n")
				.trim();
			if (!summary) {
				if (ctx.hasUI && !signal.aborted) ctx.ui.notify("Team compaction returned empty text; using Pi's own summary", "warning");
				return fallback("empty");
			}
			return {
				compaction: { summary, firstKeptEntryId, tokensBefore, usage: response.usage, details: { policy: POLICY } },
			};
		} catch (error) {
			if (signal.aborted) return { cancel: true };
			if (ctx.hasUI) {
				const message = error instanceof Error ? error.message : String(error);
				ctx.ui.notify(`Team compaction failed (${message}); using Pi's own summary`, "warning");
			}
			return fallback("exception");
		}
	});

	pi.on("session_compact", async (event, ctx) => {
		let after: number | null = null;
		try {
			after = ctx.sessionManager.buildSessionProjection().messages.reduce((sum, message) => sum + estimateTokens(message), 0);
		} catch {
			after = null;
		}
		// Pi keeps the LAST extension's result, so judge by what was stored, not by what this extension returned.
		const details = event.compactionEntry.details as { policy?: string } | undefined;
		const custom = details?.policy === POLICY;
		writeLog(logPath(ctx.cwd), {
			ts: new Date().toISOString(),
			event: "compact",
			role: ctx.sessionManager.getSessionName() ?? null,
			session: ctx.sessionManager.getSessionId(),
			model: ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : null,
			tokensBefore: event.compactionEntry.tokensBefore,
			tokensAfterEstimate: after,
			reason: event.reason,
			summary: custom ? "custom" : "fallback",
			fallback: custom ? null : (lastFallback ?? (event.fromExtension ? "other-extension" : "not-attempted")),
			policy: custom ? POLICY : null,
			strategy: null,
		});
		lastFallback = null;
	});

	pi.on("session_compact_failed", async (event, ctx) => {
		writeLog(logPath(ctx.cwd), {
			ts: new Date().toISOString(),
			event: "compact_failed",
			role: ctx.sessionManager.getSessionName() ?? null,
			session: ctx.sessionManager.getSessionId(),
			model: ctx.model ? `${ctx.model.provider}/${ctx.model.id}` : null,
			reason: event.reason,
			aborted: event.aborted,
			error: event.errorMessage ?? null,
		});
	});
}
