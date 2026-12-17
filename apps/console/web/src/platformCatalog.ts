import generated from "./platformCatalog.generated.json" with { type: "json" };
import content from "./platformCatalog.content.json" with { type: "json" };

export type HarnessDomain = "shared" | "governance" | "execution" | "control_plane" | "delivery" | "platform";
export type HarnessFacet = { title: string; detail: string };
type HarnessContent = {
  title: string; summary: string; purpose: string; owns: string[]; excludes: string[];
  inputs: string[]; outputs: string[]; seams: string[]; api: string[]; console: string; flow: string[];
};
export type HarnessEntry = HarnessContent & {
  id: string; name: string; domain: HarnessDomain; distribution: string; import_name: string;
  package_requires: string[]; profile_requires: string[]; integrates_with: string[]; required: boolean;
  sourcePath: string; blueprintPath: string; certificationPath: string | null;
  declaredProbes: { id: string; title: string; phase: string }[];
  providerLiveRequirements: unknown[];
  facets: HarnessFacet[];
};
export const HARNESS_DOMAINS: { id: HarnessDomain; title: string; description: string }[] = [
  { id: "shared", title: "Shared foundations", description: "Typed boundaries, trusted context and common evidence." },
  { id: "governance", title: "Governance", description: "Permission, safety, quality, human decisions and budgets." },
  { id: "execution", title: "Execution", description: "Model calls, retrieval, state and agent coordination." },
  { id: "control_plane", title: "Control plane", description: "Governed discovery, selection and transport." },
  { id: "delivery", title: "Delivery", description: "Certified artifacts, reviewed changes and release promotion." },
  { id: "platform", title: "Composition & certification", description: "Connect the capabilities and bind proof to the application." },
];

