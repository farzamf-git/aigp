import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { BudgetAmounts } from "./BudgetAmounts";
import { accountingWindowTime } from "./enterpriseInsightsModel";

describe("displayed ledger commitments", () => {
  it("preserves an uncertain ceiling as a commitment without calling it measured usage", () => {
    const html = renderToStaticMarkup(<BudgetAmounts budget={{
      limit: "1.00", reserved: "0", usage: "0.160005", currency: "USD",
    }} />);
    expect(html).toContain("Committed budget: 0.160005 USD");
    expect(html).toContain("Reserved: 0 USD");
    expect(html).toContain("conservative amounts for uncertain outcomes");
    expect(html).toContain("does not establish measured provider usage or a final invoice");
    expect(html).not.toContain("Usage:");
    expect(html).toContain("Priced usage estimate: No amount observed");
    expect(html).toContain("Uncertain liability: No amount observed");
    expect(html).toContain("Remaining allowance: No amount observed");
  });
  it("does not turn an unavailable commitment into zero", () => {
    const html = renderToStaticMarkup(<BudgetAmounts budget={{
      limit: "1.00", reserved: null, usage: null, currency: "USD",
    }} />);
    expect(html).toContain("Committed budget: No amount observed");
    expect(html).not.toContain("Committed budget: 0 USD");
    expect(html).toContain("Reserved: No amount observed");
  });
  it("separates the independently observed liability and allowance from usage estimates", () => {
    const html = renderToStaticMarkup(<BudgetAmounts budget={{
      limit: "1", reserved: "0", usage: "0.160005", currency: "USD",
      committed_balance: "0.160005", remaining_balance: "0.839995",
      uncertain_liability: "0.160005", priced_usage_estimate: null,
    }} />);
    expect(html).toContain("Remaining allowance: 0.839995 USD");
    expect(html).toContain("Uncertain liability: 0.160005 USD");
    expect(html).toContain("Priced usage estimate: No amount observed");
    expect(html).toContain("They are not added to it");
    expect(html).not.toContain("Invoice:");
  });
  it("retains explicit observed zeros without filling unknown components", () => {
    const html = renderToStaticMarkup(<BudgetAmounts budget={{
      limit: "1", reserved: "0", usage: "1", currency: "USD",
      committed_balance: "1", remaining_balance: "0",
      uncertain_liability: null, priced_usage_estimate: "1",
    }} />);
    expect(html).toContain("Remaining allowance: 0 USD");
    expect(html).toContain("Uncertain liability: No amount observed");
    expect(html).toContain("Priced usage estimate: 1 USD");
  });
  it("shows nonzero microcosts exactly rather than rounding them to zero", () => {
    const html = renderToStaticMarkup(<BudgetAmounts budget={{
      limit: "1", reserved: "0", usage: "0.000005", currency: "USD",
      committed_balance: "0.000005", remaining_balance: "0.999995",
      priced_usage_estimate: "0.000005",
    }} />);
    expect(html).toContain("Committed budget: 0.000005 USD");
    expect(html).toContain("Priced usage estimate: 0.000005 USD");
    expect(html).not.toContain("0.00 USD");
  });
  it("displays accounting boundaries in UTC without changing the owner period", () => {
    expect(accountingWindowTime("2026-10-25T08:00:00+08:00")).toBe("2026-10-25 00:00:00.000 UTC");
    expect(accountingWindowTime(null)).toBe("No accounting time observed");
    expect(accountingWindowTime("invalid")).toBe("No accounting time observed");
  });
});
