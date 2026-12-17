"""Capabilities tab (tab id `capabilities`) for docs/platform-planes.html.

Usage: python3 capabilities.py [ORIGINAL.html] [platform-planes.md]   -> writes capabilities.html next to this file.
Top: a one-line intro, the Demo | Production switch and the totals. Then a plane picker (Control, Build, Execution,
Observability, Outside the planes), one per persona (source/JOURNEYS-MODEL.md). Each plane lists its persona's journey steps with
their AWS services and an honest today status, then what works "Today" and what "Production adds" (switches, gaps, P1-P10 targets), plus a closed disclosure with the plane's duties and value table (ids capflow-1..3). Selecting an item fills the
side panel (a full-screen sheet below 900 px) with its details and its one related flow. The switch uses the shared AIGP.profile API.
Capability data is ported from the earlier interactivity layer (CAPS, 77 items) and extended. Gap facts are parsed from the md.
Stdlib only, no network.
"""
import html
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from jmap import TBI_CSS, export_status, target_only, tbi  # noqa: E402

PROFILES = {
    "demo": (
        "Demo keeps every plane feature and lowers only retention: data Delete, PITR off, bucket versioning Suspended, "
        "table protection off, logs 7 days. Every test path and gate step runs and approvals are KMS-signed, as in production (v23). "
        "The approved relaxations (v24): guardrails and evaluations off by default, policy engine LOG_ONLY, advisory IAM findings report-only, an 8 h window, "
        "one shared VPC, one key per use case without rotation, and KMS signing of the kit and bundles without the SLSA release chain. Security checks stay on."
    ),
    "prod": (
        "Production turns it all back on: nothing skipped, data Retain, PITR on, versioning Enabled, table "
        "protection on, logs 30 days, KMS-signed approvals, guardrails and evaluations on, key rotation on (one key per use case), and the full release chain (KMS/DSSE/SLSA provenance, SBOM, Object Lock, attestation). Its values "
        "match the template defaults."
    ),
    "repo": 'The repository is set to mode = "demo" today. Switch with production/switch.sh production, then commit, re-run and redeploy.',
}
SAME = "Same in both profiles."
ON = "On"
RET = "Retain"
# Capability details, ported from enhance.py. Schema: w what it is, y why it matters, d demo value, p production value,
# f where it lives, g related gap numbers. Sources: docs/platform-planes.md, docs/production-hardening.md, hardening.toml.
CAPS = {
    # Overview table: production-hardening.md "What demo mode lowers"
    "ov:1": dict(w="Slow tests that check release packaging, release trust and repository tidiness, not plane features.",
                 y="They find a packaging, release-trust or naming regression before release time.",
                 d="Today the demo profile skips 13 test paths (SDK suite 194 s to 40 s): a defect, to fix to the production behaviour (v23).",
                 td="None skipped, as in production (v23).", p="None skipped.",
                 f="production/hardening.toml (skip_tests); root conftest.py", g=[]),
    "ov:2": dict(w="The slowest local gate steps: release-receipts, sdk-build, detached-signature-verifier (Go) and browser-desktop-and-narrow (Playwright).",
                 y="They find a broken build, a rewritten receipt or a browser layout fault before release.",
                 d="Today the demo profile skips 4 steps: a defect, to fix to the production behaviour (v23).",
                 td="All steps run, as in production (v23).", p="All steps run.",
                 f="production/hardening.toml (skip_gate_steps); tools/local_ci.py", g=[]),
    "ov:3": dict(w="What a pull request must contain.",
                 y="Production asks for more review evidence per change.",
                 d="Today the demo rule asks only for tests of the changed area and short pull request text: a defect, to fix to the production behaviour (v23).",
                 td="Full evidence rules, as in production (v23).",
                 p="Full evidence rules.", f="CONTRIBUTING.md#demo-mode (a written rule, not a toml value)", g=[]),
    "ov:4": dict(w="How an onboarded application proves where its source code came from.",
                 y="With the demo key, anyone who has the key is a trusted builder.",
                 d="Today the demo profile uses an HMAC-SHA256 demo key verifier (AIGP_CONSOLE_ONBOARDING_FACTORY = aigp_console_api.onboarding.demo:install): a defect, to fix to the production behaviour (v23).",
                 td="KMS/DSSE/SLSA trust chain, as in production (v23).",
                 p="Hook empty: KMS/DSSE/SLSA trust chain. The demo factory refuses to load in production mode.",
                 f="production/hardening.toml ([profiles.*.console]); apps/console/api/src/aigp_console_api/onboarding/demo.py", g=[11, 12]),
    "ov:A": dict(w="What CloudFormation does with tables, buckets and log groups when a stack is deleted.",
                 y="With Delete, deleting a stack loses its data. A deleted resource cannot be restored.",
                 d="DataDeletionPolicy = Delete", p="DataDeletionPolicy = Retain",
                 f="production/hardening.toml ([profiles.*.infra]); console.yaml, application-service-binding.yaml, coordination-read-verifier.yaml. host.py applies it to the Console stack only; other templates need the generated override file.", g=[]),
    "ov:B": dict(w="Undo history for DynamoDB tables (point-in-time recovery) and S3 objects (versioning), and protection against deleting a table.",
                 y="Without them there is no rollback after a bad write or delete.",
                 d="PointInTimeRecovery = false, BucketVersioning = Suspended, TableDeletionProtection = false",
                 p="true, Enabled, true. ConsoleManifestBucket versioning is always Enabled.",
                 f="production/hardening.toml; console.yaml, application-service-binding.yaml, shared-services.yaml", g=[]),
    "ov:C": dict(w="How many days CloudWatch keeps Console, verifier and interceptor logs.",
                 y="Less history for investigations. Decision records need audit retention beyond telemetry (gap 7).",
                 d="LogRetentionDays = 7", p="LogRetentionDays = 30",
                 f="production/hardening.toml; console.yaml, shared-interceptors.yaml, coordination-read-verifier.yaml", g=[7]),
    "ov:D": dict(w="The record that a person approved the exact plan before a deployment runs.",
                 y="The approve step is required in both. An unsigned record can be forged by anyone who can write the store.",
                 d="Today the demo profile still loads the unsigned digest proof (issuer:aigp-demo-unsigned): a defect, to fix to the production path (v15, v23).",
                 p="KMS-signed proof (KmsApprovalIssuer) from aigp_console_api.providers.aws.reference:approval_issuer_factory.",
                 f="production/hardening.toml (AIGP_CONSOLE_APPROVAL_ISSUER); apps/console/api/src/aigp_console_api/demo_mode.py", g=[8, 24]),
    "ov:E": dict(w="A contributor rule: keep the stored form (canonical bytes and digests) of signed plans unchanged.",
                 y="If the form changes, plans signed before the change may no longer verify. Runtime digest checks do not change.",
                 d="Today the demo waives it: a defect, to fix to the production behaviour (v23).", td="Rule applies, as in production (v23).", p="Rule applies.", f="CONTRIBUTING.md#contracts-and-evidence (a written rule)", g=[]),
    # Always on in both: production-hardening.md "Always on in both modes"
    "on:Gitleaks secret scan": dict(w="Scans the source for committed secrets such as keys and tokens.",
                 y="A leaked secret is a security incident, so no profile turns this off.", d=ON, p=ON,
                 f="scripts/check_secrets.py; tools/local_ci.py", g=[]),
    "on:lint and lock checks": dict(w="Ruff lint, uv lock --check and the npm lock check in the gate.",
                 y="Code and dependencies match what was reviewed.", d=ON, p=ON, f="tools/local_ci.py", g=[]),
    "on:credential-free gate": dict(w="The local gate runs without cloud credentials.",
                 y="A gate run cannot change a real AWS account.", d=ON, p=ON, f="tools/local_ci.py", g=[]),
    "on:authorization / Cedar / policy checks": dict(w="Every Console action is authorized (for example control:activate). A Cedar policy engine in ENFORCE mode decides Gateway tool calls; only the engine ships, no AIGP code writes its policies.",
                 y="Who can do what is the same in both profiles.", d=ON, p=ON,
                 f="apps/console/api/src/aigp_console_api/main.py; shared-services.yaml (policy engine)", g=[]),
    "on:account, Region and teardown guards": dict(w="Deploys and teardowns check the target account and Region. Teardown deletes only resources whose names and tags prove ownership.",
                 y="They make frequent demo teardown safe.", d=ON, p=ON,
                 f="sdk/delivery/…/deployment/teardown.py", g=[21]),
    "on:oidc pin (hosted Console)": dict(w="A hosted Console must use OIDC sign-in.",
                 y="Stops a hosted Console from running with a weaker sign-in mode. A Guard rule file exists, but no gate step runs Guard files today.",
                 d=ON, p=ON, f="apps/console/infra/guard/console.guard", g=[20]),
    "on:FinOps budget reservation": dict(w="The Gateway request interceptor reserves budget before a call; the response interceptor settles it.",
                 y="No call runs without a budget. If settlement cannot be proven, the caller gets 503.", d=ON, p=ON,
                 f="apps/console/api/src/aigp_console_api/providers/aws/shared_gateway.py", g=[]),
    "on:Gateway interceptors": dict(w="Lambda functions called on each Gateway request and response. Closed by default: any error denies (403; 503 only for retryable hold contention before dispatch).",
                 y="They check token scopes, tool binding and arguments on every call.", d=ON, p=ON,
                 f="shared-interceptors.yaml; providers/aws/shared_gateway.py", g=[26]),
    # Retain in both: platform-planes.md "Stay Retain in both profiles"
    "ret:KMS keys": dict(w="Shared keys: ConsoleKey (Console state), ConsoleCandidateKey (Build: signs candidates), ConsoleApprovalKey (Execution: the API role signs approvals, the worker verifies), SourceSigningKey (Build: onboarding source admission).",
                 y="Data encrypted or signed with a deleted key can no longer be read or verified. Cost: about $1 per month per key after a demo stack is deleted.",
                 d=RET, p=RET, f="console.yaml:300, 949, 965; application-service-binding.yaml:46", g=[]),
    "ret:Cognito pools": dict(w="The Console user pool, the Gateway resource server and the machine clients.",
                 y="Deleting them removes every user and Gateway client. They keep costing after a demo stack is deleted.",
                 d=RET, p=RET, f="console.yaml:1315; shared-services.yaml:102; application-service-binding.yaml:89", g=[]),
    "ret:secrets": dict(w="Secrets Manager: the onboarding cursor key (Console), the attribution secret (correlation proof) and each machine-client secret (Control identity).", y="They keep costing after a demo stack is deleted. Why they stay Retain is not stated in the sources (unconfirmed).",
                 d=RET, p=RET, f="console.yaml:287; application-service-binding.yaml:69, 106", g=[]),
    "ret:Lambda versions": dict(w="AWS::Lambda::Version resources (published function versions).",
                 y="Why they stay Retain is not stated in the sources (unconfirmed).", d=RET, p=RET,
                 f="apps/console/infra/templates/*.yaml", g=[]),
    "ret:interceptor log groups": dict(w="The RequestLog, ResponseLog and ReconcileLog groups of the Gateway interceptors.",
                 y="They hold Gateway decisions. Only their retention days follow the profile.",
                 d="Retain · 7 days", p="Retain · 30 days", f="apps/console/infra/templates/shared-interceptors.yaml:50-86", g=[7]),
    "ret:shared-services resources": dict(w="GatewayResourceServer, the RequestRouting table, GatewayPolicyEngine and the Gateway.",
                 y="Every use case shares them.", d="Retain (RequestRouting PITR follows the profile)", p=RET,
                 f="apps/console/infra/templates/shared-services.yaml", g=[]),
    # Control plane: platform-planes.md "Control plane"
    "control:Define versioned controls once": dict(w="The Platform Controller writes a control profile for a scope (platform, line of business, use case): a versioned, digest-bound definition.",
                 y="Every use case meets one definition, written once.", f="sdk/runtime/…/core/control_profiles.py", g=[]),
    "control:Publish gates and limits": dict(w="Build refuses a release that misses the active controls; Execution applies the same profile on every live call.",
                 y="Today only the Build half works. The runtime never receives the profile.", f="apps/console/api/src/aigp_console_api/services.py; providers/aws/shared_gateway.py", g=[2]),
    "control:Own required evaluations": dict(w="Control lists the evaluations every release must pass.",
                 y="Today the Builder's manifest owns them and can set them to empty.", f="apps/console/api/src/aigp_console_api/operations.py", g=[5]),
    "control:Prove controls work": dict(w="Drift checks, policy tests and kill-switch drills, with owner sign-off before restore.",
                 y="Nothing proves a control is live today.", f="No code yet (gap 14).", g=[14]),
    "control:Hub and spoke": dict(w="The hub publishes a baseline. A spoke inherits it and can only make it stricter.",
                 y="Lines of business share one enterprise floor.", f="apps/console/api/src/aigp_console_api/services.py (effective())", g=[13]),
    "control:Digest-bound profiles, fenced activation": dict(w="profile@version with a sha256 digest. Lifecycle: draft → simulate → impact → activate → rollback. Activation is fenced and writes a ControlEvent.",
                 y="An active profile cannot change silently.", f="sdk/runtime/…/core/control_profiles.py:22-68; services.py:64-320", g=[]),
    "control:Baseline narrows only": dict(w="Per-application EnterpriseControls. A profile cannot weaken them: scalars must match and lists must be supersets, else 422 universal_controls_required.",
                 y="A team cannot lower the enterprise floor.", f="enterprise_contracts.py:13-40; enterprise.py:59-132", g=[]),
    "control:Control gates Build": dict(w="Validation fails on CONTROL_NOT_ACTIVE or CONTROL_BINDING_STALE. Nomination is refused if the binding, owner configuration, build setup or governance digest changed, or the candidate is unsigned.",
                 y="Only candidates built under the active controls can move on.", f="services.py:365-395; enterprise.py:135-212", g=[]),
    "control:Owner configuration not applied": dict(w="Owner configuration for 29 capabilities is validated and folded into a digest, but nothing applies it to an IdP, Gateway or policy engine.",
                 y="The configuration is checked, not enforced.", f="apps/console/api/src/aigp_console_api/control_configuration.py", g=[2]),
    "control:Inheritance: 422": dict(w="parent_profile_refs exists, but any parent profile returns 422: \"Inherited Control profiles require an adopter resolver\".",
                 y="Hub and spoke cannot work yet.", f="services.py:115-125,322-337", g=[13]),
    "control:No bundle reaches the runtime (gap 2)": dict(w="Activation records the profile; nothing publishes it to the runtime.",
                 y="Execution enforces only what the shared stack was deployed with.", f="services.py (activate()); 🎯 core/control_bundle.py (CTL-1)", g=[2]),
    "control:At least seven mode vocabularies (gap 3)": dict(w="ControlMode defaults to enforce, but SDK settings use other vocabularies that default to LOG_ONLY or observe.",
                 y="\"Enforce\" in Control can stay log-only in the runtime.", f="core/control_profiles.py:14-19; shared/config/features.py", g=[3]),
    "control:Evaluations not Control-owned (gap 5)": dict(w="Mandatory evaluations come from the Builder's system manifest.",
                 y="A Builder can set them to empty.", f="apps/console/api/src/aigp_console_api/operations.py:323-329", g=[5]),
    "control:No hub-and-spoke (gap 13)": dict(w="Any parent profile returns 422.", y="Spokes cannot inherit the hub baseline.",
                 f="services.py:115-125", g=[13]),
    "control:No control-health check (gap 14)": dict(w="Nothing checks that the deployed policy engine and Gateway mode match the active profile.",
                 y="A control can drift without anyone knowing.", f="No code yet.", g=[14]),
    "control:ConsoleStateTable (all control state)": dict(t="ConsoleStateTable (all Console state)", w="One DynamoDB table with the Console state of all planes: control profiles and events, build systems and candidates, nominations, approvals and overrides.",
                 y="In demo, deleting the stack deletes this history.", d="Delete · PITR off", p="Retain · PITR on",
                 f="apps/console/infra/templates/console.yaml:343-370; providers/aws/state.py", g=[]),
    "control:Profiles, narrowing, gating, Cedar control:*": dict(w="All control logic: profiles, baseline narrowing, Build gating and Cedar authorization of control:* actions.",
                 y="Control behaves the same in both profiles.", f="services.py; enterprise.py", g=[]),
    "control:Gateway ENFORCE, FinOps reservation": dict(w="The Gateway policy engine runs in ENFORCE mode, and the interceptor reserves budget before dispatch.",
                 y="The mode is fixed in the template, not read from the profile.", d=ON, p=ON,
                 f="shared-services.yaml:171; providers/aws/shared_gateway.py", g=[2, 3]),
    # Build plane: platform-planes.md "Build plane"
    "build:Start from approved patterns": dict(w="Teams start from approved templates, skills, tools and prompts, not a blank page.",
                 y="Today the SDK ships two templates, each with only a GUIDE.md.", f="sdk/delivery/…/development/templates.py", g=[10]),
    "build:Test against Control thresholds": dict(w="Contract tests and evaluations of quality, safety and cost, against thresholds set by Control.",
                 y="Release evidence must be real and Control-owned.", f="sdk/runtime/…/governance/evaluation/", g=[4, 5]),
    "build:Package one signed version": dict(w="One exact, unchangeable artifact (for example an ECR image behind an immutable AgentCore Runtime version), with release manifest, SBOM and provenance.",
                 y="Today the hosted artifact is a JSON manifest and the artifact fields are optional.", f="contracts.py:297-298; providers/aws/reference.py:288-315", g=[6]),
    "build:Hand over to Control": dict(w="Control qualifies and registers the candidate. CI/CD and human approval keep merge and deploy authority.",
                 y="People keep the final say.", f="enterprise.py:184-212 (nominate)", g=[9]),
    "build:Compose, bind, validate in Console": dict(w="A Builder saves a system manifest, binds it to a Control profile version and digest, and validation checks it.",
                 y="Builds start under the active controls.", f="main.py:1295; services.py:356-403; ControlBuild.tsx", g=[25]),
    "build:SDK release gate": dict(w="produce_release_candidate refuses a candidate without a passing evaluation, every required check, bound certification evidence and a content-addressed artifact.",
                 y="Unevaluated candidates cannot be released.", f="sdk/…/ci/release/candidates.py:50-125", g=[]),
    "build:Hosted worker: reference adoption only": dict(w="The hosted CI worker certifies only the reference adoption. Any other composition is refused.",
                 y="Other use cases cannot be certified without writing a worker.", f="providers/aws/reference.py:225-251", g=[9]),
    "build:Two prose-only templates": dict(w="The development CLI generates projects, but the two SDK templates contain only a GUIDE.md.",
                 y="No team gets a runnable project on day one.", f="sdk/delivery/…/development/templates.py:16-46", g=[10]),
    "build:Synthetic local pass (gap 4)": dict(w="The local candidate claims console-local-validation passed 1/1 with score 1.0.",
                 y="Evidence overstates what ran.", f="apps/console/api/src/aigp_console_api/services.py:652-700", g=[4]),
    "build:Builder-owned evaluations (gap 5)": dict(w="The Builder decides which evaluations are mandatory.", y="A Builder can remove them.",
                 f="operations.py:323-329", g=[5]),
    "build:Weak artifact contract (gap 6)": dict(w="artifact_ref and artifact_digest are optional; ReleaseStandard is not enforced.",
                 y="A release is not pinned to an image or runtime version.", f="contracts.py:297-298; ci/release/standards.py", g=[6]),
    "build:No generic CI worker (gap 9)": dict(w="Only the reference adoption can be certified.", y="Every other team writes its own worker.",
                 f="providers/aws/reference.py:225-251", g=[9]),
    "build:No runnable templates (gap 10)": dict(w="Two prose-only guides, no --pattern scaffold.", y="Adoption is hand-written.",
                 f="sdk/delivery/…/development/", g=[10]),
    "build:Tests, gate, contributor rules (items 1–3)": dict(w="Shared items 1 to 3 of the overview table: production-only tests, heavy gate steps and contributor ceremony.",
                 y="They protect releases, not plane behavior.", d="Lowered: 13 test paths and 4 gate steps skipped, short PR text.", p="All on.",
                 f="production/hardening.toml; tools/local_ci.py; CONTRIBUTING.md", g=[]),
    "build:Local certification": dict(w="Without a CI worker, the Console makes a local candidate with a synthetic passed evaluation. Nomination refuses it.",
                 y="This follows whether a CI dispatcher is configured (services.py:505), not the profile.",
                 d="Allowed; synthetic pass, cannot nominate.", p="Use the hosted CI worker.", f="services.py:652-700", g=[4]),
    "build:Candidate store": dict(t="Manifest bucket (shared)", w="ConsoleManifestBucket in S3, shared Console storage: KMS-signed candidates (Build), onboarding and authorization config, and large hosting templates.",
                 y="Versioning stays Enabled in both, because host.py pins every artifact by S3 VersionId.",
                 d="Versioning Enabled · Delete", p="Versioning Enabled · Retain", f="console.yaml:373-397; providers/aws/reference.py:303-309; host.py:653-727", g=[]),
    "build:Release receipts, package builds": dict(w="Gate steps that prove what was released and who signed it, and that build the packages.",
                 y="Without them a rewritten receipt or broken build is found only at release time.",
                 d="release-receipts and sdk-build skipped (item 2).", p="Required.", f="tools/local_ci.py", g=[]),
    "build:Signed SDK release (hosted Console)": dict(w="The hosted Console installs only SDK packages that were signed and published.",
                 y="host.py configure checks it in both profiles; local runs do not need it.", d="Required", p="Required",
                 f="apps/console/infra/tools/build_bundle.py (verified_release); host.py", g=[27]),
    # Execution plane: platform-planes.md "Execution plane"
    "exec:Isolate each workload": dict(w="Each use case runs in its own runtime and session, so one failure stays inside one boundary.",
                 y="Limits the damage of one failure.", f="Target duty (primer slide 64); no AIGP file checked for it (unconfirmed).", g=[]),
    "exec:Govern every outside call": dict(w="Model, retrieval, tool and agent calls use approved routes only, through AgentCore Gateway.",
                 y="Today direct Bedrock calls from agents bypass the Gateway controls: a defect in demo and production alike (v23).",
                 ty="Every model call goes through Gateway inference targets in demo and production, so the Gateway controls cover all of them (v23).", f="shared-services.yaml:131-186", g=[30]),
    "exec:Check every request": dict(w="Identity, scopes, action policy and budget are checked before a call goes out.",
                 y="Today overrides and the active profile are not part of that check.", f="providers/aws/shared_gateway.py; shared-services.yaml", g=[1, 2]),
    "exec:Return correlated evidence": dict(w="Telemetry and audit go back on their own path, joined by one correlation ID.",
                 y="Evidence from different systems must join up.", f="providers/aws/shared_gateway.py:644-700", g=[15, 7]),
    "exec:Stop harm at the smallest boundary": dict(w="Scoped circuit breakers and kill switches per agent, use case or platform.",
                 y="Stop one bad agent without stopping everyone.", f="sdk/runtime/…/routing/resilience/fleet.py", g=[1, 16]),
    "exec:Prepare → approve exact plan_digest → execute → verify": dict(w="The Executor (today console-operator) prepares a review. Approval binds to the exact plan_digest for the stage window (v16: 4 h by default). Execute refuses a stale approval or one for another plan. The result must reach verified.",
                 y="What was approved is exactly what runs.", f="main.py:1134-1160; work.py", g=[8]),
    "exec:Shared Gateway: JWT, Cedar ENFORCE": dict(w="One MCP Gateway with a Cognito CUSTOM_JWT authorizer (scope aigp-gateway/invoke) and a Cedar policy engine in ENFORCE mode.",
                 y="Every live call is authenticated and authorized.", f="apps/console/infra/templates/shared-services.yaml:131-186", g=[]),
    "exec:FinOps reservation before dispatch": dict(w="A per-client ledger reserves budget before the call. The response interceptor settles it, idempotent per request ID, and withholds the answer with 403 RESPONSE_WITHHELD when settlement cannot be proven. A retry is charged once. A reconciler runs every 5 minutes.",
                 y="Spend is bounded before it happens.", f="providers/aws/shared_gateway.py:587-642", g=[]),
    "exec:In-process circuit breakers": dict(w="Breakers per key with a failure threshold and a half-open trial. They live in process memory only, so each process has its own copy.",
                 y="Not a shared kill switch.", f="sdk/runtime/…/routing/resilience/circuit_breaker.py:87-105", g=[1]),
    "exec:Overrides stored, never read": dict(w="POST /v1/execute/resilience/overrides stores a versioned, expiring override, but no request path reads it.",
                 y="\"Pause traffic\" does not stop traffic today.", f="services.py:890-988; sdk/runtime/…/routing/resilience/fleet.py:38-86", g=[1]),
    "exec:Overrides not enforced (gap 1)": dict(w="The override reader has no implementation and no caller; console-operator holds execute:resilience.",
                 y="No request is ever denied by an override.", f="sdk/runtime/…/routing/resilience/fleet.py; providers/aws/shared_gateway.py", g=[1]),
    "exec:No decision audit retention (gap 7)": dict(w="Interceptor and policy decision records are audit data, but CloudWatch retention (7 or 30 days) covers telemetry only.",
                 y="Decisions cannot be shown later to an auditor.", f="shared-interceptors.yaml (log groups)", g=[7]),
    "exec:No separation of duties (gap 8)": dict(w="Hosted e2e prepares and approves with the same Executor (today one console-operator user).", y="One person can approve their own change.",
                 f="apps/console/api/src/aigp_console_api/work.py", g=[8]),
    "exec:Synthetic trace ID (gap 15)": dict(w="The trace ID is a hash of the request ID, not carried in from the caller.",
                 y="Evidence does not join end to end.", f="providers/aws/shared_gateway.py:692-693", g=[15]),
    "exec:Deployment approval": dict(w="The record that a person approved the exact plan (item D).",
                 y="Today's demo issuer does not use the approval key: a defect, to fix to the production path (v23).",
                 d="Today the demo issuer signs no approval (unsigned digest proof): a defect (v23).", p="KMS-signed (KmsApprovalIssuer).",
                 f="production/hardening.toml; apps/console/api/src/aigp_console_api/demo_mode.py", g=[8]),
    "exec:Binding tables": dict(w="BudgetLedger, GatewayCorrelation and ObservationProjection tables of an application service binding.",
                 y="Demo stacks are torn down often.", d="Delete · PITR off · unprotected (with the generated override file)",
                 p="Retain · PITR on · protected", f="apps/console/infra/templates/application-service-binding.yaml", g=[]),
    "exec:Interceptor logs": dict(w="CloudWatch log groups of the Gateway interceptors.",
                 y="Lower storage cost in demo. Decision records need audit retention in production.",
                 d="7 days · Retain (with the generated override file)", p="30 days · Retain",
                 f="apps/console/infra/templates/shared-interceptors.yaml:50-86", g=[7]),
    "exec:Gateway, interceptors, Cedar ENFORCE, FinOps, teardown guards": dict(w="The Gateway, its interceptors, Cedar ENFORCE, the FinOps reservation and the teardown guards.",
                 y="Always on in both profiles.", d=ON, p=ON, f="shared-services.yaml; shared-interceptors.yaml; teardown.py", g=[]),
}

