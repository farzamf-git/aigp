import type * as Wire from "./contracts.generated";

// Executor sections (plan WP CON-5): one view per tab, chosen by ?view=; /execute and its old deep links open the lifecycle.
export const executorViews = ["overview", "universal", "spoke", "lifecycle", "durable"] as const;
export type ExecutorView = typeof executorViews[number];
export function executorView(search: string): ExecutorView {
  const view = new URLSearchParams(search).get("view");
  return executorViews.includes(view as ExecutorView) ? view as ExecutorView : "lifecycle";
}

// Shared (hub) servers once each, however many spokes resolve them.
export function sharedServers(overview: Wire.ExecutorOverview | undefined): Wire.McpServerEntry[] {
  const seen = new Map<string, Wire.McpServerEntry>();
  for (const spoke of overview?.spokes ?? []) for (const server of spoke.shared_servers) if (!seen.has(server.server_id)) seen.set(server.server_id, server);
  return [...seen.values()];
}

export const CLIENT_WIDE = "*";
// The budget cap is a check-only override (np budget check); the Console offers the three stop kinds.
export type PauseKind = Exclude<Wire.PauseRequest["kind"], "cap_budget">;
export const pauseKindLabels: Record<PauseKind, string> = { pause: "Pause traffic", disable_route: "Disable route", revoke_credential: "Revoke credential" };
export const targetLabel = (target: string) => target === CLIENT_WIDE ? "Whole use case" : `Route ${target}`;
// The record version the screen shows is the CAS the server checks; a moved record answers 409.
export const versionOf = (state: Wire.PauseState | undefined, target: string) =>
  state?.overrides.find(item => item.target_ref === target)?.version ?? null;

export function pauseRequest(routingScope: string, kind: PauseKind, toolName: string, hours: number, state: Wire.PauseState | undefined, now = Date.now()): Wire.PauseRequest {
  const tool = kind === "disable_route" ? toolName.trim() : null;
  if (kind === "disable_route" && (!tool || tool === CLIENT_WIDE)) throw new Error("Name the one route to disable.");
  if (!Number.isInteger(hours) || hours < 1 || hours > 24) throw new Error("A pause lasts 1 to 24 hours.");
  return { routing_scope: routingScope, kind, tool_name: tool, expires_at: new Date(now + hours * 3_600_000).toISOString(),
    expected_version: versionOf(state, tool ?? CLIENT_WIDE), budget_limit_usd: null };
}
