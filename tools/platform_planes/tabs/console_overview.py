"""Plane map for the Console Overview screens: OV_CSS and OV_JS.

The map shows one plane's live services and components as clickable nodes and
the other planes greyed out. A side panel shows the selected node's config.
Values are copied from console.py (Controller Overview, Universal controls,
Spoke controls, Registry, Candidate reviews, Builder screens, Executor
screens) and arch2.py (architecture nodes). Do not add facts here that those
files do not hold.

Use from console.py:
  JS:  window.AIGP_OV.render('control'|'build'|'exec', mountElement, state)
       window.AIGP_OV.mountAll(rootElement, state)  # every [data-ov-plane]
  The state object is optional; the map keeps its selection in state.ov.
"""
import json

from jmap import WINDOW_H

# Table cells and values are trusted HTML constants (only <code> markup).
C = "<code>{}</code>".format


def PV(demo, prod):
    """v21: a value that differs by edition; OV_CSS shows the one for html[data-profile]."""
    return f'<span class="ov-pd">{demo}</span><span class="ov-pp">{prod}</span>'


PE = PV("LOG_ONLY in demo", "ENFORCE in production")
GR = PV("off by default in demo; Control can turn them on per hub or spoke", "on by default in production")
EV = PV("off by default in demo", "on by default in production")
MCPR = "Control approves · Build packages and proves · Execution attaches as Gateway targets"
AGRUN = PV("demo: runs in the Console backend (Strands Agents SDK in the Console API Lambda), persona and scope in its prompt, read-only IAM role",
            "production: runs on AgentCore Runtime; every model and tool call goes through the Gateway")
ICPT = "chained and fail-closed in demo and production (not a relaxation)"
IAMM = PV("demo: denied actions, validation errors and the permissions boundary block; advisory findings are report-only, the IAM Review agent explains",
          "blocking in production: the preflight fails until the checks pass")


def n(i, label, svc, what, kv=(), tables=(), rel=""):
    return dict(id=i, label=label, svc=svc, what=what, kv=[list(x) for x in kv],
                tables=[dict(cap=t[0], h=list(t[1]), r=[list(r) for r in t[2]]) for t in tables], rel=rel)


ARN_L = "arn:aws:lambda:us-west-2:111122223333:function:"
STAGES = "draft → candidate → approved → deployed → deprecated → retired"