# Plane-model targets P1-P13 (PLANES-MODEL.md, JOURNEYS-MODEL.md). v11 made them numbered gaps 28-42; the plan closes them by WP.
from _pp import GAP_PT, GAP_WP, WPS  # noqa: E402
from console import CTLS  # noqa: E402  the Universal control tabs: one source for the control count


def _ty(k):
    gs = sorted(n for n, pk in GAP_PT.items() if pk == k)
    wps = sorted({w for n in gs for w in GAP_WP.get(n, [])})
    by = "; closed by " + ", ".join(f"{w} ({WPS[w]['eff']})" for w in wps) if wps else "; deferred"
    return f"Numbered gap{'s' if len(gs) > 1 else ''} {', '.join(map(str, gs))} (v11){by}."


_TF = "Plane model (primer architecture deck v1.2, slides 62–67)."
_TD = "Target design; status is in Gaps."
for _k, _t, _w in (
    ("P1", "Release qualification in Control", "Control checks that the exact candidate passed the required gates and evaluations, then registers it as allowed. An Executor then approves deploying it (decision 3C). Today Build nominates straight to Execution."),
    ("P2", "Control in its own account", "Control runs today in the platform account. Target: a dedicated control (shared-services) account."),
    ("P3", "Agent Island VPC per workload", "Target: per-workload accounts, with the agent runtime in a VPC that has no direct exits. Every call goes through the Gateway. Today the runtime is adopter-provisioned."),
    ("P4", "Registry lifecycle in Control", "Agent, tool, MCP and skill records with version and environment: publish, curate, approve, deprecate. Today: an SDK registry adapter and the Catalogue and Releases screens, no lifecycle workflow."),
    ("P5", "Model-context definitions in Control", "Memory and knowledge definitions, prompt and model versions, fallback routes, owned by Control. Today they exist in the SDK only."),
    ("P6", "Response actions", "Roll back, disable a route, revoke, tighten, record an exception, driven by evidence. Today there are dashboards only."),
    # JOURNEYS-MODEL.md (owner-approved, 3 Nov 2026): persona and agent targets.
    ("P7", "Admin persona and the Users and access screen", "An Admin runs the Console: hosts it, connects sign-in to Cognito (other IdPs show as \"AIGP: ToBeImplemented\"), manages users, assigns personas and scopes (each scope with a hub or spoke Controller line; Verified Permissions) in the Console UI and sets Console settings. Today users and groups are managed in Cognito, outside the Console."),
    ("P8", "Persona rename", "Before #822 the plan had Admin, Platform Controller, Builder, Executor and Observer. Done on main (#822, #823, #832) as five groups: Control (console-admin), Build (console-builder), Execute (console-operator, the old Observer reads merged in), Owner (platform) (console-identity-admin) and Super user (console-superuser); console-viewer and console-observer are removed."),
    ("P9", "AIGP assistive agents", "Evidence Review, Policy Drafting, Build Review, Deployment Planning and Observability Triage agents, plus one Assistant per persona (a chatbot that replaces Welcome). They propose and explain; people and deterministic gates decide, and every agent action is a proposal the persona must Apply. Today the Console has one assistant that returns read-only proposals (POST /v1/assistant/proposals, assistant.py); apply stays human-owned."),
    ("P11", "Spoke (LoB) control setup and spoke bundles", "To be built: CTL-2. A spoke per line of business is a Cognito group (profile) with a Console scope; the Console enforces access and visibility (role → actions, group → scopes; Verified Permissions optional), and IAM policies and Gateway route policies limit model access. It picks from the hub catalog, adds rules that don't contradict the hub, and publishes a signed spoke bundle that references the hub version. Today any parent profile returns 422 (gap 13)."),
    ("P12", "Build Review agent with an AWS Security Agent hook", "To be built: BLD-4. The Build Review agent reads uploaded code against the hub and spoke controls, suggests fixes and lists the bindings the Builder must supply; AWS Security Agent (preview, us-east-1) checks design and code against the security standards (no secrets in code, least privilege, encryption, no PII in logs or prompts, no critical CVEs, OWASP Top 10 for LLM applications), and the Evidence Review agent judges them. Today there is no review agent."),
    ("P13", "Observability plane", "To be built: OBS-1. One platform-wide view of every use case, filtered by LoB or use case, as CloudWatch dashboards, with high-level health, cost, trace and quality summaries that click through to the AWS console. Today the Console shows dashboards from the reference adapter."),
    ("P10", "Execution bound by the bundle", "The deployment gate refuses any plan that adds, changes or omits something the signed control bundle defines, and deploys only Control-approved releases. The Executor cannot change policies, catalogs or limits. Today no bundle exists (gap 2) and the plan is checked only against its own approved plan_digest."),
):
    CAPS[f"tgt:{_k}"] = dict(t=f"{_k} {_t}", sk=f"{_k} {_t}", w=_w, y=_ty(_k), d=_TD, p=_TD, f=_TF, g=sorted(n for n, pk in GAP_PT.items() if pk == _k))
for _k in ("P7", "P8", "P9", "P10", "P11", "P12", "P13"):
    CAPS[f"tgt:{_k}"]["f"] = "Journeys model (JOURNEYS-MODEL.md, owner-approved 3 Nov 2026)."

# td/ty: the target value the views show where it differs from today's (today's stays in d/y for the Gaps records).
# v15/v16: demo approvals are KMS-signed on the prod path.
for _k in ("ov:D", "exec:Deployment approval"):
    CAPS[_k].update(td=CAPS[_k]["p"], ty="The approve step is required in both, and both sign it with KMS on the same path (v15).")

# ---------------------------------------------------------------- end of ported CAPS
# Brief: the reconciler charges expired holds in full and never releases them (ah-arch.md section 4b, item 7).
CAPS["exec:FinOps reservation before dispatch"]["w"] = CAPS["exec:FinOps reservation before dispatch"]["w"].replace(
    "A reconciler runs every 5 minutes.",
    "A reconciler runs every 5 minutes and charges expired holds in full; it never releases them.")

# New items. Sources: docs/platform-planes.md ("What it does today" tables), source/architecture-inventory.md sections 2 and 4.
CAPS.update({
    "new:roles": dict(t="Console sign-in and roles", w="The Console signs people in with Cognito (OIDC authorization code with PKCE). The API maps role to actions and group to scopes, and can also ask Amazon Verified Permissions.",
                      y="Each persona does only what its role allows. Today's roles (apps/console/infra/config/roles.json): console-admin (Control), console-builder (Build), console-operator (Execute), console-identity-admin (Owner (platform)) and console-superuser (Super user), plus aigp-console-sandbox-operator in the shared pool. console-operator holds temporal:read and onboarding:read; marketplace:read is in no default role.",
                      d=SAME, p=SAME, f="apps/console/api auth.py, authorization_configuration.py; console.yaml:736-766; web/src/EnterpriseShell.tsx:43-45", g=[18]),
    "new:changeset": dict(t="CloudFormation change-set review", w="Reviews a CloudFormation change set for one stack in one Region. It checks that the service role belongs to the target account, rejects dynamic, custom or nested changes, and records replacements.",
                      y="A deployment changes only what was reviewed. Execution needs a mutation checkpoint.",
                      d=SAME, p=SAME, f="sdk/delivery/…/provisioning/cloudformation_review.py:83-100, 370-390, 445-472", g=[]),
    "new:obs": dict(t="Request, cost and error observations", w="The response interceptor writes request, cost and error observations per client to the observations table. The Operations dashboard reads them. /v1/execute/health lists health projections; only the reference adapter writes one.",
                    y="Execute sees cost and errors per client. The trace ID is a hash of the request ID, so evidence does not join end to end. The templates have no X-Ray.",
                    d=SAME, p=SAME, f="providers/aws/shared_gateway.py:644-700; main.py:642, 1510-1517", g=[15]),
    "new:onbsvc": dict(t="Fail-closed onboarding service", w="A scoped onboarding lifecycle: allocation, drafts, plans, approval, apply, operations, activation and retirement plans. A missing verifier, compiler resolver, planner or execution authority returns 503, never a fake success.",
                       y="Onboarding fails closed. No known consumer calls the onboarding client yet; teams hand-write adoption code.",
                       d=SAME, p=SAME, f="apps/console/api/src/aigp_console_api/onboarding/routes.py:69-195, service.py; contract_config_routes.py:137,303", g=[11, 12]),
    "new:onbdemo": dict(t="Demo onboarding plug-in (steps 1–3)", w="The demo onboarding plug-in verifies source-inventory import with an HMAC-SHA256 demo key. It refuses to load outside the demo profile. It fills the one onboarding factory slot (AIGP_CONSOLE_ONBOARDING_FACTORY).",
                        y="The demo profile proves onboarding steps 1 to 3 only: compile, plan and approve return 503 because no host adapters are installed.",
                        d="Steps 1–3 work; compile, plan and approve return 503.",
                        p="Hook empty. Host adapters come from the host (for example platform_onboarding:configure); without them the 503 stays.",
                        f="onboarding/demo.py:84-91; service.py:850-856", g=[11, 12]),
})

