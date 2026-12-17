import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { OwnerBadge, ownedBy, ownerOf, type ValueOwner } from "./OwnerBadge";

const rows: ValueOwner[] = [
  { id: "budget-caps", plane: "Control", module: "apps/console/infra/config/np-hub-v*.json aws_budgets_backstop.monthly_limit_usd", what: "Budget caps." },
  { id: "probe-runtime-name", plane: "Build", module: "onboarding-agent:kit/runtime-target.yaml", what: "Kit runtime name." },
];

describe("owner badge and edit gating", () => {
  it("shows the owner plane and module of a registered value", () => {
    const html = renderToStaticMarkup(<OwnerBadge owner={ownerOf(rows, "budget-caps")} />);
    expect(html).toContain("Owner: Control");
    expect(html).toContain("aws_budgets_backstop.monthly_limit_usd");
  });
  it("shows UNKNOWN for a value with no registry row", () => {
    expect(renderToStaticMarkup(<OwnerBadge owner={ownerOf(rows, "not-registered")} />)).toContain("Owner: UNKNOWN");
  });
  it("lets a view edit only the values its plane owns", () => {
    expect(ownedBy(ownerOf(rows, "budget-caps"), "Control")).toBe(true);
    expect(ownedBy(ownerOf(rows, "probe-runtime-name"), "Control")).toBe(false);
    expect(ownedBy(ownerOf(rows, "not-registered"), "Control")).toBe(false);
    expect(ownedBy(ownerOf(undefined, "budget-caps"), "Control")).toBe(false);
  });
});
