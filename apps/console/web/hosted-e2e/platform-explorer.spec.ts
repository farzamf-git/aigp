import { expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { resolve } from "node:path";
import { login, test } from "./helpers";
import { platformCatalog, CANONICAL_CAPABILITY_COUNT } from "../src/platformCatalog";

test("live hosted capability explorer covers every owner with read-only details and preserved deep links", async ({ page }) => {
  // Sign in at the tested route so late Overview reads cannot enter this
  // explorer-only request audit while navigation cancels their responses.
  await login(page, undefined, true, "/releases?view=harnesses&harness=rag&review=retained-reference");
  await expect(page.getByRole("heading", { name: "RAG", level: 2, exact: true })).toBeVisible();
  const requests: { method: string; path: string }[] = [];
  page.on("request", request => {
    const path = new URL(request.url()).pathname;
    if (path.startsWith("/v1/")) requests.push({ method: request.method(), path });
  });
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
  expect(CANONICAL_CAPABILITY_COUNT).toBe(27);
  expect(platformCatalog).toHaveLength(29);
  await page.getByRole("searchbox", { name: "Find a capability", exact: true }).fill("no-such-platform-capability");
  await expect(page.getByRole("heading", { name: "No matching capabilities", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  await expect(page.getByRole("button", { name: /^Inspect / })).toHaveCount(29);
  await page.getByRole("button", { name: /^Capability domain / }).click();
  await page.getByRole("option", { name: "Execution", exact: true }).click();
  await expect(page.getByRole("button", { name: /^Inspect / })).toHaveCount(7);
  await page.getByRole("button", { name: "Clear filters", exact: true }).click();
  const identity = platformCatalog.find(entry => entry.name === "identity")!;
  await page.getByRole("button", { name: `Inspect ${identity.title} ${identity.summary}`, exact: true }).focus();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/harness=identity/);
  await expect(page).toHaveURL(/review=retained-reference/);
  await page.reload();
  await expect(page.getByRole("heading", { name: "Identity", level: 2, exact: true })).toBeVisible();
  for (const tab of ["Ownership", "Adoption", "Evidence"]) {
    await page.getByRole("tab", { name: tab, exact: true }).click();
    for (const width of [1440, 320]) {
      await page.setViewportSize({ width, height: 950 });
      await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth))
        .toBeLessThanOrEqual(1);
      const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
      test.info().annotations.push({ type: "a11y-findings", description: JSON.stringify({
        route: `/releases?view=harnesses&harness=identity`, tab, width, violations: scan.violations,
      }) });
      expect(scan.violations).toEqual([]);
      await page.screenshot({ path: resolve(process.env.AIGP_CONSOLE_TEST_REPORT!,
        `../harness-identity-${tab.toLowerCase()}-${width === 1440 ? "desktop" : "mobile"}.png`), fullPage: true });
    }
  }
  expect(requests.every(request => request.method === "GET")).toBe(true);
  expect(requests.some(request => request.path.startsWith("/v1/control/") ||
    request.path.startsWith("/v1/build/") || request.path === "/v1/execute/deployment-reviews")).toBe(false);
  test.info().annotations.push({ type: "harness-coverage", description: JSON.stringify({
    canonical_capabilities: CANONICAL_CAPABILITY_COUNT, entries: platformCatalog.map(entry => entry.name),
    tabs: ["Ownership", "Adoption", "Evidence"], mutations: 0,
    scope: "Real hosted frontend and sign-in; the reference catalog establishes no live adopter or provider certification.",
  }) });
});
