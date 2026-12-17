import { expect, type BrowserContext } from "@playwright/test";
import { readFileSync } from "node:fs";
import { api, login, test } from "./helpers";

function deploymentRecords(items: any[]) {
  // Aging observations can legitimately change while the operator inspects a
  // preview. Compare every stored deployment/setup/lineage field separately
  // from the four derived freshness/status fields.
  return items.map(({ freshness_seconds, health_status, runtime_status, telemetry_status, ...record }) => record);
}

test("administrator previews and removes only unused entries while deployment lineage remains protected", async ({ page, browser }) => {
  const adminFile = process.env.AIGP_CONSOLE_ADMIN_CREDENTIALS_FILE;
  if (!adminFile) throw new Error("Retention acceptance requires a separate Administrator credential file.");
  await login(page, JSON.parse(readFileSync(adminFile, "utf8")), true, "/dashboard?dashboard=maintenance");
  const context: BrowserContext = await browser.newContext({ baseURL: process.env.AIGP_CONSOLE_URL });
  const builder = await context.newPage();
  try {
    await login(builder, JSON.parse(readFileSync(process.env.AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE!, "utf8")), true, "/build");
    const system = (await api(builder, "/v1/build/systems")).body[0];
    const candidates: string[] = [];
    // Three completed, un-nominated CI outputs guarantee an eligible unused
    // entry under the existing keep-two policy. No additional agent is deployed.
    for (let index = 0; index < 3; index++) {
      const response = await api(builder, `/v1/build/systems/${encodeURIComponent(system.system_ref)}/ci-runs`,
        "POST", { source_provider_ref: "repository" });
      expect(response.status).toBe(200);
      const jobRef = response.body.job.job_ref;
      let job: any;
      await expect.poll(async () => {
        const current = await api(builder, `/v1/jobs/${encodeURIComponent(jobRef)}`);
        expect(current.status).toBe(200);
        job = current.body;
        if (job.state === "failed") throw new Error("Retention setup CI failed.");
        return job.state;
      }, { timeout: 600_000, intervals: [2000, 5000] }).toBe("succeeded");
      const candidate = (await api(builder, "/v1/build/candidates")).body.find((item: any) =>
        item.evidence_refs.some((ref: string) => job.evidence_refs.includes(ref)));
      expect(candidate.state).toBe("certified");
      expect(candidate.signature_ref).toContain(":kms:");
      candidates.push(candidate.candidate_ref);
    }
    const beforeFleet = (await api(page, "/v1/execute/fleet")).body;
    const beforeReleases = (await api(page, "/v1/releases/agents")).body;
    const preview = (await api(page, "/v1/enterprise/retention")).body;
    expect(preview.items.some((item: any) => item.ref === candidates[0] && item.disposition === "archive")).toBe(true);
    for (const ref of candidates.slice(1)) {
      expect(preview.items.find((item: any) => item.ref === ref).disposition).toBe("keep");
    }
    const protectedRefs = preview.items.filter((item: any) => item.disposition === "protected").map((item: any) => item.ref);
    expect(protectedRefs.length).toBeGreaterThan(0);
    const writes: any[] = [];
    page.on("request", request => {
      if (request.method() === "POST" && new URL(request.url()).pathname === "/v1/enterprise/retention") {
        writes.push(request.postDataJSON());
      }
    });
    await page.getByRole("button", { name: "Review unused entries", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Dependency-safe cleanup", exact: true })).toBeVisible();
    await expect(page.getByRole("row").filter({ hasText: candidates[0] })).toContainText("archive");
    await page.getByRole("button", { name: "Close cleanup preview", exact: true }).click();
    await expect(page.getByRole("heading", { name: "Dependency-safe cleanup", exact: true })).toHaveCount(0);
    expect(writes).toEqual([]);
    await page.getByRole("button", { name: "Review unused entries", exact: true }).click();
    const remove = page.getByRole("button", { name: "Remove unused entries", exact: true });
    await expect(remove).toBeEnabled();
    await remove.click();
    await expect(page.getByText("Unused entries removed. Referenced history is preserved.", { exact: true })).toBeVisible();
    expect(writes).toEqual([{ preview_digest: preview.preview_digest }]);
    const after = (await api(page, "/v1/enterprise/retention")).body;
    expect(after.archived_refs).toContain(candidates[0]);
    for (const ref of candidates.slice(1)) expect(after.archived_refs).not.toContain(ref);
    for (const ref of protectedRefs) {
      expect(after.archived_refs).not.toContain(ref);
      expect(after.items.find((item: any) => item.ref === ref).disposition).toBe("protected");
    }
    expect(deploymentRecords((await api(page, "/v1/execute/fleet")).body)).toEqual(deploymentRecords(beforeFleet));
    expect(deploymentRecords((await api(page, "/v1/releases/agents")).body)).toEqual(deploymentRecords(beforeReleases));
    test.info().annotations.push({ type: "live-retention", description: JSON.stringify({
      signed_unused_candidates_created: 3, preview_only_close_mutations: 0,
      submitted_preview_digest: preview.preview_digest,
      own_oldest_archived: true, own_newest_kept: 2,
      protected_entries_preserved: protectedRefs.length, fleet_and_agent_releases_unchanged: true,
      scope: "Real administrator preview/digest submission and server archive projections; original evidence and deployment lineage remain protected.",
    }) });
  } finally {
    await context.close();
  }
});
