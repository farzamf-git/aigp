import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test("bookmarked plane routes and scoped lifecycle work", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: /Authorized scope Reference application/ })).toBeVisible();
  await page.goto("/control");
  await expect(page.getByRole("heading", { name: "Control profiles", exact: true })).toBeVisible();
  await page.goto("/build");
  await expect(page.getByRole("heading", { name: "Build a system" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Universal controls (locked)", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Use case and delivery", exact: true }).click();
  await page.getByRole("textbox", { name: "Use case", exact: true }).fill("Controlled reference digest");
  await page.getByRole("textbox", { name: "Accountable owner", exact: true }).fill("owner:local-browser-check");
  await page.getByRole("button", { name: "Apply delivery setup", exact: true }).click();
  await expect(page.getByText("Delivery setup applied.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Compose", exact: true }).click();
  await expect(page.getByRole("button", { name: "Submit to CI" })).toBeEnabled();
  await expect(page.getByRole("button", { name: /^(Prepare deployment|Approve exact plan|Execute approved plan|Promote candidate)$/ })).toHaveCount(0);
  await page.goto("/execute");
  await expect(page.getByRole("heading", { name: "Agent execution" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Prepare deployment" })).toBeDisabled();
  await page.reload();
  await expect(page.getByRole("heading", { name: "Agent execution" })).toBeVisible();
});

test("the shared shell fits its viewport", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Assistant", exact: true })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
});

test("every reference Console route passes serious and critical accessibility checks at 320px", async ({ page }) => {
  test.setTimeout(120_000);
  await page.setViewportSize({ width: 320, height: 800 });
  const routes = [
    ["/", "Assistant"],
    ["/dashboard", "Dashboards"],
    ["/dashboard?dashboard=health", "Dashboards"],
    ["/dashboard?dashboard=finops", "Dashboards"],
    ["/dashboard?dashboard=models", "Dashboards"],
    ["/control", "Control profiles"],
    ["/control?view=configure", "Control profiles"],
    ["/build", "Build a system"],
    ["/build?stage=compose", "Build a system"],
    ["/build?stage=bundle", "Build a system"],
    ["/execute", "Agent execution"],
    ["/fleet", "Dashboards"],
    ["/observability", "Observability"],
    ["/hitl", "Human review"],
    ["/releases", "Releases"],
    ["/releases?view=agents", "Releases"],
    ["/releases?view=harnesses", "Releases"],
  ];
  const writes: string[] = [];
  page.on("request", request => {
    if (new URL(request.url()).pathname.startsWith("/v1/") && request.method() !== "GET")
      writes.push(`${request.method()} ${new URL(request.url()).pathname}`);
  });
  for (const [route, heading] of routes) {
    await page.goto(route);
    await expect(page.getByRole("heading", { name: heading, level: 1, exact: true })).toBeVisible();
    await page.waitForLoadState("networkidle");
    const result = await new AxeBuilder({ page }).analyze();
    expect(result.violations.filter(item => ["serious", "critical"].includes(item.impact ?? "")), route).toEqual([]);
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth), route).toBeLessThanOrEqual(1);
    test.info().annotations.push({ type: "reference-a11y-320", description: `${route}: no serious or critical violations` });
  }
  expect(writes).toEqual([]);
});
