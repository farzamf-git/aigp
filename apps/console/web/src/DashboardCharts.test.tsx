import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { DashboardCharts } from "./DashboardCharts";
import type { EnterpriseInsights, LedgerCostObservation } from "./contracts.generated";

function view(kind: LedgerCostObservation["kind"]) {
  const now = Date.now();
  const observation = {
    amount: "0.010005", application_ref: "application:sample", environment: "environment:sample",
    currency: "USD", kind, observation_ref: "cost:sample", resource_ref: "resource:sample",
    source: "ledger:sample", ledger_ref: "ledger:sample", ledger_event_ref: "event:sample",
    attribution_rule_ref: null, coverage: "complete",
    window_start: new Date(now - 60_000).toISOString(), window_end: new Date(now - 10_000).toISOString(),
    observed_at: new Date(now - 5_000).toISOString(), expires_at: new Date(now + 300_000).toISOString(),
    status: "fresh", price_version: "price:sample", release_ref: null, trace_ref: null,
    billing_class: "application-usage", evidence_class: "provider-live",
  } as LedgerCostObservation;
  const insight: EnterpriseInsights = {
    schema_version: "aigp.enterprise-insights.v1", observed_at: observation.observed_at,
    application_ref: observation.application_ref, environment: observation.environment,
    finops: { aggregation: "separate-accounting-categories", items: [observation], budgets: [],
      categories: [], reason: "Controlled display check", source: "ledger:sample", truncated: false },
    runtime_infrastructure: [], consumer_operations: [], consumer_operation_status: "omitted",
    access: { evaluation_scope: "console-current-principal-and-configured-routes", grants: [], identity: null,
      identity_layers: [], reason: "Controlled display check", routes: [], status: "unavailable" },
    assets: { adapter_reason: "Controlled display check", adapter_status: "not-configured",
      counts_scope: "returned-authorized-inventory", edges: [], items: [], source: "catalogue:sample",
      truncated: false, type_counts: {} },
    attention: { counts_by_severity: {}, counts_scope: "returned-authorized-inventory", items: [], source: "attention:sample" },
  };
  return renderToStaticMarkup(<DashboardCharts mode="finops" insights={[insight]} />);
}

describe("displayed cost accounting semantics", () => {
  it("explains a live priced observation as an estimate from units and rates", () => {
    const html = view("priced-usage");
    expect(html).toContain("Priced usage");
    expect(html).toContain("estimate calculated from recorded usage units");
    expect(html).toContain("published or configured rates");
    expect(html).toContain("not a reconciled provider invoice");
    expect(html).toContain("live observation does not make billing final");
    expect(html).not.toContain("Reconciled billed cost");
  });
  it("keeps conservative commitments separate from measured usage and final billing", () => {
    const html = view("reservation");
    expect(html).toContain("Reservations");
    expect(html).toContain("conservative commitments do not establish measured usage");
    expect(html).not.toContain("Priced usage");
  });
  it("requires the separate owner reconciled category before using billed cost language", () => {
    const html = view("billed");
    expect(html).toContain("Reconciled billed cost");
    expect(html).toContain("Billing reconciled by its owner");
    expect(html).not.toContain("Priced usage");
  });
});
