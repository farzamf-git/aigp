"""Generate tabs/onboard.html: the use-case onboarding journey map.

Facts from docs/platform-planes.md › Use-case onboarding and apps/console/web/src
(OnboardingWorkspace.tsx, ContractConfigurationWorkspace.tsx, PlatformRegistration.tsx).
Run: python3 onboard.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jmap import WINDOW_H, WINDOW_RULE, dump, merge, render  # noqa: E402

# v21 (JOURNEYS-MODEL.md): values these steps show for the selected profile.
IAM_PV = {"demo": "Validation errors, a missing permissions boundary and a hub-denied action (CheckAccessNotGranted) block. The advisory findings (unused, external and new access) are report-only, and the IAM Review agent explains them.",
          "production": "Blocking: validation, the custom checks and unused or external access findings fail the step until fixed."}
WIN_PV = {p: f"Stage window {h} h by default (1–8 h per hub)." for p, h in WINDOW_H.items()}

# Builder journey (JOURNEYS-MODEL.md), then Control approves and the Executor hooks up and deploys
LANES = {
    "bu": ("Builder", "#006b70"),
    "pc": ("Platform Controller", "#6741ae"),
    "ex": ("Executor", "#9f4c08"),
    "app": ("Use-case traffic", "#232f3e"),
}
PFX = "`/v1/onboarding/applications/{application_ref}/environments/{environment}`"
WITH_ADAPTERS = ("ok", "with host adapters")
S503 = lambda why: ("lack", "503")  # noqa: E731
GAP11 = "Demo stops here: compile returns 503 (gap 11)"

S = {}
S["register"] = dict(
    lane="bu", title="Onboard: register",
    screen="Console › Govern and build › today's onboarding screen (`/onboarding`) › Allocate application",
    action="Choose an **Allocation policy**, enter **Application name** and **Use case reference**, pick **Source repository** and **Data classification**, then click **Allocate application**.",
    behind="`POST /v1/onboarding/applications`. The server allocates the `application:<id>` / `environment:<id>` scope from an approved allocation policy; the server picks the refs.",
    evidence="Server-owned application and environment refs, and the onboarding record.",
    status={"demo": ("ok", ""), "production": ("ok", "")},
    diff={"demo": "Allocation policies must be configured.", "production": "The approved private platform configuration supplies the policies."},
    pains=["No standard role sees the onboarding screen (`/onboarding`): it needs `onboarding:read` or `onboarding:allocate` (gap 18)."],
    infra=[("permanent", "Onboarding records: `AIGP_CONSOLE_ONBOARDING_TABLE`, or `ConsoleStateTable` (hosted); in memory when neither is set", "`Delete`, PITR off", "`Retain`, PITR on")],
    ax=[("onboard", 5, "register, compile, plan, approve")],
    refs="`platform_onboarding.py:327-339`, `onboarding_repository.py:375-381`, `OnboardingWorkspace.tsx:43-61`")

S["manifest"] = dict(
    lane="bu", title="Onboard: connect source",
    screen="Team CI (exporter), then Console › Onboarding screen (`/onboarding`) › Contracts and configuration: \"Approved application source inventory\"",
    action="The team's CI signs and submits the `ApplicationSchemaManifest` with its attestation. In the Console, **1 · Compose** saves the draft: source revision, SDK release, system manifest reference, AIGP capabilities, partner mode.",
    behind="`POST " + PFX[1:-1] + "/source-model-inventories`. Verifies DSSE pre-authentication bytes before parsing; the signer comes from a verifier port, not the payload. All other manifest checks run.",
    evidence="Source inventory accepted (201). Only verified inventories appear in the Console list.",
    status={"demo": ("ok", ""), "production": ("ok", "")},
    diff={"demo": "KMS/DSSE signature, verified by the gate; no SLSA provenance in demo (v24). Today item 4 uses HMAC-SHA256 over DSSE PAE with `AIGP_CONSOLE_DEMO_SIGNING_KEY`: a defect, to fix to the production behaviour (v23).",
          "production": "KMS/DSSE/SLSA trust chain; signer/builder pair, repository, revision and build inputs pinned by platform policy. Needs a real KMS/SLSA verifier adapter."},
    pains=["AIGP ships no template for the CI exporter or the signing adapter; Build gaps 9 and 10 block them.",
           "The onboarding SDK client (`client.py`) is built and unit-tested, but no known consumer uses it."],
    hook=dict(tag="capabilities", title="Optional capabilities hook",
              text="The **AIGP capabilities** field in Compose selects SDK capabilities. `build_profile(...)` always adds six required ones (`contracts`, `config`, `identity`, `observability`, `context`, `prompts`); with no selection it uses the `shared` group, which also adds `aws`; then it adds every `package_requires` and `profile_requires` dependency. Console integrations start only when their factory parameter is set.",
              tab="optional", btn="Open Optional capabilities"),
    infra=[("use-case", "Source admission signing key (`SourceSigningKey`, one per binding)", "`Retain`; KMS key (v23)", "`Retain`; KMS key")],
    ax=[("onboard", 5, "register, compile, plan, approve")],
    refs="`demo.py:1-13,54-82`, `attestations.py:1-5,20,57,73`, `adopter_manifest.py:1,31`, `OnboardingWorkspace.tsx:193-211`")

S["validate"] = dict(
    lane="bu", title="Spoke: validate contracts",
    screen="Contracts and configuration › Contract studio: **Validate saved contract**",
    action="Validate the saved, exact draft revision.",
    behind="`.../contract-drafts/{ref}/validate` runs on the installed SDK definitions.",
    evidence="Validation result; `publication_ready` stays false.",
    status={"demo": ("ok", ""), "production": ("ok", "")},
    diff={"same": "Same in both profiles. Unverified whether a schema resolver is also needed."},
    pains=["Onboarding screen (`/onboarding`) › 2 · Validate (**Compile and validate**, `.../drafts/{ref}/validate`) needs a trusted compiler: `503 compiler_unavailable` in the demo."],
    ax=[("onboard", 5, "register, compile, plan, approve")],
    refs="`APPLICATION_ONBOARDING.md` step 5, `ContractConfigurationWorkspace.tsx:416`, `service.py:413-414`, `OnboardingWorkspace.tsx:222`")

S["compile"] = dict(
    lane="bu", title="Spoke: compile configuration",
    screen="Contracts and configuration › Configuration studio: **Compile saved configuration** (needs `configuration:compile`)",
    action="Compile the saved configuration draft: locked parent values and bounded fields.",
    behind="`.../configuration-drafts/{ref}/compile` needs an approved application compilation resolver.",
    evidence="Compiled, owner-governed configuration.",
    status={"demo": S503("resolver"), "production": WITH_ADAPTERS},
    stop={"demo": GAP11},
    diff={"demo": "❌ `503`: the demo plug-in installs no compilation resolver. The demo profile proves steps 1–3 only.",
          "production": "✅ With an approved application compilation resolver. ❌ `503` without host adapters, in both profiles."},
    pains=["Demo onboarding stops at compile (gap 11); no work package yet (4–6 h est.).",
           "A missing verifier, compiler resolver, planner or execution authority returns `503`, never a fake success."],
    target="A demo factory that also installs a resolver, planner and authority, or composes with `platform_onboarding:configure` (gap 11).",
    infra=[("permanent", "Approved platform configuration (`ConsoleManifestBucket` `approved-platform/onboarding/<sha256>.json`, exact S3 version)", "Not used by the demo plug-in; bucket `Delete`", "Read before every deploy; bucket `Retain`")],
    ax=[("onboard", 5, "register, compile, plan, approve")],
    refs="`contract_config_routes.py:137,303`, `demo.py:84-91`, `ContractConfigurationWorkspace.tsx:330`")

S["plan"] = dict(
    lane="bu", title="Submit: prepare the plan",
    screen="Onboarding screen (`/onboarding`) › **3 · Review and apply**: plan purpose (registration, activation, bootstrap, contract publication, retirement, compensation) → **Prepare read-only plan**. \"Prepare registration bundle\" fills a bootstrap plan.",
    action="Prepare the plan for review.",
    behind="`POST .../plans`. `platform_onboarding:configure` adds the `bootstrap` planner. No resource deletion or replacement is approved by default.",
    evidence="A plan with its exact digest.",
    status={"demo": S503("planner"), "production": WITH_ADAPTERS},
    diff={"demo": "❌ `503 planner_unavailable`.", "production": "✅ The `bootstrap` planner from `platform_onboarding:configure`."},
    ax=[("onboard", 5, "register, compile, plan, approve")],
    refs="`service.py:479-482`, `platform.py:605-606`, `OnboardingWorkspace.tsx:225-236`, `PlatformRegistration.tsx:68`")

S["approve"] = dict(
    lane="pc", title="Control approves",
    screen="Onboarding screen (`/onboarding`) › 3 · Review and apply: **Approval reason code** → **Approve exact digest** (needs `onboarding:approve`)",
    action="Approve the exact plan digest.",
    behind="`.../plans/{ref}/approval`. The execution authority approves the exact plan digest.",
    evidence="Approval bound to the plan digest.",
    status={"demo": S503("authority"), "production": WITH_ADAPTERS},
    diff={"demo": "❌ `503 execution_authority_unavailable`.", "production": "✅ Execution authority approves the exact plan digest."},
    ax=[("onboard", 5, "register, compile, plan, approve")],
    refs="`service.py:659-662`, `OnboardingWorkspace.tsx:249-250`")

S["apply"] = dict(
    lane="ex", title="Hook up: apply",
    screen="Onboarding screen (`/onboarding`) › 3 · Review and apply: **Apply approved plan** (needs `onboarding:apply`)",
    action="Apply the approved plan.",
    behind="`.../plans/{ref}/apply` (202). One execution grant covers the plan's exact effects; the operation is queued through an outbox to the shared worker (EventBridge → SQS).",
    evidence="Operation reference and its execution lineage.",
    status={"demo": ("na", "not reached"), "production": WITH_ADAPTERS},
    diff={"demo": "n/a: not reached.", "production": "✅ Execution grant for the exact effects; queued operation."},
    ax=[("onboard", 6, "apply and bind")],
    refs="`service.py:688-738`, `integrations/dispatch.py:16-27`, `OnboardingWorkspace.tsx:251`")

S["bind"] = dict(
    lane="ex", title="Hook up: bind and accept",
    screen="Onboarding screen (`/onboarding`) › **4 · Operations**: **Reconcile through read-back**; the binding view shows \"Admission and inherited controls\", shared allocations and \"Verified provider binding\"",
    action="Reconcile and confirm the live result matches what was approved.",
    behind="Owner read-back and native acceptance through an independent owner. Coordination and maintenance owners use 20-minute freshness windows; they are built only when `application_adapters` are declared, all-or-nothing after that.",
    evidence="Native acceptance (or non-acceptance) record and the verified service binding.",
    status={"demo": ("na", "not reached"), "production": WITH_ADAPTERS},
    diff={"demo": "n/a: not reached.", "production": "✅ Owner read-back and native acceptance; `Retain`."},
    infra=[("use-case", "Service binding per onboarded use case (`application-service-binding.yaml`)", "Tables `Delete`, PITR off, protection off (with the generated override file); client, KMS key and secrets `Retain`", "`Retain`, PITR on, protected"),
           ("temporary", "Native acceptance identities and stack", "Deleted by the cleanup commands", "Deleted by the cleanup commands")],
    ax=[("onboard", 6, "apply and bind")],
    refs="`native-acceptance.md`, `console.yaml:85-88,345`, `platform_onboarding.py:341`, `workflow_windows.py:7`, `OnboardingWorkspace.tsx:183-190,263`")

S["first-call"] = dict(
    lane="app", title="Deployed: first governed call",
    screen="No screen: the use case calls through the shared Gateway with its binding's machine client",
    action="Send the first real request.",
    behind="Machine token → Gateway checks the JWT → request interceptor (budget reservation, or a 403/409 denial the Gateway returns) → Cedar policy (`ENFORCE`) → target → response interceptor settles the ledger and writes observations.",
    evidence="Observations rows and interceptor logs; the binding view shows whether ordinary traffic was independently verified.",
    status={"demo": ("na", "not reached"), "production": ("tgt", "unconfirmed")},
    diff={"demo": "n/a: onboarding does not get here. The shared Gateway itself works on the reference path.",
          "production": "🎯 Unconfirmed end to end for a newly onboarded use case."},
    pains=["Controls on this call are the deployed stack's, not the active profile's (gap 2).",
           "Operator overrides are not enforced (gap 1)."],
    ax=[("governed", 1, "governed request")],
    refs="`OnboardingWorkspace.tsx:184`")

S["catalog"] = dict(
    lane="bu", title="See only the approved catalog",
    screen="Onboarding screen (`/onboarding`) › Allocate application: the approved allocation policies; Build (`/build`) shows the locked \"Universal controls (locked)\" panel",
    action="Pick models, tools (shared MCP, spoke MCP and retrieval tools) and the agents it may call (A2A) only from what Control approved.",
    behind="Today the Builder sees only the approved allocation policies and the inherited controls. There is no catalog of approved models, tools or agents to pick from.",
    evidence="None today.",
    status={"demo": ("part", "policies and locked controls only"), "production": ("part", "policies and locked controls only")},
    diff={"same": "Same in both profiles."},
    target="Build sees only the approved catalog, and the build fails on anything else (rule 2).")

S["bind-controls"] = dict(
    lane="bu", title="Bind controls",
    screen="Build (`/build`) › Compose: **Bind active controls** → CI and evaluations: **Validate system**",
    action="Bind coverage, logging, tracing, evals and budget to the active profile ref and digest.",
    behind="Console Build stores the manifest with the profile ref and digest; validation returns `CONTROL_BINDING_STALE` when the profile changed.",
    evidence="Saved manifest bound to profile ref + digest.",
    status={"demo": ("ok", "in Build"), "production": ("ok", "in Build")},
    diff={"same": "Works in Build in both profiles; the demo onboarding path does not get here (gap 11)."},
    refs="`services.py:356,365-395`, `ControlBuild.tsx:347,527,578`")

S["build"] = dict(
    lane="bu", title="Build and test, gated",
    screen="Build › CI and evaluations: **Submit to CI**, then the team's CI",
    action="CI runs in Build: the gates, evals (prod; off by default in demo), security checks and IAM analysis, then package and sign. Control defines which gates are required. The build fails outside the catalog or with a missing binding.",
    behind="CI dispatch: EventBridge → SQS → worker Lambda. The SDK release gate (`produce_release_candidate`) checks evaluations and checks before it makes a candidate.",
    evidence="A release candidate with its evaluation results.",
    status={"demo": ("part", "reference only"), "production": ("lack", "hand-written CI")},
    diff={"demo": "Reference worker only; a local candidate claims a synthetic pass (gap 4).", "production": "❌ Hand-written by the team (gap 9)."},
    pains=["No generic CI worker (gap 9).", "No runnable pattern templates (gap 10)."],
    refs="`services.py:505-521`, `reference.py:225-251`")

S["package"] = dict(
    lane="bu", title="Package and sign",
    screen="Automatic at certify (worker)",
    action="Package the candidate and sign it.",
    behind="The worker signs it with the KMS candidate key and writes `candidates/*` to `ConsoleManifestBucket` (shared Console storage).",
    evidence="A KMS-signed candidate in the versioned store.",
    status={"demo": ("ok", ""), "production": ("ok", "")},
    diff={"same": "Same in both profiles; demo `Delete`, production `Retain`."},
    refs="`console.yaml:373-376,390-391,949-980`")

# ---- v2 order (JOURNEYS-MODEL.md): the Builder flow, then Control's C3, then the Executor's E2. Today's facts above are merged in.
O, S = S, {}  # noqa: E741
REVIEW = ("review", "reviews the code against hub and spoke controls, suggests fixes and lists the bindings the Builder must supply (logging, tracing, evals, budget).")


def m(sid, lane, plane, title, base, aws, agent, **kw):
    S[sid] = merge([O[b] for b in base], lane=lane, plane=plane, title=title, aws=aws, agent=agent, bound=lane == "ex",
                   status=kw.pop("status", O[base[0]]["status"] if base else None), action=kw.pop("action", O[base[0]]["action"] if base else ""), **kw)


m("register", "bu", "build", "Create the use case", ["register"], "AWS Agent Registry", None,
  action="The Builder creates the use case in its spoke (Console › Onboard a build), so it gets its own scope and inherits the hub and spoke rules.")
m("manifest", "bu", "build", "Point the repository", ["manifest"], "AWS CodeConnections, AWS KMS", None,
  action="The Builder points the use case at its repository, and the team's CI signs the source inventory, so AIGP knows exactly which code it checks. AIGP writes no use-case code: the Builder brings it, plus the onboarding code (the hook-up kit, IaC, bindings, tests).")
m("catalog", "bu", "build", "See hub-and-spoke rules", ["catalog"], "AWS AppConfig, AWS Agent Registry", None, vo="view only",
  action="The Builder sees every rule that applies and where it comes from, so the build stays inside them. Example: hub \"no IAM `*`\" (inherited, locked) + spoke Retail \"daily budget 50 USD\" (added) = the use case's rule set.",
  target=O["catalog"]["target"])
m("bind-controls", "bu", "build", "Agent review", ["bind-controls"], "AWS Security Agent (preview, us-east-1), CloudWatch, AgentCore Observability, AgentCore Evaluations, AWS Budgets",
  REVIEW, status={"demo": ("part", "binding only"), "production": ("part", "binding only")},
  action="The Build Review agent and AWS Security Agent review the code against the hub and spoke controls, and the Builder applies their fixes in the repository. The review covers contracts, config and the AIGP best practices Control enforces; AWS Security Agent checks the security standards (no secrets in code, least privilege, encryption, no PII in logs or prompts, no critical CVEs, OWASP Top 10 for LLM applications). The agent also lists the bindings the Builder must supply (logging, tracing, evals, budget).",
  pre="Today the Builder binds controls by hand in Build; there is no agent review and no AWS Security Agent hook.", target="Build Review agent with an AWS Security Agent hook (P12, to be built: BLD-4).")
m("compile", "bu", "build", "Provide requested proofs", ["validate", "compile", "build"], "CodeBuild, CodePipeline, AgentCore Evaluations, AWS Security Agent",
  ("review", "explains why a gate failed and which binding or catalog entry is missing."), status=O["compile"]["status"],
  action="The Builder provides the proofs the review asks for (contract checks, compiled config, tests, evals, security findings), because the gate fails the build without them.")
m("iam", "bu", "build", "IAM analysis", [], "IAM Access Analyzer",
  ("iam", "explains the Access Analyzer findings and drafts least-privilege fixes for the Builder; it never approves, and the deterministic checks are the gate."),
  status={"demo": ("lack", "not built"), "production": ("lack", "not built")},
  action="The Builder runs the IAM analysis on the candidate's policies with IAM Access Analyzer (policy validation, `CheckNoNewAccess`, `CheckAccessNotGranted` against the hub's denied actions, external and unused access), so the conformance evidence shows least privilege. In production a failed check fails the build; in demo the checks report only.",
  today="No IAM Access Analyzer step exists in Build.", target="IAM analysis as a Build gate, with the IAM Review agent (v13).", pv=IAM_PV)
m("package", "bu", "build", "Package and keys", ["package"], "Amazon ECR, CodeArtifact, S3, AWS KMS", None,
  action="Build packages the candidate as immutable, KMS-signed versions, so Control reviews exactly what Execution will later deploy. The gate verifies the KMS signature in demo and prod and refuses an unsigned package. Prod adds the full release chain: ECR tag immutability, S3 Object Lock, an SBOM, SLSA provenance and a release attestation; demo has KMS signing only (v24). Build also creates the use-case keys under Control's KMS setup and key-policy baseline: one customer-managed key per use case, with rotation on in prod and off in demo (v24, v32), and generates and signs the **hook-up kit**: the change-set template, a resolved parameter file per stage, the IAM and KMS policies, and the lint and guard results, with one kit digest.")
m("plan", "bu", "build", "Submit to Control", ["plan"], "CodePipeline, S3", None,
  action="The Builder submits the signed candidate, the hook-up kit digest and the conformance report to Control, so the Platform Controller can review the evidence.")
m("review", "pc", "control", "Review and approve evidence", [], "AgentCore Evaluations results, AWS Security Agent findings",
  ("evidence", "drafts the conformance review, per hub and spoke rule: met / how / missing."), status={"demo": ("lack", "not built"), "production": ("lack", "not built")},
  action="The Platform Controller reviews the conformance report rule by rule (Console › Candidate reviews) and approves each evidence item; candidate approval opens only after that.",
  today="No review step exists: any holder of `onboarding:approve` approves the digest.", target="C3: the Platform Controller reviews the evidence (P1).")
m("approve", "pc", "control", "Approve and register", ["approve"], "CodePipeline manual approval, AWS Agent Registry",
  ("evidence", "puts its drafted review in front of you when you decide."),
  action="With the evidence approved, the Platform Controller approves the candidate and registers the release, so Execution may deploy it. Each stage's deploy approval then holds for one window (8 h by default in demo, 4 h in production; 1–8 h per hub, spokes may only shorten) bound to the same digest.",
  target="Today any holder of `onboarding:approve` approves; in the target the Platform Controller approves after reviewing the evidence and registers the release (P1, P4).")
m("ex-approve", "ex", "exec", "Prepare and approve plan", [], "CloudFormation change sets, IAM Access Analyzer, AWS KMS",
  ("deploy", "explains a refused plan and drafts the fix; it never approves."), status={"demo": ("part", "no separation of duties"), "production": ("part", "no separation of duties")},
  action="An Executor prepares the exact plan for the stage from the signed kit, with a read-only preflight against the bundles and the IAM analysis. A second Executor approves that exact digest; the approver is never the preparer. " + WINDOW_RULE,
  today="Today the preparer can approve their own plan (gap 8), and the onboarding window is 20 minutes.", target="Separation of duties and one stage window per approval: 8 h in demo, 4 h in production (v10, v16, v21).", pv=WIN_PV)
m("apply", "ex", "exec", "Run the hook-up flow", ["apply"], "AWS Step Functions, CloudFormation change sets, IAM Access Analyzer, AgentCore Gateway targets, AgentCore Identity, IAM",
  ("deploy", "explains a failed preflight or read-back and drafts the fix for the Builder or the Controller; it is never the gate, and never changes the kit, approves or retries."),
  action="Execution runs one Step Functions flow per stage (dev, test, prod: environments in one account, from the hub's stage list plus any the spoke adds): a read-only preflight on live facts (real ARNs, grants, keys), apply, read back, then a test call. Every stage uses the same signed kit digest from Build, so no one writes the hook-up by hand. Each stage starts only after its signed approval; **test → prod needs a human** Executor who is not the preparer. The flow runs inside the approval window on machine credentials, so human tokens stay short.")
m("bind", "ex", "exec", "Bind dedicated services", ["bind"], "Secrets Manager, DynamoDB, AWS KMS, AgentCore Runtime and Memory",
  ("deploy", "checks the read-back against the bundles and explains any mismatch."),
  action="The use case's own services (runtime, memory, secrets, state) deploy inside each stage's flow, in the apply state, before its Gateway targets point at them; the read back then confirms both match what was approved.")
m("first-call", "app", "exec", "First governed call", ["first-call"], "AgentCore Gateway, AgentCore Policy, Bedrock Guardrails", None,
  action="The use case sends its first real request through the shared Gateway, and every hub and spoke control applies to it.",
  pv={"demo": "Policy engine LOG_ONLY (decisions logged, not refused); guardrails off unless Control turned them on; evaluations off; budgets at the same five levels. The agent uses real data (S3, retrieval tools); the minimal onboarding agent is separate.",
      "production": "Policy engine ENFORCE; guardrails on; budgets at the same five levels."})
# What AIGP does at each step in the target design; today's facts go to Gaps (v4 rule).
AIGP = {
    "register": "Allocates the use case's server-owned refs and scope in its spoke from an approved allocation policy.",
    "catalog": "Shows the hub and spoke rules, each marked inherited (hub) or added (spoke); the build fails on anything outside them. The Builder may add memory strategies within the hub rules.",
    "manifest": "Verifies the signed source inventory before parsing it; the signer comes from a trusted verifier, not the payload.",
    "bind-controls": "Runs the Build Review agent and AWS Security Agent on the code, and binds logging, tracing, evals and budget to the bundle version and digest.",
    "compile": "Validates the contracts, compiles the configuration against the locked hub and spoke values, and runs the gates; a missing check fails closed.",
    "iam": "Runs the Access Analyzer validation, custom policy checks and findings on the candidate's policies, and adds the results to the conformance evidence; a failed check fails the build in production; the demo reports only.",
    "package": "Signs the candidate and the hook-up kit with the Build package key (the bundle signing key stays with Control) and stores them immutably (ECR tag immutability, S3 Object Lock); the kit's checks (cfn-lint, cfn-guard, IAM Access Analyzer ValidatePolicy, KMS condition tests, size) run here and fail closed.",
    "plan": "Sends the candidate digest and the conformance report (where and how it meets each rule) to Candidate reviews.",
    "review": "Lists every hub and spoke rule with the evidence that meets it, or marks it missing, and records each evidence approval.",
    "approve": "Binds the approval to the exact candidate and kit digests, registers the release in the hub or spoke Registry, and pushes it to Execution; a rejection goes back to the Builder with reasons.",
    "ex-approve": "Builds the exact plan and digest from the kit, runs the read-only preflight and IAM analysis, refuses an approval by the preparer, and signs the approval with KMS; the signed approval opens the stage window.",
    "apply": "Per stage, after its signed approval: preflight (account and Region match, every kit ARN exists, the key policy allows the generated roles, CheckNoNewAccess against the kit, a change set whose resources equal the kit's), apply with one execution grant (client token = kit digest + stage), read back, test call. Prod starts only after the Executor approves the test → prod promotion, with the earlier stages' evidence.",
    "bind": "In each stage's apply state, deploys the dedicated services with the use-case keys Build created (the deployment gate refuses any resource without an approved key), then reads the live result back through an independent owner and accepts it only if it matches what was approved.",
    "first-call": "Checks the machine token at the Gateway; AIGP's request interceptor reserves budget and runs the hub, then spoke, custom interceptors (fail closed); the policy engine (Cedar, Dogwood) and Guardrails decide; the response interceptor settles the ledger and writes observations.",
}
assert set(AIGP) == set(S), set(AIGP) ^ set(S)
for k, v in AIGP.items():
    S[k]["aigp"] = v
assert all(len(x["title"].split()) <= 4 for x in S.values())
assert set(O) <= {b for b in ("register", "catalog", "manifest", "bind-controls", "validate", "compile", "build", "package", "plan", "approve", "apply", "bind", "first-call")}

JOURNEY = dict(
    id="onb", label="Use-case onboarding", lanes=["bu", "pc", "ex", "app"],
    phases=[("Builder: onboard a build", ["register", "manifest", "catalog", "bind-controls", "compile", "iam", "package", "plan"]),
            ("Controller: review (C3)", ["review", "approve"]), ("Executor: hook up and deploy (E2)", ["ex-approve", "apply", "bind", "first-call"])],
    handoffs={("plan", "review"): "Signed candidate and conformance report → Platform Controller reviews the evidence first",
              ("approve", "ex-approve"): "Approved release and kit digest → the Executor prepares the stage plan; a second Executor approves it",
              ("bind", "first-call"): "Prod read back and test call passed → the use case sends traffic"},
    entry=(None, "", "Admin: Console hosted, onboarding factory set (`AIGP_CONSOLE_ONBOARDING_FACTORY`). Executor: the shared platform deployed (E1). Platform Controller: the hub and spoke bundles."),
    exit=(None, "", "Execute: the use case is live behind the governed Gateway, and its evidence lands in the approved sinks (E4)."),
    start="Builder › Onboard a build, then Controller › Candidate reviews, then Executor › Deploy lifecycle",
    persona=dict(initials="B", role="Builder, Platform Controller, Executor", sub="one use case across three personas: the Builder onboards a build, the Platform Controller reviews, the Executor hooks up and deploys",
                 goal="Onboard one use case through one governed path, across the three personas that own it.",
                 start="Builder › Onboard a build.",
                 outcome={"same": "A use case onboarded through one governed path: built from the approved catalog, approved by Control, hooked up and live behind the shared Gateway."},
                 notes=["Console path: Builder › Onboard a build → Controller › Candidate reviews → Executor › Deploy lifecycle. Each persona can ask its own Assistant along the way.",
                        "Every mutation uses the `aigp.onboarding.v1` envelope and an `Idempotency-Key`. Scoped paths start with " + PFX + "."]),
    source='Source: <a href="platform-planes.md#use-case-onboarding">platform-planes.md › Use-case onboarding</a> and <code>blueprints/docs/APPLICATION_ONBOARDING.md</code>.')

LEDE = "One use case across three personas: the Builder onboards a build, the Platform Controller reviews it (C3), the Executor hooks it up and deploys it (E2)."

if __name__ == "__main__":
    dump(os.path.join(os.path.dirname(os.path.abspath(__file__)), "onboard.html"),
         render("onb", "onboarding", [(None, None, [JOURNEY])], S, LANES, "Use-case onboarding", LEDE)
         # phones: "Starts at ..." fills its own line, so the separator would orphan before "14 steps"
         + "<style>@media (max-width:760px){.onb-meta .sep{display:none}}</style>")