# Journeys model (source/JOURNEYS-MODEL.md, owner-approved 3 Nov 2026): each plane lists its persona's journey steps.
PLANES = [("ctl", "Control"), ("bld", "Build"), ("exe", "Execution"), ("obs", "Observability"), ("fnd", "Outside the planes")]
PLANEW = dict(PLANES)
PERSONA = {"ctl": "Control", "bld": "Build", "exe": "Execute", "obs": "Execute"}  # #822: Execute holds the old Observer views
PLEAD = {"ctl": "Control defines everything that is allowed: the full catalog areas, the signed bundle and the approvals.",
         "bld": "Build uses only the approved catalog, gated: the build fails outside the catalog or with a missing binding.",
         "exe": "Execution deploys the shared version once and each use case's dedicated services. It is bound by the bundle and cannot deviate.",
         "obs": "Execute watches the platform view, logs and traces, cost and quality through the sinks Control approved, decides Human review, and raises findings.",
         "fnd": "The Owner (platform) runs the Console outside the planes. Shared data, Console gaps and AIGP's own release also sit here."}
A_EV, A_PO, A_BW, A_DP, A_OT = ("Evidence Review agent", "Policy Drafting agent", "Build Review agent", "Deployment Planning agent",
                                "Observability Triage agent")
A_CC = "Contradiction Check agent"  # v8: separate from Policy Drafting
# (id, plane, step, what the persona does, AWS services, today status, today note, AIGP agent or "")
STEPS = [
    ("cidn", "ctl", "Identity", "Edit, then Enforce: sign-in through Cognito (other IdPs \"AIGP: ToBeImplemented\"), workload identity, on-behalf-of rules and the identity every call must carry (user, agent, use case, request).",
     "Cognito (existing AIGP pool); others AIGP: ToBeImplemented; AgentCore Identity, IAM", "part", "Cognito machine clients and the Gateway resource server exist; no IdP catalog or on-behalf-of rules.", ""),
    ("cmod", "ctl", "Models", "Edit, then Enforce: models entered by ARN (Bedrock foundation-model or inference-profile ARN, with Region), validated (format, Region allowed, resource exists) before Enforce; Regions and endpoints, with cost, routing, fallback, quota and data-path policies.",
     "Bedrock model access, inference profiles, IAM policies and Gateway route policies, Gateway inference targets", "lack", "No model catalog and no ARN entry. Models are adopter-provisioned, and direct Bedrock calls bypass the Gateway. A direct call is a defect in demo and prod alike: every model call must go through Gateway inference targets (v23).", ""),
    ("ctool", "ctl", "Tools, agents and MCP servers", "Edit, then Enforce: the approved catalog in the Registry, at hub and spoke level; entries entered by ARN (Gateway target, Lambda or Agent Registry record) and validated before Enforce. Retrieval is a tool like any other: Control approves the retrieval tool and its data classification. Agents are Gateway targets too, so agent-to-agent (A2A) calls go through the shared Gateway. Each entry has a signature (schema, version, owner, signed) and a lifecycle stage (draft, candidate, approved, deployed, deprecated, retired), with View, Sort and Filter. MCP servers (a separate tab): approve shared (hub) MCP servers by ARN or endpoint (hosted on AgentCore Runtime, or an existing endpoint), with per-tool policies (Cedar or Dogwood), the Registry lifecycle, and which spokes or use cases may use each. A spoke adds its own servers to the spoke catalog, never contradicting the hub. Build packages and proves each server; Execution attaches it as a Gateway target.",
     "AWS Agent Registry, Gateway target definitions, KMS", "lack", "An SDK registry adapter (not provisioned) and the Catalogue and Releases screens; the Catalogue has its own states (draft, submitted, quarantined, approved, deprecated, revoked); no signed entries.", ""),
    ("ckb", "ctl", "Hub memory", "Hub memory rules: multi-tenancy (a namespace pattern per tenant and actor), access controls (IAM conditions on namespace and actor), retention (event expiry, default 30 days, within 7 to 365) and the use-case memory key (Build-created, Control baseline).",
     "AgentCore Memory, IAM, KMS", "lack", "The memory package models namespaces, event expiry and KMS in the SDK only; Control sets no hub memory rule.", ""),
    ("cmem", "ctl", "Use-case memory strategies", "Per use case, the Controller sets the short-term memory (session events) and the long-term strategies (SEMANTIC, USER_PREFERENCE, SUMMARIZATION, EPISODIC, custom overrides or self-managed), each with its record expiry (recordExpiryDurationDays). The Builder may add strategies within the hub rules, never remove or weaken these.",
     "AgentCore Memory", "lack", "The memory package models semantic, summary, user-preference, episodic and custom strategies (SDK only); no Control setting and no hub or use-case level.", ""),
    ("cstor", "ctl", "Storage", "Encryption, retention, residency and deletion.", "KMS, S3 (Object Lock, lifecycle), DynamoDB PITR, AWS Backup",
     "part", "Retention and undo history come from the repository hardening profile, not from a Control setting.", ""),
    ("ckms", "ctl", "KMS setup and encryption rules", "Control defines KMS as an approved service, creates the KMS setup (including the platform signing key alias/control-signing) and the key policy baseline, and sets where encryption is required (which resources need a customer-managed key). Build creates the use-case keys; Execution enforces encryption at the deployment gate and at runtime.",
     "AWS KMS (customer-managed keys, key policies, rotation)", "part", "Keys exist, but each stack creates its own: ConsoleKey, ConsoleCandidateKey, ConsoleApprovalKey (console.yaml), one SourceSigningKey per binding, a Temporal key. Control sets no key policy baseline and no encryption rules, and no gate refuses an unencrypted or wrongly keyed resource.", ""),
    ("cobs", "ctl", "Observability", "Approved systems and sinks; what must be logged, traced and kept.",
     "CloudWatch, AgentCore Observability, X-Ray, CloudTrail, S3 audit archive", "part", "CloudWatch logs only; no X-Ray in the templates and no audit archive.", ""),
    ("cpol", "ctl", "Policies and safety", "Edit, then Enforce the enforcement types: Cedar policies, Dogwood policies (AgentCore Policy's open-source language that extends Cedar with session-aware temporal conditions), Bedrock Guardrails; each policy is shadow-tested LOG_ONLY, then set ACTIVE (Enforce), and forbid wins; universal action rules (the hub) and approval tiers.", "AgentCore Policy (Cedar), Dogwood policies, Bedrock Guardrails",
     "part", "The Cedar policy engine ships in ENFORCE mode; no AIGP code writes its policies. Dogwood appears only in the SDK guardrail package; no Control setting.", A_PO),
    ("cguard", "ctl", "Guardrails", "Edit, then Enforce the hub Amazon Bedrock Guardrails: content filters, denied topics, sensitive information (PII), prompt attack and contextual grounding. Spokes only add. Execution enforces the pinned version on every model route, and Dogwood policies can read the Guardrails score; Build inherits them, view only.", "Amazon Bedrock Guardrails, AgentCore Policy (Dogwood information provider)",
     "part", "Guardrails are used only through the SDK guardrail package (governance/guardrails/managed/bedrock.py); the baseline holds guardrail_profile_refs, and no Control setting defines a guardrail.", ""),
    ("cicpt", "ctl", "Custom interceptors", "Register universal custom interceptor Lambdas by ARN, no coding: REQUEST and/or RESPONSE point and order. A spoke adds more after the hub ones and never removes or reorders them. AIGP's request and response interceptors chain the registered Lambdas (hub, then spoke, in list order). AIGP enforces order and fail-closed: a Lambda error, timeout or invalid output denies the call. The Lambdas must be idempotent and stay under Lambda's 6 MB payload limit. Execution grants AIGP's interceptor role lambda:InvokeFunction on each registered ARN. Build sees and inherits them.", "Lambda, AgentCore Gateway interceptors",
     "lack", "Not built. A Gateway takes at most one REQUEST and one RESPONSE interceptor, and AIGP uses both (shared-services.yaml:172-177); they call no registered Lambda, and no Lambda ARN can be entered.", ""),
    ("ccost", "ctl", "Cost and resilience", "Budgets and quotas at five levels, account → LoB (spoke) → use case → agent → single session, each with a limit and the action on breach (warn, throttle, refuse); agent limits are keyed on workload identity, session limits use the AIGP budget hold plus a Dogwood sum session policy. Also circuit-breaker, timeout and retry rules. Execution enforces; Build sees and inherits.", "AWS Budgets, Service Quotas, AppConfig",
     "part", "Budget limits are set in each use case's configuration (no account or LoB level); a breach is refused (403 BUDGET_EXCEEDED), no warn or throttle choice; breakers live in process memory.", ""),
    ("cstage", "ctl", "CI/CD baseline", "Edit, then Enforce the steps every release must pass, set once at the hub. CI (run by Build): the required gates (tests, contract and config checks, security, IAM analysis, evaluations in prod), then package and sign. CD (run by Execution): the stages (dev, test, prod: environments in one account, environment:<id>), the per-stage hook-up flow steps, promotion approval (test → prod needs a human), rollback and retirement rules. Spokes may add steps or stages, or tighten a hub step, never remove or weaken one; the deterministic contradiction check refuses it, and the Contradiction Check agent explains why.",
     "AWS AppConfig, AWS KMS (signed bundle), CodePipeline and CodeBuild (CI), AWS Step Functions (CD)", "lack", "Onboarding is scoped per environment, but there is one live environment, no stage list and no CI/CD baseline in Control; the Builder's manifest names the gates (gap 5).", A_CC),
    ("cqual", "ctl", "Quality bars", "Evaluators, datasets and thresholds per risk tier.", "AgentCore Evaluations",
     "lack", "The Builder's manifest names the mandatory evaluations (gap 5).", ""),
    ("csec", "ctl", "Security standards", "The requirements AWS Security Agent reviews designs and code against: (no secrets in code, least privilege, encryption, no PII in logs or prompts, no critical CVEs, OWASP Top 10 for LLM applications).", "AWS Security Agent (requirements)",
     "lack", "No security standards in Control; no Security Agent hook.", ""),
    ("cbp", "ctl", "AIGP best practices", "Edit, then Enforce: which AIGP best practices (contracts, config, others) apply hub-wide and which per spoke; the Build Review agent checks code against them.",
     "AppConfig, KMS", "lack", "AIGP best practices are not a control area.", A_BW),
    ("cbun", "ctl", "Enforce and propagate the hub bundle", "Enforce publishes a new signed, versioned hub bundle plus an event. Build: the Build Review agent re-checks open use cases; a rejection goes back with reasons. Execution: the gate pins the version, the Deployment Planning agent drafts update plans, the Executor approves.",
     "KMS, S3 (versioned), AppConfig", "part", "Profiles are versioned and digest-bound, and activation is fenced; nothing publishes a bundle (gap 2).", ""),
    ("bspoke", "ctl", "Set up a spoke (LoB)", "Create the spoke, pick from the hub Registry, then per control see the inherited hub items (locked) and Add: the spoke may expand the hub, never contradict it. Confirm unlocks when the deterministic check passes (the Contradiction Check agent only explains); then it publishes the signed spoke bundle.",
     "AgentCore Policy, AppConfig, AWS Budgets, KMS, S3", "lack", "Any parent profile returns 422 (gap 13); no Contradiction Check agent.", A_CC),
    ("capr", "ctl", "Approve and register", "In Candidate reviews, evidence approval comes first: review the signed artifacts and conformance report and approve the evidence. Only then does candidate approval appear: approve or reject, then register the release in the hub or spoke Registry, where each entry shows its lifecycle stage (draft, candidate, approved, deployed, deprecated, retired).",
     "Evaluations results, CodePipeline (manual approval), S3, AWS Agent Registry", "tgt", "Build gating works; there is no qualification step and no registration (P1).", A_EV),
    ("cwatch", "ctl", "Accept evidence over time", "Accept the evidence, or record a finding or exception.",
     "CloudTrail, policy decision logs, CloudWatch, Evaluations (online)", "lack", "Dashboards only; nothing checks that a control is live (gap 14).", A_EV),
    ("bonb", "bld", "Create a use case", "Register a new use case in a spoke; it inherits hub and spoke.", "AWS Agent Registry",
     "part", "Fail-closed onboarding allocates a scope and registers the use case; there are no spokes.", ""),
    ("brepo", "bld", "Point the repository", "Point the use case at its repository. AIGP writes no use-case code: the Builder brings it, plus the onboarding code (the hook-up kit, IaC, bindings, tests).", "AWS CodeConnections",
     "part", "Onboarding admits a signed source manifest; the demo profile proves steps 1–3 only.", ""),
    ("bcat", "bld", "See the hub-and-spoke rules", "See each rule and where it comes from: inherited from the hub (locked) or added by the spoke (view only), including the enforcement types, custom interceptors and budgets.", "AppConfig, AWS Agent Registry",
     "lack", "No catalog view; two prose-only templates.", A_BW),
    ("bbind", "bld", "Agent review", "The Build Review agent checks the code against contracts, config and the enforced AIGP best practices (hub and spoke), suggests fixes and lists the bindings the Builder must supply (logging, tracing, evals, budget, and any memory strategies the Builder adds within the hub rules); AWS Security Agent checks the code against the security standards (no secrets in code, least privilege, encryption, no PII in logs or prompts, no critical CVEs, OWASP Top 10 for LLM applications).",
     "AWS Security Agent (preview, us-east-1), CloudWatch, AgentCore Observability (OpenTelemetry), Evaluations, Budgets", "part", "The manifest binds to the active profile version and digest; validation checks it.", A_BW),
    ("btest", "bld", "Run CI (Build)", "CI is in Build: run the resolved CI baseline (the hub gates from Control plus the spoke's additions) on the proofs the review asks for (contract tests, evals, security findings, IAM analysis), then package and sign; the gate fails the build without them.", "CodeBuild, CodePipeline, AgentCore Evaluations, AWS Security Agent",
     "part", "The hosted worker certifies the reference adoption only.", A_BW),
    ("biam", "bld", "IAM analysis", "Prove compliance before submit with IAM Access Analyzer: policy validation (ValidatePolicy), custom policy checks (CheckNoNewAccess, CheckAccessNotGranted against the hub's denied actions), and external and unused access findings. Execution runs the same analysis as a preflight item on every plan, shared and per stage. The results go into the conformance evidence that Control reviews in C3. The IAM Review agent explains the findings and drafts least-privilege fixes for the Builder and the Executor; it never approves, and the deterministic checks are the gate.",
     "IAM Access Analyzer (ValidatePolicy, CheckNoNewAccess, CheckAccessNotGranted, external and unused access analyzers)", "lack",
     "The kit design runs ValidatePolicy only; no custom policy checks, no findings and no IAM Review agent.", "IAM Review agent"),
    ("bpkg", "bld", "Package and sign", "Containers, infrastructure and the hook-up kit, signed with the Control KMS signing key; the gate verifies the signature. Production adds the full release chain: immutable objects (ECR tag immutability, S3 Object Lock), SBOM, SLSA provenance and release attestation.", "Amazon ECR, CodeArtifact, S3, KMS", "part", "The SDK release gate works; artifact fields are optional (gap 6).", ""),
    ("bmcp", "bld", "Build an MCP server", "Package and prove an MCP server like any other build: host it on AgentCore Runtime or register an existing endpoint, sign it, and prove it through the gates, evals, security review and IAM analysis. A spoke server is built by that spoke's Builders, a shared server by a platform or shared-services team.",
     "AgentCore Runtime, CodeBuild, AgentCore Evaluations, AWS Security Agent, IAM Access Analyzer, AWS KMS", "lack", "No MCP server build path (P4).", A_BW),
    ("bkey", "bld", "Create use-case keys", "In Package and keys, create the use case's customer-managed keys within the Control key policy baseline, where Control requires encryption. The platform signing key (alias/control-signing) stays in the Control setup. Execution refuses unencrypted or wrongly keyed resources.", "AWS KMS (customer-managed keys, rotation)",
     "part", "The service binding creates one SourceSigningKey per use case with rotation on; no Control baseline applies, and Build does not own the key.", ""),
    ("bkit", "bld", "Hook-up kit", "In Package and keys, Build generates and signs the hook-up kit: the change-set template, a resolved parameter file per stage, the IAM and KMS policies, the cfn-lint, cfn-guard, IAM Access Analyzer and KMS condition results, and one kit digest that goes into the conformance report and the plan Control approves. No parameter is typed by hand.",
     "AWS CloudFormation, AWS CloudFormation Guard, IAM Access Analyzer (ValidatePolicy), AWS KMS (Sign), Amazon S3 (Object Lock)", "lack",
     "The signed manifest carries the wiring template and its digest; no kit generator, and the binding template has no guard file.", A_BW),
    ("bsub", "bld", "Submit to Control", "Hand the candidate to Control with its conformance report: where and how it meets each hub and spoke rule.", "CodePipeline, S3",
     "tgt", "Nomination goes straight to the Executor, without a conformance evidence package (P1).", ""),
    ("eshared", "exe", "Set up the shared platform", "Deploy the shared Gateway, Policy Engine, registry and model routes once per hub or Region.",
     "AgentCore Gateway, Lambda interceptors, AgentCore Policy, Agent Registry, inference profiles, CloudWatch sinks, CloudFormation",
     "part", "shared-services.yaml and shared-interceptors.yaml deploy the Gateway, interceptors, routing table and Policy Engine.", A_DP),
    ("emcp", "exe", "Attach MCP servers", "Attach every MCP server and tool (the retrieval tool included) as a Gateway target: shared servers once per hub (Execute universal), spoke servers per spoke (Execute spoke). Inbound auth, outbound credentials, policy-filtered tool lists, tracing and budgets come through the Gateway.",
     "AgentCore Gateway targets, AgentCore Identity (outbound credentials), AgentCore Policy", "lack", "No MCP server is attached as a Gateway target from a catalog (P4).", A_DP),
    ("ehook", "exe", "Apply and bind the use case", "CD is in Execution. Each stage's flow applies the change set from Build's signed hook-up kit and binds the use case to the shared services. The Deployment Planning agent explains a failed check and drafts the fix; it never decides.", "CloudFormation change sets, Step Functions, Gateway targets, AgentCore Identity, IAM",
     "part", "The service binding stack adds the machine client and the ledger, correlation and observations tables.", A_DP),
    ("eflow", "exe", "Per-stage hook-up flow", "One Step Functions flow per stage, in the stage list's order: read-only preflight on live facts (real ARNs, grants, keys; the IAM analysis: ValidatePolicy, CheckNoNewAccess against the kit, CheckAccessNotGranted against the hub's denied actions, external and unused access findings; a change set whose resources equal the kit's), apply, read back, then a test call. The same signed kit digest at every stage. Dev and test run after Control approves; prod runs after an Executor approves the promotion (the approver is not the preparer). The Deployment Planning agent explains a failed preflight and drafts the fix; it is never the gate.",
     "AWS Step Functions, CloudFormation change sets, IAM Access Analyzer (CheckNoNewAccess), AWS KMS", "lack",
     "One apply per plan through the shared worker (EventBridge → SQS), with custom retry and recovery code, in one live environment.", A_DP),
    ("eded", "exe", "Deploy dedicated services", "The use case's own runtime, memory, secrets, state and isolated network, encrypted with the use-case keys Build created; the Builder's added memory strategies are deployed with the Controller's.",
     "AgentCore Runtime, Memory, Secrets Manager, DynamoDB, KMS, VPC, PrivateLink, Network Firewall", "lack", "Adopter-provisioned today (P3).", A_DP),
    ("espoke", "exe", "Load hub and spoke policies", "Load the hub policies, then each spoke's, from the signed bundles into the shared Policy Engine.", "AgentCore Policy",
     "lack", "No AIGP code creates Cedar policies.", A_DP),
    ("erel", "exe", "Prepare and approve a release", "Only Control-approved releases. The approver is not the preparer, and the gate checks the plan against the bundle and refuses any unencrypted or wrongly keyed resource.",
     "CloudFormation change sets, IAM Access Analyzer, KMS, CodePipeline", "part", "Approval binds to the exact plan_digest; no bundle check (P10) and no separation of duties (gap 8).", A_DP),
    ("edep", "exe", "Deploy and promote", "CD in Execution: apply the approved plan and promote it, by the resolved CD baseline (hub stages, flow, promotion and rollback rules from Control, plus the spoke's additions).", "CloudFormation, CodePipeline, AgentCore Runtime versions and endpoints",
     "part", "The worker applies the change set and must reach verified; the promote route exists.", A_DP),
    ("eenf", "exe", "Enforce at run time", "Identity, tool signature, policy, model route, budget and guardrails on every model, tool and agent-to-agent (A2A) call. Run the Control custom interceptors: AIGP's request and response interceptors chain the registered Lambdas (hub, then spoke, in order, fail-closed), and Execution grants invoke. Enforce encryption at runtime (approved keys only) and enforce budgets at all five levels (account, LoB, use case, agent, session) with their breach action.", "Gateway, Policy, Guardrails, Lambda interceptors, Budgets actions",
     "part", "JWT, interceptors, Cedar and budget reservation work; the runtime never receives the profile (gap 2).", ""),
    ("eobsq", "exe", "Async observations", "After settlement, the response interceptor answers; cost, metric and trace records are projected afterwards from DynamoDB Streams on the usage outbox, with retries and a dead-letter alarm to Execute. A projection conflict raises an alarm instead of withholding the answer. Settlement of budget holds stays before the answer (fail closed).",
     "Amazon DynamoDB Streams, AWS Lambda, Amazon SQS (dead-letter queue), Amazon CloudWatch alarms", "lack",
     "The response interceptor writes every observation before it answers; a projection conflict withholds the answer.", ""),
    ("elife", "exe", "Run the lifecycle", "Roll back, pause or drain, retire, tear down.", "CloudFormation, Runtime endpoints, AppConfig, Step Functions",
     "part", "Retire and guarded teardown exist; no rollback or pause flow.", A_DP),
    ("eint", "exe", "Apply Control's interventions", "Disable a route, revoke a credential, tighten a limit.", "Gateway, AgentCore Identity, Budgets actions",
     "lack", "Overrides are stored but never read (gap 1).", ""),
    ("eobs", "exe", "Populate the observability plane", "Wire each use case's telemetry to the approved sinks and create the platform-wide view, with LoB and use-case filters.",
     "CloudWatch (centralization rules, cross-account observability), CloudWatch dashboards, AgentCore Observability, X-Ray, cost allocation tags",
     "lack", "Console logs and alarms per stack; no centralization, no platform-wide dashboards, no LoB filter (P13, to be built: OBS-1).", ""),
    ("edw", "exe", "Durable workflows", "Long-running use-case runs on the durable workflow engine: see running, waiting-for-a-human, failed and retried runs; retry, cancel or drain. Runs waiting for a human go to Human review.",
     "Durable workflow engine: AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)", "part", "Durable workflows (`/temporal`) exist, opt-in, and no standard role holds `temporal:read` (gap 18).", ""),
    ("ohealth", "obs", "Platform view", "The top-line summary (health, cost, quality, alarms), platform-wide or filtered by LoB or use case; click through to CloudWatch.", "CloudWatch alarms and dashboards, AWS Health", "part", "Console alarms and the Operations dashboard.", A_OT),
    ("ocost", "obs", "Cost", "Spend platform-wide, per LoB, use case, agent and principal; click through to Cost Explorer.", "Cost Explorer, CUR 2.0, AWS Budgets", "part", "Per-client cost observations on the Operations dashboard.", A_OT),
    ("oobs", "obs", "Logs and traces", "The latest few log lines and trace rows (span tree summary) inline, then open CloudWatch Logs Insights, X-Ray or AgentCore Observability.", "CloudWatch Logs Insights, X-Ray / Transaction Search, AgentCore Observability",
     "part", "Observations and interceptor logs; the trace ID is synthetic (gap 15).", A_OT),
    ("oqual", "obs", "Quality in production", "Watch online evaluation results.", "AgentCore Evaluations (online)", "lack", "No online evaluations.", A_OT),
    ("ohitl", "obs", "Human review", "Approve, reject or escalate a run that waits for a human, in Execute's Observe views.", "AWS Step Functions (durable port), Amazon EventBridge",
     "part", "Human review (`/hitl`) sits under Operate; the Executor role decides.", ""),
    ("ofind", "obs", "Investigate and raise a finding", "The Observability Triage agent, connected to AWS DevOps Agent, drafts a root cause and a finding for the Platform Controller or the Executor.", "AWS DevOps Agent, EventBridge, SNS",
     "lack", "No Console hand-off; people escalate.", A_OT),
    ("fadm", "fnd", "Admin: Console, users, personas and scopes", "Host the Console; in the Console UI connect sign-in (Cognito; other IdPs \"AIGP: ToBeImplemented\"), manage users, assign personas and scopes (each with a hub or spoke Controller line), set Console settings.",
     "CloudFront, S3, API Gateway, Lambda, AWS WAF, CloudFormation; Cognito (existing AIGP pool; others AIGP: ToBeImplemented); Verified Permissions; AppConfig, Parameter Store",
     "part", "The Console is hosted and signs in with Cognito; users and groups are managed in Cognito, outside the Console (P7).", ""),
    ("fagt", "fnd", "AIGP assistive agents", "Seven agents, plus one Assistant per persona (a chatbot scoped to the user's persona and scopes), propose and explain; people and deterministic gates decide.", "Amazon Bedrock (the Console assistant today)",
     "part", "One Console assistant returns read-only proposals; a person applies them (P9).", ""),
    ("fdat", "fnd", "Shared data, keys and retention", "Console state, keys and secrets that several planes use.", "DynamoDB, S3, KMS, Secrets Manager, Lambda",
     "ok", "Deployed by the Console and binding stacks.", ""),
    ("fcon", "fnd", "Console gaps", "Console screens the journeys still need.", "Console web app", "part", "Screens missing or inconsistent.", ""),
    ("frel", "fnd", "Platform release and infra", "AIGP's own release gate, not a persona journey.", "CodeArtifact, KMS release key, CloudTrail",
     "ok", "Signed SDK releases; secret scan and lint always on.", ""),
]
CATS = [(c, pl, n) for c, pl, n, *_ in STEPS]
# v6 Executor menu; the leading code keeps the e1/e2 links (E3 enforcement sits in Execute universal and spoke, E4 wiring in Deploy lifecycle).
SUBJ = {"bspoke": "C2 Spoke setup", "capr": "C3 Approve", "cmem": "C3 Approve", "cwatch": "C3 Approve", "eshared": "E1 Hub: execute universal", "emcp": "E1 Hub: execute universal", "espoke": "E1 Spoke: execute spoke",
        "eenf": "E1 Hub: execute universal", "eint": "E1 Hub: execute universal", "eobs": "E2 Deploy lifecycle", "edw": "E2 Durable workflows"}