CONTROL = dict(
    title="Control plane", who="Platform Controller", rule="Defines everything allowed",
    runs=[("AWS AppConfig · signed bundle", "hub"), ("KMS · alias/control-signing", "kms"), ("AgentCore Policy", "policies"), ("Bedrock Guardrails", "guardrails"),
          ("AWS Agent Registry", "registry"), ("AgentCore Evaluations", "quality"), ("AWS Budgets", "budgets"), ("CI/CD baseline", "cicd")],
    groups=[
        ("Bundles", [
            n("hub", "Hub bundle", "v6 · universal", "Universal controls, signed and versioned. Build verifies them; the deployment gate pins them.",
              [("Controller line", "ana@example.com"), ("Version", "v6"), ("Controls", "11 controls"),
               ("Signature", "KMS-signed · " + C("alias/control-signing")), ("Stored in", "AWS AppConfig, KMS, versioned S3")],
              [("History", ("Change", "Detail"), [("hub v6 enforced", "Budgets and resilience: tool timeout 20 s · ana · 29 Oct"),
                                                   ("hub v6 enforced", "Security standards: OWASP Top 10 for LLM applications · ana · 20 Oct")]),
               ("What Enforce pushes", ("To", "Effect"), [("Bundle", "A new signed bundle version (KMS, versioned S3, AppConfig) plus an event."),
                                                         ("Build", "The Build Review agent re-checks open use cases. A rejection goes back to the Builder with reasons."),
                                                         ("Execution", "The gate pins the new version. The Deployment Planning agent drafts update plans; the Executor approves them, and the approver is not the preparer. Urgent tightening applies at once through E3.")])]),
            n("spokes", "Spoke bundles", "one per LoB", "The same controls, per spoke. A spoke inherits every hub row and may add to it, never contradict it.",
              [("Cognito group", C("aigp-spoke-retail")), ("Stages", "hub dev → test → prod (locked); the spoke may add stages, never override or remove them"),
               ("MCP servers", "a spoke adds its own servers (for example " + C("claims-mcp") + "); it never contradicts the hub's shared servers"),
               ("Change check", "Confirm spoke unlocks when the deterministic check passes; the Contradiction Check agent is advisory.")],
              [("Bundles", ("Spoke", "Controller line", "Version", "Controls", "Signature"),
                [("Retail Banking", "raj@example.com", "v2 · on hub v6", "11 inherited + 5 additions", "KMS-signed"),
                 ("Payments", "mia@example.com", "v4 · on hub v6", "11 inherited + 5 additions", "KMS-signed")]),
               ("Spoke policies", ("Spoke", "Policies"), [("Retail Banking", "no customer data to model-b; PII redaction in memory"),
                                                          ("Payments", "step-up sign-in; model-c public documents only")]),
               ("History", ("Change", "Detail"), [("retail-banking v2 enforced", "Memory: PII redaction in memory · raj · 27 Oct"),
                                                   ("payments v4 enforced", "Models: model-c for public documents only · mia · 18 Oct")])]),
        ]),
        ("Identity and catalog", [
            n("identity", "Identity", "Cognito, AgentCore Identity", "Approved IdPs, workload identity, on-behalf-of rules, and the identity detail every call carries.",
              [("IdPs", "Cognito (existing AIGP pool); IAM Identity Center, Okta, Entra ID, other SAML or OIDC: to be implemented"), ("Workload identity", "AgentCore Identity"),
               ("On-behalf-of", "required for user-facing tools"), ("Every call carries", "user, agent, use case, request")]),
            n("models", "Models", "Bedrock · by ARN", "Models by ARN, Regions and route policies.",
              [("Validation", "Every ARN is validated (format, Region allowed, resource exists) before Enforce.")],
              [("Models", ("Model", "ARN", "Route policy"),
                [("model-a", C("arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-haiku-5-5"), "primary · called from us-west-2 · quota 200 rpm · cost cap"),
                 ("model-b", C("arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-opus-5-5"), "fallback for model-a · called from us-west-2"),
                 ("model-c", C("arn:aws:bedrock:us-west-2::foundation-model/…"), "blocked: not approved for customer data")])]),
            n("tools", "Tools and agents", "Gateway targets, Lambda", "Tools and agents by ARN, each with version, owner and signature. Retrieval is a tool like any other.",
              [("Validation", "Every ARN is validated (format, Region allowed, resource exists) before Enforce."),
               ("Retrieval", "a Gateway tool: Control approves the tool and its data classification; there is no separate knowledge layer"),
               ("Agent-to-agent (A2A)", "agents are Gateway targets too; every A2A call goes through the shared Gateway")],
              [("Entries", ("Entry", "ARN", "Version · owner · signature"),
                [("doc-search (retrieval tool, Gateway target)", C("arn:aws:bedrock-agentcore:us-west-2:111122223333:gateway/…"), "2.1.0 · team:knowledge · KMS-signed · data: internal"),
                 ("ticket-create (Lambda)", C(ARN_L + "ticket-create"), "1.0.3 · team:support · KMS-signed"),
                 ("summarise (Agent Registry record)", C("arn:aws:bedrock-agentcore:us-west-2:111122223333:…"), "0.4.0 · team:platform · KMS-signed")])]),
            n("mcp", "MCP servers", "shared (hub) · by ARN or endpoint", "A catalog entry type for MCP servers shared by the hub. Every spoke the catalog allows can use them; spokes add their own.",
              [("Validation", "Every ARN or endpoint is validated before Enforce."), ("Per-tool policies", "Cedar or Dogwood, per tool on the server"),
               ("Lifecycle", "Registry: " + STAGES), ("Built by", "a platform or shared-services team (spoke servers: that spoke's Builders)"),
               ("Attached by", "Execution, once per hub, as Gateway targets (E1)")],
              [("Shared servers", ("Server", "ARN or endpoint", "Tools", "Allowed for"),
                [("calendar-mcp (AgentCore Runtime)", C("arn:aws:bedrock-agentcore:us-west-2:111122223333:runtime/…"), "calendar-read, calendar-book", "every spoke"),
                 ("hr-directory-mcp (existing endpoint)", C("https://mcp.hr.example.com/mcp"), "person-lookup", "Retail Banking, Payments")])],
              rel=MCPR),
            n("registry", "Registry", "AWS Agent Registry", "Approved tools (retrieval included), MCP servers, agents and models, at hub and spoke level, with each entry's lifecycle stage.",
              [("Stages", STAGES), ("Signature", "KMS-signed"), ("Visibility", "Builders in a spoke see only that spoke's registry.")],
              [("Hub entries", ("Entry", "Kind", "Version", "Owner", "Stage"),
                [("doc-search", "retrieval tool", "2.1.0", "team:knowledge", "deployed"), ("ticket-create", "tool", "1.0.3", "team:support", "deployed"),
                 ("ticket-create", "tool", "0.9.0", "team:support", "retired"), ("summarise", "skill", "0.4.0", "team:platform", "approved"),
                 ("summarise", "skill", "0.3.0", "team:platform", "deprecated"), ("model-a", "model", "us-west-2", "platform", "deployed"),
                 ("calendar-mcp", "MCP server (shared)", "1.2.0", "team:platform", "deployed")])]),
        ]),
        ("Data and keys", [
            n("memory", "Memory rules", "AgentCore Memory", "Hub rules every use-case memory follows.",
              [("Multi-tenancy", "namespace per tenant and actor: " + C("/tenant/{tenantId}/actor/{actorId}/")),
               ("Access controls", "IAM conditions on namespace and actor"), ("Retention", "event expiry 30 days (default; allowed 7–365 days)"),
               ("Long-term record expiry", C("recordExpiryDurationDays") + " must match within SEMANTIC + USER_PREFERENCE, and within SUMMARIZATION + EPISODIC"),
               ("Allowed strategies", "SEMANTIC, USER_PREFERENCE, SUMMARIZATION, EPISODIC, custom overrides, self-managed"),
               ("Encryption", "customer managed use-case key (created by Build)")]),
            n("kms", "KMS setup", "AWS KMS · customer managed keys", "Control defines KMS as an approved service, creates the KMS setup and the key policy baseline, and sets where encryption is required.",
              [("Approved service", "AWS KMS, customer managed keys"),
               ("Key policy baseline", "use-case runtime roles may use; the deployment role may create; no cross-account use"),
               ("Platform signing key", C("alias/control-signing") + " (asymmetric) · Build pipeline role: Sign; deployment gate: Verify"),
               ("Encryption required for", "runtime, memory, DynamoDB state, S3 artifacts, logs"),
               ("Use-case keys", "created and rotated by Build (Onboard a build, Package); Execution refuses resources without them")],
              rel="Control defines · Build creates use-case keys · Execution enforces"),
            n("storage", "Storage", "S3, DynamoDB, AWS Backup", "Encryption, retention, residency and deletion rules for stored data.",
              [("Encryption", "KMS customer key"), ("Retention", "audit 1 year · state 30 days"), ("Residency", "EU Regions only"), ("Deletion", "on retire, after retention"),
               ("AWS", "KMS, S3 (Object Lock, lifecycle), DynamoDB PITR, AWS Backup")]),
            n("sinks", "Observability sinks", "CloudWatch, X-Ray, CloudTrail, S3", "Where every use case must send its telemetry.",
              tables=[("Sinks", ("Sink", "Must carry"), [("CloudWatch", "logs, alarms"), ("AgentCore Observability, X-Ray", "traces"),
                                                         ("CloudTrail", "every control action"), ("S3 audit archive", "policy decisions, kept 1 year")])]),
        ]),
        ("Runtime guardrails", [
            n("policies", "Policies", "AgentCore Policy · Cedar · Dogwood", "The policy engine on the shared Gateway, with Bedrock Guardrails on every model route. Forbid wins.",
              [("Policy engine", PE + "; each policy keeps its own ACTIVE or LOG_ONLY mode"), ("Rollout", "Test a new policy as LOG_ONLY, then Enforce sets it ACTIVE")],
              [("Policies", ("Policy", "Type", "Mode", "Applies to"),
                [("Refuse tool calls without a catalog signature", "Cedar", "ACTIVE", "every call"),
                 ("No public endpoints or unapproved egress", "Cedar", "ACTIVE", "every use case"),
                 ("Permit disburse only if approve_claim happened within 1 h (" + C("formerly within") + ")", "Dogwood", "LOG_ONLY", "payment tools"),
                 ("Session spend: forbid when " + C("sum") + " of call cost in the session exceeds USD 5", "Dogwood", "ACTIVE", "every session"),
                 ("pii-strict", "Bedrock Guardrail", "n/a", "every model route")]),
               ("Policy types", ("Type", "Runs in"),
                [("Cedar policies", "AgentCore Policy: permit and forbid rules"),
                 ("Dogwood policies", "AgentCore Policy: extends Cedar with session-aware temporal conditions (" + C("formerly within") + ", " + C("since within") + ", " + C("count") + ", " + C("sum") + ") and information providers (a Guardrails score)"),
                 ("Bedrock Guardrails", "every model route (Guardrails tab)"), ("Custom interceptors", "AgentCore Gateway (Interceptors tab)")])]),
            n("guardrails", "Guardrails", "Amazon Bedrock Guardrails", "Hub guardrail pii-strict v3. Spokes only add to it. Execution enforces it on every model route; Dogwood policies can read its score.",
              [("Default", GR), ("Versioning", "each Enforce publishes a new guardrail version; Execution pins it"),
               ("Spokes", "add filters and denied topics, never remove or weaken the hub's")],
              [("Hub guardrail pii-strict v3", ("Filter", "Setting", "Applies to"),
                [("Content filters", "hate, insults, sexual, violence, misconduct: HIGH on input and output", "every model route"),
                 ("Denied topics", "legal advice; competitor pricing", "every model route"),
                 ("Sensitive information (PII)", "names, account numbers, card numbers: ANONYMIZE in output, BLOCK in input", "every model route"),
                 ("Prompt attack", "HIGH on input", "every model route"),
                 ("Contextual grounding", "grounding 0.75 · relevance 0.75", "answers from the retrieval tool (doc-search)")]),
               ("Spoke additions", ("Spoke", "Addition"),
                [("Retail Banking", "denied topic: investment advice"), ("Payments", "PII: card numbers BLOCK in output")])],
              rel="Control defines · Execution enforces · Build inherits, view only"),
            n("interceptors", "Interceptors", "Lambda ARNs, chained", "Custom REQUEST and RESPONSE Lambdas, registered by ARN. AIGP's interceptors invoke them: hub first, then spoke, in list order.",
              [("In both profiles", ICPT), ("Grant", "Execution grants AIGP's interceptor role lambda:InvokeFunction on each ARN"),
               ("Limits", "idempotent (the Gateway may retry), under the 6 MB synchronous payload"),
               ("Spokes", "add interceptors after these and never remove or reorder them")],
              [("Hub interceptors", ("Order", "Lambda ARN", "Interception points"),
                [("1", C(ARN_L + "pii-redact"), "REQUEST"), ("2", C(ARN_L + "audit-tag"), "REQUEST, RESPONSE"), ("3", C(ARN_L + "response-scrub"), "RESPONSE")]),
               ("AIGP rules", ("Rule", "Value"), [("Order", "enforced by AIGP"), ("Fail-closed", "AIGP denies on error, timeout or invalid output"),
                                                  ("Input to each Lambda", "AIGP passes only what the hub allows: no raw tokens unless the hub permits it")])],
              rel="Control defines · Execution wires · Build sees"),
            n("budgets", "Budgets and resilience", "AWS Budgets, Service Quotas", "Budgets, quotas and resilience limits, with the action on breach. Five budget levels, the same in demo and production (only the amounts differ): account → LoB → use case → agent → session.",
              [("Agent and session", "agent limits keyed on workload identity; session limits use the AIGP budget hold plus a Dogwood " + C("sum") + " session policy"), ("Enforced by", "Execution: Gateway admission, AWS Budgets actions. Build inherits them, view only")],
              [("Limits", ("Scope", "Rule", "Limit", "On breach"),
                [("Account 111122223333", "Budget", "USD 5,000 / day", "warn at 80% · refuse at 100%"),
                 ("LoB Retail Banking", "Budget", "USD 2,000 / day", "throttle at 90% · refuse at 100%"),
                 ("Use case onboarding-agent", "Budget", "USD 50 / day", "warn at 80% · refuse at 100%"),
                 ("Agent onboarding-agent/answerer (workload identity)", "Budget", "USD 20 / day", "throttle at 90% · refuse at 100%"),
                 ("Every session", "Budget (AIGP hold + Dogwood " + C("sum") + ")", "USD 5 / session", "refuse the call"),
                 ("Every use case", "Quota", "200 requests per minute", "throttle"),
                 ("Every tool call", "Circuit breaker", "open after 5 failures in 1 min", "refuse until reset"),
                 ("Every tool call", "Timeout and retries", "30 s · 2 retries", "refuse")])]),
        ]),
        ("Standards and approval", [
            n("quality", "Quality bars", "AgentCore Evaluations", "Evaluators and thresholds per risk tier.",
              [("Default", EV)],
              tables=[("Bars", ("Risk tier", "Evaluators", "Threshold"), [("Tier 1", "correctness, safety", "0.90"), ("Tier 2", "correctness, safety, grounding", "0.85"), ("Tier 3", "correctness", "0.75")])]),
            n("security", "Security standards", "AWS Security Agent", "Standards the AWS Security Agent reviews against.",
              tables=[("Standards", ("Standard", "Review"),
                       [("No secrets in code", "code review"), ("Every call authenticated", "code review"), ("Least privilege (no IAM *)", "code review"),
                        ("Encryption at rest and in transit", "design review"), ("No PII in logs or prompts", "code review"),
                        ("Prompt-injection defenses; tools only through the Gateway", "design review"), ("No public endpoints or unapproved egress", "design review"),
                        ("No critical or high CVEs; approved package sources only", "code review"), ("OWASP Top 10, OWASP Top 10 for LLM applications", "design and code review")])]),
            n("practices", "AIGP best practices", "Build Review agent, CodeBuild", "Practices the Build Review agent checks on every build.",
              tables=[("Practices", ("Practice", "Checked by", "Enforced"),
                       [("Contract tests for every tool", "Build Review agent", "per spoke"), ("Config from AppConfig, nothing hardcoded", "Build Review agent", "hub-wide"),
                        ("Typed contracts on every agent boundary", "Build Review agent", "hub-wide"), ("Tracing bound to an approved sink", "Build Review agent", "hub-wide")])]),
            n("cicd", "CI/CD baseline", "hub v6 · AppConfig", "The steps every release must pass, set once at the hub. Build runs the resolved CI; Execution runs the resolved CD.",
              [("Spokes", "add steps or tighten a hub step; never remove or weaken one (the deterministic contradiction check refuses it, the agent explains)"),
               ("Resolved", "hub v6 + spoke additions, read by Build and Execution from the signed bundles")],
              [("Baseline", ("Part", "Steps"),
                [("CI gates", "tests, contract and config checks, security, IAM analysis, evaluations (" + EV + ")"),
                 ("CI package", "package and sign (KMS " + C("alias/control-signing") + ")"),
                 ("CD stages", "dev → test → prod; spokes may add stages"),
                 ("CD flow", "Preflight → Apply → Read back → Test call, per stage"),
                 ("CD rules", "promotion by signed approval per stage; rollback to the previous approved release; retirement after drain")])],
              rel="Control defines · Build runs CI · Execution runs CD"),
            n("reviews", "Candidate reviews", "evidence, then approval", "Approve the candidate's evidence first, then approve and register the candidate.",
              [("Candidate", C("candidate:onboarding-agent@1.4.0")), ("Digest", C("sha256:e03…")), ("Bundles", C("hub@v6 + retail-banking@v2")), ("Submitted by", "builder:ben")],
              [("Waiting for approval", ("Item", "Scope", "From", "Kind"),
                [("onboarding-agent 1.4.0", "Retail Banking", "builder:ben", "Candidate review"), ("Spoke rule: step-up sign-in", "Payments", "controller:mia", "Spoke change")]),
               ("Conformance evidence", ("Rule", "Met via"),
                [("Signed, immutable artifacts", PV("KMS signature on the kit and bundles", "ECR and S3 digests, KMS signature, SBOM, SLSA provenance, release attestation")), ("Identity on every call", "AgentCore Identity: user, agent, use case, request"),
                 ("Models from the catalog", "model-a · us-west-2"), ("Signed tools only", "doc-search 2.1.0, KMS-signed"), ("Logging and tracing", "OpenTelemetry to the approved sinks"),
                 ("Budget binding", "USD 50 / day"), ("Spoke retail-banking v2", "no customer data to model-b"), ("Quality bar, tier 2", PV("evaluations off by default in demo", "eval 0.91 against 0.85"))])]),
        ]),
    ])

