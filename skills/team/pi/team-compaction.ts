/**
 * Lifetime-scoped compaction for Eval Foundry's persistent Pi sessions.
 *
 * Auto-discovered from `.pi/extensions/` in interactive and Herdr team sessions
 * (`pi/r&d`, `pi/dev`, `pi/researcher`, `pi/luna`, `pi/haiku`, `pi/qa`, `pi/oracle`).
 * Evaluation runs remain isolated (`pi_operator.py` passes `--no-extensions`,
 * and Subject Pi runs inside task containers with an isolated config dir).
 *
 * Unlike Pi's stock `UPDATE_SUMMARIZATION_PROMPT` ("PRESERVE all existing
 * information from the previous summary" + cumulative `<read-files>` /
 * `<modified-files>` inventories), this hook treats each compaction as a
 * lifetime-scoped reconciliation pass so multi-week sessions stay compact
 * without dropping active authority or safety constraints.
 */

import { uuidv7 } from "@earendil-works/pi-ai";
import type { ExtensionAPI, SessionBeforeCompactEvent } from "@earendil-works/pi-coding-agent";
import { convertToLlm, serializeConversation } from "@earendil-works/pi-coding-agent";

export const LIFETIME_SYSTEM_PROMPT = `You are a working-memory compaction assistant for long-lived engineering and evaluation sessions.
Read the serialized conversation (and any <previous-summary>) and write a clean, reconciled working-memory checkpoint.

Do NOT continue the conversation. Do NOT answer questions in the conversation. Do NOT call tools. Output ONLY the structured markdown checkpoint.`;

export const LIFETIME_COMPACTION_INSTRUCTIONS = `Scope working memory by lifetime. Compaction is live working memory, NOT a permanent history ledger:

1. **Standing policy (preserve verbatim):** Keep applicable safety, privacy, credential, Git/index coordination, and operating constraints exact. Never meet a size target by dropping an applicable safety or authority rule.
2. **Active authority (preserve verbatim, expire when closed):** Keep currently active permissions, budget anchors/ceilings/thresholds, frozen run conditions, and protected-work bindings verbatim with explicit scope and expiry. Once an operation or spending window is completed/closed, replace its full block with a one-line closed note stating it does NOT authorize new work or model calls.
3. **Live state (reconcile in place):** Lead with current identity/state, active jobs/PIDs/guard or wake-timer owner files, live peer delegations (e.g. pi/dev, pi/researcher, pi/luna, pi/qa, pi/oracle), blockers/unknowns, and the immediate next action with its evidence gates. Replace superseded status instead of stacking chronological updates.
4. **Actionable paths only:** Keep paths currently being edited, inspected next, or gating delivery. Omit historical file-read/edit inventories; do NOT emit <read-files> or <modified-files> blocks.
5. **Completed history (one-line decay):** Collapse every finished issue, campaign, or resolved investigation—including multi-bullet items inherited from <previous-summary>—to at most ONE line: \`- [x] <ID/topic>: <outcome + key limitation> (\`<commit or evidence path>\`)\`. Omit resolved troubleshooting chatter whose records already live in git or docs/evidence/.

Use this EXACT section layout:

## Live State
- **Status**: [Idle / active task / running job, with latest known UTC timestamp if present]
- **Active delegations & timers**: [Pending peer handoffs, active guard/wake owner files, or "none"]
- **Next action & gates**: [Immediate next step and what gates it, or "awaiting user direction"]
- **Open blockers / unknowns**: [Unresolved issues or "(none)"]

## Standing Policy & Active Authority
- [Applicable standing safety/operating rules]
- [Verbatim active authority/budget/frozen-condition bindings, OR explicit one-line note that prior authority is closed]

## Actionable Paths
- [Only files/directories needed for active or next work, or "(none)"]

## Key Decisions
- **[Still-governing decision]**: [Brief rationale — drop decisions superseded by newer ones]

## Completed History (Pointers Only)
- [x] [One line per relevant completed item: outcome + limitation + commit/path]`;

