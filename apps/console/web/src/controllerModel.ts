// Pure models behind the Controller sections (plan WP CON-4); the screens only render them.
import type { ControlProfile } from "./api";
import type * as Wire from "./contracts.generated";
import { capabilityPatch, type ControlCapability } from "./controlBuildModel";

export const byNewest = (left: Wire.ControlEvent, right: Wire.ControlEvent) => right.observed_at.localeCompare(left.observed_at);
export const history = (events: Wire.ControlEvent[]) => [...events].sort(byNewest);

// The active profile, and every other version of it in the scope, newest first: the rollback targets.
export function profileVersions(profiles: ControlProfile[], activeRef: string | undefined) {
  const active = profiles.find(item => `${item.profile_id}@${item.version}` === activeRef);
  const versions = profiles.filter(item => !active || item.profile_id === active.profile_id).sort((left, right) => right.version - left.version);
  return { active, rollbackTargets: versions.filter(item => item !== active) };
}

// Edit then Enforce on one capability: the active profile with that capability's patch, as the next version.
export function editedManifest(profiles: ControlProfile[], active: ControlProfile, capability: ControlCapability, text: string): { manifest?: ControlProfile; error: string } {
  const { patch, error } = capabilityPatch(text, capability);
  if (!patch) return { error };
  const version = Math.max(...profiles.filter(item => item.profile_id === active.profile_id).map(item => item.version)) + 1;
  return { manifest: { ...active, ...patch, version } as ControlProfile, error: "" };
}

// Candidate reviews: releases the Controller still has to decide (evidence, then the candidate).
export const waitingApprovals = (records: Wire.ReleaseRecord[]) => records.filter(item => item.stage === "candidate" && item.evidence !== "rejected");

// T7.9: the evidence items as the Controller sees them, worst first, with the indicator each colour shows. Advisory:
// nothing here decides; an item with an unknown colour shows as red (fail closed).
const COLOUR_RANK = { red: 0, yellow: 1, green: 2 } as const;
const INDICATOR = { red: "error", yellow: "warning", green: "success" } as const;
export function evidenceRows(release: Wire.ReleaseRecord) {
  return [...release.evidence_items]
    .map(item => { const colour = item.colour in COLOUR_RANK ? item.colour : "red"; return { ...item, colour, indicator: INDICATOR[colour] }; })
    .sort((left, right) => COLOUR_RANK[left.colour] - COLOUR_RANK[right.colour] || left.item_ref.localeCompare(right.item_ref));
}
// Pending evidence goes back to Build; accepted evidence rejects the candidate.
export const rejectLabel = (release: Wire.ReleaseRecord) => release.evidence === "pending" ? "Send back" : "Reject";

export type RegistrySort = "updated_at" | "release_ref" | "stage" | "bundle_version";
export function registryRows(records: Wire.ReleaseRecord[], filter: string, sort: RegistrySort, descending: boolean) {
  const needle = filter.trim().toLowerCase();
  const rows = records.filter(item => !needle || [item.release_ref, item.application_ref, item.candidate_ref, item.stage, item.evidence]
    .some(value => value.toLowerCase().includes(needle)));
  const sign = descending ? -1 : 1;
  return rows.sort((left, right) => sign * (sort === "bundle_version" ? left.bundle_version - right.bundle_version : String(left[sort]).localeCompare(String(right[sort]))));
}

// Spoke controls: the hub items a spoke inherits (locked: it may not drop them) and its current picks from the hub.
export function lockedItems(effective: Wire.EffectiveControls) {
  return [
    ...effective.ci_cd.ci_required_gates.map(id => ({ kind: "CI gate", id: String(id) })),
    ...effective.ci_cd.cd_stages.map(id => ({ kind: "CD stage", id })),
    ...effective.bundle.evaluation_refs.map(id => ({ kind: "Evaluation", id })),
    ...effective.bundle.security_standard_refs.map(id => ({ kind: "Security standard", id })),
    ...effective.bundle.denied_iam_actions.map(id => ({ kind: "Denied IAM action", id })),
  ];
}
export const currentPicks = (effective: Wire.EffectiveControls | undefined) => effective ? [
  ...effective.models.map(item => item.model_id), ...effective.tools.map(item => item.tool_id), ...effective.mcp_servers.map(item => item.server_id),
] : [];
// Add one hub ID to the picks; blank and repeated IDs are no change.
export function addPick(picks: string[], id: string) {
  const value = id.trim();
  return value && !picks.includes(value) ? [...picks, value] : picks;
}
