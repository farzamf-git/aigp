// Durable workflows e2e (mocked API): retry and cancel show the route's answer.
import { expect, test } from "@playwright/test";

// Ticket 2: durable runs with Retry and Cancel. The local API has no durable backend, so the routes are mocked.
const runs = [
  { hookup_ref: "hookup:claims-triage:dev:3", execution_arn: "arn:aws:states:us-west-2:000000000000:execution:durable:claims-triage-3", state: "FAILED" },
  { hookup_ref: "hookup:onboarding-agent:dev:1", execution_arn: "arn:aws:states:us-west-2:000000000000:execution:durable:onboarding-agent-1", state: "RUNNING" },
];

test("an Executor retries a durable run and sees the route's answer for cancel", async ({ page }, testInfo) => {
  await page.route("**/v1/execute/durable/runs?**", route => route.fulfill({ json: runs }));
  await page.route("**/v1/execute/durable/runs/*/retry", route => route.fulfill({ json: { hookup_ref: runs[0].hookup_ref, action: "retry", state_after: "RUNNING", cancelled_review_refs: [] } }));
  await page.route("**/v1/execute/durable/runs/*/cancel", route => route.fulfill({ status: 503, json: { detail: "The durable backend is not configured in this environment." } }));
  await page.goto("/temporal");
  const table = page.getByRole("table", { name: "Durable runs" });
  await expect(table.getByText("claims-triage", { exact: true })).toBeVisible();
  await expect(page.getByText("AWS Step Functions (durable port)")).toBeVisible();
  await expect(page.getByRole("button", { name: "Drain" })).toBeDisabled();
  if (testInfo.project.name === "desktop") await page.screenshot({ path: "/tmp/s171/shots/durable.png", fullPage: true });
  await page.getByRole("button", { name: `Retry ${runs[0].hookup_ref}` }).click();
  await expect(page.getByText(`retry ${runs[0].hookup_ref}: the run is now RUNNING.`)).toBeVisible();
  await page.getByRole("button", { name: `Cancel ${runs[1].hookup_ref}` }).click();
  await page.getByLabel("Cancel reason").fill("incident-1234");
  await page.getByRole("button", { name: "Cancel run" }).click();
  await expect(page.getByText("The durable backend is not configured in this environment.")).toBeVisible();
  await expect(page.getByRole("button", { name: `Cancel ${runs[1].hookup_ref}` })).toBeVisible();
});
