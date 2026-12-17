// Unit tests for the platform view client: filters and summary text that keeps unknown values unknown.
import { describe, expect, it } from "vitest";
import { costText, costTotalText, errorRateText, healthText, platformUrl, qualityText, traceCountText, type PlatformRow } from "./observerApi";

const row = (changes: Partial<PlatformRow> = {}): PlatformRow => ({ application_ref: "application:a", display_name: "A", lob: null, health: "unknown",
  alarms: 0, cost: [], cost_as_of: null, error_rate: null, quality_status: "unknown", pending_reviews: 0, trace_refs: [], links: [], ...changes });

describe("observer platform view", () => {
  it("narrows with LoB and use-case filters", () => {
    expect(platformUrl({})).toBe("/v1/observer/platform");
    expect(platformUrl({ lob: "retail", useCase: "application:a" })).toBe("/v1/observer/platform?lob=retail&use_case=application%3Aa");
  });
  it("keeps unknown cost and quality unknown", () => {
    expect(costText(row())).toBe("unknown");
    expect(errorRateText(row())).toBe("unknown");
    expect(costText(row({ cost: [{ kind: "priced-usage", currency: "USD", amount: "1.25", status: "observed" }] }))).toBe("1.25 USD priced-usage");
    expect(errorRateText(row({ error_rate: "0.025" }))).toBe("2.50% errors");
  });
  it("summarises only observed values and counts the rest as unknown", () => {
    const usd = (amount: string, status: "observed" | "stale" = "observed") => ({ kind: "priced-usage", currency: "USD", amount, status });
    const rows = [row({ cost: [usd("1.25")], alarms: 2, health: "critical", error_rate: "0.01", quality_status: "observed", trace_refs: ["t1", "t2"] }),
      row({ cost: [usd("0.5")], health: "ok", error_rate: "0.03", quality_status: "observed" }), row({ cost: [usd("9", "stale")] })];
    expect(costTotalText(rows)).toBe("1.75 USD priced-usage · 1 use case unknown");
    expect(costTotalText([row()])).toBe("unknown");
    expect(healthText(rows)).toBe("2 alarms · 1 need attention · 1 unknown");
    expect(qualityText(rows)).toBe("2 of 3 observed · highest 3.00% errors");
    expect(qualityText([row()])).toBe("unknown");
    expect(traceCountText(rows)).toBe("2 recent traces");
  });
});
