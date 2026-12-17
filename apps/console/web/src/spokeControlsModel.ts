// Spoke additions (prototype Console › Spoke controls): the rule fields a spoke edits on top of the hub. The server's
// contradiction gate decides; these helpers only shape the draft.
import type * as Wire from "./contracts.generated";

// The spoke addition tabs and the bundle fields each edits.
export const SPOKE_ADDITIONS = [
  { id: "budgets", title: "Budgets", fields: ["budgets"] },
  { id: "guardrails", title: "Guardrails", fields: ["guardrails"] },
  { id: "mcp", title: "MCP servers", fields: [] },
  { id: "cicd", title: "CI/CD", fields: ["stages", "evaluation_refs"] },
] as const;
const FIELDS = ["budgets", "guardrails", "stages", "evaluation_refs"] as const;

// The spoke's current additions from its effective controls (empty lists when absent).
export function additionsOf(effective: Wire.EffectiveControls | undefined): Record<string, unknown> {
  return Object.fromEntries(FIELDS.map(field => [field, effective?.bundle[field] ?? []]));
}
// Why an edited additions text is invalid, or "" when valid.
export function additionsError(text: string): string {
  let value: unknown;
  try { value = JSON.parse(text); } catch { return "Invalid JSON. Check quotation marks, commas, and brackets."; }
  if (!value || typeof value !== "object" || Array.isArray(value)) return "Use a JSON object.";
  const keys = Object.keys(value);
  if (keys.length !== FIELDS.length || FIELDS.some(field => !keys.includes(field))) return `Use exactly ${FIELDS.join(", ")}.`;
  const record = value as Record<string, unknown>;
  for (const field of FIELDS) if (!Array.isArray(record[field])) return `${field} is a list.`;
  if ((record.stages as unknown[]).some(item => typeof item !== "string") || (record.evaluation_refs as unknown[]).some(item => typeof item !== "string")) return "stages and evaluation_refs are lists of names.";
  return "";
}
// Apply suggested fix: the agent's picks and addition fields replace the draft's; anything else is ignored.
export function mergeSuggestion(proposed: Record<string, unknown>, additions: Record<string, unknown>) {
  const applied: string[] = [];
  const next: { picks?: string[]; additions?: Record<string, unknown>; applied: string[] } = { applied };
  if (Array.isArray(proposed.picks) && proposed.picks.every(item => typeof item === "string")) { next.picks = [...new Set(proposed.picks as string[])]; applied.push("picks"); }
  const fields = FIELDS.filter(field => Array.isArray(proposed[field]));
  if (fields.length) { next.additions = { ...additions, ...Object.fromEntries(fields.map(field => [field, proposed[field]])) }; applied.push(...fields); }
  return next;
}
