// Console API client: typed wrappers for the /v1 routes, plus the request admission, token and idempotency rules every call
// shares, so auth headers, session changes and error text have one owner.
import type * as Wire from "./contracts.generated";
import { insightUrl, type EnterpriseInsights } from "./enterpriseInsightsModel";
import { RequestAdmission, RequestAdmissionError } from "./requestAdmission";
export type { EnterpriseInsights } from "./enterpriseInsightsModel";
// Wire aliases the screens import by short name.
export type ScopeRef = Wire.ScopeRef | Wire.AllocatedScopeRef;
export type ControlProfile = Wire.ControlProfileManifest;
export type ControlDraft = Wire.ControlDraft;
export type ControlSimulation = Wire.ControlSimulation;
export type AgentBinding = Wire.AgentBinding;
export type SystemEdge = Wire.SystemEdge;
export type AgenticSystem = Wire.AgenticSystemManifest;
export type ReleaseCandidate = Wire.ReleaseCandidate;
export type Promotion = Wire.PromotionProjection;
export type ConsoleJob = Wire.ConsoleJob;

let tokenProvider: () => Promise<string | null> = async () => null;
let mutationIdentity = "local-development";
const fallbackPending = new Map<string, string>();
let requestEpoch = 0;
const requestAdmission = new RequestAdmission();
// Drop every queued or in-flight request admitted under the old session (sign-out, token or identity change).
export function invalidateSessionRequests() {
  requestEpoch++;
  requestAdmission.invalidate();
}
// Set the identity that keys pending idempotent mutations; a new identity invalidates older requests.
export function configureMutationIdentity(identity: string) {
  if (identity !== mutationIdentity) invalidateSessionRequests();
  mutationIdentity = identity;
}
// Forget every stored pending mutation key (on sign-out), in memory and in sessionStorage.
export function clearPendingMutations() {
  fallbackPending.clear();
  if (typeof sessionStorage !== "undefined") {
    Object.keys(sessionStorage).filter(key => key.startsWith("aigp.console.pending:")).forEach(key => sessionStorage.removeItem(key));
  }
}
// An API refusal or failure with the HTTP status and the reader-facing message built from the reply detail.
export class ApiError extends Error {
  constructor(message: string, readonly status: number) { super(message); }
}
// Set the bearer token source for every later request; older requests are invalidated.
export function configureTokenProvider(provider: () => Promise<string | null>) {
  invalidateSessionRequests();
  tokenProvider = provider;
}
function requestOrigin() {
  const epoch = requestEpoch;
  return () => epoch === requestEpoch;
}
function currentRequest(current: () => boolean, signal?: AbortSignal) {
  signal?.throwIfAborted();
  if (!current()) throw new RequestAdmissionError("Your session changed. Sign in and try again.");
}
async function requestHeaders(): Promise<Record<string, string>> {
  const bearerToken = await tokenProvider();
  if (bearerToken) {
    return {
      Authorization: `Bearer ${bearerToken}`,
      "Content-Type": "application/json"
    };
  }
  if (import.meta.env.DEV) {
    return {
      "Content-Type": "application/json",
      "X-AIGP-Subject": "operator:console",
      "X-AIGP-Actions": "*",
      "X-AIGP-Scopes": "*"
    };
  }
  return { "Content-Type": "application/json" };
}
async function admittedHeaders(init?: HeadersInit): Promise<Record<string, string>> {
  const custom = Object.fromEntries(new Headers(init).entries());
  // Resolve principal credentials at dispatch, including requests that waited.
  for (const name of ["authorization", "x-aigp-subject", "x-aigp-actions", "x-aigp-scopes"]) delete custom[name];
  const current = await requestHeaders();
  if (custom["content-type"]) {
    current["Content-Type"] = custom["content-type"];
    delete custom["content-type"];
  }
  return { ...custom, ...current };
}

