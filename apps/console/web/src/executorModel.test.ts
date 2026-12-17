import { describe, expect, it } from "vitest";
import type * as Wire from "./contracts.generated";
import { executorView, pauseRequest, sharedServers, targetLabel, versionOf } from "./executorModel";

const server = (server_id: string, level: "hub" | "spoke") => ({ server_id, level }) as unknown as Wire.McpServerEntry;
const state = { routing_scope: "application:a", gateway_published: true, blocking_target_refs: ["*"],
  overrides: [{ target_ref: "*", version: 3 }] } as unknown as Wire.PauseState;

describe("executor sections (plan WP CON-5)", () => {
  it("opens the view in the URL, and keeps /execute and its deep links on the lifecycle", () => {
    expect(executorView("")).toBe("lifecycle");
    expect(executorView("?view=spoke")).toBe("spoke");
    expect(executorView("?view=overview")).toBe("overview");
    expect(executorView("?view=unknown&review=r")).toBe("lifecycle");
  });

  it("lists each shared MCP server once across spokes", () => {
    const overview = { pinned_bundles: [], spokes: [
      { shared_servers: [server("docs", "hub")], spoke_servers: [server("own", "spoke")] },
      { shared_servers: [server("docs", "hub"), server("search", "hub")], spoke_servers: [] },
    ] } as unknown as Wire.ExecutorOverview;
    expect(sharedServers(overview).map(item => item.server_id)).toEqual(["docs", "search"]);
    expect(sharedServers(undefined)).toEqual([]);
  });

  it("builds the pause request with the shown version and refuses an unnamed route", () => {
    const now = Date.parse("2026-11-04T00:00:00Z");
    expect(pauseRequest("application:a", "pause", "", 8, state, now)).toEqual({ routing_scope: "application:a", kind: "pause",
      tool_name: null, expires_at: "2026-11-04T08:00:00.000Z", expected_version: 3, budget_limit_usd: null });
    expect(pauseRequest("application:a", "disable_route", " search ", 1, state, now).expected_version).toBeNull();
    expect(() => pauseRequest("application:a", "disable_route", " ", 1, state, now)).toThrow("Name the one route");
    expect(() => pauseRequest("application:a", "disable_route", "*", 1, state, now)).toThrow("Name the one route");
    expect(() => pauseRequest("application:a", "pause", "", 48, state, now)).toThrow("1 to 24 hours");
    expect(versionOf(undefined, "*")).toBeNull();
    expect(targetLabel("*")).toBe("Whole use case");
    expect(targetLabel("search")).toBe("Route search");
  });
});
