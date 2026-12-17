// Controller section calls (plan WP CON-4): the CTL-1 to CTL-4 routes and the Control helper agents, no new endpoints.
import { api, ApiError, type ControlDraft, type ControlProfile } from "./api";
import type * as Wire from "./contracts.generated";

const q = encodeURIComponent;
const post = <T>(path: string, body: unknown) => api<T>(path, { method: "POST", body: JSON.stringify(body) });

// The scope's control event history.
export const controlEvents = (scope: string) => api<Wire.ControlEvent[]>(`/v1/control/events?scope_ref=${q(scope)}`);
// A scope with no published bundle answers 404; local Consoles publish none. Null means "no head yet" (version 0).
export async function bundleHead(scope: string): Promise<Wire.ControlBundleHead | null> {
  try { return await api<Wire.ControlBundleHead>(`/v1/control/bundles/head?scope_ref=${q(scope)}`); }
  catch (error) { if (error instanceof ApiError && error.status === 404) return null; throw error; }
}
// The head's signed bundle and catalog (read by its pins); null when the scope has no published bundle.
export async function bundleContent(scope: string): Promise<Wire.BundleContent | null> {
  try { return await api<Wire.BundleContent>(`/v1/control/bundles/content?scope_ref=${q(scope)}`); }
  catch (error) { if (error instanceof ApiError && error.status === 404) return null; throw error; }
}
// Exists, missing or not-checked per ARN (read only, at most 20 per call).
export const arnChecks = (arns: string[]) => post<Wire.ArnCheck[]>("/v1/control/arn-checks", { arns });
// Roll a scope back to an earlier control profile.
export const rollback = (profileRef: string, scope: string) =>
  post<Wire.ControlActivation>(`/v1/control/profiles/${q(profileRef)}/rollback`, { scope_ref: scope });
// Edit then Enforce: a new profile version as a draft, then its activation on the head it was edited on (409 if moved).
export async function enforce(manifest: ControlProfile, expectedHeadVersion: number) {
  const draft = await post<ControlDraft>("/v1/control/drafts", manifest);
  return post<Wire.ControlActivation>(`/v1/control/drafts/${q(draft.draft_ref)}/activate`,
    { expected_digest: draft.effective_digest, expected_head_version: expectedHeadVersion });
}

// Release records for a scope, and the evidence and release approvals, each bound to the version shown (409 if it moved).
export const releases = (scope: string) => api<Wire.ReleaseRecord[]>(`/v1/control/releases?scope_ref=${q(scope)}`);
export const approveEvidence = (release: Wire.ReleaseRecord) =>
  post<Wire.ReleaseRecord>(`/v1/control/releases/${q(release.release_ref)}/evidence/approve`, { expected_version: release.version });
export const approveRelease = (release: Wire.ReleaseRecord) =>
  post<Wire.ReleaseRecord>(`/v1/control/releases/${q(release.release_ref)}/approve`, { expected_version: release.version });
// Reject a release with a reason, bound to the version shown.
export const rejectRelease = (release: Wire.ReleaseRecord, reason: string) =>
  post<Wire.ReleaseRecord>(`/v1/control/releases/${q(release.release_ref)}/reject`, { expected_version: release.version, reason });

// One spoke, its effective controls, and creating a spoke.
export const spoke = (id: string) => api<Wire.SpokeRecord>(`/v1/spokes/${q(id)}`);
export const effectiveSpoke = (id: string) => api<Wire.EffectiveControls>(`/v1/spokes/${q(id)}/effective`);
export const createSpoke = (request: Wire.SpokeRequest) => post<Wire.SpokeRecord>("/v1/spokes", request);
// Confirm: the server runs the deterministic contradiction check before any write and refuses with its findings (422). rules: the spoke's rule fields; omitted keeps its current rules.
export const publishSpoke = (id: string, hub: Wire.ControlBundleHead, picks: string[], rules?: Wire.ControlBundle_Input_3705bea2a3042441) =>
  post<Wire.ControlBundleHead>(`/v1/spokes/${q(id)}/bundle`, {
    expected_hub_ref: hub.bundle_ref, ...(rules ? { rules } : {}),
    // The publisher re-binds bundle_ref and bundle_digest to the new spoke bundle.
    catalog: { bundle_ref: hub.bundle_ref, bundle_digest: hub.bundle_digest, level: "spoke", picks },
  });

// The Control helper agents (HelperAgentRequest -> Proposal): advisory, read only, scoped to the Control persona.
const helper = (path: string) => (scope: string, question: string) => post<Wire.Proposal>(path, { persona: "control", scope_ref: scope, question });
// Policy Drafting, Contradiction Check and Evidence Review agents.
export const policyDrafting = helper("/v1/control/policy-drafting");
export const contradictionCheck = helper("/v1/control/drafts/contradiction-check");
export const evidenceReview = helper("/v1/control/releases/evidence-review");