// Call a /v1 route through request admission and return its JSON reply; a non-2xx reply throws ApiError.
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  return apiFromOrigin<T>(path, init, requestOrigin());
}
function apiFromOrigin<T>(path: string, init: RequestInit | undefined, current: () => boolean): Promise<T> {
  return requestAdmission.run(async signal => {
    const headers = await admittedHeaders(init?.headers);
    currentRequest(current, signal);
    const response = await fetch(path, { ...init, signal, headers });
    if (!response.ok) {
      const body = await response.json().catch(() => null);
      currentRequest(current, signal);
      const detail = body?.detail;
      // Refusals with findings (the spoke contradiction gate, catalog checks) show every finding.
      const findings = Array.isArray(detail?.findings) ? detail.findings.map((item: { path: string; reason: string }) => `${item.path}: ${item.reason}`).join("; ") : "";
      const reasons = Array.isArray(detail?.reasons) ? `${detail.message ?? "Refused"}: ${detail.reasons.join("; ")}` : "";
      const validation = Array.isArray(detail) ? detail.map(item => `${(item.loc ?? []).filter((part: string) => part !== "body").join(".") || "Manifest"}: ${item.msg}`).join("; ") : "";
      throw new ApiError(typeof detail === "string" ? detail : (reasons || detail?.message) ?? (findings || validation || (response.status === 403 ? "You do not have permission for this action or scope." : response.status === 429 ? "Too many requests. Wait briefly and try again." : `Request failed (${response.status}). Try again.`)), response.status);
    }
    const result = (await response.json()) as T;
    currentRequest(current, signal);
    return result;
  }, current, init?.signal ?? undefined);
}

// Read a generated onboarding artifact and return its text only if its size and SHA-256 match the reviewed descriptor.
export async function compiledArtifact(path: string, descriptor: { digest: string; size_bytes: number }, signal?: AbortSignal): Promise<string> {
  const current = requestOrigin();
  const { digest: expectedDigest, size_bytes: expectedSize } = descriptor;
  if (!path.startsWith("/v1/onboarding/applications/") || !/^sha256:[0-9a-f]{64}$/.test(expectedDigest)
    || !Number.isSafeInteger(expectedSize) || expectedSize < 0 || expectedSize > 4_194_304)
    throw new Error("The generated artifact descriptor is invalid or exceeds 4 MiB.");
  return requestAdmission.run(async admittedSignal => {
    const headers = await requestHeaders();
    currentRequest(current, admittedSignal);
    const response = await fetch(path, { headers, redirect: "error", signal: admittedSignal });
    if (!response.ok) throw new ApiError("The generated artifact could not be read with your current access.", response.status);
    if (!response.body) throw new Error("The generated artifact has no readable body.");
    const reader = response.body.getReader(), bytes = new Uint8Array(expectedSize);
    let size = 0;
    try {
      while (true) {
        const chunk = await reader.read();
        currentRequest(current, admittedSignal);
        if (chunk.done) break;
        size += chunk.value.byteLength;
        if (size > expectedSize) throw new Error("The generated artifact exceeds its reviewed size.");
        bytes.set(chunk.value, size - chunk.value.byteLength);
      }
    } finally {
      await reader.cancel();
    }
    if (size !== expectedSize) throw new Error("The generated artifact differs from its reviewed size.");
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), byte => byte.toString(16).padStart(2, "0")).join("");
    if (`sha256:${digest}` !== expectedDigest) throw new Error("The generated artifact differs from its reviewed digest.");
    currentRequest(current, admittedSignal);
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  }, current, signal);
}

// Send a mutation with an Idempotency-Key that survives reload, so a retry after an unconfirmed send replays the same key.
export async function idempotentMutation<T>(path: string, body: unknown, snapshot?: unknown, method: "POST" | "PUT" | "PATCH" = "POST"): Promise<T> {
  const current = requestOrigin();
  const serializedBody = JSON.stringify(body);
  const capturedBody: unknown = serializedBody === undefined ? undefined : JSON.parse(serializedBody);
  // Retain only a UUID under a hashed request/identity fingerprint. Never store
  // tokens or input payloads. Unconfirmed delivery survives reload and renewal.
  const fingerprint = new TextEncoder().encode(JSON.stringify(method === "POST"
    ? [mutationIdentity, path, capturedBody, snapshot]
    : [mutationIdentity, method, path, capturedBody, snapshot]));
  const digest = await crypto.subtle.digest("SHA-256", fingerprint);
  currentRequest(current);
  const storageRef = "aigp.console.pending:" + Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
  const pending = typeof sessionStorage === "undefined" ? fallbackPending.get(storageRef) : sessionStorage.getItem(storageRef);
  const key = pending || crypto.randomUUID();
  const forget = () => {
    fallbackPending.delete(storageRef);
    if (typeof sessionStorage !== "undefined") sessionStorage.removeItem(storageRef);
  };
  if (typeof sessionStorage === "undefined") fallbackPending.set(storageRef, key);
  else sessionStorage.setItem(storageRef, key);
  try {
    const result = await apiFromOrigin<T>(path, { method, headers: { "Idempotency-Key": key }, body: serializedBody }, current);
    forget();
    return result;
  } catch (error) {
    // A conflict may represent a concurrent durable write: replay its key.
    // Other client rejections are definitive and have not dispatched work.
    if (error instanceof ApiError && error.status >= 400 && error.status < 500 && error.status !== 409) forget();
    throw error;
  }
}

