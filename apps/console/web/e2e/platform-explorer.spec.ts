import { expect, test, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import seed from "./seed.json" with { type: "json" };
import { platformCatalog, CANONICAL_CAPABILITY_COUNT, PLATFORM_ENTRY_COUNT } from "../src/platformCatalog";

function inspectionName(name: string) {
  const entry = platformCatalog.find(item => item.name === name)!;
  return `Inspect ${entry.title} ${entry.summary}`;
}

async function observerPlatform(page: Page) {
  const calls: { method: string; path: string }[] = [];
  await page.route("**/v1/**", async route => {
    const request = route.request(), path = new URL(request.url()).pathname;
    calls.push({ method: request.method(), path });
    const projections: Record<string, unknown> = {
      "/v1/session": {
        subject: "observer:platform-review", actions: ["fleet:read", "releases:read", "evidence:query"],
        scope_refs: ["application:reference", "environment:reference"], action_scope_refs: null,
        console_roles: ["observer"], visible_sections: ["overview", "fleet", "releases"],
      },
      "/v1/scopes": seed.scopes,
      "/v1/releases": [{
        version: "0.2.1",
        distributions: ["aigp-agentic-harness", "aigp-agentic-harness-delivery", "aigp-agentic-harness-testing"],
        source_revision: "source:platform-fixture", signature_ref: "signature:platform-fixture",
        registry: "registry:platform-fixture", evidence_refs: [],
      }],
      "/v1/releases/agents": [], "/v1/jobs": [], "/v1/execute/fleet": [],
    };
    if (request.method() !== "GET" || !(path in projections))
      return route.fulfill({ status: 403, json: { detail: "This observer fixture grants no privileged operations." } });
    return route.fulfill({ json: projections[path] });
  });
  return calls;
}

test("every canonical capability has a reachable visual inspector without privileged requests", async ({ page }) => {
  test.setTimeout(90_000);
  const calls = await observerPlatform(page);
  await page.goto("/releases?view=harnesses");
  await expect(page.getByRole("tab", { name: "Capabilities", exact: true })).toHaveAttribute("aria-selected", "true");
  expect(platformCatalog).toHaveLength(PLATFORM_ENTRY_COUNT);
  expect(CANONICAL_CAPABILITY_COUNT).toBe(27);
  expect(PLATFORM_ENTRY_COUNT).toBe(29);
  for (const entry of platformCatalog) {
    const card = page.getByRole("button", { name: `Inspect ${entry.title} ${entry.summary}`, exact: true });
    await expect(card).toHaveCount(1);
    await card.click();
    await expect(page.getByRole("heading", { name: entry.title, level: 2, exact: true })).toBeVisible();
    for (const tab of ["Adoption", "Evidence", "Ownership"]) {
      await page.getByRole("tab", { name: tab, exact: true }).click();
      await expect(page.getByRole("tab", { name: tab, exact: true })).toHaveAttribute("aria-selected", "true");
    }
  }
  expect(calls.every(call => call.method === "GET")).toBe(true);
  expect(calls.some(call => call.path.startsWith("/v1/control/") || call.path.startsWith("/v1/build/") ||
    call.path === "/v1/execute/deployment-reviews")).toBe(false);
});

test("capability search, deep links, browser history and empty recovery retain the selected inspector", async ({ page }) => {
  await observerPlatform(page);
  await page.goto("/releases?view=harnesses&harness=rag&review=preserved-reference");
  await expect(page.getByRole("tab", { name: "Capabilities", exact: true })).toHaveAttribute("aria-selected", "true");
  const rag = platformCatalog.find(entry => entry.name === "rag");
  expect(rag).toBeTruthy();
  await expect(page.getByRole("heading", { name: rag!.title, level: 2, exact: true })).toBeVisible();
  const search = page.getByRole("searchbox", { name: "Find a capability", exact: true });
  await search.fill("no-matching-enterprise-harness");
  await expect(page.getByRole("button", { name: /^Inspect / })).toHaveCount(0);
  await search.fill("");
  await expect(page.getByRole("button", { name: /^Inspect / })).toHaveCount(29);
  await page.getByRole("button", { name: /^Capability domain / }).click();
  await page.getByRole("option", { name: "Execution", exact: true }).click();
  await expect(page.getByRole("button", { name: /^Inspect / })).toHaveCount(7);
  await expect(page).toHaveURL(/harnessDomain=execution/);
  await expect(page.getByRole("heading", { name: rag!.title, level: 2, exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  await expect(page.getByRole("button", { name: /^Inspect / })).toHaveCount(29);
  await page.getByRole("button", { name: inspectionName("identity"), exact: true }).click();
  await expect(page).toHaveURL(/harness=identity/);
  await expect(page).toHaveURL(/review=preserved-reference/);
  await page.goBack();
  await expect(page.getByRole("heading", { name: rag!.title, level: 2, exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByRole("heading", { name: rag!.title, level: 2, exact: true })).toBeVisible();
  await page.goto("/releases?view=harnesses&harness=unsupported");
  await expect(page.getByRole("region", { name: "Unknown capability details", exact: true }))
    .toContainText(/unknown|not.*catalog|not.*available|choose/i);
});

test("the capability map and architecture views support keyboard, narrow layout and accessible detail", async ({ page }) => {
  await observerPlatform(page);
  await page.goto("/releases?view=harnesses&harness=context");
  await expect(page.getByRole("button", { name: inspectionName("context"), exact: true })).toBeVisible();
  await page.getByRole("button", { name: inspectionName("identity"), exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", { name: "Identity", level: 2, exact: true })).toBeVisible();
  for (const width of [1440, 768, 320]) {
    await page.setViewportSize({ width, height: 950 });
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
      .toBeLessThanOrEqual(1);
    if (width !== 768) {
      const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
      expect(results.violations.filter(item => ["critical", "serious"].includes(item.impact ?? ""))).toEqual([]);
    }
  }
  await page.setViewportSize({ width: 1440, height: 950 });
  await page.getByRole("button", { name: "Architecture cabinet", exact: true }).click();
  await page.getByRole("button", { name: "Request", exact: true }).click();
  await expect(page.getByText("How an agent request is governed", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Evidence", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Separate evidence planes", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Close architecture cabinet", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Identity", level: 2, exact: true })).toBeVisible();
});
