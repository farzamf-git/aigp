import { beforeEach, describe, expect, it, vi } from "vitest";
import { configureMutationIdentity, configureTokenProvider } from "./api";
import { coordinationReview, type CoordinationReview } from "./onboardingApi";
import { coordinationReviewAvailability, onboardingPlanRequest } from "./coordinationPlanModel";

const now = Date.parse("2026-10-25T12:00:00Z"), digest = "sha256:" + "a".repeat(64);
const scope = { ref: "application-environment:example-production", applicationRef: "application:example", environmentRef: "environment:production" };
const reference = "coordination-review:exact";
function savedReview(): CoordinationReview {
  return {
    ref: reference, scope_ref: scope.ref, review_digest: digest,
    owner_evidence: {
      acceptance_binding: { domain: "application-acceptance", scope_ref: scope.ref,
        application_ref: scope.applicationRef, environment: scope.environmentRef },
      scope_ref: scope.ref, effect_class: "application-acceptance", original_outcome: "unresolved",
      classification_verified: true, financial_obligations_preserved: true, legacy_records_preserved: true,
      old_dispatch_excluded: true, participating_writers_excluded: true,
      observed_at: "2026-10-25T11:59:00Z", expires_at: "2026-10-25T12:04:00Z",
    },
  } as CoordinationReview;
}
const intent = () => ({ purpose: "activation", subject: { kind: "effective-binding-snapshot", snapshot_ref: "snapshot:exact", snapshot_digest: digest },
  allow_removals: false, allow_replacements: false });
const request = (payload = intent(), ref = reference, review: CoordinationReview | null = savedReview()) =>
  onboardingPlanRequest(scope.applicationRef, scope.environmentRef, JSON.stringify(payload), ref, review, scope, now);

beforeEach(() => {
  configureTokenProvider(async () => "controlled-session");
  configureMutationIdentity("principal:operator");
  vi.unstubAllGlobals();
});
describe("optional persisted shared-resource review selection", () => {
  it("keeps the normal endpoint and exact original intent when there is no selection", () => {
    expect(request(intent(), "", null)).toEqual({
      path: "/v1/onboarding/applications/application%3Aexample/environments/environment%3Aproduction/plans", payload: intent(),
    });
  });
  it("sends only a generated typed activation intent and the separately selected exact reference", () => {
    const result = request();
    expect(result.path).toMatch(/\/coordination\/plans$/);
    expect(result.payload).toEqual({ ...intent(), coordination_review_ref: reference });
    expect(Object.keys(result.payload).sort()).toEqual(["allow_removals", "allow_replacements", "coordination_review_ref", "purpose", "subject"]);
  });
  it.each(["owner_grant", "owner_evidence", "coordination_review_ref", "acceptance_binding", "read_set"])(
    "rejects attempts to insert %s through the plan editor", field => {
      expect(() => request({ ...intent(), [field]: "forged" })).toThrow(/separately/);
    },
  );
  it("never silently falls back to ordinary planning for an unloaded, mismatched or expired selection", () => {
    for (const review of [null, { ...savedReview(), ref: "coordination-review:other" },
      { ...savedReview(), scope_ref: "application-environment:other" }]) {
      expect(() => request(intent(), reference, review)).toThrow(/current shared-resource review/);
    }
    const expired = savedReview();
    expired.owner_evidence.expires_at = "2026-10-25T12:00:00Z";
    expect(coordinationReviewAvailability(expired, reference, scope, now)).toBe("expired");
    expect(() => request(intent(), reference, expired)).toThrow(/current shared-resource review/);
  });
  it.each(["application_ref", "environment", "scope_ref"] as const)("rejects a foreign acceptance %s", field => {
    const review = savedReview();
    review.owner_evidence.acceptance_binding[field] = "foreign";
    expect(coordinationReviewAvailability(review, reference, scope, now)).toBe("unavailable");
  });
  it("fails closed for unresolved proof flags, malformed dates, future evidence and excessive lifetime", () => {
    const review = savedReview();
    review.owner_evidence.old_dispatch_excluded = false;
    expect(coordinationReviewAvailability(review, reference, scope, now)).toBe("unavailable");
    for (const [observed_at, expires_at] of [
      ["invalid", "2026-10-25T12:04:00Z"], ["2026-10-25T12:01:00Z", "2026-10-25T12:04:00Z"],
      ["2026-10-25T11:59:00Z", "2026-10-25T12:05:00Z"],
    ]) {
      const value = savedReview();
      Object.assign(value.owner_evidence, { observed_at, expires_at });
      expect(coordinationReviewAvailability(value, reference, scope, now)).toBe("unavailable");
    }
  });
  it("allows only an exact activation snapshot without destructive intent", () => {
    expect(() => request({ ...intent(), allow_removals: true })).toThrow(/without removals/);
    expect(() => request({ ...intent(), allow_replacements: true })).toThrow(/without removals/);
    expect(() => request({ ...intent(), purpose: "registration" })).toThrow(/only for an activation/);
    expect(() => request({ ...intent(), subject: { ...intent().subject, snapshot_digest: "wrong" } })).toThrow(/exact validated/);
  });
  it("reads only the selected canonical scoped reference with the current authenticated session", async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify(savedReview())));
    vi.stubGlobal("fetch", fetcher);
    await coordinationReview(scope.applicationRef, scope.environmentRef, "coordination-review:exact+/");
    expect(fetcher.mock.calls[0][0]).toBe("/v1/onboarding/applications/application%3Aexample/environments/environment%3Aproduction/coordination/reviews/coordination-review%3Aexact%2B%2F");
    expect(fetcher.mock.calls[0][1].headers.Authorization).toBe("Bearer controlled-session");
    expect(fetcher.mock.calls[0][1].method).toBeUndefined();
  });
});
