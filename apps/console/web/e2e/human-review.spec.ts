// Human review e2e (mocked API): the queue shows waiting time and source.
import { expect, test } from "@playwright/test";

// Human review queue: waiting time and source, with the queue route mocked.
test("the human review queue shows how long each review has waited and its source", async ({ page }, testInfo) => {
  const created = new Date(Date.now() - 12 * 60_000).toISOString();
  await page.route("**/v1/operations/hitl?**", route => route.fulfill({ json: [{
    can_decide: true, digest: "sha256:" + "c".repeat(64), escalation: false, expired: false, lineage_refs: [], resolution_status: "available",
    review: { review_ref: "hitl:7c1", task_type: "Refund above the auto limit", state: "pending", assigned_to_ref: null, created_at: created,
      expires_at: null, payload_ref: "run:onboarding-agent/a21", scope_ref: "application:reference" },
  }] }));
  await page.goto("/hitl");
  const table = page.getByRole("table").first();
  await expect(table).toContainText("12 min");
  await expect(table).toContainText("run:onboarding-agent/a21");
  if (testInfo.project.name === "desktop") await page.screenshot({ path: "/tmp/s171/shots/human-review.png", fullPage: true });
});