const facets: Record<string, HarnessFacet[]> = {
  contracts: [
    { title: "Public interfaces", detail: "Project one canonical operation into API, MCP, generic tool and structured-output schemas." },
    { title: "Agent handoffs", detail: "Validate invocation/outcome metadata while application models own the payload." },
    { title: "Context firewall", detail: "Declare least-privilege delegated fields and inspect compatibility findings." },
  ],
  config: [
    { title: "Layered loading", detail: "Load owner-defined models from YAML and explicit environment overlays." },
    { title: "Secret references", detail: "Resolve runtime secrets through injected clients; committed settings hold references." },
    { title: "Infrastructure provenance", detail: "Validate non-secret generated references against their declared owners and digest." },
  ],
  aws: [
    { title: "Explicit environment", detail: "Consumers pass AwsEnvironment rather than relying on a global service locator." },
    { title: "Retry isolation", detail: "Adaptive retry requires a resource-specific scope; standard retry is the default." },
    { title: "Endpoint routing", detail: "Custom endpoints support local and private-service integration." },
  ],
  identity: [
    { title: "Four identity levels", detail: "Keep principal, agent, workload and delegated-job identity independent." },
    { title: "Delegation & authority", detail: "Recover caller ownership from exact trusted RunAuthority records, with revocation and bounded resources." },
    { title: "Workload & OBO", detail: "Use explicit workload, M2M, federation and on-behalf-of credential patterns through injected brokers." },
  ],
  observability: [
    { title: "Journey continuity", detail: "Preserve task-local correlation across retries, queues, handoffs and durable resumes." },
    { title: "Privacy & completeness", detail: "Redact content and evaluate required events, timing and opaque identity propagation." },
    { title: "Delivery & flush", detail: "Hosts configure exporters and can invoke an explicit bounded flush hook." },
  ],
  context: [
    { title: "Authorized sources", detail: "Authorize each fragment and external-source query before cache, budget or provider access." },
    { title: "Compilation tactics", detail: "Project, deduplicate, compact, rank and offload within declared byte/token/fragment limits." },
    { title: "Destination views", detail: "Compile prompt and handoff views with trust, sensitivity, lifetime and delegation boundaries." },
    { title: "Boundary proof", detail: "Bind the compiled dynamic context to a replay-resistant proof for downstream APIs." },
  ],
  prompts: [
    { title: "Versions & references", detail: "Resolve immutable artifacts by exact reference or host-selected version." },
    { title: "Activation & rollback", detail: "Prompt stores and governance own publication, activation and rollback decisions." },
    { title: "Runtime assembly", detail: "Keep the immutable prefix separate from already-compiled dynamic context and enforce slot budgets." },
  ],
  policies: [
    { title: "Authorization policies", detail: "Declare exact operations and target groups; validate before associating enforcement." },
    { title: "Traffic & rate limits", detail: "Define target, agent and user TPM/RPM/connection requirements without owning transport." },
    { title: "Temporal budgets", detail: "Bind trusted session-count and cumulative-value constraints to owner policy evidence." },
  ],
  guardrails: [
    { title: "Local checks", detail: "Detect, redact or block PII, malformed input and injection attempts at declared boundaries." },
    { title: "Managed safeguards", detail: "Optional Bedrock and AgentCore safety adapters retain explicit owner configuration." },
    { title: "Discriminatory probes", detail: "Adopters supply benign, blocked and bypass canaries to verify actual enforcement." },
  ],
  hitl: [
    { title: "Review & vote state", detail: "Generic subject/workflow/payload references support one vote per reviewer." },
    { title: "Atomic transitions", detail: "Compare-and-swap decisions bind current versions and prevent duplicate resolution." },
    { title: "Continuation", detail: "Workflow and repository ports apply committed decisions; they remain application-owned." },
  ],
  evaluation: [
    { title: "Datasets & evaluators", detail: "Version datasets and deterministic or model-backed checks against exact subjects." },
    { title: "Managed lifecycle", detail: "Evaluation owns launch, polling and normalization before CI consumes completed results." },
    { title: "Campaigns", detail: "Bound shadow/canary evaluation by time and sessions; quality failure remains a failure." },
  ],
  health: [
    { title: "Serving facets", detail: "Separate liveness, readiness and required serving health from advisory operational health." },
    { title: "Freshness", detail: "Missing or expired observations cannot become a healthy result." },
    { title: "Dependency aggregation", detail: "Resolve scoped evidence through dependency criticality and component-kind policy." },
  ],
  finops: [
    { title: "Reservations", detail: "Reserve request, workflow, day or month budgets before dispatch and settle afterward." },
    { title: "Pricing & attribution", detail: "Apply adopter rate cards and opaque dimensions to model, tool, cache, runtime and retrieval usage." },
    { title: "Billing reconciliation", detail: "Compose optional billing adapters and reconcile grouped provider costs with the usage ledger." },
  ],
  agentcore_runtime: [
    { title: "Host & invocation", detail: "Bind an application callback or invoke an already-selected Runtime endpoint." },
    { title: "Runtime configuration", detail: "Declare network, JWT, memory, filesystem, lifecycle and OTEL settings explicitly." },
    { title: "Asynchronous work", detail: "Track bounded native asynchronous tasks and integrate narrow identity/health hooks." },
  ],
  inference: [
    { title: "API capabilities", detail: "Validate the selected endpoint/API and require an explicit output-token limit." },
    { title: "Invocation & streaming", detail: "Normalize supported provider response and stream shapes without selecting targets." },
    { title: "Usage & safeguards", detail: "Emit content-free usage evidence and apply explicitly injected model guardrails." },
  ],
  orchestration: [
    { title: "Typed graphs", detail: "Declare dependencies, acceptance criteria, checker independence and bounded dynamic expansion." },
    { title: "Execution limits", detail: "Bound iterations and node/coordination activity at every step." },
    { title: "Control boundaries", detail: "Invoke externally owned identity, budget, health and policy controls before dispatch." },
  ],
  durable: [
    { title: "Checkpoint & replay", detail: "Bind completed-result reuse to request digests, verified checkpoints and compatibility." },
    { title: "Lease & fencing", detail: "Use expiring claims and monotonic fences to reject stale workers." },
    { title: "Resume & revalidation", detail: "Check current authority before execution, reuse, external waits and compensation." },
  ],
  memory: [
    { title: "Working memory", detail: "Store bounded short-term interaction events through a selected storage port." },
    { title: "Long-term memory", detail: "Retrieve curated records under relevance, age, metadata and scope policy." },
    { title: "Curation & revisions", detail: "Manage publication/revision lifecycle and project only already-authorized records into Context." },
  ],
  cache: [
    { title: "Cache classes", detail: "Compose exact, tool, model-response, prompt-planning and semantic cache contracts." },
    { title: "Scope & keys", detail: "Bind canonical HMAC keys to tenant, authority, version and freshness requirements." },
    { title: "Reuse mechanics", detail: "Choose expiry, invalidation, single-flight and synchronous/asynchronous backend behavior." },
  ],
  rag: [
    { title: "Governed retrieval", detail: "Authorize exact corpus, purpose, strategy, actor and target before provider or cache access." },
    { title: "Citations & sufficiency", detail: "Validate trusted filters, source revisions, freshness and citation integrity before releasing evidence." },
    { title: "Explicit abstention", detail: "Return bounded evidence or an abstention; retrieval does not silently generate an answer." },
    { title: "Corpus lifecycle", detail: "Separate ingestion, activation and revision management from retrieval and model generation." },
  ],
  gateway: [
    { title: "Target protocols", detail: "Transport declared MCP, API, Runtime and inference operations through explicit target definitions." },
    { title: "Task exposure", detail: "Authorize exact tool/target use and validate request/response contracts." },
    { title: "Interception & propagation", detail: "Carry bounded policy and signed trace context through owner-controlled interceptors." },
  ],
  registry: [
    { title: "Typed admission", detail: "Validate agent, MCP, skill, model and API manifests before provider publication." },
    { title: "Governed lifecycle", detail: "Create, revise, approve, reject or deprecate records through explicit control-plane ports." },
    { title: "Discovery & projection", detail: "Resolve approved records and project safe discovery metadata without absorbing invocation." },
  ],
  routing: [
    { title: "Selection strategies", detail: "Compose deterministic, semantic, complexity and intersecting target selection." },
    { title: "Resilience", detail: "Bound retry, circuit breaking, failover, degradation and failback." },
    { title: "Per-attempt governance", detail: "Revalidate identity, contracts, health, cache, guardrails and budgets before each permitted attempt." },
  ],
  deployment: [
    { title: "Dependency plan", detail: "Order immutable resource inventories and retain a stable plan digest." },
    { title: "Review receipt", detail: "Bind target, readiness, provider preview, exact assets and expiring approval." },
    { title: "Lifecycle & teardown", detail: "Use create/stabilize/use/delete/verify-absent barriers through injected lifecycle ports." },
  ],
  iam: [
    { title: "Least privilege", detail: "Validate exact resource scope, permissions boundaries and PassRole/trust constraints." },
    { title: "Owned convergence", detail: "Plan and apply only explicitly owned roles, policies and tags." },
    { title: "Simulation evidence", detail: "Use injected policy simulation/analyzer clients before and after authorized changes." },
  ],
  ci: [
    { title: "Release gates", detail: "Require lint, architecture, contracts, security, tests and completed evaluation checks." },
    { title: "Supply chain", detail: "Bind exact artifacts and scoped vulnerability-exception evidence to candidate acceptance." },
    { title: "Certification tuple", detail: "Bind source fingerprint, capability plan, adoption evidence and deployable digests before signing." },
  ],
  cd: [
    { title: "Trust & artifact binding", detail: "Verify signed certification and exact CI-approved deployables without substitution." },
    { title: "Promotion & rollback", detail: "Coordinate pre/post gates, isolated deployment, cutover, observation and exact restoration." },
    { title: "Verification scope", detail: "A release-pointer check does not claim full workload health or exact applied-artifact verification." },
  ],
  core: [
    { title: "Dependency closure", detail: "Select individual capabilities or domain groups; mandatory core and transitive requirements close automatically." },
    { title: "Integration declarations", detail: "Declare application-required seams and register owner adapters without a global service locator." },
    { title: "Progressive adoption", detail: "Installed, configured, wired, tested and live-certified are separate cumulative facts." },
  ],
  testing: [
    { title: "Source & artifact conformance", detail: "Validate public imports, adoption manifests, immutable source identity and generated-artifact parity." },
    { title: "Provider-live proof", detail: "Map declared live requirements to exact adopter/provider evidence; registration is not execution." },
    { title: "Evidence & budgets", detail: "Bind plans, attempts and checkpoints to bounded retries, time, token, cost and mutation policy." },
    { title: "Owned cleanup", detail: "Fence mutations and delegate teardown through Deployment-owned lifecycle ports." },
  ],
};

