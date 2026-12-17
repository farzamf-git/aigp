// Executor telemetry e2e (mocked API): planned views and sink subscriptions.
import { expect, test } from "@playwright/test";

// Execute > Overview: telemetry views and their sink subscriptions, with the plan route mocked.
test("the Executor overview shows the planned views and sink subscriptions and creates the views", async ({ page }, testInfo) => {
  const digest = "sha256:" + "b".repeat(64);
  await page.route("**/v1/execute/telemetry-views", async route => {
    if (route.request().method() === "POST") {
      expect(route.request().postDataJSON()).toEqual({ expected_digest: digest });
      return route.fulfill({ json: { digest, dashboards: ["aigp-lob-retail"], links: [{ label: "aigp-lob-retail", url: "https://console.aws.amazon.com/cloudwatch/home#dashboards/dashboard/aigp-lob-retail", kind: "dashboard" }] } });
    }
    return route.fulfill({ json: { digest, subscription_status: "planned-only", subscription_reason: "No approved sink is configured for this Console.",
      dashboards: [{ name: "aigp-lob-retail", lob: "retail", application_ref: null, body: {} }],
      subscriptions: [{ application_ref: "application:reference", log_group_prefix: "/aws/bedrock-agentcore/runtimes/reference", filter_name: "aigp-sink-reference" }] } });
  });
  await page.goto("/execute?view=overview");
  await expect(page.getByRole("heading", { name: "Telemetry to sinks" })).toBeVisible();
  const sinks = page.getByRole("table", { name: "Sink subscriptions" });
  await expect(sinks).toContainText("aigp-sink-reference");
  await expect(sinks).toContainText("Planned only");
  await expect(page.getByText("Planned only: No approved sink is configured", { exact: false })).toBeVisible();
  if (testInfo.project.name === "desktop") await page.screenshot({ path: "/tmp/s171/shots/execute-overview-telemetry.png", fullPage: true });
  await page.getByRole("button", { name: "Create the views" }).click();
  await expect(page.getByText("1 views created")).toBeVisible();
});