BUILD = dict(
    title="Build plane", who="Builder", rule="Uses only what Control approved",
    runs=[("AWS CodeConnections · GitHub", "repo"), ("CodeBuild", "proofs"), ("AWS Security Agent", "secagent"), ("IAM Access Analyzer", "iam"),
          ("Amazon ECR · S3 Object Lock", "package"), ("KMS use-case keys", "keys"), ("CodePipeline", "pipeline")],
    groups=[
        ("Use cases · Retail Banking", [
            n("usecases", "My use cases", "spoke Retail Banking", "Use cases in your scope: spoke Retail Banking.",
              tables=[("Use cases", ("Use case", "Running", "In onboarding", "Owner"),
                       [("onboarding-agent", "1.3.0 · prod", "1.4.0", "team:knowledge"), ("claims-triage", "0.9.2 · prod", "none", "team:claims"), ("branch-faq", "none", "0.1.0", "team:knowledge")])]),
            n("repo", "Repository", "AWS CodeConnections", "There is no code editor here. You change code in your repository.",
              [("Connection", "AWS CodeConnections · GitHub"), ("Repository", "example-org/onboarding-agent"), ("Branch", "main · 4f2a9c1"), ("Registered in", "AWS Agent Registry")]),
        ]),
        ("Inherited · view only", [
            n("inherited", "Hub and spoke rules", "AppConfig, Agent Registry", "From AppConfig and Agent Registry. The build fails on anything else, or on a missing binding.",
              [("Hub v6 · universal", "11 controls · Gateway ENFORCE · signed tools only · Tier 2 quality bar 0.85 · Contract tests for every tool"),
               ("Spoke retail-banking v2", "+ no customer data to model-b · + USD 2,000 / day · + PII redaction in memory"),
               ("onboarding-agent · effective", "hub + spoke rules · model-a, model-b · us-west-2 · doc-search 2.1.0 (retrieval tool) · calendar-mcp (shared MCP server)")],
              [("Inherited", ("Inherited", "Value", "Enforced by"),
                [("Budget", "USD 50 / day · warn 80% · refuse 100% (LoB USD 2,000, account USD 5,000)", "Execution"),
                 ("Interceptors", "pii-redact, audit-tag, response-scrub (hub) · claims-mask (spoke)", "Execution, at the Gateway")])]),
            n("bmemory", "Memory", "AgentCore Memory · onboarding-agent", "You can add strategies within the hub rules; you cannot remove or weaken the Controller's.",
              [("Namespace", C("/tenant/{tenantId}/actor/{actorId}/")), ("Encryption", C("alias/onboarding-agent-memory"))],
              [("Strategies", ("Memory", "Strategy", "Source"),
                [("Short-term", "session events, expiry 30 days", "Controller"), ("Long-term", "SEMANTIC · records 365 days", "Controller"),
                 ("Long-term", "USER_PREFERENCE · records 365 days", "Controller"), ("Long-term", "SUMMARIZATION · records 90 days", "Controller"),
                 ("Long-term", "EPISODIC, custom override or self-managed", "Builder may add, within the hub rules")])]),
        ]),
        ("Prove", [
            n("review", "Build Review agent", "findings on 4f2a9c1", "The agent never writes into your repository. It reviews, suggests and drafts; you apply the fixes there.",
              [("Never", "applies anything; read only, scoped to your persona and spoke"), ("Runs", AGRUN)],
              tables=[("Findings", ("Area", "Finding", "Rule", "Suggested fix"),
                       [("Contracts", "doc-search has no contract test", "Hub: AIGP best practices", "add the contract test"),
                        ("Config", "tracing not bound", "Hub: sinks", "bind OpenTelemetry to the approved sink"),
                        ("Best practices", "doc-search pinned to 2.0.0", "Hub: tools and agents", "pin 2.1.0"),
                        ("Security (AWS Security Agent)", "no high-risk issues", "Hub: security standards", "none")])]),
            n("secagent", "AWS Security Agent", "design and code review", "An AWS agent AIGP connects to, not an AIGP agent: security review and pen testing.",
              [("Standards", "set by the Platform Controller (C1)"), ("Hooked in by", "the Build Review agent, for design and code review"),
               ("Findings read by", "the Evidence Review agent (C3)"), ("Region", "Preview, us-east-1")]),
            n("proofs", "Proofs", "CodeBuild, Evaluations, Budgets", "The proofs Control asks for before hand-over.",
              tables=[("Proofs", ("Proof", "Produced by"),
                       [("Contract tests for every tool", "CodeBuild"), ("Tier 2 evaluation, 0.85 or higher", "AgentCore Evaluations · " + EV),
                        ("Security review, no high findings", "AWS Security Agent"), ("Budget binding, USD 50 / day", "AWS Budgets"),
                        ("IAM analysis: validation, custom checks, external and unused access", "IAM Access Analyzer")])]),
            n("bmcp", "MCP server", "spoke Retail Banking · claims-mcp", "Package and prove an MCP server like any other build: hosted on AgentCore Runtime, or an existing endpoint registered.",
              [("Level", "spoke server, built by this spoke's Builders (shared servers: a platform or shared-services team)"),
               ("Proofs", "gates, evaluations (" + EV + "), security review, IAM analysis"), ("Signed", "KMS, with the hook-up kit"),
               ("Then", "Control approves it into the spoke catalog; Execution attaches it as a Gateway target")],
              rel=MCPR),
            n("iam", "IAM analysis", "IAM Access Analyzer", "Part of proving compliance before submit. The results go into the conformance evidence Control reviews in C3.",
              [("Validation", C("ValidatePolicy")), ("Custom policy checks", C("CheckNoNewAccess") + ", " + C("CheckAccessNotGranted") + " against the hub's denied actions"),
               ("Findings", "external access, unused access"), ("Explained by", "the IAM Review agent, which drafts least-privilege fixes and never approves"), ("Mode", IAMM),
               ("Gate", "the deterministic checks")]),
        ]),
        ("Package and hand over", [
            n("package", "Package", "ECR, S3 Object Lock", "The gate accepts only a KMS-signed package. " + PV("Demo: KMS signs the kit and bundles; the gate verifies them.", "Production: the full release chain (immutable objects, SBOM, SLSA provenance, release attestation).") ,
              tables=[("Artifacts", ("Artifact", "Stored in", "Immutability"),
                       [("Container image onboarding-agent:1.4.0", "Amazon ECR", "tag immutability"), ("IaC template", "Amazon S3", "Object Lock"),
                        ("SBOM", "Amazon S3", PV("not in demo", "Object Lock")), ("Provenance (SLSA)", "Amazon S3", PV("not in demo", "Object Lock")),
                        ("Hook-up kit: template, parameters, IAM and KMS policies, lint and guard results, digests", "Amazon S3", "Object Lock")])]),
            n("keys", "Use-case keys", "AWS KMS", "Build creates the use-case keys. The signing key stays with Control.",
              [("Keys and rotation", PV("demo: one customer-managed key per use case for data, memory and logs; key and secret rotation off",
                                        "production: the same one key per use case, with key rotation and Secrets Manager rotation on")), ("Signing key", C("alias/control-signing") + " · stays with Control; Build calls Sign with it (the Build pipeline role may only Sign)")],
              [("Keys", ("Use-case key", "Encrypts"),
                [("The one use-case key", "runtime, DynamoDB state, S3 artifacts, AgentCore Memory, CloudWatch Logs")])]),
            n("submit", "Submit to Control", "candidate", "The signed candidate goes to Control's Candidate reviews.",
              [("Candidate", C("candidate:onboarding-agent@1.4.0")), ("Digest", C("sha256:e03…")), ("Signature", "KMS-signed"), ("Bundles", C("hub@v6 + retail-banking@v2"))]),
            n("pipeline", "CI in Build", "CodePipeline", "CI is in Build: it runs the resolved CI baseline from Control (hub gates plus spoke additions): gates, evaluations, security checks, IAM analysis, package and sign. CD is in Execution. Release path: the Builder submits with conformance evidence, the Platform Controller approves (manual approval), the Executor deploys and promotes.",
              [("Resource", "Pipeline with a manual approval stage"), ("Rule", "Control qualifies every release.")]),
        ]),
    ])