// Route wrappers: each calls the /v1 route in its body and returns the typed reply. Mutations that create durable work use
// idempotentMutation; reads and simple writes use api.
export const scopes = () => api<ScopeRef[]>("/v1/scopes");
export const controlProfiles = (scope?: string) =>
  api<ControlProfile[]>(
    `/v1/control/profiles${scope ? `?scope_ref=${encodeURIComponent(scope)}` : ""}`
  );
export const activeControl = (scope: string) => api<Wire.ControlActivation | null>(`/v1/control/activation?scope_ref=${encodeURIComponent(scope)}`);
export const systems = () => api<AgenticSystem[]>("/v1/build/systems");
export const candidates = (applicationRef?: string) => api<ReleaseCandidate[]>(`/v1/build/candidates${applicationRef ? `?application_ref=${encodeURIComponent(applicationRef)}` : ""}`);
export const buildCandidates = candidates;
export const executionCandidates = (applicationRef?: string) => api<ReleaseCandidate[]>(`/v1/execute/candidates${applicationRef ? `?application_ref=${encodeURIComponent(applicationRef)}` : ""}`);
export const promotions = () => api<Promotion[]>("/v1/execute/promotions");

export const createControlDraft = (manifest: ControlProfile) =>
  api<ControlDraft>("/v1/control/drafts", {
    method: "POST",
    body: JSON.stringify(manifest)
  });
export const resolveControlDraft = (draftRef: string) =>
  api<ControlDraft>(`/v1/control/drafts/${encodeURIComponent(draftRef)}/effective`);
export const simulateControlDraft = (draftRef: string) =>
  api<ControlSimulation>(`/v1/control/drafts/${encodeURIComponent(draftRef)}/simulate`, {
    method: "POST"
  });
export const activateControlDraft = (draft: ControlDraft) =>
  api(`/v1/control/drafts/${encodeURIComponent(draft.draft_ref)}/activate`, {
    method: "POST",
    body: JSON.stringify({ expected_digest: draft.effective_digest })
  });
// Builder › Onboard a build › Agent review (BLD-4): the deterministic review, plus an optional agent explanation.
export const buildReview = (request: Wire.BuildReviewRequest) =>
  api<Wire.BuildReviewResponse>("/v1/build/reviews", { method: "POST", body: JSON.stringify(request) });
export const testSystem = (systemRef: string) =>
  api<ConsoleJob>(`/v1/build/systems/${encodeURIComponent(systemRef)}/test`, {
    method: "POST",
    body: JSON.stringify({ mode: "local" })
  });
// Builder › Onboard a build (plan WP BLD-3): submit the signed kit to the EXE-1 hook-up flow, read its status,
// and make the first governed call. The Console runs no effects itself.
export const submitKit = (request: Wire.HookupPrepareRequest) =>
  api<Wire.HookupView>("/v1/execute/hookups", { method: "POST", body: JSON.stringify(request) });
export const hookupStatus = (hookupRef: string) =>
  api<Wire.HookupView>(`/v1/execute/hookups/${encodeURIComponent(hookupRef)}`);
// #830 Build steps 4 and 7: read-only views of the approved hook-up; the strategy draft mutates nothing.
const buildStage = (useCaseRef: string, stage: string) =>
  `/v1/build/use-cases/${encodeURIComponent(useCaseRef)}/stages/${encodeURIComponent(stage)}`;
export const buildPackage = (useCaseRef: string, stage: string) =>
  api<Wire.PackageView>(`${buildStage(useCaseRef, stage)}/package`);
export const buildMemory = (useCaseRef: string, stage: string) =>
  api<Wire.MemoryView>(`${buildStage(useCaseRef, stage)}/memory`);
export const draftMemoryStrategy = (useCaseRef: string, stage: string, request: Wire.StrategyDraftRequest) =>
  api<Wire.StrategyDraft>(`${buildStage(useCaseRef, stage)}/memory/strategy-drafts`, { method: "POST", body: JSON.stringify(request) });
export const tryAgent = (request: Wire.TryAgentRequest) =>
  api<Wire.TryAgentView>("/v1/build/try-agent", { method: "POST", body: JSON.stringify(request) });
