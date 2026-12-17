import { describe, expect, it } from "vitest";
import type { ControlProfile } from "./api";
import type * as Wire from "./contracts.generated";
import { CONTROL_CAPABILITIES } from "./controlBuildModel";
import { addPick, currentPicks, editedManifest, evidenceRows, history, lockedItems, profileVersions, registryRows, rejectLabel, waitingApprovals } from "./controllerModel";

const profile = (version: number) => ({ profile_id: "control:hub", version, scope_ref: "organisation:hub", identity_profile_ref: "identity:strict@1", policy_profile_refs: ["policy:baseline@1"], mode: "enforce" }) as unknown as ControlProfile;
const release = (ref: string, stage: Wire.ReleaseRecord["stage"], evidence: Wire.ReleaseRecord["evidence"], updated: string, bundle = 1) =>
  ({ release_ref: ref, application_ref: `application:${ref}`, candidate_ref: `candidate:${ref}`, stage, evidence, updated_at: updated, bundle_version: bundle }) as Wire.ReleaseRecord;
const event = (ref: string, at: string) => ({ event_ref: ref, observed_at: at }) as Wire.ControlEvent;

describe("Controller overview", () => {
  it("lists history newest first and every other version as a rollback target", () => {
    expect(history([event("a", "2026-11-01T00:00:00Z"), event("b", "2026-11-03T00:00:00Z")]).map(item => item.event_ref)).toEqual(["b", "a"]);
    const { active, rollbackTargets } = profileVersions([profile(1), profile(3), profile(2)], "control:hub@3");
    expect(active?.version).toBe(3);
    expect(rollbackTargets.map(item => item.version)).toEqual([2, 1]);
  });
});

describe("Universal controls: Edit then Enforce", () => {
  const policies = CONTROL_CAPABILITIES.find(item => item.id === "policies")!, identity = CONTROL_CAPABILITIES.find(item => item.id === "identity")!;
  it("enforces the next version with only the edited capability changed", () => {
    const { manifest, error } = editedManifest([profile(1), profile(4)], profile(4), identity, JSON.stringify({ identity_profile_ref: "identity:stricter@2" }));
    expect(error).toBe("");
    expect(manifest).toMatchObject({ version: 5, identity_profile_ref: "identity:stricter@2", policy_profile_refs: ["policy:baseline@1"] });
  });
  it("refuses fields outside the tab and invalid JSON", () => {
    expect(editedManifest([profile(1)], profile(1), identity, JSON.stringify({ mode: "log_only" })).manifest).toBeUndefined();
    expect(editedManifest([profile(1)], profile(1), policies, "{").manifest).toBeUndefined();
  });
});

describe("Registry and Candidate reviews", () => {
  const records = [release("r-b", "approved", "approved", "2026-11-02T00:00:00Z", 2), release("r-a", "candidate", "pending", "2026-11-03T00:00:00Z"),
    release("r-c", "candidate", "rejected", "2026-11-01T00:00:00Z", 3), release("r-d", "candidate", "approved", "2026-11-04T00:00:00Z")];
  it("filters on any shown field and sorts either way", () => {
    expect(registryRows(records, "APPROVED", "updated_at", true).map(item => item.release_ref)).toEqual(["r-d", "r-b"]);
    expect(registryRows(records, "", "release_ref", false).map(item => item.release_ref)).toEqual(["r-a", "r-b", "r-c", "r-d"]);
    expect(registryRows(records, " ", "bundle_version", true)[0].release_ref).toBe("r-c");
  });
  it("waits only on candidates whose evidence is not rejected", () => {
    expect(waitingApprovals(records).map(item => item.release_ref)).toEqual(["r-a", "r-d"]);
  });
  it("shows the evidence items worst first and an unknown colour as red", () => {
    const item = (item_ref: string, colour: string) => ({ item_ref, kind: "evaluation", colour, cause: "c", meaning: "m" });
    const reviewed = { ...records[1], evidence_items: [item("b", "green"), item("a", "yellow"), item("c", "purple"), item("d", "red")] } as unknown as Wire.ReleaseRecord;
    const rows = evidenceRows(reviewed);
    expect(rows[0].indicator).toBe("error");
    expect(rows.find(row => row.item_ref === "c")?.indicator).toBe("error");
    expect(rows.at(-1)?.item_ref).toBe("b");
  });
  it("sends pending evidence back and rejects an accepted candidate", () => {
    expect(rejectLabel(records[1])).toBe("Send back");
    expect(rejectLabel(records[3])).toBe("Reject");
  });
});

describe("Spoke controls", () => {
  const effective = {
    models: [{ model_id: "model:claude" }], tools: [{ tool_id: "tool:search" }], mcp_servers: [{ server_id: "mcp:docs" }],
    ci_cd: { ci_required_gates: ["unit"], cd_stages: ["dev", "prod"] },
    bundle: { evaluation_refs: ["evaluation:core@1"], security_standard_refs: [], denied_iam_actions: ["iam:*"] },
  } as unknown as Wire.EffectiveControls;
  it("shows hub items as locked and the spoke's current picks", () => {
    expect(lockedItems(effective).map(item => `${item.kind}:${item.id}`)).toEqual(["CI gate:unit", "CD stage:dev", "CD stage:prod", "Evaluation:evaluation:core@1", "Denied IAM action:iam:*"]);
    expect(currentPicks(effective)).toEqual(["model:claude", "tool:search", "mcp:docs"]);
    expect(currentPicks(undefined)).toEqual([]);
  });
  it("adds a trimmed new pick and ignores blanks and repeats", () => {
    expect(addPick(["a"], " b ")).toEqual(["a", "b"]);
    expect(addPick(["a"], "a")).toEqual(["a"]);
    expect(addPick(["a"], "  ")).toEqual(["a"]);
  });
});