EXEC = dict(
    title="Execution plane", who="Executor", rule="Bound by the bundles",
    runs=[("AgentCore Gateway", "gw"), ("AgentCore Policy · ENFORCE", "pe"), ("Lambda interceptors", "custom"), ("Bedrock Guardrails", "xguard"), ("AgentCore Runtime and Memory", "runtime"),
          ("Step Functions · dev, test, prod", "stepfn"), ("IAM Access Analyzer", "xiam"), ("Step Functions (durable runs)", "temporal"), ("CloudWatch, X-Ray, AgentCore Observability", "telemetry")],
    groups=[
        ("Pinned and gated", [
            n("pinned", "Pinned bundles", "hub v6 · 2 spokes", "What is enforced now: hub and spoke shared services and controls. The bundles are view only.",
              tables=[("Enforced now", ("Scope", "Pinned bundle", "Shared services"),
                       [("Hub (universal)", "v6", "Gateway, interceptors, Policy Engine, Registry, model-a, doc-search retrieval tool, shared MCP servers, sinks"),
                        ("Spoke Retail Banking", "retail-banking v2 · on hub v6", "claims-lookup target, claims-mcp server, route policy us-west-2"),
                        ("Spoke Payments", "payments v4 · on hub v6", "fraud-score target, step-up sign-in")]),
                      ("Spoke policies", ("Spoke", "Policies"), [("Retail Banking", "no customer data to model-b; PII redaction in memory"),
                                                                 ("Payments", "step-up sign-in; model-c public documents only")])]),
            n("gate", "Deployment gate", "checks every plan", "Checks every plan against the bundles; refuses any change. The Executor cannot deviate; only Control can widen the bundle, by publishing again.",
              [("Exact plan", "CloudFormation change set, fingerprinted (" + C("plan_digest") + "). Approval covers this list only"),
               ("Approver", "an Executor who is not the preparer"), ("Stage window", PV(f"{WINDOW_H['demo']} h in demo", f"{WINDOW_H['production']} h in production") + " from the signed approval (1–8 h per hub); retries reuse it"), ("Removals", "blocked")],
              [("Plans waiting", ("Plan", "Why", "Drafted by", "State"),
                [("onboarding-agent 1.4.0", "Control approved a release", "Hook-up flow", "Ready to prepare"), ("claims-triage 0.9.2 → hub v6", "Hub v6 changed the tool timeout", "Deployment Planning agent", "Waiting for a second Executor")]),
               ("KMS enforcement", ("Resource", "Approved key"),
                [("AgentCore Runtime", C("alias/onboarding-agent-data")), ("AgentCore Memory", C("alias/onboarding-agent-memory")),
                 ("DynamoDB state", C("alias/onboarding-agent-data")), ("CloudWatch log group", C("alias/onboarding-agent-logs"))])]),
        ]),
        ("Shared · once per hub (E1)", [
            n("gw", "AgentCore Gateway", "MCP, shared", "Shared MCP Gateway. Every model, tool, MCP server and agent-to-agent (A2A) call goes through it.",
              [("Authorizer", "CUSTOM_JWT: allowed client IDs, scope " + C("aigp-gateway/invoke") + ", " + C("token_use=access")),
               ("Rollout", "disabled, bootstrap, final. Interceptors attach in the final stage")],
              [("Checked on every call", ("Check", "From"),
                [("Identity", "AgentCore Identity"), ("Tool signature", "hub catalog"), ("A2A", "agent-to-agent calls to agents registered as Gateway targets"), ("Policy", "AgentCore Policy, hub + spoke · " + PE), ("Model route", "hub + spoke routes"),
                 ("Interceptors", "AIGP interceptors chain hub then spoke Lambda ARNs"), ("Budget", "account, LoB, use case, agent and session: Gateway admission, AWS Budgets actions, Dogwood " + C("sum")),
                 ("Guardrails", "Bedrock Guardrails pii-strict v3 + spoke additions, every model route · " + GR)])]),
            n("xguard", "Bedrock Guardrails", "enforced on every model route", "Execution applies the pinned hub guardrail and each spoke's additions on every model route, in and out. It never edits them.",
              [("Default", GR), ("Source", "pii-strict v3 from hub bundle v6, plus spoke additions from the spoke bundles"),
               ("How", "guardrail ID and version on every model call, which always goes through the shared Gateway (v23), or ApplyGuardrail"),
               ("Policy", "Dogwood policies read the Guardrails score (content safety, prompt attack) as an information provider")],
              [("Enforced", ("Guardrail", "Level", "Routes"),
                [("pii-strict v3", "hub", "every model route"), ("investment-advice denied topic", "spoke Retail Banking", "Retail Banking routes"),
                 ("card numbers BLOCK in output", "spoke Payments", "Payments routes")])]),
            n("req", "Request interceptor", "admit or deny", "AIGP's RequestFunction admits or denies every request, then calls the custom REQUEST Lambdas.",
              [("Checks", "machine token and scopes, closed MCP envelope, approved tool, argument schema, request ID against replay, budget reservation, correlation record"),
               ("Custom Lambdas", "hub first, then spoke, in list order"),
               ("Denials", C("409 REQUEST_REPLAY") + " · " + C("403 BUDGET_EXCEEDED") + " · " + C("403 ADMISSION_DENIED") + " (fail-closed)"),
               ("Timeout", "30 s")]),
            n("pe", "Policy Engine", "Cedar · Dogwood", "AgentCore Policy Engine with no implicit tool permits; forbid wins. The Gateway calls it on every request.",
              [("Mode", PE), ("Source", "hub and spoke Cedar policies from Control's signed bundles, loaded, never edited here")],
              [("Hub policies", ("Policy", "Type", "Mode"),
                [("Refuse tool calls without a catalog signature", "Cedar", "ACTIVE"), ("No public endpoints or unapproved egress", "Cedar", "ACTIVE"),
                 ("Permit disburse only if approve_claim happened within 1 h", "Dogwood", "LOG_ONLY"), ("Session spend: forbid above USD 5", "Dogwood", "ACTIVE")])]),
            n("resp", "Response interceptor", "settle, filter, answer", "AIGP's ResponseFunction settles, filters and answers, then writes cost, metric and trace.",
              [("Settle", "the reservation in the ledger, else " + C("503 SETTLEMENT_UNAVAILABLE") + " (fail closed)"),
               ("Filter", C("tools/list") + " to the approved tools"), ("Custom Lambdas", "RESPONSE Lambdas, hub then spoke, fail-closed"),
               ("Telemetry", "cost, request metric and trace after the answer, through DynamoDB Streams"), ("Timeout", "60 s")]),
            n("custom", "Custom interceptors", "Lambda ARNs, chained", "Hub interceptors run first, then the spoke's, in list order.",
              [("In both profiles", ICPT), ("Grant", "lambda:InvokeFunction on each ARN for AIGP's interceptor role"), ("Limits", "idempotent, under the 6 MB synchronous payload")],
              [("Chain", ("Order", "Lambda", "Point", "Level"),
                [("1", C("pii-redact"), "REQUEST", "hub"), ("2", C("audit-tag"), "REQUEST, RESPONSE", "hub"), ("3", C("response-scrub"), "RESPONSE", "hub"),
                 ("4", C("claims-mask"), "REQUEST", "spoke Retail Banking")])]),
            n("xregistry", "Agent Registry", "approved tools and agents", "Approved tools and agents from bundle v6, plus each spoke's targets.",
              [("Stages", STAGES)],
              [("Entries", ("Entry", "Kind", "Version", "Level"),
                [("doc-search", "retrieval tool", "2.1.0", "hub"), ("ticket-create", "tool", "1.0.3", "hub"), ("summarise", "skill", "0.4.0", "hub"),
                 ("calendar-mcp", "MCP server", "1.2.0", "hub (shared)"), ("claims-mcp", "MCP server", "0.2.0", "spoke Retail Banking"),
                 ("claims-lookup", "tool", "0.3.0", "spoke Retail Banking"), ("fraud-score", "tool", "2.2.0", "spoke Payments")])]),
            n("xmodels", "Bedrock models", "inference profiles", "Models through the inference profiles, with the route policies from the bundles.",
              [("Guardrail", "pii-strict v3 (hub) + spoke additions on every model route")],
              [("Routes", ("Model", "Route policy"), [("model-a", "primary · quota 200 rpm · cost cap · us-west-2"), ("model-b", "fallback for model-a"),
                                                      ("model-c", "blocked: not approved for customer data")])]),
            n("xmcp", "MCP servers", "Gateway targets", "Every MCP server is a Gateway target: shared servers once per hub (E1), spoke servers per spoke (Execute spoke). Retrieval (doc-search) is a Gateway tool target too.",
              [("Through the Gateway", "inbound auth, outbound credentials (AgentCore Identity), tool lists filtered by policy, tracing and budgets")],
              [("Targets", ("Server", "Level", "Attached in"),
                [("calendar-mcp", "hub (shared)", "Execute universal (E1)"), ("hr-directory-mcp", "hub (shared)", "Execute universal (E1)"),
                 ("claims-mcp", "spoke Retail Banking", "Execute spoke")])],
              rel=MCPR),
        ]),
        ("Dedicated · per use case (E2)", [
            n("runtime", "AgentCore Runtime", "onboarding-agent", "Hosts the use-case agent from the signed package.",
              [("Package", C("candidate:onboarding-agent@1.4.0")), ("Digest", "the same signed " + C("sha256:e03…") + " at every stage"),
               ("Encryption", C("alias/onboarding-agent-data"))]),
            n("xmemory", "AgentCore Memory", "onboarding-agent", "Use-case memory under the Controller's rules.",
              [("Namespace", C("/tenant/{tenantId}/actor/{actorId}/")), ("Encryption", C("alias/onboarding-agent-memory")),
               ("Strategies", "SEMANTIC and USER_PREFERENCE · 365 days; SUMMARIZATION · 90 days; session events · 30 days")]),
            n("xidentity", "AgentCore Identity", "workload identity, IAM roles", "Every call carries the identity detail Control requires.",
              [("Every call carries", "user, agent, use case, request"), ("On-behalf-of", "required for user-facing tools"), ("Machine client", "client_credentials")]),
            n("secrets", "Secrets Manager", "attribution, client", "Use-case secrets, encrypted with the use-case key.", [("Holds", "attribution, client")]),
            n("state", "DynamoDB state", "per use case", "Use-case state, with the approved key.",
              [("Encryption", C("alias/onboarding-agent-data")), ("Retention", "state 30 days"), ("Backup", "DynamoDB PITR")]),
            n("network", "Isolated network", "VPC, PrivateLink, Network Firewall", "Dedicated network per use case, deployed by the Executor (Agent Island VPC).",
              [("Network", PV("demo: one shared VPC for the use cases", "production: an isolated VPC per use case with no direct exits")), ("Resources", "VPC, interface endpoints, Network Firewall"), ("Rule", "No public endpoints or unapproved egress")]),
            n("ledger", "Budget ledger", "FinOps", "The interceptors enforce the limits in the ledger: use case and agent (workload identity) holds, plus the session hold a Dogwood sum policy checks.",
              [("Budget", "USD 50 / day · warn 80% · refuse 100% (LoB USD 2,000, account USD 5,000)"), ("Quota", "200 requests per minute · throttle"),
               ("Circuit breaker", "open after 5 failures in 1 min"), ("Timeout and retries", "30 s · 2 retries"), ("Enforced with", "Gateway admission, AWS Budgets actions")]),
        ]),
        ("Delivery and lifecycle", [
            n("stepfn", "Step Functions", "hook-up per stage", "CD is in Execution: it runs the resolved CD baseline from Control (hub + spoke): one hook-up flow per stage and the promotion, with the same kit digest at every stage. Test → prod waits for an Executor's approval (not the preparer).",
              [("Flow", "Preflight (read only, live facts, IAM analysis) → Apply → Read back → Test call"),
               ("Kit", "Build's signed hook-up kit · " + C("candidate:onboarding-agent@1.4.0")), ("Approved by", "controller:ana"),
               ("Lifecycle", "roll back, pause or drain, retire, tear down")],
              [("Stages · from hub v6, one account", ("Stage", "Environment", "Digest", "Gate"),
                [("1", C("environment:dev"), C("sha256:e03…"), "hook-up flow"), ("2", C("environment:test"), C("sha256:e03…"), "after dev"),
                 ("3", C("environment:prod"), C("sha256:e03…"), "Human approval: an Executor who is not the preparer")])],
              rel="A spoke may add stages, never override or remove the hub's"),
            n("xiam", "IAM analysis", "IAM Access Analyzer", "A preflight item on every plan: the shared platform plan and each stage plan. The results go into the conformance evidence Control reviews in C3.",
              [("Validation", C("ValidatePolicy")), ("Custom policy checks", C("CheckNoNewAccess") + ", " + C("CheckAccessNotGranted") + " against the hub's denied actions"),
               ("Findings", "external access, unused access"), ("Explained by", "the IAM Review agent, which drafts least-privilege fixes and never approves"), ("Mode", IAMM),
               ("Gate", "the deterministic checks")]),
            n("temporal", "Durable workflows", "Step Functions (durable port)", "Long-running use-case runs: running, waiting for a human, failed and retried.",
              [("Engine", "AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)"), ("Drain scope", "retail-banking"),
               ("Actions", "Retry, Cancel and Drain, each with the " + C("execute:durable") + " grant"), ("Drain", "lets running runs finish and starts no new ones")]),
            n("telemetry", "Observability wiring", "E4 · CloudWatch, X-Ray, AgentCore Observability", "The Executor wires each use case's telemetry into Execute's views.",
              [("Logs and metrics", "CloudWatch centralization, cross-account"), ("Traces", "AgentCore Observability, X-Ray"), ("Cost", "cost allocation tags"), ("In both profiles", "the same sinks and click-through; retention " + PV("7 days in demo", "30 days in production"))],
              [("Execute views · CloudWatch dashboards", ("View", "Scope"), [("Platform-wide", "all use cases"), ("LoB filter", "Cognito group"), ("Use-case filter", "per use case")])]),
        ]),
    ])