SUBJ.update({c: "C1 Hub setup" for c in ("cidn", "cmod", "ctool", "ckb", "cstor", "ckms", "cobs", "cpol", "cguard", "cicpt", "ccost", "cqual", "csec", "cbp", "cbun")})
SUBJ.update({c: "E2 Deploy lifecycle" for c in ("ehook", "eflow", "eded", "erel", "edep", "elife")})
SUBJ.update(cstage="C1 Hub setup", eobsq="E1 Hub: execute universal")
# Headings show the Executor journey tab names (no codes); SUBJ keeps the coded keys for sort order and the Gaps mapping.
SJ_SHOW = {"E1 Hub: execute universal": "Execute universal", "E1 Spoke: execute spoke": "Execute spoke",
           "E2 Deploy lifecycle": "Deploy lifecycle", "E2 Durable workflows": "Durable workflows"}
CATW = {c: n for c, _, n in CATS}
CATP = {c: pl for c, pl, _ in CATS}
STEP = {x[0]: x for x in STEPS}
# The Admin lens lists the Admin journey's steps (journeys.py, JOURNEYS-MODEL.md) as areas. View only: no Gaps records.
from journeys import BLOCKS as JBLOCKS  # noqa: E402
from journeys import S as JS  # noqa: E402

C1_STEPS = next(sum(len(ss) for _, ss, *_ in j["phases"]) for *_, js in JBLOCKS for j in js if j["id"] == "c1")
ADMIN_AREAS = ["ad-host", "ad-signin", "ad-users", "ad-personas", "ad-scopes", "ad-settings"]
STEP.update({k: (k, "fnd", JS[k]["title"], JS[k]["action"], JS[k]["aws"], "", "", "") for k in ADMIN_AREAS})
OWNER_FND = {"fadm": "Admin", "fagt": "Each persona owns the proposals it applies",
             "fdat": "Admin hosts the Console stack that holds them; Control sets the storage rules",
             "fcon": "Admin (Console)", "frel": "AIGP maintainers (platform release, not a persona)"}

# Per step: what works today; then what production adds (profile switches, gaps that must close, plane-model targets).
TODAY = {
    "cidn": ["ret:Cognito pools"],
    "cpol": ["on:authorization / Cedar / policy checks", "control:Baseline narrows only", "control:Inheritance: 422"],
    "cbun": ["control:Digest-bound profiles, fenced activation", "control:Owner configuration not applied"],
    "capr": ["control:Control gates Build"],
    "bonb": ["new:onbsvc"],
    "brepo": ["new:onbdemo"],
    "bcat": ["build:Two prose-only templates"],
    "bbind": ["build:Compose, bind, validate in Console"],
    "btest": ["build:Hosted worker: reference adoption only"],
    "bpkg": ["build:SDK release gate"],
    "eshared": ["exec:Shared Gateway: JWT, Cedar ENFORCE", "on:Gateway interceptors", "ret:shared-services resources"],
    "erel": ["exec:Prepare → approve exact plan_digest → execute → verify", "new:changeset"],
    "eenf": ["exec:FinOps reservation before dispatch", "on:FinOps budget reservation", "exec:In-process circuit breakers"],
    "elife": ["on:account, Region and teardown guards"],
    "eint": ["exec:Overrides stored, never read"],
    "oobs": ["new:obs", "ret:interceptor log groups"],
    "fadm": ["new:roles", "on:oidc pin (hosted Console)"],
    "fdat": ["ret:KMS keys", "ret:secrets", "ret:Lambda versions"],
    "frel": ["build:Signed SDK release (hosted Console)", "on:Gitleaks secret scan", "on:lint and lock checks", "on:credential-free gate"],
}
PROD = {
    "cmod": ([], [], ["tgt:P5"]),
    "ctool": ([], [], ["tgt:P4"]),
    "bmcp": ([], [], ["tgt:P4"]),
    "emcp": ([], [], ["tgt:P4"]),
    "ckb": ([], [], ["tgt:P5"]),
    "cmem": ([], [], ["tgt:P5"]),
    "ckms": ([], [], ["tgt:P10"]),
    "bkey": ([], [], ["tgt:P10"]),
    "cstor": (["ov:A", "ov:B"], [], []),
    "cobs": (["ov:C"], ["exec:No decision audit retention (gap 7)"], []),
    "cpol": ([], ["control:No hub-and-spoke (gap 13)"], []),
    "cguard": ([], ["control:No bundle reaches the runtime (gap 2)", "control:No hub-and-spoke (gap 13)"], []),
    "cqual": ([], ["control:Evaluations not Control-owned (gap 5)"], []),
    "cbun": ([], ["control:No bundle reaches the runtime (gap 2)", "control:At least seven mode vocabularies (gap 3)"], ["tgt:P2"]),
    "capr": ([], [], ["tgt:P1"]),
    "cwatch": ([], ["control:No control-health check (gap 14)"], ["tgt:P6"]),
    "bonb": ([], ["gap:11", "gap:12"], []),
    "brepo": (["ov:4"], [], []),
    "bbind": ([], [], ["tgt:P12"]),
    "eobs": ([], [], ["tgt:P13"]),
    "bcat": ([], ["build:No runnable templates (gap 10)"], []),
    "bspoke": ([], [], ["tgt:P11"]),
    "btest": ([], ["build:Synthetic local pass (gap 4)", "build:No generic CI worker (gap 9)"], []),
    "bpkg": ([], ["build:Weak artifact contract (gap 6)"], []),
    "bsub": ([], [], ["tgt:P1"]),
    "eshared": ([], ["gap:26"], []),
    "ehook": (["exec:Binding tables"], [], []),
    "eded": ([], [], ["tgt:P3"]),
    "erel": (["ov:D"], ["exec:No separation of duties (gap 8)"], ["tgt:P10"]),
    "eint": ([], ["exec:Overrides not enforced (gap 1)"], []),
    "oobs": ([], ["exec:Synthetic trace ID (gap 15)"], []),
    "fadm": ([], ["gap:18"], ["tgt:P7", "tgt:P8"]),
    "fagt": ([], [], ["tgt:P9"]),
    "fdat": (["control:ConsoleStateTable (all control state)", "build:Candidate store"], [], []),
    "fcon": ([], ["gap:16", "gap:17", "gap:24", "gap:polish"], []),
    "frel": (["ov:1", "ov:2", "ov:3", "ov:E"], ["gap:27", "gap:19", "gap:20", "gap:21"], []),
}
OV_TITLE = {"ov:1": "Production-only tests", "ov:2": "Heavy gate steps", "ov:3": "Contributor ceremony",
            "ov:4": "Onboarding provenance", "ov:A": "Data retention", "ov:B": "PITR · versioning · table protection",
            "ov:C": "Log retention", "ov:D": "Deployment approvals", "ov:E": "Historical signed-plan bytes"}

# Status chips (demo, production). Today-column chips are copied from the plane sections.
ST = {
    "control:Owner configuration not applied": ("part", "part"), "control:Inheritance: 422": ("lack", "lack"),
    "build:Hosted worker: reference adoption only": ("part", "part"), "build:Two prose-only templates": ("part", "part"),
    "exec:In-process circuit breakers": ("part", "part"), "exec:Overrides stored, never read": ("lack", "lack"),
    "new:obs": ("part", "part"), "new:onbdemo": ("part", "part"),
    "control:ConsoleStateTable (all control state)": ("part", "ok"), "build:Tests, gate, contributor rules (items 1–3)": ("part", "ok"),
    "build:Local certification": ("part", "ok"), "build:Candidate store": ("part", "ok"), "build:Release receipts, package builds": ("part", "ok"),
    "exec:Deployment approval": ("part", "ok"), "exec:Binding tables": ("part", "ok"), "exec:Interceptor logs": ("part", "ok"),
}
CHIP = {"ok": "✅ Works", "part": "🟡 Partial", "lack": "❌ Lacking", "tgt": "🎯 Target"}
SHOULD = {"control:Define versioned controls once", "control:Publish gates and limits", "control:Own required evaluations",
          "control:Prove controls work", "control:Hub and spoke", "build:Start from approved patterns",
          "build:Test against Control thresholds", "build:Package one signed version", "build:Hand over to Control",
          "exec:Isolate each workload", "exec:Govern every outside call", "exec:Check every request",
          "exec:Return correlated evidence", "exec:Stop harm at the smallest boundary"}


def status(k):
    if k in ST:
        return ST[k]
    if k.startswith("ov:"):
        return ("part", "ok")
    if k.startswith(("gap:", "tgt:")) or "(gap " in k or k in SHOULD:
        return ("tgt", "tgt")
    return ("ok", "ok")


