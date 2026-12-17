// Executor e2e (mocked API): pause and restore from the Deploy lifecycle, URL-selected sections, shared platform status.
import { expect, test } from "@playwright/test";

// CON-5 Isolated rung: pause and restore through the local API's override records (no Gateway document in development).
test("an Executor pauses a use case from the Deploy lifecycle and restores it", async ({ page }, testInfo) => {
  test.skip(testInfo.project.name !== "desktop", "One project writes the shared local override record.");
  await page.goto("/execute?view=lifecycle&lifecycle=executing");
  const state = page.getByLabel("Traffic state");
  await expect(state).toHaveText("Serving");
  await page.getByRole("button", { name: "Pause traffic", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByRole("radio", { name: "Disable route" })).toBeVisible();
  await dialog.getByRole("button", { name: "Pause traffic", exact: true }).click();
  await expect(state).toHaveText("Paused");
  await expect(page.getByText("Local development: the pause is recorded here only.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Restore traffic", exact: true }).click();
  await expect(state).toHaveText("Serving");
  await expect(page.getByRole("table", { name: "Active pauses" }).getByText("No pause is active.", { exact: false })).toBeVisible();
});

test("the Executor sections open from the URL", async ({ page }) => {
  await page.goto("/execute?view=overview");
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByText("Pinned bundles", { exact: true })).toBeVisible();
  await page.getByRole("tab", { name: "Execute spoke" }).click();
  await expect(page).toHaveURL(/view=spoke/);
  await page.getByRole("tab", { name: "Durable workflows" }).click();
  await expect(page.getByRole("link", { name: "Open durable workflows" })).toBeVisible();
});

test("Execute universal shows the shared platform status and the interventions", async ({ page }, testInfo) => {
  await page.goto("/execute?view=universal");
  await expect(page.getByRole("tab", { name: "Shared platform and hub policies" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByText("it has no deploy action", { exact: false })).toBeVisible();
  await expect(page.getByRole("button", { name: /deploy/i })).toHaveCount(0);
  if (testInfo.project.name === "desktop") await page.screenshot({ path: "/tmp/s171/shots/execute-universal-shared.png", fullPage: true });
  await page.getByRole("tab", { name: "Enforcement and interventions" }).click();
  await expect(page).toHaveURL(/part=enforce/);
  await expect(page.getByLabel("Traffic state")).toBeVisible();
  await expect(page.getByRole("button", { name: "Pause traffic", exact: true })).toBeVisible();
  if (testInfo.project.name === "desktop") await page.screenshot({ path: "/tmp/s171/shots/execute-universal-enforce.png", fullPage: true });
});