export const submitSystemToCI = (system: AgenticSystem, setupDigest?: string) =>
  idempotentMutation<Wire.CIRunResponse>(
    `/v1/build/systems/${encodeURIComponent(system.system_ref)}/ci-runs`,
    { source_provider_ref: "repository" }, { system, setup_digest: setupDigest ?? null },
  );
export const requestPromotion = (candidate: ReleaseCandidate, environment: string) =>
  idempotentMutation<Promotion>("/v1/execute/promotions", {
      candidate_ref: candidate.candidate_ref,
      environment
  });

export type DeploymentReview = Wire.DeploymentReviewProjection;
export type DeploymentTarget = Wire.ConsoleDeploymentTarget;
export type JobEvent = Wire.ConsoleEvent;
export const deploymentTargets = () => api<DeploymentTarget[]>("/v1/execute/targets");
export const deploymentReviews = () => api<DeploymentReview[]>("/v1/execute/deployment-reviews");
export const prepareDeployment = (candidateRef: string, targetRef: string) => idempotentMutation<DeploymentReview>("/v1/execute/deployment-reviews",
  { candidate_ref: candidateRef, target_ref: targetRef });
export const approveDeployment = (review: DeploymentReview) => api<DeploymentReview>(`/v1/execute/deployment-reviews/${encodeURIComponent(review.review_ref)}/approval`, {
  method: "POST", body: JSON.stringify({ expected_plan_digest: review.plan_digest }),
});
export const executeDeployment = (review: DeploymentReview) => idempotentMutation<DeploymentReview>(`/v1/execute/deployment-reviews/${encodeURIComponent(review.review_ref)}/execute`,
  { expected_plan_digest: review.plan_digest });
export const jobs = () => api<ConsoleJob[]>("/v1/jobs");
export const job = (jobRef: string) => api<Awaited<ReturnType<typeof jobs>>[number]>(`/v1/jobs/${encodeURIComponent(jobRef)}`);
export const jobEvents = (jobRef: string) => api<JobEvent[]>(`/v1/jobs/${encodeURIComponent(jobRef)}/events`);
export const journeyEvidence = (ref: string) => api<Wire.EvidenceProjection[]>(`/v1/execute/evidence?journey_ref=${encodeURIComponent(ref)}`);
export const session = () => api<Wire.ConsoleSession>("/v1/session");
export const saveSystem = (system: AgenticSystem) => api<AgenticSystem>("/v1/build/systems", { method: "POST", body: JSON.stringify(system) });
export const validateSystem = (ref: string) => api<Wire.SystemValidation>(`/v1/build/systems/${encodeURIComponent(ref)}/validate`, { method: "POST" });
export const publishedReleases = () => api<Wire.PublishedSDKRelease[]>("/v1/releases");

export type EnterpriseGovernance = Wire.EnterpriseGovernance;
export type CandidateNomination = Wire.CandidateNomination;
export type FleetDeployment = Wire.FleetDeployment;
export type RetentionPreview = Wire.RetentionPreview;
export const enterpriseGovernance = (applicationRef?: string) =>
  api<EnterpriseGovernance>(`/v1/enterprise/governance${applicationRef ? `?application_ref=${encodeURIComponent(applicationRef)}` : ""}`);
export const saveEnterpriseGovernance = (value: Wire.GovernanceUpdate) =>
  api<EnterpriseGovernance>("/v1/enterprise/governance", { method: "PUT", body: JSON.stringify(value) });
export const buildTargets = () => api<DeploymentTarget[]>("/v1/build/targets");
export const buildNominations = (applicationRef?: string) =>
  api<CandidateNomination[]>("/v1/build/nominations").then(items => applicationRef ? items.filter(item => item.application_ref === applicationRef) : items);
export const nominations = buildNominations;
export const executionNominations = () => api<CandidateNomination[]>("/v1/execute/nominations");
export const nominateCandidate = (candidateRef: string, targetRef: string) =>
  idempotentMutation<CandidateNomination>("/v1/build/nominations", { candidate_ref: candidateRef, target_ref: targetRef });
export const fleet = () => api<FleetDeployment[]>("/v1/execute/fleet");
export const agentReleases = () => api<FleetDeployment[]>("/v1/releases/agents");
export const retentionPreview = () => api<RetentionPreview>("/v1/enterprise/retention");
export const applyRetention = (previewDigest: string) =>
  api<RetentionPreview>("/v1/enterprise/retention", { method: "POST", body: JSON.stringify({ preview_digest: previewDigest }) });