# ---------------------------------------------------------------- flows
# Target design only (v4 rule); status lives in Gaps. Node: (label, plain sentence: who does what and why, AWS services,
# AWS detail, lane:step, kind, demo value, production value). The sentence shows in the panel; services and detail go in the
# step's drawer. kind: "" same, "chg" changes with the profile. Lanes and steps: tabs/ARCH_LANES.md. Model: JOURNEYS-MODEL.md v2–v9.
FLOWS_TODAY = [
    ("loop", "Hand-off loop", "Who hands what to whom, from set-up to tightening the rules: the 8 Overview steps (Personas › Hand-off loop splits them into 18)", [], "control", [
        ("Admin sets up the Console", "The Admin hosts the Console and assigns each user to a persona and to spokes, so everyone sees only their own work.",
         "CloudFront, S3, API Gateway, Lambda, AWS WAF, Amazon Cognito",
         "Users are assigned to personas (Cognito groups) and spokes in the Console. The Admin does not create spokes: the Controller does.", "console:", "", "", ""),
        ("Controller publishes the rules", "The Platform Controller defines what is allowed, creates each spoke and publishes a signed hub bundle and one per spoke, so Build and Execution work from the same rules.",
         "AgentCore Policy, AWS KMS, Amazon S3 (versioned), AWS AppConfig",
         "Creating a spoke covers its Cognito group, Console scope, owner and controls. The hub sets the stage list (dev, test, prod); a spoke may add stages, never remove the hub's. Each control is edited, then enforced. A spoke inherits the hub and may only add to it: the deterministic check must pass before a spoke can confirm; the Contradiction Check agent is advisory. A spoke bundle references the hub version it extends.", "control:", "", "", ""),
        ("Executor sets up shared services", "The Executor deploys the shared services once per hub or Region, so every use case goes through the same governed entry point.",
         "AgentCore Gateway, Lambda interceptors, AgentCore Policy, AWS Agent Registry, Bedrock inference profiles, CloudFormation",
         "Attaches the shared MCP servers and tools (the retrieval tool included) as Gateway targets, then each spoke's servers. Loads the hub policies and each spoke's policies. AIGP's own request and response interceptors sit on the Gateway and run the Controller's custom interceptors in order.", "exec:", "", "", ""),
        ("Builder proves and submits", "The Builder uploads the code, applies the fixes the review asks for and proves compliance, then submits a signed candidate.",
         "AWS CodeConnections, CodeBuild, CodePipeline, AgentCore Evaluations, AWS Security Agent, Amazon ECR, AWS KMS",
         "AIGP writes no use-case code: the Builder brings it, plus the onboarding code (the hook-up kit, IaC, bindings, tests). The Build Review agent and AWS Security Agent review the code against the hub and spoke controls; this is CI, in Build: gates, contract tests and evals (on in production, off by default in demo) must pass. The package is KMS-signed; production adds the full release chain.", "build:", "", "", ""),
        ("Controller approves", "The Platform Controller approves the evidence first and the candidate second, then registers the release, so nothing deploys without proof.",
         "AgentCore Evaluations results, AWS Security Agent findings, CodePipeline manual approval, AWS Agent Registry",
         "The Evidence Review agent drafts, per hub and spoke rule, met / how / missing. Candidate approval appears only after the evidence is approved. The decision is pushed to Build and Execution.", "control:", "", "", ""),
        ("Executor hooks up and deploys", "The Executor connects the use case to the shared services, deploys its own services and wires its telemetry, all within the bundles.",
         "AWS Step Functions, CloudFormation change sets, AgentCore Runtime and Memory, AgentCore Gateway, CloudWatch",
         "One Step Functions flow per stage runs preflight, apply, read back and a test call with Build's signed hook-up kit, the same digest at every stage. Test → prod needs an Executor's approval, and the approver is not the preparer.", "exec:", "", "", ""),
        ("Execute raises a finding", "Execute watches the platform-wide view; when something is wrong, the Observability Triage agent investigates with AWS DevOps Agent and drafts a finding for the Controller.",
         "CloudWatch, X-Ray, AgentCore Observability, AgentCore Evaluations (online), AWS DevOps Agent, EventBridge, SNS",
         "Detection is the Observability plane's job. The agent correlates health, cost, trace and quality anomalies and drafts a root cause; Execute raises the finding. Human review and Raise finding are its only actions here; neither changes any control.", "observe:", "", "", ""),
        ("Controller tightens and publishes", "The Platform Controller decides to tighten the hub or a spoke bundle; the Policy Drafting agent drafts the change and the advisory Contradiction Check agent explains any conflict. Enforce publishes a new signed bundle version, so Build re-checks open use cases and Execution rolls the change out.",
         "AgentCore Policy (policy generation; LOG_ONLY, then ACTIVE), Bedrock Guardrails, AWS Budgets, AWS KMS, Amazon S3, AWS AppConfig, EventBridge, AgentCore Gateway",
         "The decision is the Controller's. The new rule is shadow-tested in log-only mode, then enforced. For a spoke, the deterministic contradiction check must also pass. The agents propose; they never publish. "
         "Build: the Build Review agent re-checks, and a rejection goes back to the Builder with reasons. Execution: the deployment gate pins the new version, the Deployment Planning agent drafts update plans and an Executor approves them. Urgent tightening (disable a route, revoke a credential, tighten a limit) applies at once at the Gateway.", "control:", "", "", ""),
    ]),
    ("gov", "Governed request", "Every live tool call, through the shared Gateway", ["ida", "pol", "obs"], "governed", [
        ("Use case gets a token", "The use case signs in as itself and gets a short-lived token, so every call carries a known identity.",
         "Amazon Cognito (client_credentials), AgentCore Identity",
         "A 5-minute access token with scope aigp-gateway/invoke, from the use case's machine client.", 1, "", "", ""),
        ("Gateway checks identity", "The shared Gateway accepts only tokens from approved clients with the right scope.",
         "AgentCore Gateway (CUSTOM_JWT authorizer)",
         "Checks the approved client, the scope and token_use=access.", 2, "", "", ""),
        ("AIGP admits the call", "AIGP's request interceptor checks the call, refuses replays, reserves budget and runs the Controller's custom interceptors; a call that fails any check is denied.",
         "Lambda (AIGP request interceptor); routing, ledger and correlation tables (DynamoDB); custom interceptor Lambdas",
         "Checks scopes, tool, arguments and RPC id; claims the request ID (replay: 409 REQUEST_REPLAY); holds budget at all five levels in one transaction: account, LoB, use case, agent (keyed on workload identity) and session (the hold plus a Dogwood sum session policy), and any level can refuse (403 BUDGET_EXCEEDED); any other failure is 403 ADMISSION_DENIED. "
         "A Gateway has one request and one response interceptor, so AIGP's interceptor invokes the registered custom Lambdas itself: hub ones first, then spoke ones, in list order. "
         "If one errors, times out or returns invalid output, AIGP denies the call. Custom Lambdas must be idempotent and stay under the 6 MB payload limit.", 3, "", "", ""),
        ("Policy decides", "The policy engine permits or forbids the tool call against the hub and spoke policies; a forbid always wins.",
         "AgentCore Policy (Cedar and Dogwood; LOG_ONLY in demo, ENFORCE in production), Bedrock Guardrails (off by default in demo, on in production)",
         "Runs after the request interceptor (AWS-documented order). Dogwood adds session-aware rules, for example a call count or a running total, and Guardrails scores can feed the decision. Each policy keeps its own ACTIVE or LOG_ONLY mode.", 4, "chg",
         "the policy engine runs LOG_ONLY, so decisions are logged and no call is refused; guardrails are off unless Control turned them on",
         "the policy engine runs ENFORCE, so a forbid refuses the call; guardrails are on"),
        ("Tool runs", "The Gateway calls the approved tool or API.",
         "Gateway target: Lambda, MCP server or API",
         "Only targets the bundle approves, by ARN.", 5, "", "", ""),
        ("AIGP settles, then answers", "AIGP's response interceptor settles the budget and runs the custom response interceptors before the answer, so no call goes out unaccounted.",
         "Lambda (AIGP response interceptor), budget ledger and usage outbox (DynamoDB); reconciler (Lambda, EventBridge 5-minute rule)",
         "Settlement is idempotent per request ID and fails closed: the call fails with 503 SETTLEMENT_UNAVAILABLE when settlement cannot be proven. "
         "A reconciler runs off the request path every 5 minutes and charges expired holds in full; it never releases them.", 6, "", "", ""),
        ("Observations follow", "After the answer, cost, metric and trace records are written from the usage outbox, so recording never slows the call.",
         "DynamoDB Streams, Lambda, SQS dead-letter queue, CloudWatch alarms, Observations table, X-Ray",
         "DynamoDB Streams on the usage outbox feeds a projector with retries; a record that keeps failing goes to the dead-letter queue and alarms Execute. "
         "A projection conflict raises an alarm instead of withholding the answer.", 6, "", "", ""),
    ]),
    ("cb", "Control → Build", "Control sets the rules; Build proves the use case meets them and hands back a signed candidate", ["cprof", "cqual", "bpat"], "control", [
        ("Edit, then Enforce", "The Platform Controller edits a control, tests it, then enforces it, which publishes the signed bundle Build must follow.",
         "Console › Universal and Spoke controls, AgentCore Policy, AWS KMS, AWS AppConfig",
         "A spoke can only add to the hub (else 422 universal_controls_required); the deterministic check is the gate and the Contradiction Check agent explains. New policies run LOG_ONLY first, then ACTIVE.", 1, "", "", ""),
        ("Read the rules, link the code", "The Builder creates the use case, reads its hub and spoke rules (view only) and links the repository, so the code is checked against the right rules.",
         "AWS Agent Registry, AWS AppConfig, AWS CodeConnections",
         "The team's CI signs the source inventory, and AIGP verifies it before parsing; the signer comes from a trusted verifier, not the payload. "
         "The manifest is bound to the bundle version and digest; a stale binding fails validation (CONTROL_BINDING_STALE).", "build:1", "", "", ""),
        ("Review and prove", "The Build Review agent and AWS Security Agent review the code, the Builder applies the fixes, and the gates prove compliance or fail the build.",
         "AWS Security Agent (preview, us-east-1), CodeBuild, CodePipeline, AgentCore Evaluations",
         "The review covers contracts, config, the AIGP best practices Control enforces, and the security standards. Gates, contract tests, evals and security checks must all pass.", "build:2", "", "", ""),
        ("Package and sign", "Build packages the use case as immutable, KMS-signed versions, so Control reviews exactly what Execution will later deploy.",
         "Amazon ECR (tag immutability), CodeArtifact, Amazon S3 (Object Lock), AWS KMS",
         "Build signs the kit and bundles with KMS under Control's key-policy baseline, and the gate refuses an unsigned package. Production adds an SBOM, SLSA provenance, immutable objects and a release attestation. "
         "Control reviews the candidate next; Execution deploys it only after approval.", "build:2", "", "", ""),
        ("Submit with evidence", "The Builder submits the candidate with a conformance report that shows how it meets each hub and spoke rule.",
         "CodePipeline, Amazon S3",
         "Submission is refused if the binding, owner configuration, build setup or bundle digest changed since the checks, or if the candidate is unsigned.", "build:3", "", "", ""),
        ("Control reviews, then approves", "The Platform Controller approves the evidence first, then the candidate, and registers the release.",
         "Console › Candidate reviews, AgentCore Evaluations results, AWS Security Agent findings, AWS Agent Registry",
         "The Evidence Review agent drafts met / how / missing for each rule; it never approves. A rejection goes back to the Builder with reasons.", "control:", "", "", ""),
    ]),
    ("ex", "Approve and deploy", "The approved release runs through one hook-up flow per stage, dev and test first, then prod after a human promotes it", ["eapr"], "exec", [
        ("Release approved", "Execution starts only from a release the Platform Controller approved and registered.",
         "AWS Agent Registry, CodePipeline",
         "The approval reaches Execution with the bundle version and the hook-up kit digest it was approved against.", "control:", "", "", ""),
        ("Stages come from the hub", "The stage list decides where the release runs: the hub's stages, plus any a spoke added.",
         "AWS AppConfig (signed hub and spoke bundles)",
         "Stages are environments in one account (environment:<id>): dev, test, prod. A spoke may add stages, never override or remove the hub's.", 1, "", "", ""),
        ("Preflight checks live facts", "Each stage's flow first checks, read only, that the account matches the kit, so a wrong ARN, grant or key stops it before any change.",
         "AWS Step Functions, IAM Access Analyzer (CheckNoNewAccess), AWS KMS, CloudFormation change sets",
         "Account and Region match; every kit ARN exists; the key policy allows the generated roles; the change set is created, not executed, and its resources must equal the kit's. "
         "The Deployment Planning agent explains a failed preflight and drafts the fix; it is never the gate.", 1, "", "", ""),
        ("Apply, read back, test", "The flow applies the kit's change set, reads the result back and makes a test call, with the same signed digest at every stage.",
         "AWS Step Functions, CloudFormation change set, AgentCore Gateway",
         "One execution grant per stage; Step Functions holds the retry state (client token = kit digest + stage). Dev and test run automatically after Control approves.", 3, "", "", ""),
        ("Executor promotes to prod", "Test → prod needs a human: an Executor who did not prepare the release approves the promotion.",
         "Console API, approval key",
         "The approval binds to the exact kit digest and the earlier stages' evidence, and covers approval → apply → read back in one stage window (4 h by default; retries reuse it; one-click re-approval of the same digest on expiry).", 2, "chg", "KMS-signed proof (same path as prod)", "KMS-signed proof"),
        ("Prod goes live", "The prod flow runs the same steps; only after its read back and test call pass does live traffic flow through the Gateway.",
         "AWS Step Functions, CloudFormation change set, AgentCore Gateway",
         "Execute refuses a stale approval or one for another digest. The result must reach verified without changing the kit, receipt or bundle digest.", 3, "", "", ""),
    ]),
    ("con", "Console request", "How a person reads and changes platform state", ["ida", "dat", "obs"], "console", [
        ("Sign in", "A person opens the Console and signs in, so every action is tied to a named user.",
         "CloudFront, Amazon S3, Amazon Cognito (OIDC + PKCE)",
         "CloudFront serves the web app; the browser signs in to the Console user pool.", 1, "", "", ""),
        ("Console checks the role", "The Console API allows only the actions of the person's persona, and only within their scopes.",
         "API Gateway HTTP API (JWT authorizer), Lambda, Amazon Verified Permissions (optional)",
         "Role maps to actions and group maps to scopes; Verified Permissions can decide finer cases.", 2, "", "", ""),
        ("Read or record", "The Console reads and records state in its own table and bucket.",
         "Amazon DynamoDB (ConsoleStateTable), Amazon S3 (manifest bucket)",
         "ConsoleStateTable holds the Console state; the manifest bucket holds manifests and candidates.", 3, "chg", "Delete · PITR off", "Retain · PITR on"),
        ("Apply the change", "A change to AWS resources runs in the background as a CloudFormation change set, and its result is written back.",
         "Amazon EventBridge, Amazon SQS, worker Lambda, CloudFormation",
         "The API puts a command event on the bus, a rule queues it, and the worker applies the change set and writes the result to ConsoleStateTable.", 4, "", "", ""),
        ("Log and alarm", "Every Console action is logged, and alarms fire on errors.",
         "Amazon CloudWatch Logs and alarms",
         "Console logs and alarms.", 6, "chg", "7 days", "30 days"),
    ]),
]
FLOWS_PROD = [
    ("prel", "Release evidence", "AIGP's own release (outside the planes): nothing is skipped", ["bld"], "release", [
        ("Pull request", "A maintainer opens a pull request with the evidence the contributor rules ask for.",
         "CONTRIBUTING.md",
         "The stored form of signed plans stays unchanged.", 1, "", "", ""),
        ("Tests and gate", "Every test and every local gate step runs, so a release proves the full suite passed.",
         "pytest, tools/local_ci.py",
         "Includes the 13 production-only test paths (the SDK suite takes 194 s instead of 40 s) and the release-receipts, sdk-build, detached-signature-verifier and browser-desktop-and-narrow steps.",
         1, "", "", ""),
        ("Package and sign", "The maintainer builds and signs the packages, and the detached signature is verified.",
         "sdk-build, release key",
         "Packages are built and the detached signature is verified.", 2, "", "", ""),
        ("Publish and verify", "The maintainer publishes and promotes the release; receipts prove what was released and who signed it.",
         "Maintainer tooling, AWS CodeArtifact",
         "Publish, promote, then verify against the receipts.", 3, "", "", ""),
    ]),
    ("pdat", "Data survives a stack delete", "Control sets the storage rules; Execution deploys with them", ["dat", "obs"], "console", [
        ("Stack deleted, data kept", "When a stack is deleted, the storage policy Control set decides whether its tables, buckets and log groups stay.",
         "CloudFormation (DataDeletionPolicy)",
         "Retain keeps the data after the stack is gone.", 3, "chg", "Delete", "Retain"),
        ("Undo history", "Point-in-time recovery and bucket versioning let the Executor restore earlier data.",
         "DynamoDB PITR, Amazon S3 versioning",
         "ConsoleManifestBucket versioning is always on.", 3, "chg", "PITR off · Suspended", "PITR on · Enabled"),
        ("Protection stays on", "Deletion protection guards the binding tables, and a deploy that would lower Retain, PITR or deletion protection is refused.",
         "DynamoDB deletion protection, downgrade guard (host.py)",
         "The downgrade guard compares the new settings with the existing stack before it deploys.", 3, "chg", "off", "on"),
        ("Logs kept", "Console, verifier and interceptor logs are kept for the period the storage policy sets.",
         "Amazon CloudWatch Logs",
         "Console, verifier and interceptor log groups.", 6, "chg", "7 days", "30 days"),
        ("Audit archive", "Decision records are exported to a locked archive, so audit evidence cannot be changed or deleted.",
         "Amazon S3 Object Lock",
         "Object Lock retention follows Control's storage policy.", 6, "", "", ""),
    ]),
    ("pctl", "Control change reaches live traffic", "Edit, Enforce and publish; then Build and Execution pick up the new version", ["pol", "dep"], "control", [
        ("Edit, then Enforce", "The Platform Controller edits a control, shadow-tests it, then enforces it.",
         "Console › Universal and Spoke controls, AgentCore Policy (LOG_ONLY, then ACTIVE)",
         "The Policy Drafting agent can draft from plain intent; for a spoke, the deterministic check is the gate; the Contradiction Check agent is advisory.", 2, "", "", ""),
        ("Publish a signed version", "Enforce publishes a new signed bundle version and an event, so every plane knows the rules changed.",
         "AWS KMS, Amazon S3 (versioned), AWS AppConfig, Amazon EventBridge",
         "The bundle holds the profile ref, digest, mode and owner configurations.", 3, "", "", ""),
        ("Build re-checks", "The Build Review agent re-checks open use cases against the new version; one that no longer passes goes back to its Builder with reasons.",
         "AgentCore Policy, AWS Security Agent, CodePipeline",
         "Open candidates bound to the old digest must be validated again.", "build:", "", "", ""),
        ("Execution rolls it out", "The deployment gate pins the new version, the Deployment Planning agent drafts update plans, and each stage's flow runs them in the stage list's order.",
         "CloudFormation change sets, AWS Step Functions, AgentCore Gateway",
         "Dev and test run first; prod runs after an Executor approves the promotion, and the approver is not the preparer. Urgent tightening (disable a route, revoke a credential, tighten a limit) applies at once at the Gateway, before any plan runs.", "exec:", "", "", ""),
        ("Runtime enforces it", "The Gateway interceptors refuse calls under a bundle version that does not match, and the Gateway stays in enforce mode.",
         "AgentCore Gateway interceptors, AgentCore Policy (ENFORCE)",
         "Overrides are read from a cache that refreshes every 5 s; after 60 s without a fresh read, calls are denied. A downgrade from enforce is refused.", 3, "", "", ""),
        ("Health check confirms", "A scheduled check compares the live policy engine and Gateway mode with the published bundle, and raises a finding for the Controller if they differ.",
         "Scheduled check (Lambda), AgentCore Policy, ControlEvent record",
         "Each check records a ControlEvent.", 3, "", "", ""),
    ]),
]
CAT_FLOW_T = {"cidn": "gov", "cmod": "loop", "ctool": "loop", "bmcp": "cb", "emcp": "gov", "ckb": "loop", "cmem": "loop", "cstor": "pdat", "ckms": "pdat", "cobs": "gov", "cpol": "gov", "cguard": "gov", "cicpt": "gov",
              "ccost": "gov", "cqual": "cb", "cbp": "cb", "cbun": "cb", "cstage": "ex", "capr": "loop", "cwatch": "loop",
              "bonb": "cb", "brepo": "cb", "csec": "cb", "eobs": "pdat", "bcat": "cb", "bspoke": "cb", "bbind": "cb", "btest": "cb", "bpkg": "cb", "bkey": "cb", "bkit": "cb", "biam": "cb", "bsub": "loop",
              "eshared": "gov", "ehook": "loop", "eflow": "ex", "eded": "loop", "espoke": "loop", "erel": "ex", "edep": "ex", "eenf": "gov", "eobsq": "gov",
              "elife": "ex", "edw": "ex", "ohitl": "loop", "eint": "gov", "ohealth": "loop", "ocost": "gov", "oobs": "gov", "oqual": "loop", "ofind": "loop",
              "fadm": "con", "fagt": "loop", "fdat": "pdat", "fcon": "con", "frel": "prel"}