OBSERVE = dict(title="Observability plane", who="Execute", rule="Watches all use cases, view only",
               labels=["Platform view", "Logs and traces", "Cost", "Quality", "Human review", "Findings", "CloudWatch, X-Ray, AgentCore Observability", "AWS DevOps Agent"])

PLANES = {"control": CONTROL, "build": BUILD, "exec": EXEC}
LINKS = {"control-build": "Build verifies the signed bundles · submits candidates to Control",
         "build-exec": "Control's approved release and signed bundles reach Execution",
         "exec-observe": "Execution populates observability (E4)"}


def _check():
    for k, p in PLANES.items():
        nodes = [x for _, g in p["groups"] for x in g]
        ids = [x["id"] for x in nodes]
        assert len(nodes) >= 5, (k, len(nodes))
        assert len(ids) == len(set(ids)), k
        for x in nodes:
            assert x["kv"] or x["tables"], (k, x["id"])
            assert all(len(r) == len(t["h"]) for t in x["tables"] for r in t["r"]), (k, x["id"])
        assert all(r in ids for _, r in p["runs"]), k


_check()

DATA = dict(planes={k: dict(title=p["title"], who=p["who"], rule=p["rule"], runs=p["runs"],
                            groups=[dict(name=g, nodes=ns) for g, ns in p["groups"]]) for k, p in PLANES.items()},
            observe=OBSERVE, links=LINKS, order=["control", "build", "exec", "observe"])

