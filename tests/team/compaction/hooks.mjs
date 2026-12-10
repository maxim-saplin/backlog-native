import { stubs } from "./stubs.mjs";
export function resolve(specifier, context, nextResolve) {
  if (specifier in stubs) return { url: `stub:${specifier}`, shortCircuit: true };
  return nextResolve(specifier, context);
}
export function load(url, context, nextLoad) {
  if (url.startsWith("stub:")) return { format: "module", source: stubs[url.slice(5)], shortCircuit: true };
  return nextLoad(url, context);
}