CAT_FLOW_P = {"cstor": "pdat", "ckms": "pdat", "cobs": "pdat", "cpol": "pctl", "cbun": "pctl", "cwatch": "pctl", "bonb": "cb", "erel": "ex",
              "eenf": "pctl", "eint": "pctl", "fdat": "pdat", "frel": "prel"}
FLOWNAME = {f[0]: f[1] for f in FLOWS_TODAY + FLOWS_PROD}


# ---------------------------------------------------------------- sources
def section(t, sid):
    m = re.search(rf'<section id="{sid}"[^>]*>(.*?)</section>', t, re.S)
    assert m, sid
    return m.group(1)


def plain(x):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", x)).split())


def esc(x):
    return html.escape(x, quote=True)


def md_plain(s):
    return re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s).replace("**", "").replace("`", "")


def load_gaps(md):
    blk = md[md.index("## Consolidated gap table"): md.index("## Contents")]
    gaps = {}
    for line in blk.splitlines():
        if not re.match(r"\| \d+ \|", line):
            continue
        c = [x.strip() for x in line.strip("|").split("|")]
        title = re.match(r"\*\*(.+?)\*\*", c[1])
        det = re.search(r"\]\(#([^)]+)\)", c[6])
        gaps[int(c[0])] = dict(t=md_plain(title.group(1) if title else c[1]).rstrip("."), w=re.sub(r"\b(the )?Operator\b(?! overrides)", "console-operator", md_plain(c[1])), pl=md_plain(c[2]),
                               sev=c[3], eff=md_plain(c[4]), fix=md_plain(c[5]).replace("the Operator", "console-operator"), det=det.group(1) if det else "")
    assert len(gaps) >= 27, len(gaps)  # v11: the register grew to one numbered list (28+)
    # Pass 3: "Operator" is not a persona; the gap bodies name today's role (the gap-1 title keeps its quoted wording).
    assert "Operator" not in gaps[18]["w"] and "Operator" not in gaps[1]["w"].replace("Operator overrides", ""), "gap text"
    return gaps


def add_gap_items(gaps):
    for n in (11, 12, 16, 17, 18, 19, 20, 21, 24, 26, 27):
        g = gaps[n]
        CAPS[f"gap:{n}"] = dict(t=f"{g['t']} (gap {n})", w=g["w"], y=f"{g['sev']} gap, {g['pl']}. Effort: {g['eff']}.",
                                f=f"platform-planes.md#{g['det']}", g=[n])
    CAPS["gap:polish"] = dict(t="Console wording and navigation (gaps 22, 23, 25)",
                              w="Navigation is not plane-aligned, jargon is on screen, and api.testSystem is never called.",
                              y="Low-severity Console polish. Effort: 2 h + 4 h + 1 h (est.).", f="platform-planes.md#console-lacking", g=[22, 23, 25])


def title(k):
    c = CAPS[k]
    if "t" in c:
        return c["t"]
    if k in OV_TITLE:
        return OV_TITLE[k]
    return k.split(":", 1)[1]


def cat_of(k):
    for side in (TODAY, ):
        for cat, ks in side.items():
            if k in ks:
                return cat, "today"
    for cat, (a, b, c) in PROD.items():
        if k in a or k in b or k in c:
            return cat, "prod"
    return None, None


PREFIX_PLANE = {"control": "ctl", "build": "bld", "exec": "exe"}
OUTSIDE = {"build:Tests, gate, contributor rules (items 1–3)", "build:Release receipts, package builds"}
TAG_OF = {"ov": "changes with the profile", "on": "always on in both", "ret": "Retain in both", "tgt": "plane-model target"}


def plane_label(k, cat):
    """Drawer kicker: plane (from the category, else the key prefix), category, tag. Gateway items enforce Control's policy."""
    pre = k.split(":")[0]
    if k in OUTSIDE:  # AIGP's own release gate, listed in the original Build table
        return "Platform release (outside the planes)"
    gw = cat in ("eshared", "eenf") or "Gateway" in k
    pl = "exe" if gw else CATP.get(cat) or PREFIX_PLANE.get(pre)
    bits = ["Outside the planes" if pl == "fnd" else f"{PLANEW[pl]} plane" if pl else "Platform"]
    if cat:
        bits.append(CATW[cat])
    if gw:
        bits.append("enforces Control's policy")
    if pre in TAG_OF:
        bits.append(TAG_OF[pre])
    return " · ".join(bits)


# Flow for items outside the category lists (plane duty lists, switch table).
OV_FLOW = {"ov:1": "prel", "ov:2": "prel", "ov:3": "prel", "ov:E": "prel", "ov:4": "cb", "ov:A": "pdat", "ov:B": "pdat",
           "ov:C": "pdat", "ov:D": "ex"}


# Items whose own subject has a closer flow than their category's.
FLOW_KEY = {"tgt:P10": "ex", "new:roles": "con", "on:oidc pin (hosted Console)": "con", "control:Gateway ENFORCE, FinOps reservation": "gov",
            "exec:Binding tables": "pdat", "exec:Interceptor logs": "pdat", "exec:No decision audit retention (gap 7)": "pdat",
            "exec:Synthetic trace ID (gap 15)": "gov", "gap:11": "cb", "gap:12": "cb",
            "build:Tests, gate, contributor rules (items 1–3)": "prel", "build:Release receipts, package builds": "prel"}


def flow_of(k, cat, side):
    if k in FLOW_KEY:
        return FLOW_KEY[k]
    if cat:  # production categories without their own flow show the category's flow today
        return (CAT_FLOW_P.get(cat) if side == "prod" else None) or CAT_FLOW_T.get(cat) or ""
    if k in OV_FLOW:
        return OV_FLOW[k]
    pre = k.split(":")[0]
    if pre == "exec":
        return "ex" if re.search(r"approv|Deploy|Prepare", k) else "gov"
    return {"control": "cb", "build": "cb", "on": "gov", "ret": "pdat"}.get(pre, "")


def owner_agent(k, cat):
    """Persona who owns the item and the AIGP agent that helps (JOURNEYS-MODEL.md). Every agent is 🎯 P9 and only proposes."""
    pl = CATP.get(cat) or PREFIX_PLANE.get(k.split(":")[0], "fnd")
    if k in OUTSIDE:
        pl, cat = "fnd", "frel"
    owner = PERSONA.get(pl) or OWNER_FND.get(cat, "Admin (Console)")
    agent = STEP[cat][7] if cat else {"bld": A_BW, "exe": A_DP}.get(pl, "")
    if cat == "fagt":
        agent = ", ".join((A_EV, A_PO, A_BW, A_DP, A_OT, "the persona Assistants"))
    if not agent:
        return owner, "No AIGP agent is assigned to this step in the model."
    return owner, f"{agent}. It proposes and explains; the persona applies, and deterministic gates decide."


def item_data(gaps):
    out = {}
    for k, c in CAPS.items():
        cat, side = cat_of(k)
        sd, sp = status(k)
        d, p = c.get("td") or c.get("d"), c.get("p")
        o, a = owner_agent(k, cat)
        out[k] = dict(t=title(k), k=plane_label(k, cat), cat="", w=target_only(c["w"]) or c["w"], y=target_only(c.get("ty") or c["y"]), o=o, a=a,
                      d=target_only(d or SAME), p=target_only(p or SAME), f=target_only(c["f"]), fl=flow_of(k, cat, side))
    return out


# ---------------------------------------------------------------- rendering
STXT = {"ok": "Works", "part": "Partial", "lack": "Lacking", "tgt": "🎯 Target"}
PLANE_SUB = {"ctl": "Control", "bld": "Build", "exe": "Execute", "obs": "Execute", "fnd": "Owner (platform), shared data, release"}
PLANE_KEY = {"ctl": "control", "bld": "build", "exe": "exec"}


def stat(s, txt=None):
    return f'<span class="cap-s {s}">{esc(txt or STXT[s])}</span>'


def stats(k):
    sd, sp = status(k)
    if sd == sp:
        return stat(sd)
    return f'<span class="cap-od">{stat(sd)}</span><span class="cap-op">{stat(sp)}</span>'


def vals(k):
    c = CAPS[k]
    d, p = target_only(c.get("td") or c.get("d")), target_only(c.get("p"))
    if not d or d == p:
        return ""
    return (f'<span class="cap-val cap-od">Demo: {esc(d)}</span>'
            f'<span class="cap-val cap-op">Production: {esc(p)}</span>')


def item_btn(k, kind="today"):
    if kind == "gap":
        g = CAPS[k]["g"]
        tag = stat("gap", ("Gap " if len(g) == 1 else "Gaps ") + ", ".join(map(str, g)))
    elif kind == "target":
        tag = stat("tgt")
    else:
        tag = stats(k)
    tag = esc(TAG_OF.get(k.split(":")[0], ""))  # target only: no status chip (v4 rule)
    return (f'<li><button type="button" class="cap-it" data-cap="{esc(k)}" aria-pressed="false">'
            f'<span class="cap-tt">{esc(title(k))}</span><span class="cap-tg">{tag}</span>{vals(k)}</button></li>')


LENS = [("admin", "fnd", ["fadm"] + ADMIN_AREAS), ("controller", "ctl", None), ("builder", "bld", None), ("executor", "exe", None)]
SHARED = ["fagt", "fdat", "fcon", "frel"]
ABOUT = {"ctl": "capflow-1", "bld": "capflow-2", "exe": "capflow-3"}  # keep old #control/#build/#exec links
FULL = {"gov": ("#how/request", "Governed request"), "cb": ("#how/onboarding", "Onboarding"), "loop": ("#overview", "Overview")}


def counts(cids):
    nt = sum(len(TODAY.get(c, [])) for c in cids)
    npd = sum(len(x) for c in cids for x in PROD.get(c, ([], [], [])))
    return nt, npd


def design_items(cid):
    """Items that describe the design (profile settings and always-on or retained resources), not today's status."""
    a = PROD.get(cid, ([], [], []))[0]
    return [k for k in TODAY.get(cid, []) + a if k.split(":")[0] in ("ov", "on", "ret")]


# v21 owner decisions (JOURNEYS-MODEL.md): areas whose value differs by profile -> (demo, production).
AREA_PV = {
    "cpol": ("The Gateway policy engine runs LOG_ONLY; each policy still shows its own ACTIVE or LOG_ONLY mode.",
             "The Gateway policy engine runs ENFORCE; each policy shows its own ACTIVE or LOG_ONLY mode."),
    "cguard": ("Guardrails are off by default; Control can turn them on per hub or spoke.", "Guardrails are on by default."),
    "biam": ("Validation errors, a missing permissions boundary and a hub-denied action (CheckAccessNotGranted) block. The advisory findings (unused, external and new access) are report-only, and the IAM Review agent explains them.",
             "Blocking: validation, the custom checks and unused or external access fail the build."),
    "erel": ("IAM analysis in the preflight: denied actions, validation and the boundary block; advisory findings report only. Stage window 8 h by default.",
             "IAM analysis in the preflight blocks approval. Stage window 4 h by default."),
    "eenf": ("Policy engine LOG_ONLY; guardrails off unless Control turned them on.", "Policy engine ENFORCE; guardrails on."),
    "cqual": ("Evaluations are off by default; Control can turn them on.", "Evaluations are on by default."),
    "btest": ("Evaluations are off by default.", "Evaluations are on by default."),
    "bmcp": ("Evaluations are off by default.", "Evaluations are on by default."),
    "bpkg": ("KMS signs the kit and bundles, and the gate verifies them. No SBOM, SLSA provenance, Object Lock or release attestation.",
             "The full release chain: KMS signature, immutable objects, SBOM, SLSA provenance and release attestation."),
    "bkey": ("One customer-managed key per use case for data, memory and logs; key and Secrets Manager rotation off. Encryption and the gate's key check stay.",
             "The same one key per use case, with key rotation and Secrets Manager rotation on."),
    "ckms": ("Use-case keys: one per use case, rotation off.", "Use-case keys: one per use case, rotation on."),
    # v28: the five AIGP agents are built in the demo; they review, suggest and draft and never apply.
    "fagt": ("The agents run in the Console backend (Strands Agents SDK in the Console API Lambda), read only, with the persona and spoke scope in the prompt. Evaluations off by default.",
             "The agents run on AgentCore Runtime, with every model and tool call through the Gateway. Evaluations on by default."),
    "cicpt": ("Custom interceptors are registered and chained, fail-closed (not a relaxation).", "Custom interceptors are registered and chained, fail-closed."),
    "oqual": ("Evaluations are off by default, so online scores show only where Control turned them on.", "Evaluations are on by default; online scores for every use case."),
    "eded": ("One shared VPC for the use cases.", "An isolated VPC per use case with no direct exits."),
    "elife": ("Rollback, pause and retire as in production; stage window 8 h.", "Rollback, pause and retire; stage window 4 h."),
    "ohealth": ("Click through to CloudWatch, X-Ray and AgentCore Observability.", "The same click-through: CloudWatch, X-Ray and AgentCore Observability."),
}


def area_drawer(cid, num):
    """Layer 3 for one area, target only (v4 rule): what the persona does, AWS services, the agent, the profile settings."""
    _, pl, name, does, svc, st, note, agent = STEP[cid]
    rows = "".join(item_btn(k) for k in design_items(cid))
    out = (f'<div class="drawer-src cap-ad" id="cap-d-{cid}" data-title="{num} · {esc(name)}" hidden>'
           f'<p class="cap-gd">{esc(target_only(does) or does)}</p><p class="cap-gs"><b>AWS:</b> {esc(target_only(svc))}</p>'
           + (f'<p class="cap-gs"><b>Agent:</b> {esc(agent)}. It proposes; the persona applies.</p>' if agent else ""))
    if cid in AREA_PV:
        d, p = AREA_PV[cid]
        out += f'<p class="cap-gs"><b>This profile:</b> <span class="cap-od">Demo: {esc(d)}</span><span class="cap-op">Production: {esc(p)}</span></p>'
    if rows:
        out += f'<p class="cap-sub">Settings and resources</p><ul class="cap-list">{rows}</ul>'
    return out + "</div>"


def area_row(cid, num):
    _, pl, name, *_ = STEP[cid]
    return (f'<li><button type="button" class="cap-row" id="cap-g-{cid}" data-drawer="cap-d-{cid}">'
            f'<span class="cap-gn">{num}</span><span class="cap-gtl">{esc(name)}</span></button></li>')


CHIP_RE = re.compile(r'<span class="chip[^"]*">[^<]*</span>\s*')