OV_CSS = r'''
html[data-profile=production] .ov-pd,html:not([data-profile=production]) .ov-pp{display:none}
.ov{--ov-c:#6741ae;--ov-s:#f1ebfb;--ov-b:#c8b5e7;container-type:inline-size;font-size:13px;color:#16191f;margin:0 0 16px}
.ov[data-plane=build]{--ov-c:#006b70;--ov-s:#e9f5f5;--ov-b:#9acbd0}
.ov[data-plane=exec]{--ov-c:#9f4c08;--ov-s:#fff2e5;--ov-b:#e6bc90}
.ov *{box-sizing:border-box}
.ov ::selection{background:var(--ov-s)}
.ov-runs{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:0 0 12px}
.ov-runs>span{font-size:12px;font-weight:700;color:#414d5c;margin-right:4px}
.ov-run{font:inherit;font-size:12px;line-height:1;padding:6px 10px;border:1px solid var(--ov-b);border-radius:6px;background:#fff;color:var(--ov-c);cursor:pointer}
.ov-run:hover{background:var(--ov-s)}
.ov-body{display:grid;grid-template-columns:minmax(0,1fr);gap:16px;align-items:start}
.ov.open .ov-body{grid-template-columns:minmax(0,1fr) minmax(320px,380px)}
@container (max-width:820px){.ov.open .ov-body{grid-template-columns:minmax(0,1fr)}}
.ov-map{display:flex;flex-direction:column;border:1px solid #d5dbdb;border-radius:8px;background:#fff;padding:12px;box-shadow:0 1px 2px rgba(0,7,22,.06)}
.ov-lane{border:1px solid #e9ebed;border-radius:2px;background:#f7f8f8;padding:0}/* padding:0 overrides the page-wide section padding */
.ov-lane>header{display:flex;flex-wrap:wrap;align-items:baseline;gap:2px 10px;padding:7px 12px;background:#eef0f1;color:#5f6b7a}
.ov-lane>header b{font-size:13px;color:#5f6b7a}
.ov-lane>header span{font-size:12px}
.ov-lane>header .ov-who{margin-left:auto}
.ov-ghost{display:flex;flex-wrap:wrap;gap:4px;padding:8px 12px;margin:0;list-style:none}
.ov-ghost li{font-size:11.5px;line-height:1;padding:5px 8px;border:1px dashed #c6ccd2;border-radius:2px;color:#7d8998;background:#fbfbfb}
.ov-lane.is-live{border:1.5px solid var(--ov-c);background:#fff}
.ov-lane.is-live>header{background:var(--ov-c);color:#fff}
.ov-lane.is-live>header b,.ov-lane.is-live>header span{color:#fff}
.ov-groups{columns:200px auto;column-gap:16px;padding:12px}
.ov-g{margin:0 0 14px}.ov-g h4{break-after:avoid}.ov-g li{break-inside:avoid;padding-bottom:6px}.ov-g ul{display:block!important}.ov-g:last-child{margin-bottom:0}
.ov-g h4{margin:0 0 6px;font-size:12px;font-weight:700;color:var(--ov-c)}
.ov-g ul{display:grid;gap:6px;margin:0;padding:0;list-style:none}
.ov-n{display:block;width:100%;text-align:left;font:inherit;padding:7px 10px 8px;border:1px solid #d5dbdb;border-radius:2px;background:#fff;color:#16191f;cursor:pointer;transition:background-color .15s ease-out,border-color .15s ease-out}
.ov-n b{display:block;font-size:13px;font-weight:600;line-height:1.3}
.ov-n span{display:block;font-size:12px;line-height:1.35;color:#5f6b7a;margin-top:1px}
.ov-n:hover{background:#f2f8fd;border-color:#0972d3}
.ov-n[aria-pressed=true]{background:#f2f8fd;border-color:#0972d3;box-shadow:inset 0 0 0 1px #0972d3}
.ov-n[aria-pressed=true] b{color:#034b8c}
.ov-n:focus-visible,.ov-run:focus-visible,.ov-x:focus-visible{outline:2px solid #0972d3;outline-offset:2px}
.ov-link{display:flex;align-items:center;gap:8px;padding:4px 0 4px 22px;font-size:11.5px;color:#5f6b7a}
.ov-link svg{flex:none;color:#9ba7b6}
.ov-panel{border:1px solid #d5dbdb;border-radius:8px;background:#fff;box-shadow:0 2px 8px rgba(0,7,22,.10);position:sticky;top:12px;max-height:calc(100vh - 24px);overflow:auto;animation:ov-in .2s cubic-bezier(.16,1,.3,1)}
@keyframes ov-in{from{opacity:.4;transform:translateX(8px)}to{opacity:1;transform:none}}
@media (prefers-reduced-motion:reduce){.ov-panel{animation:none}.ov-n{transition:none}}
@container (max-width:820px){.ov-panel{position:static;max-height:none}}
.ov-ph{display:flex;align-items:flex-start;gap:8px;padding:14px 16px 12px;border-bottom:1px solid #e9ebed;border-top:3px solid var(--ov-c);border-radius:8px 8px 0 0}
.ov-ph h3{margin:0;font-size:16px;font-weight:700;line-height:1.3;outline:none}
.ov-ph p{margin:2px 0 0;font-size:12px;color:#5f6b7a}
.ov-x{margin-left:auto;flex:none;width:28px;height:28px;display:grid;place-items:center;border:0;border-radius:6px;background:transparent;color:#414d5c;cursor:pointer}
.ov-x:hover{background:#f2f3f3;color:#16191f}
.ov-pb{padding:12px 16px 16px}
.ov-what{margin:0 0 12px;line-height:1.5;color:#414d5c;max-width:65ch}
.ov-rel{display:inline-block;margin:0 0 12px;font-size:12px;padding:3px 8px;border-radius:6px;background:var(--ov-s);color:var(--ov-c)}
.ov-kv{display:grid;gap:10px;margin:0 0 14px}
.ov-kv div{display:grid;gap:2px}
.ov-kv dt{font-size:12px;color:#5f6b7a}
.ov-kv dd{margin:0;line-height:1.45;overflow-wrap:anywhere}
.ov code{font-family:"SFMono-Regular",Consolas,"Liberation Mono",monospace;font-size:11.5px;background:#f4f4f4;padding:1px 4px;border-radius:3px;overflow-wrap:anywhere}
.ov-tw{overflow-x:auto;margin:0 0 14px}
.ov-t{width:100%;border-collapse:collapse;font-size:12.5px;font-variant-numeric:tabular-nums}
.ov-t caption{text-align:left;font-size:13px;font-weight:700;padding:0 0 6px}
.ov-t th{text-align:left;font-weight:700;color:#414d5c;font-size:12px;padding:6px 8px;border-bottom:1px solid #d5dbdb;background:#fafafa;white-space:nowrap}
.ov-t td{padding:6px 8px;border-bottom:1px solid #e9ebed;vertical-align:top;line-height:1.4}
.ov-t tr:last-child td{border-bottom:0}
.ov-t code{white-space:nowrap}
.ov-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
@container (max-width:560px){
 .ov-map{padding:8px}
 .ov-groups{columns:1;padding:10px}
 .ov-runs>span{width:100%}
 .ov-ghost{display:none}
 .ov-lane>header .ov-who{margin-left:0}
 .ov-link{padding-left:10px}
}
'''

