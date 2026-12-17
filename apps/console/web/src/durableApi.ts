// Durable runs API client: list, retry, cancel, roll back and drain AIGP hook-up flows.
import { api, idempotentMutation } from "./api";
import type * as Wire from "./contracts.generated";

// Durable runs of one application on the durable port (Step Functions today). Retry and cancel return the route's receipt or its error verbatim.
export const durableRuns = (applicationRef: string) =>
  api<Wire.DurableRunView[]>(`/v1/execute/durable/runs?${new URLSearchParams({ application_ref: applicationRef })}`);
const runPath = (hookupRef: string, action: "retry" | "cancel") => `/v1/execute/durable/runs/${encodeURIComponent(hookupRef)}/${action}`;
// Retry or cancel one run by its hook-up ref; each is an idempotent mutation.
export const retryRun = (hookupRef: string) => idempotentMutation<Wire.ActionReceiptView>(runPath(hookupRef, "retry"), undefined);
export const cancelRun = (hookupRef: string, reason: string) => idempotentMutation<Wire.ActionReceiptView>(runPath(hookupRef, "cancel"), { reason });
// Hook-up refs are hookup:<use case>:<stage>:<attempt>.
export const useCaseOf = (hookupRef: string) => hookupRef.split(":")[1] ?? hookupRef;
// Rollback restores a stage's earlier approved kit digest as a new attempt the server assigns (above every attempt of the stage).
export const rollbackHookup = (hookupRef: string) => idempotentMutation<Wire.HookupView>(`/v1/execute/hookups/${encodeURIComponent(hookupRef)}/rollback`, undefined);
// Drain writes the DRAIN override for one use case's AIGP hook-up flows; the demo profile answers 409 DURABLE_NOT_AVAILABLE_IN_PROFILE.
export const drainFlows = (applicationRef: string, useCaseRef: string, expiresAt: string) =>
  idempotentMutation<Wire.TargetAvailabilityOverride>("/v1/execute/durable/drain",
    { application_ref: applicationRef, use_case_ref: useCaseRef, reason_code: "operator-drain", expires_at: expiresAt });