export const CANONICAL_CAPABILITY_COUNT = generated.authority.canonicalCapabilityCount;
export const CATALOG_AUTHORITY = generated.authority;
export const platformCatalog: readonly HarnessEntry[] = generated.entries.map(entry => ({
  ...entry, id: entry.name, domain: entry.domain as HarnessDomain,
  ...(content as Record<string, HarnessContent>)[entry.name],
  facets: facets[entry.name],
}));
export const PLATFORM_ENTRY_COUNT = platformCatalog.length;

export function filterHarnesses(query: string, domain = "all"): HarnessEntry[] {
  const term = query.trim().toLowerCase();
  return platformCatalog.filter(entry => (domain === "all" || entry.domain === domain)
    && (!term || [entry.name, entry.title, entry.summary, entry.purpose, entry.import_name,
      ...entry.owns, ...entry.seams, ...entry.api, ...entry.facets.flatMap(facet => [facet.title, facet.detail])]
      .some(value => value.toLowerCase().includes(term))));
}

export function harnessHref(name: string, search = ""): string {
  const query = new URLSearchParams(search);
  query.set("view", "harnesses");
  query.set("harness", name);
  return `/releases?${query.toString()}`;
}

/** A real SDK composition example; provider setup and certification stay separate. */
export function adoptionExample(entry: HarnessEntry): string {
  if (entry.name === "testing") return [
    "from agentic_harness_testing import (",
    "    load_packaged_harness_catalog,",
    "    validate_application_adoption,",
    ")",
    "",
    "# Load declared requirements, not live outcomes.",
    "catalog = load_packaged_harness_catalog()",
    "# Supply your versioned adoption manifest and declared adapters.",
    "# Run provider-live probes only under explicit execution grants.",
  ].join("\n");
  const selection = entry.name === "core" ? "core" : entry.name;
  return [
    "from agentic_harness.core import (",
    "    build_profile, HarnessApplication, HarnessComposition,",
    ")",
    "",
    `profile = build_profile(${JSON.stringify(selection)}, name="example-application")`,
    'application = HarnessApplication(application="example-application", profile=profile)',
    "composition = HarnessComposition(application)",
    "selection_manifest = application.manifest()",
    "",
    "# Implement and register required adopter integrations.",
    "# Selection does not configure providers or establish certification.",
  ].join("\n");
}
