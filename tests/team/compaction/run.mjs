// Usage: node --import ./register.mjs run.mjs <extension.ts> <scenario.json>
// Loads the extension, replays a scenario of events against it and prints what it returned and logged.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [, , extPath, scenarioPath] = process.argv;
const scenario = JSON.parse(readFileSync(scenarioPath, "utf8"));
const mod = await import(pathToFileURL(extPath).href);

const handlers = {};
mod.default({ on: (name, fn) => (handlers[name] = fn) });

const notes = [];
const calls = [];
const ctx = {
  cwd: scenario.cwd,
  hasUI: true,
  ui: { notify: (m, level) => notes.push({ m, level }) },
  model: scenario.model === null ? undefined : { provider: "fake", id: "model-1", reasoning: true, maxTokens: 1000 },
  thinkingLevel: "high",
  compact: () => { throw new Error("ctx.compact must never be called"); },
  modelRegistry: {
    streamSimple: (model, request, options) => {
      calls.push({ request, options });
      if (scenario.throws) throw new Error(scenario.throws);
      return { result: async () => scenario.response };
    },
  },
  sessionManager: {
    getSessionName: () => scenario.sessionName,
    getSessionId: () => "sess-1",
    buildSessionProjection: () => {
      if (scenario.projectionFails) throw new Error("boom");
      return { messages: scenario.afterMessages ?? [] };
    },
  },
};

const prep = {
  messagesToSummarize: scenario.messages ?? [{ text: "hello" }],
  turnPrefixMessages: scenario.prefix ?? [],
  isSplitTurn: !!scenario.prefix,
  previousSummary: scenario.previousSummary,
  firstKeptEntryId: scenario.firstKept === undefined ? "e1" : scenario.firstKept,
  tokensBefore: 412345,
};
const signal = new AbortController().signal;
const before = await handlers.session_before_compact(
  { type: "session_before_compact", preparation: prep, customInstructions: scenario.focus, reason: "threshold", willRetry: false, signal },
  ctx,
);
if (scenario.after !== false) {
  await handlers.session_compact(
    { type: "session_compact", compactionEntry: { tokensBefore: prep.tokensBefore, details: scenario.entryDetails !== undefined ? scenario.entryDetails : before?.compaction?.details }, fromExtension: !!before?.compaction, reason: "threshold", willRetry: false },
    ctx,
  );
}
if (scenario.failed) await handlers.session_compact_failed({ type: "session_compact_failed", reason: "manual", aborted: false, errorMessage: "nope", willRetry: false, fromExtension: false }, ctx);
console.log(JSON.stringify({ before: before ?? null, notes, calls }));