def status_records(gaps):
    """One Gaps record per capability area and per capability item (v4 rule), from today's data before it is hidden."""
    def pnum(*t):
        return sorted({f"P{n}" for x in t for n in re.findall(r"\bP(\d+)\b", x or "")}, key=lambda x: int(x[1:]))
    def gnum(*t):
        return sorted({int(n) for x in t for m in re.finditer(r"\bgaps? (\d+(?:(?:, | and |–)\d+)*)", x or "") for n in re.findall(r"\d+", m.group(1))})
    recs = []
    for cid, pl, name, does, svc, st, note, _ in STEPS:
        a, b, c = PROD.get(cid, ([], [], []))
        today = [note] + [f"Today: {title(k)}" for k in TODAY.get(cid, [])] + [f"Production adds: {title(k)}" for k in a + b + c]
        g = sorted(set(gnum(note, *map(title, b))) | {n for k in b for n in CAPS[k]["g"]})
        recs.append(dict(view="capabilities", persona=PLANE_SUB[pl], journey=SUBJ.get(cid) or PLANEW[pl], step=name, status=CHIP[st],
                         today=" · ".join(today), gaps=g, targets=pnum(note, *c)))
    for k, v in CAPS.items():
        cat, _ = cat_of(k)
        sd, sp = status(k)
        o, _ = owner_agent(k, cat)
        stx = CHIP[sd] if sd == sp else f"Demo: {CHIP[sd]}; Production: {CHIP[sp]}"
        recs.append(dict(view="capabilities", persona=o, journey=CATW.get(cat, "Profile and plane details"), step=v.get("sk") or title(k), status=stx,
                         today=" · ".join(x for x in (v["w"], v["y"], v.get("d") and f"Demo: {v['d']}", v.get("p") and f"Production: {v['p']}", f"Where: {v['f']}") if x),
                         gaps=sorted(set(v["g"]) | set(gnum(v["w"], v["y"]))), targets=pnum(k, v["w"], v["y"], v["f"])))
    return recs


def build(original, md):
    gaps = load_gaps(md)
    add_gap_items(gaps)
    # v15: demo approvals are KMS-signed on the prod path; the 30 Oct page still shows the unsigned demo issuer.
    t = re.sub(r'<td class="dm">(?:<span class="chip[^"]*">[^<]*</span> )?unsigned digest proof[^<]*</td>', '<td class="dm">KMS-signed proof, same path as prod (v15)</td>', original)
    # v23: only retention (A, B, C) may differ; items 1-4 and E follow the production path in the demo too.
    for old, new in (("13 paths skipped", "none skipped (v23)"), ("4 skipped", "all run (v23)"), ("short PR text", "full evidence rules (v23)"),
                     ("HMAC demo key", "KMS/DSSE/SLSA (v23)"), ("rule waived", "preserved (v23)")):
        assert f'<td class="dm">{old}</td>' in t, old
        t = t.replace(f'<td class="dm">{old}</td>', f'<td class="dm">{new}</td>')
    demo = section(t, "demo").replace("<h2>Demo vs production</h2>", "")
    used = set()

    def ib(key, inner, cls="cap-ib"):
        assert key in CAPS, f"no capability data for {key!r}"
        used.add(key)
        return f'<button type="button" class="{cls}" data-cap="{esc(key)}">{inner}</button>'

    # Details: the switch diagram, the lowers table, always-on, retain-in-both, downgrade guard (moved, not rewritten).
    m = re.search(r'<table class="cmp">.*?</table>', demo, re.S)
    tbl = re.sub(r'<th scope="row">(<span class="id">(\w)</span>.*?)</th>',
                 lambda r: f'<th scope="row">{ib("ov:" + r.group(2), r.group(1))}</th>', m.group(0))
    demo = demo[: m.start()] + tbl + demo[m.end():]
    for cls, pre in (("strip on", "on"), ("strip ret", "ret")):
        m = re.search(rf'<div class="{cls}">.*?</div>', demo, re.S)
        blk = re.sub(r'<span class="tag">(.*?)</span>', lambda r: ib(f"{pre}:{plain(r.group(1))}", r.group(1), "tag cap-ib"), m.group(0))
        demo = demo[: m.start()] + blk + demo[m.end():]
    demo = CHIP_RE.sub("", demo)
    demo = demo.replace('<a href="platform-planes.md#demo-vs-production-at-a-glance">Details →</a>',
                        '<a href="platform-planes.md#demo-vs-production-at-a-glance">Details in platform-planes.md →</a>')

    planes = {}
    for p, sid in (("control", "control"), ("build", "build"), ("exec", "exec")):
        body = section(t, sid)
        head = body[: body.index('<h3 class="sub">Journey')]
        head = re.sub(r"<h2>(.*?)</h2>", r"<h3 class=\"cap-ph\">\1</h3>", head, count=1, flags=re.S)

        def li(r, p=p):
            inner = r.group(1)
            txt = plain(re.sub(r'<span class="chip[^"]*">.*?</span>', "", inner))
            return f"<li>{ib(f'{p}:{txt}', inner)}</li>"

        head = re.sub(r'<div class="three">.*?</ul></div></div>',
                      lambda r: re.sub(r"<li>(.*?)</li>", li, r.group(0), flags=re.S), head, count=1, flags=re.S)
        head = re.sub(r'(<table class="cmp dvp">.*?</table>)',
                      lambda r: re.sub(r'<th scope="row">(.*?)</th>',
                                       lambda x: f'<th scope="row">{ib(f"{p}:{plain(x.group(1))}", x.group(1))}</th>', r.group(1)),
                      head, count=1, flags=re.S)
        head = re.sub(r'<div class="c3 (?:today|lacking)">.*?</ul></div>', "", head, flags=re.S)
        head = head.replace('<p class="target">🎯 ', '<p class="target">')
        planes[p] = f'<div class="plane p-{p}">{CHIP_RE.sub("", head)}</div>'
    for ks in TODAY.values():
        used.update(ks)
    for a, b, c in PROD.values():
        used.update(a + b + c)
    # v4 rule: status items (today, gaps, targets) are no longer shown here; they go to status_data.json.
    for ks in list(TODAY.values()) + [a + b + c for a, b, c in PROD.values()]:
        for k in ks:
            assert k in CAPS, k
    flow_ids = [f[0] for f in FLOWS_TODAY + FLOWS_PROD]
    assert len(set(flow_ids)) == len(flow_ids)
    assert {c for c, *_ in STEPS} == set(SUBJ) | {c for c, pl, *_ in STEPS if pl in ("bld", "obs", "fnd")}, "every Control and Execution area has a sub-journey"

    # Lens: one block per persona (the shell hides the others); a numbered status list, details in drawers.
    blocks = ""
    CP = {cid: cp for cid, cp, _ in CATS}
    for pid, pl, only in LENS:
        cids = only or [cid for cid, cp, _ in CATS if cp == pl or (pl == "exe" and cp == "obs")]
        order = [x for x in dict.fromkeys(SUBJ.get(c) for c in cids)]
        cids = sorted(cids, key=lambda c: sorted(order, key=lambda x: x or '').index(SUBJ.get(c)))  # group rows by sub-journey, C1..C3 / E1..E4
        nt, npd = counts(cids)
        rows, drs, last, fold = "", "", None, []
        for i, cid in enumerate(cids, 1):
            sj = SUBJ.get(cid)
            # Control has 18 areas: groups after C1 fold into closed <details> to keep the 800 px budget at 1440.
            obs = pl == "exe" and CP[cid] == "obs"  # #822: the old Observer areas fold under Observe to keep the 800 px budget
            if (pl == "ctl" and sj != SUBJ.get(cids[0])) or obs:
                fold.append(("Observe" if obs else sj, cid, i))
                drs += area_drawer(cid, i)
                continue
            if sj and sj != last:
                n_sj = f" · {sum(1 for c in cids if SUBJ.get(c) == sj)} areas" if pl == "ctl" else ""  # matches the folded C2/C3 headings
                rows += f'<li class="cap-sj">{esc(SJ_SHOW.get(sj, sj))}{n_sj}</li>'
                last = sj
            rows += area_row(cid, i)
            drs += area_drawer(cid, i)
        for sj in dict.fromkeys(x[0] for x in fold):
            inner = "".join(area_row(c, i) for g, c, i in fold if g == sj)
            n = sum(1 for g, *_ in fold if g == sj)
            rows += (f'<li class="cap-fold"><details><summary class="cap-sj">{esc(sj)} · {n} area{"" if n == 1 else "s"}</summary>'
                     f'<ol class="cap-rows">{inner}</ol></details></li>')
        links = f'<button type="button" class="cap-lk" data-drawer="{ABOUT[pl]}">About this plane</button>' if pl in ABOUT else ""
        links += '<button type="button" class="cap-lk" data-drawer="cap-pl-sw">How the Demo and Production switch works</button>'
        about = (f'<div class="drawer-src" id="{ABOUT[pl]}" data-title="What the {esc(PLANEW[pl])} plane should do" hidden>{planes[PLANE_KEY[pl]]}</div>'
                 if pl in ABOUT else "")
        nuc = (f". C1 has {sum(1 for c in cids if SUBJ.get(c) == "C1 Hub setup")}: the {len(CTLS)} control tabs (tools and MCP servers share one area) and Enforce."
               f" The C1 journey has {C1_STEPS} steps: it joins Storage and KMS and splits Enforce from propagate."
               if pl == "ctl" else "")
        blocks += (f'<div class="cap-pp {pl}" data-persona="{pid}"><p class="cap-sum">{len(cids)} area{"" if len(cids) == 1 else "s"}{nuc}</p><ol class="cap-rows">{rows}</ol>'
                   f'<p class="cap-lks">{links}</p>{drs}{about}</div>')
    blocks += ('<div class="cap-pp fnd" data-persona="superuser"><p class="cap-sum">The Super user reads every plane: pick Control, Build or '
               'Execute to see its areas. Each action still needs that persona\'s grant.</p></div>')
    switch = (f'<div class="drawer-src" id="cap-pl-sw" data-title="How the Demo and Production switch works" hidden>'
              f'<p class="cap-psum"><span class="cap-od"><b>Viewing the demo profile.</b> {esc(PROFILES["demo"])}</span>'
              f'<span class="cap-op"><b>Viewing the production profile.</b> {esc(PROFILES["prod"])}</span></p>'
              f'{demo}</div>')
    side = ('<div class="drawer-src" id="cap-side" data-title="Capability" hidden>'
            '<button type="button" class="cap-lk cap-back" id="cap-back" data-drawer="">← Back</button>'
            '<h3 id="cap-dr-t" class="cap-drt" tabindex="-1"></h3><p class="cap-drk" id="cap-dr-k"></p><p class="cap-drc" id="cap-dr-c"></p>'
            '<dl class="cap-dro"><dt>Owner</dt><dd id="cap-dr-o"></dd><dt>AIGP agent</dt><dd id="cap-dr-a"></dd></dl><div class="cap-drb" id="cap-dr-b"></div>'
            '<div id="cap-dr-f"></div></div>')
    srows = "".join(area_row(c, i) for i, c in enumerate(SHARED, 1))
    sdrs = "".join(area_drawer(c, i) for i, c in enumerate(SHARED, 1))
    shown = {html.unescape(k) for k in re.findall(r'data-cap="([^"]+)"', blocks + switch + sdrs)}
    data = {k: v for k, v in item_data(gaps).items() if k in shown}  # only items the target views show
    export_status("capabilities", status_records(gaps))
    printable = "".join(
        f'<div class="cap-pi"><h4>{esc(v["t"])} <small>{esc(v["k"])}</small></h4>'
        f'<p><b>Owner:</b> {esc(v["o"])} <b>AIGP agent:</b> {esc(v["a"])}</p>'
        f'<p><b>What it is.</b> {esc(v["w"])}</p><p><b>Why it matters.</b> {esc(v["y"])}</p>'
        f'<p><b>Demo:</b> {esc(v["d"])} <b>Production:</b> {esc(v["p"])}</p><p><b>Where it lives:</b> {esc(v["f"])}</p>'
        + "</div>" for v in data.values())
    flows = {f[0]: dict(n=f[1], s=target_only(f[2]), lane=f[4], st=[dict(l=n[0], v=n[2], c=n[1], k=n[5], d=n[6], p=n[7]) for n in f[5]])
             for f in FLOWS_TODAY + FLOWS_PROD}
    js_data = json.dumps(dict(items=data, flows=flows), ensure_ascii=False).replace("</", "<\\/")
    lens = (f'<style>{CSS}</style><div class="view" data-view="capabilities"><h2 class="cap-sr">Capabilities</h2>{blocks}{switch}{side}'
            f'<section class="cap-print" aria-hidden="true"><h3>All capability details</h3>{printable}</section></div>'
            f'<script type="application/json" id="cap-data">{js_data}</script><script>{JS}</script>')

    # How › Flows: one flow visible at a time, steps left to right, one selection panel.
    picks = "".join(
        f'<button type="button" role="tab" id="capf-t-{f[0]}" aria-controls="cap-f-{f[0]}" aria-selected="{"true" if i == 0 else "false"}" tabindex="{0 if i == 0 else -1}">{esc(f[1])}</button>'
        for i, f in enumerate(FLOWS_TODAY + FLOWS_PROD))
    fl = "".join(flow_html(f, i == 0) for i, f in enumerate(FLOWS_TODAY + FLOWS_PROD))
    flows_html = (f'<style>{CSS}</style><div class="view" data-view="flows" id="capf-view"><h2>Flows</h2>'
                  f'<p class="lede">Eight flows across the planes. Pick one, then step through it; each step has an AWS detail drawer.</p>'
                  f'<div class="capf-pick" role="tablist" aria-label="Flow">{picks}</div>{fl}</div><script>{FJS}</script>')

    # Reference › Shared and release capabilities: one collapsed group.
    shared_html = (f'<style>{CSS}</style><details class="ref-group ax-rg cap-shared" id="cap-shared"><summary>Shared and release capabilities</summary>'
                   f'<p class="cap-sum">AIGP agents, shared data, Console gaps and AIGP\'s own release: outside any one persona.</p>'
                   f'<ol class="cap-rows">{srows}</ol>{sdrs}</details>')
    return lens, flows_html, shared_html


def flow_html(f, on=False):
    fid, name, sub, cats, lane, nodes = f
    lis, caps = [], []
    sub = target_only(sub)
    drs = []
    for i, (lab, say, svc, det, step, kind, dv, pv) in enumerate(nodes):
        assert target_only(say) == say, f"{fid} step {i + 1}: not target-only wording: {say!r}"
        mark = ('<span class="cap-nm">changes with the profile</span>' if kind == "chg" else
                "")
        nl, _, step = str(step).rpartition(":")  # "lane:step" when a node sits in another lane than its flow
        did = f"cap-fd-{fid}-{i + 1}"
        lis.append(f'<li class="cap-n {kind}"><button type="button" class="cap-nb" data-i="{i}" data-lane="{nl or lane}" '
                   f'data-say="{esc(say)}" data-dr="{did}" data-dv="{esc(dv)}" data-pv="{esc(pv)}" aria-pressed="false">'
                   f'<span class="cap-nn">{i + 1}</span><span class="cap-nl">{esc(lab)}</span>{mark}</button></li>')
        pv_txt = f" Demo: {dv}. Production: {pv}." if kind == "chg" else ""
        # The step's AWS drawer: services and how it works, kept out of the panel.
        drs.append(f'<div class="drawer-src" id="{did}" data-title="{esc(name)} · {i + 1}. {esc(lab)}" hidden>'
                   f'<p class="cap-drc">{esc(say)}</p><h4 class="cap-fdh">AWS services</h4><p class="cap-drc">{esc(svc)}</p>'
                   f'<h4 class="cap-fdh">How it works</h4><p class="cap-drc">{esc(det)}{esc(pv_txt)}</p></div>')
        caps.append(f"<li><b>{esc(lab)}</b>: {esc(say)} ({esc(svc)}) {esc(det)}{esc(pv_txt)}</li>")
    used = ", ".join(sorted({CATW[c] for c, fl in list(CAT_FLOW_T.items()) + list(CAT_FLOW_P.items()) if fl == fid}))
    full = f'<a class="cap-ax" href="{FULL[fid][0]}">Full interactive version: {FULL[fid][1]}</a>' if fid in FULL else ""
    return (f'<div class="cap-flow" id="cap-f-{fid}" role="tabpanel" aria-labelledby="capf-t-{fid}" data-lane="{lane}"{"" if on else " hidden"}>'
            f'<p class="cap-fsub"><b>{esc(name)}.</b> {esc(sub)}</p>'
            f'<ol class="cap-fn" aria-label="{esc(name)} steps">{"".join(lis)}</ol>'
            f'<div class="cap-fsel" aria-live="polite"><p class="cap-fcap"></p></div><div class="cap-fbtns">'
            f'<button type="button" class="cap-play">Play steps</button><button type="button" class="cap-ax cap-fdb" data-drawer="{nodes and f"cap-fd-{fid}-1"}">AWS detail for this step</button>'
            f'<button type="button" class="cap-ax" data-ax-lane="{lane}">See this step in the architecture</button>{full}'
            f'</div>{"".join(drs)}<div class="cap-fprint"><p>Used by {esc(used or "items outside the category lists")}.</p><ol>{"".join(caps)}</ol></div></div>')