_JS = r'''
(function(){
var D=__OVDATA__;
var ARROW='<svg width="12" height="16" viewBox="0 0 12 16" aria-hidden="true"><path d="M6 1v13M2 10l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>';
var CLOSE='<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 4l8 8M12 4l-8 8" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>';
function esc(s){return String(s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
function nodes(p){return [].concat.apply([],p.groups.map(function(g){return g.nodes;}));}
function find(p,id){return nodes(p).filter(function(x){return x.id===id;})[0]||null;}
function lane(k,live,sel){
 var p=k==='observe'?D.observe:D.planes[k], id='ov-'+k+'-'+Math.random().toString(36).slice(2,7);
 var h='<section class="ov-lane'+(live?' is-live':'')+'" aria-labelledby="'+id+'"><header><b id="'+id+'">'+esc(p.title)+'</b><span>'+esc(p.rule)+'</span><span class="ov-who">'+esc(p.who)+'</span>'+(live?'':'<span class="ov-sr">, other plane, shown for context</span>')+'</header>';
 if(live) h+='<div class="ov-groups">'+p.groups.map(function(g){return '<div class="ov-g"><h4>'+esc(g.name)+'</h4><ul>'+g.nodes.map(function(x){
   return '<li><button type="button" class="ov-n" data-ov-n="'+x.id+'" aria-pressed="'+(sel===x.id)+'" aria-controls="'+id+'-p"><b>'+esc(x.label)+'</b><span>'+esc(x.svc)+'</span></button></li>';}).join('')+'</ul></div>';}).join('')+'</div>';
 else h+='<ul class="ov-ghost" aria-hidden="true">'+(p.labels||nodes(p).map(function(x){return x.label;})).map(function(l){return '<li>'+esc(l)+'</li>';}).join('')+'</ul>';
 return h+'</section>';}
function link(t){return '<div class="ov-link">'+ARROW+'<span>'+esc(t)+'</span></div>';}
function table(t){return '<div class="ov-tw"><table class="ov-t"><caption>'+esc(t.cap)+'</caption><thead><tr>'+t.h.map(function(x){return '<th scope="col">'+esc(x)+'</th>';}).join('')+'</tr></thead><tbody>'
 +t.r.map(function(r){return '<tr>'+r.map(function(c){return '<td>'+c+'</td>';}).join('')+'</tr>';}).join('')+'</tbody></table></div>';}
function panel(p,x,pid){
 return '<aside class="ov-panel" id="'+pid+'" aria-labelledby="'+pid+'-h"><div class="ov-ph"><div><h3 id="'+pid+'-h" tabindex="-1">'+esc(x.label)+'</h3><p>'+esc(p.title)+' · '+esc(x.svc)+'</p></div>'
 +'<button type="button" class="ov-x" data-ov-x aria-label="Close configuration">'+CLOSE+'</button></div><div class="ov-pb">'
 +'<p class="ov-what">'+esc(x.what)+'</p>'+(x.rel?'<span class="ov-rel">'+esc(x.rel)+'</span>':'')
 +(x.kv.length?'<dl class="ov-kv">'+x.kv.map(function(r){return '<div><dt>'+esc(r[0])+'</dt><dd>'+r[1]+'</dd></div>';}).join('')+'</dl>':'')
 +x.tables.map(table).join('')+'</div></aside>';}
function render(plane,mount,state){
 var p=D.planes[plane]; if(!p||!mount) return;
 state=state||{}; state.ov=state.ov||{};
 var sel=state.ov[plane]&&find(p,state.ov[plane])?state.ov[plane]:null;
 var uid=mount.__ovId||(mount.__ovId='ovm'+Math.random().toString(36).slice(2,8)), pid=uid+'-p';
 var o='<div class="ov'+(sel?' open':'')+'" data-plane="'+plane+'">'
  +'<div class="ov-runs" role="group" aria-label="What runs"><span>What runs</span>'+p.runs.map(function(r){return '<button type="button" class="ov-run" data-ov-n="'+r[1]+'">'+esc(r[0])+'</button>';}).join('')+'</div>'
  +'<div class="ov-body"><div class="ov-map" role="group" aria-label="'+esc(p.title)+' map: select a component to see its configuration">';
 D.order.forEach(function(k,i){
  if(i) o+=link(D.links[D.order[i-1]+'-'+k]);
  o+=lane(k,k===plane,sel).replace(/aria-controls="[^"]*"/g,'aria-controls="'+pid+'"');});
 o+='</div>'+(sel?panel(p,find(p,sel),pid):'')+'</div></div>';
 mount.innerHTML=o;
 if(mount.__ovBound) {mount.__ovArgs=[plane,state]; return;}
 mount.__ovBound=true; mount.__ovArgs=[plane,state];
 function set(id,focus){var a=mount.__ovArgs; a[1].ov[a[0]]=id; render(a[0],mount,a[1]);
  if(focus==='panel'){var h=mount.querySelector('.ov-panel h3'), m=mount.querySelector('.ov-map'); if(h){h.focus({preventScroll:true}); var r=h.getBoundingClientRect(); var pn=h.closest('.ov-panel'), f=h.closest('.con-frame'); if(m&&r.top>=m.getBoundingClientRect().bottom){if(f) f.scrollTop+=pn.getBoundingClientRect().top-f.getBoundingClientRect().top-8; else pn.scrollIntoView({block:'nearest'});} else if(r.top<0||r.bottom>innerHeight) h.scrollIntoView({block:'nearest'});}}
  else if(focus){var b=mount.querySelector('.ov-n[data-ov-n="'+focus+'"]'); if(b) b.focus({preventScroll:true});}}
 mount.addEventListener('click',function(e){
  var x=e.target.closest('[data-ov-x]'); if(x){var cur=mount.__ovArgs[1].ov[mount.__ovArgs[0]]; set(null,cur); return;}
  var b=e.target.closest('[data-ov-n]'); if(!b||!mount.contains(b)) return;
  var id=b.getAttribute('data-ov-n'), a=mount.__ovArgs, same=a[1].ov[a[0]]===id&&b.classList.contains('ov-n');
  set(same?null:id, b.classList.contains('ov-run')||matchMedia('(max-width:820px)').matches&&!same?'panel':id);});
 mount.addEventListener('keydown',function(e){
  var a=mount.__ovArgs; if(e.key==='Escape'&&a[1].ov[a[0]]){e.stopPropagation(); e.preventDefault(); set(null,a[1].ov[a[0]]);}});}
function mountAll(root,state){(root||document).querySelectorAll('[data-ov-plane]').forEach(function(m){render(m.getAttribute('data-ov-plane'),m,state);});}
window.AIGP_OV={render:render,mountAll:mountAll,planes:Object.keys(D.planes)};
})();
'''

OV_JS = _JS.replace("__OVDATA__", json.dumps(DATA, ensure_ascii=False).replace("</", "<\\/"))
