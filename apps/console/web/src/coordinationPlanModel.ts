import type { CoordinationPlanPayload, CoordinationReview } from "./onboardingApi";
import { onboardingPrefix } from "./onboardingApi";
import { parseReviewedObject } from "./reviewedJson";

export type ReviewScope = { ref: string; applicationRef: string; environmentRef: string };
export type ReviewAvailability = "current" | "expired" | "unavailable";

/** A display gate, not an owner grant. The server rechecks the persisted proof. */
export function coordinationReviewAvailability(
  review: CoordinationReview | null | undefined, reference: string, scope: ReviewScope, now: number,
): ReviewAvailability {
  if (!review || review.ref !== reference || review.scope_ref !== scope.ref) return "unavailable";
  const evidence = review.owner_evidence, binding = evidence?.acceptance_binding;
  if (!evidence || !binding || binding.domain !== "application-acceptance"
    || evidence.scope_ref !== scope.ref || binding.scope_ref !== scope.ref
    || binding.application_ref !== scope.applicationRef || binding.environment !== scope.environmentRef
    || evidence.effect_class !== "application-acceptance" || evidence.original_outcome !== "unresolved"
    || !evidence.classification_verified || !evidence.financial_obligations_preserved
    || !evidence.legacy_records_preserved || !evidence.old_dispatch_excluded
    || !evidence.participating_writers_excluded
    || !/^sha256:[a-f0-9]{64}$/.test(review.review_digest)) return "unavailable";
  const observed = Date.parse(evidence.observed_at), expires = Date.parse(evidence.expires_at);
  if (!Number.isFinite(now) || !Number.isFinite(observed) || !Number.isFinite(expires)
    || observed > now || expires <= observed || expires - observed > 300_000) return "unavailable";
  return expires <= now ? "expired" : "current";
}

export function onboardingPlanRequest(
  application: string, environment: string, text: string, reference: string,
  review: CoordinationReview | null, scope: ReviewScope, now: number,
): { path: string; payload: Record<string, unknown> | CoordinationPlanPayload } {
  const prefix = onboardingPrefix(application, environment), payload = parseReviewedObject(text);
  if (!reference) return { path: `${prefix}/plans`, payload };
  if (coordinationReviewAvailability(review, reference, scope, now) !== "current")
    throw new Error("Load a current shared-resource review for this application and environment.");
  if (Object.keys(payload).some(key => !["purpose", "subject", "allow_removals", "allow_replacements"].includes(key)))
    throw new Error("The selected review is supplied separately. Keep only the reviewed plan intent fields.");
  const subject = payload.subject;
  if (payload.purpose !== "activation" || !subject || typeof subject !== "object" || Array.isArray(subject))
    throw new Error("A shared-resource review can be selected only for an activation snapshot.");
  const snapshot = subject as Record<string, unknown>;
  if (snapshot.kind !== "effective-binding-snapshot"
    || Object.keys(snapshot).some(key => !["kind", "snapshot_ref", "snapshot_digest"].includes(key))
    || typeof snapshot.snapshot_ref !== "string" || !snapshot.snapshot_ref.trim()
    || typeof snapshot.snapshot_digest !== "string" || !/^sha256:[a-f0-9]{64}$/.test(snapshot.snapshot_digest)
    || (payload.allow_removals !== undefined && payload.allow_removals !== false)
    || (payload.allow_replacements !== undefined && payload.allow_replacements !== false))
    throw new Error("Select an exact validated snapshot without removals or replacements.");
  const coordinated: CoordinationPlanPayload = {
    purpose: "activation", subject: { kind: "effective-binding-snapshot", snapshot_ref: snapshot.snapshot_ref,
      snapshot_digest: snapshot.snapshot_digest },
    allow_removals: false, allow_replacements: false, coordination_review_ref: reference,
  };
  return { path: `${prefix}/coordination/plans`, payload: coordinated };
}