export type OperationsDashboard = Wire.OperationsDashboard;
export type ResourceInstance = Wire.ResourceInstance;
export type ResourceDetail = Wire.ResourceDetail;
export type HumanReviewItem = Wire.HumanReviewItem;
export type AssistantProposal = Wire.AssistantProposal;
export type AssistantRequest = Wire.AssistantRequest;
export type BuildSetupProjection = Wire.BuildSetupProjection;
export const operationsDashboard = (applicationRef: string, environment?: string, signal?: AbortSignal) =>
  api<OperationsDashboard>(`/v1/operations/dashboard?application_ref=${encodeURIComponent(applicationRef)}${environment ? `&environment=${encodeURIComponent(environment)}` : ""}`, { signal });
// One resource's detail; an allocated resource needs both its application and environment, or the call is refused before sending.
export const operationResource = (ref: string, applicationRef?: string, environment?: string, signal?: AbortSignal) => {
  if (Boolean(applicationRef) !== Boolean(environment))
    throw new Error("Allocated resources require both their selected application and environment.");
  const parameters = applicationRef && environment ? `?${new URLSearchParams({ application_ref: applicationRef, environment })}` : "";
  return api<ResourceDetail>(`/v1/operations/resources/${encodeURIComponent(ref)}${parameters}`, { signal });
};
// Enterprise evidence for one application and environment; an unknown schema version is an error, not an empty view.
export const enterpriseInsights = async (applicationRef: string, environment: string, signal?: AbortSignal): Promise<EnterpriseInsights> => {
  const result = await api<EnterpriseInsights>(insightUrl(applicationRef, environment), { signal });
  if (result.schema_version !== "aigp.enterprise-insights.v1") throw new Error("The enterprise evidence response is unavailable. Refresh or ask the platform owner to update the adapter.");
  return result;
};
export type ControlConfigurationProjection = Wire.ControlConfigurationProjection;
export const controlConfigurations = (applicationRef: string) =>
  api<ControlConfigurationProjection>(`/v1/control/configurations?application_ref=${encodeURIComponent(applicationRef)}`);
export const saveControlConfiguration = (applicationRef: string, capability: string, body: Wire.ControlConfigurationUpdate) =>
  api<ControlConfigurationProjection>(`/v1/control/configurations/${encodeURIComponent(capability)}?application_ref=${encodeURIComponent(applicationRef)}`,
    { method: "PUT", body: JSON.stringify(body) });
export const humanReviews = (applicationRef: string, environment?: string) =>
  api<HumanReviewItem[]>(`/v1/operations/hitl?application_ref=${encodeURIComponent(applicationRef)}${environment ? `&environment=${encodeURIComponent(environment)}` : ""}`);
export const decideHumanReview = (ref: string, body: Wire.HumanDecisionRequest) =>
  idempotentMutation<Wire.HumanDecisionResult>(`/v1/operations/hitl/${encodeURIComponent(ref)}/decisions`, body);
export const retireNomination = (ref: string, body: Wire.RetireNominationRequest) =>
  idempotentMutation<CandidateNomination>(`/v1/execute/nominations/${encodeURIComponent(ref)}/retire`, body);
// Executor overview and the Pause dialog (plan WP CON-5) on EXE-2's override path.
export const executorOverview = () => api<Wire.ExecutorOverview>("/v1/execute/overview");
export const pauseState = (routingScope: string) =>
  api<Wire.PauseState>(`/v1/execute/pause?routing_scope=${encodeURIComponent(routingScope)}`);
export const pauseTraffic = (body: Wire.PauseRequest) => idempotentMutation<Wire.PauseState>("/v1/execute/pause", body);
export const restoreTraffic = (body: Wire.RestoreRequest) => idempotentMutation<Wire.PauseState>("/v1/execute/restore", body);
export const buildSetup = (ref: string) =>
  api<BuildSetupProjection>(`/v1/build/systems/${encodeURIComponent(ref)}/setup`);
export const saveBuildSetup = (ref: string, body: Wire.BuildSetupUpdate) =>
  api<Wire.BuildSetupProjection>(`/v1/build/systems/${encodeURIComponent(ref)}/setup`, { method: "PUT", body: JSON.stringify(body) });
// Deployment Planning agent: advisory only; the deterministic deployment gates still decide.
export const deploymentPlanCheck = (body: Wire.HelperAgentRequest) =>
  api<Wire.Proposal>("/v1/control/releases/deployment-plan", { method: "POST", body: JSON.stringify(body) });
export const assistantProposal = (body: AssistantRequest) =>
  api<AssistantProposal>("/v1/assistant/proposals", { method: "POST", body: JSON.stringify(body) });
