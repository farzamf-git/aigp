import { api, idempotentMutation } from "./api";

import type * as Wire from "./contracts.generated";

export type RecordHeader = Pick<Wire.OnboardingDraft, "ref" | "scope_ref" | "revision" | "created_at" | "created_by_ref" | "updated_at" | "updated_by_ref">;
export type AllocationPolicy = Wire.AllocationPolicy;
export type Registration = Wire.ApplicationRegistration;
export type Binding = Wire.EnvironmentBinding;
export type BindingView = Wire.BindingSummary;
export type DraftValues = Wire.DraftCreatePayload;
export type Draft = Wire.OnboardingDraft;
export type PlanView = Wire.PlanProjection;
export type OperationView = Wire.OperationProjection;
export type CoordinationReview = Wire.CoordinationReview;
export type CoordinationPlanPayload = Wire.CoordinationPlanCreatePayload;

export function onboardingPrefix(application: string, environment: string) {
  if (!/^application:[A-Za-z0-9_.:-]+$/.test(application) || !/^environment:[A-Za-z0-9_.:-]+$/.test(environment))
    throw new Error("Select an allocated application and its canonical environment.");
  return `/v1/onboarding/applications/${encodeURIComponent(application)}/environments/${encodeURIComponent(environment)}`;
}
export const allocationPolicies = () => api<Wire.OnboardingPage_AllocationPolicy_>("/v1/onboarding/allocation-policies");
export const binding = (application: string, environment: string) => api<BindingView>(onboardingPrefix(application, environment));
export const plan = (application: string, environment: string, ref: string) =>
  api<PlanView>(`${onboardingPrefix(application, environment)}/plans/${encodeURIComponent(ref)}`);
export const operation = (application: string, environment: string, ref: string) =>
  api<OperationView>(`${onboardingPrefix(application, environment)}/operations/${encodeURIComponent(ref)}`);
export const coordinationReview = (application: string, environment: string, ref: string) =>
  api<CoordinationReview>(`${onboardingPrefix(application, environment)}/coordination/reviews/${encodeURIComponent(ref)}`);
export function command<T>(path: string, revision: number, payload: unknown, subjectRef?: string, method: "POST" | "PUT" | "PATCH" = "POST") {
  if (!Number.isSafeInteger(revision) || revision < 0) throw new Error("Reload the current record revision.");
  return idempotentMutation<T>(path, {
    schema_version: "aigp.onboarding.v1",
    expected_revision: revision,
    ...(subjectRef ? { subject_ref: subjectRef } : {}),
    payload,
  }, undefined, method);
}