export const SPLIT_TURN_PREFIX_NOTE = `Note: The active turn exceeded the recent-message budget and was split.
<turn-prefix> contains the earlier part of the ongoing turn; later messages of this turn remain verbatim after your summary.
Ensure **Live State** and **Actionable Paths** capture what the ongoing turn was asked to do and what it already completed in <turn-prefix>, without inventing outcomes from the unseen tail.`;

export function buildCompactionPrompt(event: Pick<SessionBeforeCompactEvent, "preparation" | "customInstructions">): string | undefined {
	const { messagesToSummarize, turnPrefixMessages, isSplitTurn, previousSummary } = event.preparation;
	const historyText = messagesToSummarize.length > 0 ? serializeConversation(convertToLlm(messagesToSummarize)) : "";
	const prefixText = isSplitTurn && turnPrefixMessages.length > 0 ? serializeConversation(convertToLlm(turnPrefixMessages)) : "";

	if (!historyText && !prefixText) {
		return undefined;
	}

	const parts: string[] = [];
	if (previousSummary?.trim()) {
		parts.push(`<previous-summary>\n${previousSummary.trim()}\n</previous-summary>`);
	}
	if (historyText) {
		parts.push(`<conversation>\n${historyText}\n</conversation>`);
	}
	if (prefixText) {
		parts.push(`<turn-prefix>\n${prefixText}\n</turn-prefix>`);
	}

	parts.push(LIFETIME_COMPACTION_INSTRUCTIONS);
	if (prefixText) {
		parts.push(SPLIT_TURN_PREFIX_NOTE);
	}
	if (event.customInstructions?.trim()) {
		parts.push(`Additional user focus for this compaction:\n${event.customInstructions.trim()}`);
	}

	return parts.join("\n\n");
}

export default function lifetimeCompaction(pi: ExtensionAPI) {
	pi.on("session_before_compact", async (event, ctx) => {
		const model = ctx.model;
		if (!model) {
			return;
		}

		const promptText = buildCompactionPrompt(event);
		if (!promptText) {
			return;
		}

		const { preparation, signal } = event;
		const { firstKeptEntryId, tokensBefore } = preparation;
		if (!firstKeptEntryId) {
			return;
		}

		const thinkingLevel = ctx.thinkingLevel;
		const reasoning = model.reasoning && thinkingLevel && thinkingLevel !== "off" ? thinkingLevel : undefined;

		try {
			const response = await ctx.modelRegistry.streamSimple(
				model,
				{
					systemPrompt: LIFETIME_SYSTEM_PROMPT,
					messages: [
						{
							role: "user",
							content: [{ type: "text", text: promptText }],
							timestamp: Date.now(),
						},
					],
				},
				{
					...(model.maxTokens > 0 ? { maxTokens: model.maxTokens } : {}),
					...(reasoning ? { reasoning } : {}),
					signal,
					cacheRetention: "none",
					sessionId: uuidv7(),
				},
			).result();

			if (signal.aborted || response.stopReason === "aborted") {
				return { cancel: true };
			}
			// Never persist a truncated, errored, or tool-calling response as working memory;
			// fall back to Pi's built-in compaction path instead of corrupting authority state.
			if (
				response.stopReason === "error" ||
				response.stopReason === "length" ||
				response.content.some((block) => block.type === "toolCall")
			) {
				if (ctx.hasUI) {
					ctx.ui.notify(
						`Lifetime compaction skipped (${response.stopReason}); falling back to built-in compaction`,
						"warning",
					);
				}
				return;
			}

			const summary = response.content
				.filter((block): block is { type: "text"; text: string } => block.type === "text")
				.map((block) => block.text)
				.join("\n")
				.trim();

			if (!summary) {
				if (ctx.hasUI && !signal.aborted) {
					ctx.ui.notify("Lifetime compaction returned empty text; falling back to built-in compaction", "warning");
				}
				return;
			}

			return {
				compaction: {
					summary,
					firstKeptEntryId,
					tokensBefore,
					usage: response.usage,
					details: { policy: "lifetime-v1" },
				},
			};
		} catch (error) {
			if (signal.aborted) {
				return { cancel: true };
			}
			if (ctx.hasUI) {
				const message = error instanceof Error ? error.message : String(error);
				ctx.ui.notify(`Lifetime compaction failed (${message}); falling back to built-in compaction`, "warning");
			}
			return;
		}
	});
}