CSS = r"""
html[data-profile=production] .cap-od{display:none!important}
html:not([data-profile=production]) .cap-op{display:none!important}
.cap-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.cap-pp{--cap-ac:var(--ctl,#6741ae);--cap-soft:#f1ebfb}
.cap-pp.bld{--cap-ac:var(--bld,#006b70);--cap-soft:#e9f5f5}.cap-pp.exe{--cap-ac:var(--exe,#9f4c08);--cap-soft:#fff2e5}
.cap-pp.obs{--cap-ac:#0972d3;--cap-soft:#f0f7ff}.cap-pp.fnd,.cap-shared{--cap-ac:#414d5c;--cap-soft:#f2f3f3}
.cap-sum{margin:0 0 12px;font-size:13px;color:var(--mu,#414d5c);font-variant-numeric:tabular-nums}
.cap-rows{list-style:none;margin:0;padding:0;max-width:760px}
.cap-sj{font-size:12px;font-weight:700;color:var(--cap-ac);padding:10px 8px 2px}
.cap-sj:first-child{padding-top:0}
.cap-fold summary.cap-sj{cursor:pointer;list-style-position:inside}.cap-fold .cap-rows{max-width:none}
.cap-row{all:unset;box-sizing:border-box;display:grid;grid-template-columns:22px minmax(0,1fr) auto 64px;align-items:center;gap:12px;width:100%;padding:5px 8px;border-bottom:1px solid var(--bd,#d5dbdb);cursor:pointer;font-size:14.5px}
.cap-row:hover{background:var(--cap-soft)}.cap-row:hover .cap-gtl{text-decoration:underline;text-underline-offset:3px}
.cap-gn{display:inline-grid;place-items:center;width:22px;height:22px;border-radius:50%;border:2px solid var(--cap-ac);font-size:11px;color:var(--cap-ac);box-sizing:border-box;font-variant-numeric:tabular-nums}
.cap-gtl{font-weight:600;min-width:0}
.cap-gc{font-size:12px;color:var(--mu,#414d5c);font-variant-numeric:tabular-nums;text-align:right;white-space:nowrap}
.cap-lks{display:flex;flex-wrap:wrap;gap:6px 24px;margin:16px 0 0}
.cap-lk{all:unset;cursor:pointer;font-size:13.5px;color:var(--lk,#0972d3)}.cap-lk:hover{text-decoration:underline;text-underline-offset:3px}
.cap-row:focus-visible,.cap-lk:focus-visible,.cap-it:focus-visible,.cap-ib:focus-visible,.cap-nb:focus-visible,.capf-pick button:focus-visible{outline:2px solid #0972d3;outline-offset:2px}
.cap-s{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:var(--mu,#414d5c);white-space:nowrap}
.cap-s::before{content:"";width:8px;height:8px;border-radius:50%;background:#879596}
.cap-s.ok{color:#037f0c}.cap-s.ok::before{background:#037f0c}
.cap-s.part{color:#8d6605}.cap-s.part::before{background:#d8a200}
.cap-s.lack{color:#d91515}.cap-s.lack::before{background:#d91515}
.cap-s.tgt::before{display:none}.cap-s.gap::before{background:transparent;border:1px dashed #687078}
/* area and item drawers */
.cap-gd{margin:0 0 6px;font-size:14px}.cap-gs{margin:0 0 8px;font-size:13px;color:var(--mu,#414d5c)}.cap-gt{margin:0 0 6px;font-size:13px;color:var(--mu,#414d5c)}
.cap-sub{margin:12px 0 4px;font-size:12px;font-weight:700;color:var(--mu,#414d5c);display:flex;gap:10px;align-items:center}
.cap-list{list-style:none;margin:0;padding:0;border-top:1px solid var(--bd,#d5dbdb)}
.cap-list li{border-bottom:1px solid var(--bd,#d5dbdb)}
.cap-it{all:unset;box-sizing:border-box;display:grid;grid-template-columns:minmax(0,1fr) auto;column-gap:16px;width:100%;cursor:pointer;padding:8px 4px;font-size:14px;line-height:1.4}
.cap-it:hover{background:#f7f8f8}.cap-it:hover .cap-tt{text-decoration:underline}
.cap-val{grid-column:1;font-size:12px;color:var(--mu,#414d5c);overflow-wrap:anywhere}
.cap-tg{grid-row:1;grid-column:2;white-space:nowrap}
.cap-ib{all:unset;cursor:pointer;border-bottom:1px dashed #879596}.cap-ib:hover{color:var(--lk,#0972d3);border-bottom-color:var(--lk,#0972d3)}
.tag.cap-ib{font-size:12px;background:#e9f7ea;border:1px solid #9fd3a3;border-radius:4px;padding:1px 6px}.strip.ret .tag.cap-ib{background:#eaf2fc;border-color:#a6c3e5}
.cap-psum{font-size:13px;margin:0 0 4px}.cap-repo{font-size:12px;color:var(--mu,#414d5c);margin:0 0 16px}
.cap-ph{font-size:17px;margin:0 0 8px}.cap-ph .dot{display:inline-block;width:12px;height:12px;border-radius:50%;margin-right:10px}
.p-control .cap-ph .dot{background:var(--ctl)}.p-build .cap-ph .dot{background:var(--bld)}.p-exec .cap-ph .dot{background:var(--exe)}
.cap-back{display:inline-block;margin:0 0 8px}
.cap-drt{margin:0;font-size:18px;line-height:1.3}
.cap-drk{margin:4px 0 8px;font-size:12px;color:var(--mu,#414d5c)}
.cap-drc{margin:0 0 4px;font-size:13px}.cap-drc .cap-s{font-weight:700}
.cap-dro{display:grid;grid-template-columns:auto minmax(0,1fr);gap:2px 10px;margin:8px 0 0;font-size:13px}.cap-dro dt{font-weight:700;color:var(--mu,#414d5c)}.cap-dro dd{margin:0}
.cap-drb{font-size:14px;line-height:1.5}.cap-drb h4,#cap-dr-f h4{margin:16px 0 4px;font-size:13px;font-weight:700;color:var(--mu,#414d5c)}
.cap-drb p{margin:0}.cap-dv{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px}
.cap-dv div{overflow-wrap:anywhere;border:1px solid var(--bd,#d5dbdb);border-radius:6px;padding:6px 8px;font-size:13px}.cap-dv div b{display:block;font-size:12px;color:var(--mu,#414d5c)}
.cap-dv div.on{border-color:#232f3e;box-shadow:inset 0 0 0 1px #232f3e}
.cap-drb code{word-break:break-word;font-size:12px}
.cap-dg{border-top:1px solid var(--bd,#d5dbdb);padding:6px 0;font-size:13px}.cap-dg a{font-weight:700}
#cap-dr-f ol{margin:0;padding-left:20px;font-size:13px}#cap-dr-f li{margin:2px 0}
/* How › Flows */
.capf-pick{display:flex;flex-wrap:wrap;gap:6px;margin:0 0 20px}
.capf-pick button{font:inherit;font-size:13px;border:1px solid var(--bd,#d5dbdb);border-radius:16px;padding:4px 12px;background:#fff;color:#414d5c;cursor:pointer}
.capf-pick button:hover{border-color:#879596;color:#161d26}
.capf-pick button[aria-selected=true]{background:#232f3e;border-color:#232f3e;color:#fff}
.cap-fsub{margin:0 0 16px;font-size:14px;color:var(--mu,#414d5c)}.cap-fsub b{color:#161d26}
.cap-fn{list-style:none;margin:0;padding:0;display:flex;align-items:flex-start}
.cap-n{flex:1 1 0;min-width:0;position:relative}
.cap-n:not(:last-child)::after{content:"";position:absolute;top:13px;left:calc(50% + 16px);right:calc(-50% + 16px);height:2px;background:#d5dbdb}
.cap-nb{all:unset;box-sizing:border-box;cursor:pointer;display:flex;flex-direction:column;align-items:center;gap:6px;width:100%;padding:0 4px;text-align:center;font-size:13px}
.cap-nn{display:inline-grid;place-items:center;width:28px;height:28px;border-radius:50%;background:#fff;border:2px solid #879596;font-size:12px;font-weight:700;color:#161d26;box-sizing:border-box;font-variant-numeric:tabular-nums}
.cap-nb[data-lane=control] .cap-nn{border-color:var(--ctl)}.cap-nb[data-lane=build] .cap-nn{border-color:var(--bld)}.cap-nb[data-lane=exec] .cap-nn{border-color:var(--exe)}.cap-nb[data-lane=observe] .cap-nn{border-color:#0972d3}
.cap-n.tgt .cap-nn{border-style:dashed}
.cap-nl{font-weight:600;line-height:1.3}
.cap-nm{font-size:11.5px;color:#8d6605}.cap-nm.tg{color:var(--mu,#414d5c)}
.cap-nb:hover .cap-nl{text-decoration:underline;text-underline-offset:3px}
.cap-nb[aria-pressed=true] .cap-nn{background:#232f3e;border-color:#232f3e;color:#fff}
.cap-fsel{margin:20px 0 0;padding:14px 16px;border:1px solid var(--bd,#d5dbdb);border-radius:8px;max-width:760px}
.cap-fcap{margin:0;font-size:14px;line-height:1.55}.cap-fcap b{display:block}.cap-fsv{color:var(--mu,#414d5c)}
.cap-fbtns{display:flex;flex-wrap:wrap;gap:8px 20px;margin:14px 0 0;align-items:center}
.cap-play{font:inherit;font-size:13px;border-radius:6px;padding:4px 12px;cursor:pointer;border:1px solid var(--bd,#d5dbdb);background:#fff;color:#161d26}
.cap-play:hover{border-color:#232f3e}
.cap-ax{font:inherit;font-size:13px;border:0;padding:4px 0;color:var(--lk,#0972d3);background:none;cursor:pointer;text-decoration:none}.cap-ax:hover{text-decoration:underline}
.cap-ax::after{content:" \2192"}
.cap-fprint,.cap-print{display:none}.cap-fdh{margin:14px 0 4px;font-size:13px;font-weight:700;color:var(--mu,#414d5c)}
.cap-shared>summary{cursor:pointer;font-weight:600;font-size:14px}.cap-shared[open]>summary{margin-bottom:12px}
@media (max-width:640px){.cap-row{grid-template-columns:22px minmax(0,1fr) auto;font-size:14px;min-height:40px}.cap-nb{min-height:40px}.cap-lk{display:inline-block;padding:10px 0}.cap-gc{display:none}
 .cap-fn{flex-direction:column;gap:10px}.cap-n:not(:last-child)::after{display:none}.cap-nb{flex-direction:row;text-align:left;align-items:center;flex-wrap:wrap}.cap-nm{flex-basis:100%;padding-left:34px}
 .cap-it{grid-template-columns:minmax(0,1fr)}.cap-tg{grid-row:auto;grid-column:1}}
@media print{.cap-od,.cap-op{display:inline!important}.cap-val.cap-od,.cap-val.cap-op{display:block!important}
 .cap-fn,.cap-fsel,.cap-fbtns,.capf-pick,.cap-lks,.cap-back{display:none!important}.cap-flow[hidden]{display:block!important}
 .cap-fprint{display:block;font-size:11px}.cap-print{display:block;break-before:page}.cap-pi{break-inside:avoid;border-top:1px solid var(--bd);font-size:11px}.cap-pi h4{margin:6px 0 2px}.cap-pi p{margin:0 0 2px}}
"""

# Item drawer (document level: item buttons also live in the Reference group and in other drawers).
JS = r"""
(function(){
  var D=JSON.parse(document.getElementById('cap-data').textContent);
  function prof(){return (window.AIGP&&AIGP.profile&&AIGP.profile.get())||document.documentElement.dataset.profile||'demo';}
  function el(tag,cls,txt){var e=document.createElement(tag); if(cls) e.className=cls; if(txt!=null) e.textContent=txt; return e;}
  function $(id){return document.getElementById(id);}
  var cur=null;
  function fill(k){
    cur=k; var it=D.items[k], p=prof(), b=$('cap-dr-b');
    $('cap-dr-t').textContent=it.t; $('cap-dr-k').textContent=it.k; $('cap-dr-o').textContent=it.o; $('cap-dr-a').textContent=it.a;
    $('cap-dr-c').textContent='';
    b.textContent='';
    b.appendChild(el('h4',null,'What it is')); b.appendChild(el('p',null,it.w));
    if(it.y){b.appendChild(el('h4',null,'Why it matters')); b.appendChild(el('p',null,it.y));}
    b.appendChild(el('h4',null,'Demo and production'));
    var dv=el('div','cap-dv'); [['Demo',it.d,'demo'],['Production',it.p,'production']].forEach(function(r){
      var x=el('div',r[2]===p?'on':''); x.appendChild(el('b',null,r[0]+(r[2]===p?' (viewing)':''))); x.appendChild(document.createTextNode(r[1])); dv.appendChild(x);});
    b.appendChild(dv);
    b.appendChild(el('h4',null,'Where it lives')); var w=el('p'); w.appendChild(el('code',null,it.f)); b.appendChild(w);
    var f=$('cap-dr-f'); f.textContent=''; var fl=it.fl&&D.flows[it.fl];
    if(fl){f.appendChild(el('h4',null,'How it flows: '+fl.n)); var ol=el('ol');
      fl.st.forEach(function(n){var li=el('li'); li.appendChild(el('b',null,n.l+'. ')); li.appendChild(document.createTextNode(n.c)); ol.appendChild(li);}); f.appendChild(ol);
      var a=el('a','cap-ax','Open it in How it works › Flows'); a.href='#cap-f-'+it.fl; f.appendChild(a);}
  }
  document.addEventListener('click',function(e){var b=e.target.closest('button[data-cap]'); if(!b) return;
    var area=b.closest('.drawer-src'); $('cap-back').hidden=!(area&&area.id!=='cap-side'); if(area&&area.id!=='cap-side') $('cap-back').dataset.drawer=area.id;
    fill(b.dataset.cap);
    if(window.AIGP&&AIGP.drawer){AIGP.drawer.open('cap-side',b);} else {$('cap-side').hidden=false;}
    $('cap-dr-t').focus();});
  document.addEventListener('aigp:profile',function(){if(cur) fill(cur);});
  // Preview fallback before the shell drawer exists.
  document.addEventListener('click',function(e){var b=e.target.closest('.cap-row[data-drawer],.cap-lk[data-drawer]'); if(!b||(window.AIGP&&AIGP.drawer)) return; var n=$(b.dataset.drawer); if(n) n.hidden=!n.hidden;});
})();
"""

# How › Flows: tabs pick one flow; the selected step fills one panel; Play steps through.
FJS = r"""
(function(){
  var root=document.getElementById('capf-view'); if(!root) return;
  var tabs=[].slice.call(root.querySelectorAll('.capf-pick [role=tab]')), timer=null;
  function prof(){return (window.AIGP&&AIGP.profile&&AIGP.profile.get())||'demo';}
  function el(tag,cls,txt){var e=document.createElement(tag); if(cls) e.className=cls; if(txt!=null) e.textContent=txt; return e;}
  function step(f,i){var bs=f.querySelectorAll('.cap-nb'); bs.forEach(function(b,j){b.setAttribute('aria-pressed',j===i?'true':'false');});
    var b=bs[i], cap=f.querySelector('.cap-fcap'), p=prof(); cap.textContent='';
    cap.appendChild(el('b',null,(i+1)+' · '+b.querySelector('.cap-nl').textContent)); cap.appendChild(document.createTextNode(b.dataset.say));
    var fdb=f.querySelector('.cap-fdb'); if(fdb) fdb.dataset.drawer=b.dataset.dr;
    var v=p==='production'?b.dataset.pv:b.dataset.dv; if(v){cap.appendChild(document.createTextNode(' ')); cap.appendChild(el('strong',null,(p==='production'?'Production':'Demo')+': '+v+'.'));}
    f.querySelector('.cap-ax[data-ax-lane]').dataset.axLane=b.dataset.lane;}
  function cur(f){var b=f.querySelector('.cap-nb[aria-pressed=true]'); return b?+b.dataset.i:0;}
  function stop(){if(!timer) return; clearInterval(timer); timer=null; root.querySelectorAll('.cap-play').forEach(function(x){x.textContent='Play steps';});}
  function pick(fid,focus){stop(); tabs.forEach(function(t){var on=t.getAttribute('aria-controls')==='cap-f-'+fid; t.setAttribute('aria-selected',on?'true':'false'); t.tabIndex=on?0:-1;
    document.getElementById(t.getAttribute('aria-controls')).hidden=!on; if(on&&focus) t.focus();});}
  tabs.forEach(function(t,i){t.addEventListener('click',function(){pick(t.getAttribute('aria-controls').slice(6));});
    t.addEventListener('keydown',function(e){var j=i; if(e.key==='ArrowRight')j=(i+1)%tabs.length; else if(e.key==='ArrowLeft')j=(i-1+tabs.length)%tabs.length; else if(e.key==='Home')j=0; else if(e.key==='End')j=tabs.length-1; else return;
      e.preventDefault(); pick(tabs[j].getAttribute('aria-controls').slice(6),true);});});
  root.querySelectorAll('.cap-flow').forEach(function(f){var bs=f.querySelectorAll('.cap-nb'); step(f,0);
    bs.forEach(function(b,i){b.addEventListener('click',function(){stop(); step(f,i);});});
    f.querySelector('.cap-play').addEventListener('click',function(){var me=this; if(timer){stop(); return;}
      var i=0; step(f,0); me.textContent='Pause';
      timer=setInterval(function(){i++; if(i>=bs.length||f.hidden||f.closest('[hidden]')){stop(); return;} step(f,i);},matchMedia('(prefers-reduced-motion: reduce)').matches?3200:2200);});});
  document.addEventListener('aigp:profile',function(){root.querySelectorAll('.cap-flow').forEach(function(f){step(f,cur(f));});});
  // #cap-f-<id> (from an item drawer, or old links) selects that flow.
  function fromHash(){var h=location.hash.slice(1); if(h.indexOf('cap-f-')===0&&document.getElementById(h)) pick(h.slice(6));}
  window.addEventListener('hashchange',fromHash); document.addEventListener('click',function(e){var a=e.target.closest('a[href^="#cap-f-"]'); if(a) setTimeout(function(){pick(a.getAttribute('href').slice(7));},0);}); fromHash();
})();
"""


if __name__ == "__main__":
    import os
    here = os.path.dirname(os.path.abspath(__file__))
    orig = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[1] / "source" / "original.html")
    md_path = sys.argv[2] if len(sys.argv) > 2 else str(Path(__file__).resolve().parents[3] / "docs" / "platform-planes.md")
    outs = build(open(orig, encoding="utf-8").read(), open(md_path, encoding="utf-8").read())
    for name, out in zip(("capabilities", "capabilities-flows", "capabilities-shared"), outs):
        out = tbi(out).replace("</style>", TBI_CSS + "\n</style>", 1)  # the status token as a chip; no token sits in an attribute
        open(os.path.join(here, name + ".html"), "w", encoding="utf-8").write(out)
        print("wrote", name + ".html", len(out))
    print("items", len(CAPS))
