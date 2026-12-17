#!/usr/bin/env python3
"""Generate tools/platform_planes/tabs/console.html: the Console tab (interactive prototype).

Facts come from docs/platform-planes.md ("Console UI journeys"), the hosted role
table (console.yaml:753), docs/ROADMAP.md (CON-4, CON-5,
CON-2, CON-1; old WP-07a, WP-07b, WP-08, WP-14) and apps/console/web/src labels. Sample data (names, digests,
versions) is illustrative and labelled as such on screen.
"""
import html
import json
import pathlib
import re

from console_overview import OV_CSS, OV_JS
from jmap import IAM_MODE, WINDOW_H, WINDOW_RULE

OUT = pathlib.Path(__file__).with_name("console.html")
E = html.escape

# ---------------------------------------------------------------- personas
# The five personas from source/JOURNEYS-MODEL.md (owner-approved, 3 Nov 2026).
# Today's grants: hosted role table, apps/console/infra/templates/console.yaml:753.
# "today": today's role group the persona replaces. "label": the workspace-role label today's Console shows.
# "add": grants CON-1 proposes (owner Q5), shown only in the target view.
# v5 (JOURNEYS-MODEL.md, "v5 confirmed design"): each persona's left menu shows only its own sections.
MENUS = {
    "admin": [["Admin", "", ["users", "personas", "idp", "settings"]]],
    "controller": [["Control", "ctl", ["cov", "catalog", "spokes", "registry", "qualify"]]],
    "builder": [["Build", "bld", ["usecases", "build", "releases"]]],
    "executor": [["Execution", "exe", ["xov", "xuni", "xspoke", "lifecycle", "temporal"]],
                 ["Observability", "obs", ["platform", "logs", "cost", "quality", "hitl", "findings"]]],  # #822: Execute absorbed the Observer's views
}
ROLES = {
    "admin": dict(name="Owner (platform)", user="ada", group="aigp-admin", label="Owner (platform)", grants=[], add=[], menu=MENUS["admin"], ro=[]),
    "controller": dict(name="Control", user="ana", group="aigp-platform-controller", label="Control",
        grants=["governance:read", "governance:manage", "control:read", "control:draft", "control:simulate", "control:activate",
                "marketplace:review", "releases:read", "evidence:query"], add=[], menu=MENUS["controller"], ro=[]),
    "builder": dict(name="Build", user="ben", group="aigp-builder", label="Build",
        grants=["governance:read", "build:read", "build:edit", "build:test", "build:submit-ci", "build:nominate",
                "releases:read", "evidence:query"], add=[], menu=MENUS["builder"], ro=["releases"]),
    "executor": dict(name="Execute", user="lee", group="aigp-executor", label="Execute",
        grants=["execute:read", "execute:prepare", "execute:approve", "execute:promote", "execute:retire",
                "execute:resilience", "execute:durable", "temporal:read", "fleet:read", "hitl:decide", "releases:read", "evidence:query"], add=[], menu=MENUS["executor"],
        ro=["platform", "logs", "cost", "quality"]),
    "superuser": dict(name="Super user", user="sam", group="console-superuser", label="Super user", grants=["*"], add=[],
        menu=[g for k in ("admin", "controller", "builder", "executor") for g in MENUS[k]], ro=[]),
}
PERSONAS = ("admin", "controller", "builder", "executor", "superuser")

# AIGP assistive agents (JOURNEYS-MODEL.md, "AIGP agents"). They propose; the persona applies.
AGENTS = {
    "evidence": dict(name="Evidence Review agent", never="approves or rejects", via="AgentCore Evaluations, AWS Security Agent findings"),
    "policy": dict(name="Policy Drafting agent", never="publishes", via="AgentCore Policy policy generation (plain English to Cedar, with automated-reasoning findings)"),
    "contra": dict(name="Contradiction Check agent", never="confirms a spoke or overrides the deterministic check", via="hub and spoke bundles (AppConfig), AgentCore Policy automated-reasoning findings"),
    "review": dict(name="Build Review agent", never="writes code into your repository or uses anything outside the catalog", via="AWS Security Agent (design and code review against the security standards)"),
    "plan": dict(name="Deployment Planning agent", never="deviates from the bundles or approves", via="CloudFormation change sets"),
    "iam": dict(name="IAM Review agent", never="approves; the deterministic Access Analyzer checks are the gate", via="IAM Access Analyzer (policy validation, custom policy checks, external and unused access findings)"),
    "triage": dict(name="Observability Triage agent", never="changes anything", via="AWS DevOps Agent investigations over CloudWatch, X-Ray and AgentCore Observability"),
}
AG_NOTE = (" The agent reviews, suggests and drafts; it never applies anything. It runs read only, scoped to your persona and spoke, under the same control bundle. "
           "Its output is a reviewable proposal that you must Apply. Demo: the Strands Agents SDK in the Console API (Lambda), with your persona and scope in the prompt and a read-only IAM role. "
           "Production: AgentCore Runtime, with every model and tool call through the Gateway. Models come from the Control catalog: Haiku 5.5, Opus 5.5 fallback.")

# ---------------------------------------------------------------- actions
# r: personas that may run it; g: grant the API route checks (main.py), "" when unconfirmed or not defined yet.
# t: True = target design (not in the Console today). tl / tn: label / note in the target view.
ACT = {
 # Admin (v6): users, personas and scopes, identity providers, settings, all in the Console UI
 "adm-add": dict(l="Add user", r=["admin", "superuser"], g="", n="User added: ben@example.com. Cognito sends the invitation.",
   b="Creates the user in the AIGP Cognito user pool (existing; no new pool) from this screen. No terminal step."),
 "adm-persona": dict(l="Assign persona", r=["admin", "superuser"], g="", n="ben@example.com is now a Builder in scope Retail Banking.",
   b="Adds the user to the persona's Cognito group (aigp-builder). The Console maps persona to actions and scope to what the user sees."),
 "adm-disable": dict(l="Disable", r=["admin", "superuser"], g="", n="raj-old@example.com disabled. Their sessions end at the next token refresh.",
   b="Disables the Cognito user. The user keeps their audit history; they can no longer sign in."),
 "adm-scope": dict(l="Save assignments", r=["admin", "superuser"], g="", n="Assignments saved. Each group sees only the spokes it is assigned to.",
   b="The Admin assigns users and groups to personas and to spokes. The Admin does not create spokes: the Platform Controller creates each spoke end to end (Cognito group, Console scope, owner and controls) in Spoke controls (v10). Verified Permissions is optional."),
 "adm-set": dict(l="Save settings", r=["admin", "superuser"], g="", n="Console settings saved: retention default and branding written to Parameter Store.",
   b="The profile is read only here: it comes from the one profile file (hardening.toml) at deploy. Save writes the retention default (within the profile's range) and the branding to Systems Manager Parameter Store; the Console reads them at start. Demo: 7-day logs, data deleted with the stack. Production: 30-day logs, data retained."),
 # Platform Controller
 "cat-publish": dict(l="Publish signed bundle", r=["controller", "superuser"], g="", t=True,
   n="Control bundle v6 published and signed. Build sees only these entries; the Executor deploys only against them.",
   b="Target. The bundle is signed with KMS, kept in a versioned S3 bucket and served through AppConfig. Today nothing publishes the Control profile to the runtime (gap 2)."),
 "ctl-edit": dict(l="Edit", r=["controller", "superuser"], g="control:draft", n="Draft change saved for this control. Enforce it to publish.",
   b="Edit changes the underlying control as a draft. Nothing reaches Build or Execution until you Enforce it."),
 "ctl-enforce": dict(l="Enforce", r=["controller", "superuser"], g="control:activate", n="Enforced: hub bundle v7 signed with KMS and published, with an event to Build and Execution.",
   b="Enforce publishes a new signed bundle version (KMS, versioned S3, AppConfig) plus an EventBridge event. Build: the Build Review agent re-checks open use cases, and a rejection goes back to the Builder with reasons. Execution: the deployment gate pins the new version, the Deployment Planning agent drafts update plans, and the Executor approves them (the approver is not the preparer). Urgent tightening applies at once through E3."),
 "ctl-recheck": dict(l="See the re-check", r=["controller", "superuser"], g="control:read", n="3 open use cases re-checked against hub v7: 2 pass, 1 goes back to its Builder with the reason.",
   b="After every Enforce, the deterministic Build Review re-runs on every open candidate against the new bundle version and returns reasons. A rejection goes back to the Builder; nothing already approved changes without a new approval. Same in demo and production."),
 "sp-edit": dict(l="Add", r=["controller", "superuser"], g="control:draft", n="Spoke addition drafted: allow model-c for Retail Banking claims documents.",
   b="A spoke Controller adds spoke rows only. Inherited hub rows are locked here."),
 "sp-check": dict(l="Check against hub", r=["controller", "superuser"], g="control:simulate",
   b="Runs the deterministic contradiction check (the gate) and the advisory Contradiction Check agent. The deterministic check compares every spoke addition with hub v6 and fails on any rule that widens or reverses a hub rule. The agent explains any conflict; it does not decide. Confirm unlocks when the deterministic check passes."),
 "sp-enforce": dict(l="Confirm spoke", r=["controller", "superuser"], g="control:activate", n="Enforced: spoke bundle retail-banking v3 signed and published. It references hub v6.",
   b="Runs the contradiction check again, then publishes the signed spoke bundle (KMS, versioned S3, AppConfig) with an event. Build and Execution read and verify it, as for the hub."),
 "ag-policy": dict(l="Apply", r=["controller", "superuser"], g="", t=True, ag="policy", n="Proposal applied as a draft rule. You still save it.",
   b="Policy Drafting agent (P9). Drafts Cedar and Dogwood policies from plain English with AgentCore policy generation (StartPolicyGeneration). Automated reasoning flags each draft as overly permissive, overly restrictive or unsatisfiable. New policies start as LOG_ONLY. It drafts only: contradiction checks belong to the Contradiction Check agent. It never publishes. Today only the Policy Engine ships in shared-services.yaml; no AIGP code creates Cedar policies." + AG_NOTE),
 "ctl-save": dict(l="Save universal controls", r=["controller", "superuser"], g="governance:manage",
   n="Universal controls saved. Application profiles must preserve these bindings before Build can certify a candidate.",
   b="PUT /v1/enterprise/governance. The enterprise baseline is the floor every application profile inherits."),
 "ctl-draft": dict(l="Create draft", r=["controller", "superuser"], g="control:draft", n="Draft saved. Resolve and simulate before activating.",
   b="POST /v1/control/drafts. The enterprise baseline checks the draft: an application profile can only narrow the baseline, never widen it (assert_profile_governance)."),
 "ctl-resolve": dict(l="Resolve effective", r=["controller", "superuser"], g="control:read", n="Effective profile resolved.",
   b="GET /v1/control/drafts/{ref}/effective. Works out the final controls this application gets: the enterprise baseline plus this profile's narrower settings. Nothing changes yet; it is a preview."),
 "ctl-sim": dict(l="Run simulation", r=["controller", "superuser"], g="control:simulate",
   b="POST /v1/control/drafts/{ref}/simulate. Returns findings per capability: BOUND, REQUIRED_PROFILE_MISSING or UNIVERSAL_CONTROL_REQUIRED. The impact API (/impact) lists systems to rebind and candidates to recertify, but no screen calls it today."),
 "ctl-activate": dict(l="Activate", r=["controller", "superuser"], g="control:activate", n="Control profile activated. Rebind systems to this version before CI.",
   b="POST /v1/control/drafts/{ref}/activate with the expected digest. The service fences, writes the activation and a ControlEvent. Builds bound to the old version go stale (CONTROL_BINDING_STALE). Nothing publishes the profile to the runtime yet (gap 2)."),
 "ctl-rollback": dict(l="Roll back to this version", r=["controller", "superuser"], g="control:activate", t=True,
   b="Opens a confirmation with the impact first. The rollback API exists (main.py:1262-1281); no client calls it (CON-4)."),
 "ctl-rollback-ok": dict(l="Roll back to this version", r=["controller", "superuser"], g="control:activate", t=True,
   n="Rolled back to v3. Running candidates bound to v4 must be recertified.",
   b="POST /v1/control/profiles/{ref}/rollback with {scope_ref}. Recorded as an event: rollback to v3."),
 "ag-evidence": dict(l="Apply", r=["controller", "superuser"], g="", t=True, ag="evidence", n="Draft review attached to the candidate. The decision is still yours.",
   b="Evidence Review agent (P9). Checks a candidate's conformance evidence against the bundle, drafts the review (\"meets rule X via Y; missing Z\") and flags evidence anomalies. It never approves or rejects." + AG_NOTE),
 "q-qualify": dict(l="Approve", r=["controller", "superuser"], g="", t=True,
   n="Candidate approved. Register it so the Executor can deploy this exact release.",
   b="Target (CTL-4, demo and prod). Evidence first: this button is enabled only after Accept evidence. The approver must not be the submitter, and the approval fails with 409 if the bundle head moved. Next, Register release records it through native AWS Agent Registry approval."),
 "ev-approve": dict(l="Accept evidence", r=["controller", "superuser"], g="", t=True, n="Evidence accepted for onboarding-agent 1.4.0. You can now approve the candidate.",
   b="Target (rule 7). Reads CloudTrail, Policy decision logs, CloudWatch and online Evaluations through the approved sinks. Accept, or record a finding or exception. If a rule needs tightening, change it and publish the bundle again."),
 "ev-finding": dict(l="Record a finding", r=["controller", "superuser"], g="", t=True, n="Finding recorded against onboarding-agent 1.4.0.",
   b="Target (rule 7). Records a finding or an exception against the evidence, with a reason."),
 # Builder
 "b-cont-setup": dict(l="Continue to use case and delivery", r=["builder", "superuser"], g="", b="Moves to the next Build stage. No data changes."),
 "b-apply": dict(l="Apply delivery setup", r=["builder", "superuser"], g="build:edit",
   n="Delivery setup applied. New CI runs bind this configuration and its required evidence.",
   b="PUT /v1/build/systems/{ref}/setup. Binds use case, owner, runtime, SDK, orchestration, identity, budget and CI/evaluation requirements. Later edits cannot rewrite a running version's lineage."),
 "ag-review": dict(l="Apply", r=["builder", "superuser"], g="", t=True, ag="review", n="Suggested fixes listed as a patch. You apply them in your repository.",
   b="Build Review agent (P9, P12, to be built: BLD-4). Reads the uploaded code against the hub and spoke controls, suggests fixes, lists the required bindings, which the Builder supplies (logging, tracing, evals, budget) and explains gate failures. It connects to AWS Security Agent (preview, us-east-1), which checks design and code against the security standards (no secrets in code, least privilege, encryption, no PII in logs or prompts, no critical CVEs, OWASP Top 10 for LLM applications). It never writes code into the repository." + AG_NOTE),
 "ag-iam-b": dict(l="Apply", r=["builder", "superuser"], g="", t=True, ag="iam", n="Least-privilege fixes listed as a patch. You apply them in your repository; the Access Analyzer checks run again on Run the gates.",
   b="IAM Review agent (v13). IAM analysis (v13) with IAM Access Analyzer: ValidatePolicy, custom policy checks (CheckNoNewAccess, CheckAccessNotGranted against the hub's denied actions), and external and unused access findings. The results go into the conformance evidence that the Platform Controller reviews in C3. The agent explains the findings and drafts least-privilege fixes for the Builder. It never approves: the deterministic checks are the gate. " + IAM_MODE + AG_NOTE),
 "b-bind": dict(l="Bind active controls", r=["builder", "superuser"], g="build:edit", n="System bound to the active Control profile.",
   b="POST /v1/build/systems/{ref}/bind-control. The system records the profile ref and digest it was built under."),
 "b-check": dict(l="Check composition", r=["builder", "superuser"], g="build:test", t=True,
   n="Composition check passed: 1 agent, 4 capability bindings, 0 problems. This is a local check, not a live agent run.",
   b="POST /v1/build/systems/{ref}/test. api.testSystem exists (api.ts:201) but nothing calls it (gap 25). It only checks composition locally (main.py:107-108). \"Try the agent\" is still lacking."),
 "b-validate": dict(l="Validate system", r=["builder", "superuser"], g="build:test",
   b="POST /v1/build/systems/{ref}/validate. Fails with CONTROL_BINDING_STALE if a Platform Controller activated a newer profile after you bound."),
 "b-ci": dict(l="Submit to CI", tl="Run CI (the gates)", r=["builder", "superuser"], g="build:submit-ci",
   b="Runs the resolved CI baseline: the hub v6 gates from Control plus the Retail Banking additions (retail-banking v3). The Builder cannot skip or weaken a step. POST /v1/build/systems/{ref}/ci-runs. Caveats: only the reference adoption can be certified (gap 9); the local candidate claims a synthetic pass (gap 4); evaluations come from the Builder's manifest (gap 5)."),
 "b-save": dict(l="Save manifest", r=["builder", "superuser"], g="build:edit", n="System manifest saved.",
   b="Saves the generated manifest. The bundle shows delivery setup digest, Control profile and system version before nomination."),
 "b-download": dict(l="Download configuration bundle", r=["builder", "superuser"], g="",
   b="Downloads the applied delivery configuration as JSON. Read only."),
 "b-nominate": dict(l="Nominate for execution", tl="Submit to Control", r=["builder", "superuser"], g="build:nominate",
   n="Candidate nominated for execution. An Executor must review, promote, and execute it.",
   tn="Candidate submitted to Control with its conformance evidence.",
   b="Today: POST /v1/build/nominations. Needs a signed certified candidate (assert_candidate_governance). The Builder cannot approve or deploy. Target (rule 5): the candidate goes to Control with conformance evidence (where and how it meets each rule), through CodePipeline and S3."),
 # Executor
 "x-shared": dict(l="Deploy shared platform", r=["executor", "superuser"], g="", t=True,
   n="Shared platform deployed. The plan matched bundle v6 and passed the IAM analysis preflight.",
   b="Target (rule 8). Deployed once: AgentCore Gateway, Lambda interceptors, the Policy Engine with the universal policies, Agent Registry, Bedrock inference profiles, the shared MCP servers and tools (retrieval included) as Gateway targets, and CloudWatch sinks, through CloudFormation. The plan gets the IAM analysis preflight (IAM Access Analyzer) like every stage plan. Today shared-services.yaml deploys the Gateway, interceptors and Policy Engine; Registry and models are adopter or SDK-only, and no MCP server is attached as a Gateway target."),
 "x-apply": dict(l="Run the hook-up flow", r=["executor", "superuser"], g="execute:promote", n="Hook-up flow done in dev inside the approval window: preflight, apply (shared services bound, dedicated services deployed), read back and test call passed, with digest sha256:7b0….",
   b="Target (v10, v16, v26). It runs the resolved CD baseline: the hub v6 stages, flow steps, promotion and rollback rules from Control, plus the spoke's additions. After the stage's signed approval, one AWS Step Functions flow runs from the signed hook-up kit, per stage (dev → test → prod, environments in one account): preflight (live facts: real ARNs, grants, keys) → apply → read back → test call. Apply binds the use case to the shared services (Gateway targets, AgentCore Identity, IAM) and deploys its dedicated services (AgentCore Runtime, Memory, Secrets Manager, DynamoDB, isolated VPC), encrypted with the use-case keys Build created. The Executor creates no keys. The same signed digest is used at every stage. " + WINDOW_RULE + " On a failed step, the Deployment Planning agent explains it and drafts the fix; it is never the gate."),
 "ag-iam-x": dict(l="Apply", r=["executor", "superuser"], g="", t=True, ag="iam", n="Least-privilege fix drafted for the plan. The preflight runs the Access Analyzer checks again before approval.",
   b="IAM Review agent (v13). Preflight item on every plan, shared and per stage: IAM analysis with IAM Access Analyzer: ValidatePolicy, custom policy checks (CheckNoNewAccess, CheckAccessNotGranted against the hub's denied actions), and external and unused access findings. The results go into the conformance evidence that the Platform Controller reviews in C3. The agent explains the findings and drafts least-privilege fixes for the Executor. It never approves: the deterministic checks are the gate. " + IAM_MODE + AG_NOTE),
 "ag-plan": dict(l="Apply", r=["executor", "superuser"], g="", t=True, ag="plan", n="Draft plan loaded. Prepare it to get the exact plan.",
   b="Deployment Planning agent (P9). Explains a failed preflight and drafts the fix, and drafts only where the deterministic hook-up flow cannot decide. It is never the gate. It never deviates from the bundle and never approves." + AG_NOTE),
 "x-prepare": dict(l="Prepare deployment", r=["executor", "superuser"], g="execute:prepare",
   b="POST /v1/execute/deployment-reviews. Builds the exact plan from the signed hook-up kit: the full change list, fingerprinted with a sha256 digest. A read-only preflight checks it against the hub and spoke bundles and runs the IAM analysis (IAM Access Analyzer). Nothing is applied before approval."),
 "x-gate": dict(l="Check plan against bundle", r=["executor", "superuser"], g="", t=True,
   b="Target (P10). The deployment gate compares the exact plan with the signed control bundle. It refuses any plan that adds, changes or omits something the bundle defines. The Executor cannot change policies, catalogs or limits."),
 "x-gate-ok": dict(l="Remove the deviation and re-check", r=["executor", "superuser"], g="", t=True,
   n="Plan matches bundle v6: nothing added, changed or omitted.",
   b="Target (P10). The re-prepared plan drops the route the bundle does not allow and encrypts DynamoDB state with the approved use-case key. Same gate, same bundle; now it passes."),
 "x-ready": dict(l="Readiness checks", r=["executor", "superuser"], g="", b="Shows required readiness reports and provider effects (what will be created, changed or removed). Removals are blocked unless the intent allows them."),
 "x-approve": dict(l="Approve exact plan", r=["executor", "superuser"], g="execute:approve",
   b="POST /v1/execute/deployment-reviews/{ref}/approval. You approve this exact change list (its digest), nothing else. " + WINDOW_RULE + " Target (v10): every stage needs this approval, test → prod always by a human, and the approver is not the preparer: a second Executor approves. Today the same person who prepared it can approve it (gap 8). Proof: KMS-signed in demo and production, on the same path (v15)."),
 "x-execute": dict(l="Promote", r=["executor", "superuser"], g="execute:promote", n="Promoted dev → test. Prod waits for its own signed approval by an Executor who is not the preparer.",
   b="POST /v1/execute/deployment-reviews/{ref}/execute. Follows the promotion rule of the resolved CD baseline (hub + spoke). Promotes the verified release to the next stage, which runs the same flow on the same digest after its own signed approval. Test → prod needs a second Executor. A stale or mismatched approval is refused, with plan and receipt unchanged."),
 "x-rollback": dict(l="Roll back to 1.3.0", r=["executor", "superuser"], g="", t=True, n="onboarding-agent rolled back to 1.3.0 through the same gate.",
   b="Target (rule 6). Follows the rollback rule of the resolved CD baseline (hub + spoke). Redeploys the previous approved release (its digest) through the same hook-up flow, gate and approval; the approver is not the preparer. Demo: the approval window is 8 h. Production: 4 h. There is no deployment rollback in the Console today."),
 "x-retire": dict(l="Apply nomination retirement", r=["executor", "superuser"], g="execute:retire", n="Nomination retired. Runtime and proof are kept.",
   b="POST /v1/execute/nominations/{ref}/retire. Retire only withdraws a future nomination. It does not stop a running agent."),
 "x-pause": dict(l="Pause traffic", r=["executor", "superuser"], g="execute:resilience", t=True,
   b="Opens the Pause traffic dialog (CON-5). console-operator holds execute:resilience (CON-1). Ship only after gap 1, because overrides are stored but not enforced."),
 "x-pause-ok": dict(l="Pause traffic", r=["executor", "superuser"], g="execute:resilience", t=True,
   n="onboarding-agent paused for 15 min. New requests are refused at the Gateway.",
   b="POST /v1/execute/resilience/overrides with action disable, routing_scope, reason_code, expires_at, scope_level (new in CON-5) and an Idempotency-Key. Audited through authorization_decision_ref. Control's interventions are applied the same way."),
 "x-restore": dict(l="Restore traffic", r=["executor", "superuser"], g="execute:resilience", t=True, n="Traffic restored for onboarding-agent.",
   b="Sends action restore with expected_version. If someone else changed the pause, the API returns 409 and the screen says: \"Someone changed this pause. Reload.\""),
 "h-open": dict(l="Open the task", r=["executor", "superuser"], g="hitl:decide", n="Task hitl:7c1 opened: onboarding-agent run a21 asks for a refund above its auto limit.",
   b="A use-case run that needs a human pauses on the AIGP human-review port and sends a task (EventBridge) to Human review, with the run, the question and a review digest. The run waits until a decision or its timeout. Same in demo and production; the demo onboarding agent raises one such task in its loop."),
 "h-reject": dict(l="Reject", r=["executor", "superuser"], g="hitl:decide", n="Human decision recorded: reject. The run ends with the reason.", b="Rejects the waiting run with a reason. The durable workflow resumes on the reject branch."),
 "h-escalate": dict(l="Escalate", r=["executor", "superuser"], g="hitl:decide", n="Escalated to the Platform Controller.", b="Escalates the waiting run with a reason. The run keeps waiting."),
 "h-approve": dict(l="Approve", r=["executor", "superuser"], g="hitl:decide", n="Human decision recorded: approve. The durable workflow resumes.",
   b="One of the two Observe actions (with Raise finding). POST /v1/operations/hitl/{ref}/decisions with the review digest, a decision (approve, reject or escalate) and a reason. The durable workflow run resumes on that branch."),
 "lack-try": dict(l="Try the agent", r=[], g="", lack=True, b="Lacking for every persona: there is no way to run the agent from Build. Check composition (🎯) is only a local composition check."),
 # v2 (JOURNEYS-MODEL.md): hub and spokes, Builder upload/review/prove, Executor E1-E4 and the platform-wide views
 "ag-spoke": dict(l="Apply", r=["controller", "superuser"], g="", ag="contra", n="Suggested fix applied as a draft: model-c only for public product documents.",
   b="Contradiction Check agent (advisory). Runs after the deterministic check, cites the automated-reasoning findings next to it, explains why it failed and suggests a fix that keeps the spoke inside the hub. It never gates, never publishes and never overrides the check."),
 "sp-create": dict(l="Create spoke", r=["controller", "superuser"], g="", t=True, n="Spoke Retail Banking created: Cognito group aigp-spoke-retail, Console scope, owner raj@example.com, controls inherited from hub v6.",
   b="Target (P11, to be built: CTL-2; v10). The Controller creates the spoke end to end: the Cognito group, the Console scope, the spoke owner and its controls. The Admin only assigns users to it. A spoke is a line of business or department with many use cases. The Console enforces access and visibility (role → actions, group → scopes; Verified Permissions optional); IAM policies and Gateway route policies limit model access. It inherits the hub and may only add rules that don't contradict it. Today there is no spoke: any parent profile returns 422 (gap 13)."),
 "sp-pick": dict(l="Save selection", r=["controller", "superuser"], g="", t=True, n="Retail Banking may use model-a, doc-search (the retrieval tool) and calendar-mcp.",
   b="Target (P11, to be built: CTL-2). The spoke picks a subset of the hub catalog. Builders in this LoB see only that subset: the spoke's effective catalog is the hub entries it picked plus its own additions, and Build refuses anything else. Same in demo and production."),
 "sp-budget": dict(l="Save limits", r=["controller", "superuser"], g="", t=True, n="Spoke limits saved: USD 2,000 / day, 1,000 requests per minute.",
   b="Target (P11, to be built: CTL-2). Spoke budgets and quotas in AWS Budgets and AppConfig. They can only be tighter than the hub."),
 "sp-publish": dict(l="Publish spoke bundle", r=["controller", "superuser"], g="", t=True, n="Spoke bundle retail-banking v2 published and signed. It references hub v6.",
   b="Target (P11, to be built: CTL-2). The spoke bundle is signed with KMS, versioned in S3 and served through AppConfig. It references the hub version it extends. Build and Execution both read and verify it."),
 "q-reject": dict(l="Reject", r=["controller", "superuser"], g="", t=True, n="Candidate rejected, with the reason sent to the Builder.", b="Target (CTL-4). Rejects the candidate with a reason. The Builder fixes it and submits again."),
 "q-register": dict(l="Register release", r=["controller", "superuser"], g="", t=True, n="Release onboarding-agent 1.4.0 registered. The Executor can deploy this exact release.",
   b="Target (CTL-4, demo and prod). Registers the approved release through native AWS Agent Registry approval (SubmitRegistryRecordForApproval, then UpdateRegistryRecordStatus), with an outbox event in the same write. Only a registered release can be deployed."),
 "b-create": dict(l="Create use case", r=["builder", "superuser"], g="", t=True, n="Use case onboarding-agent created in spoke Retail Banking. It inherits hub v6 and spoke v2.",
   b="Target. Registers the use case in a spoke in AWS Agent Registry. Today the closest step is Apply delivery setup (PUT /v1/build/systems/{ref}/setup), which binds use case, owner, runtime, SDK, identity and budget."),
 "b-mcp": dict(l="Build an MCP server", r=["builder", "superuser"], g="build:edit", n="MCP server build claims-mcp started in spoke Retail Banking. It runs through the same steps and gates as a use case.",
   b="An MCP server is built like any use case: host it on AgentCore Runtime or register an existing endpoint, then repository, rules, Build Review agent (it also reviews the tool schemas), CI gates, IAM analysis, sign and package, and submit to Control for the spoke catalog (a spoke server) or the hub catalog (a shared server, built by a platform or shared-services team). Demo: evaluations off by default, advisory IAM findings report-only, KMS signing without the release chain. Production: evaluations on, IAM analysis blocks, the full release chain."),
 "b-cont": dict(l="Continue", r=["builder", "superuser"], g="", b="Moves to the next Build stage. The rules are view only for the Builder. No data changes."),
 "b-link": dict(l="Link repository", r=["builder", "superuser"], g="", t=True, n="Repository example-org/onboarding-agent linked through AWS CodeConnections.",
   b="Target. AIGP writes no use-case code: you bring it, plus the onboarding code (the hook-up kit, IaC, bindings, tests). AWS CodeConnections links the repository. Today onboarding admits a signed source manifest; the demo profile proves steps 1–3 only (gap 11)."),
 "b-mem": dict(l="Add strategy", r=["builder", "superuser"], g="", n="EPISODIC strategy added, records 90 days to match SUMMARIZATION. The Controller strategies stay as set.",
   b="Adds a long-term memory strategy to the use case within the hub memory rules. The Controller's short-term and long-term strategies stay locked."),
 "b-package": dict(l="Sign and package", r=["builder", "superuser"], g="", n="Use-case keys created. Package signed with KMS: the kit and bundles in demo; the full release chain (immutable objects, SBOM, SLSA provenance, attestation) in production.",
   b="Package is the end of CI in Build. It first creates the use-case KMS keys under Control's key policy baseline: in demo one key per use case for data, memory and logs, rotation off; in production the same one key, rotation on. Build then calls Sign with the Control signing key (alias/control-signing stays with Control). The package includes the signed hook-up kit: template, parameters, IAM and KMS policies, lint and guard results, digests. The package must be signed (KMS) and immutable: container images in Amazon ECR with tag immutability, IaC, SBOM and provenance in S3 with Object Lock (production; demo KMS-signs the kit and bundles only). The gate refuses an unsigned package. Today Save manifest records the delivery setup digest, Control profile and system version, and artifact fields are optional (gap 6)."),
 "x-spol": dict(l="Load spoke policies", r=["executor", "superuser"], g="", n="Spoke policies loaded: retail-banking v2, payments v4. Spoke shared services enforced.",
   b="Execute spoke. Loads each spoke's policies from its signed bundle into AgentCore Policy, and attaches the spoke's MCP servers and tools as Gateway targets, with its route policies. The Executor loads them; it never edits them."),
 "x-wf-retry": dict(l="Retry", r=["executor", "superuser"], g="execute:durable", n="Run claims-triage/7f3 retried from its last completed step.",
   b="Durable workflow engine: AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap). Retry restarts a failed run from its last completed step (Step Functions RedriveExecution); Cancel is StopExecution; Drain stops new starts while running executions finish. It needs the execute:durable grant; temporal:read only shows the runs."),
 "x-wf-cancel": dict(l="Cancel", r=["executor", "superuser"], g="execute:durable", n="Run onboarding-agent/a19 cancelled, with the reason recorded.",
   b="Cancels one run (Step Functions StopExecution) and records who cancelled it and why; open human-review tasks for the run expire first. Needs the execute:durable grant."),
 "x-wf-drain": dict(l="Drain new starts", r=["executor", "superuser"], g="execute:durable", n="retail-banking draining: running runs finish, no new runs start.",
   b="Drain sets a start-path flag on the override store: running Step Functions executions finish and no new ones start. Needs the execute:durable grant."),
 "x-pol": dict(l="Load hub policies", r=["executor", "superuser"], g="", t=True, n="Hub v6 policies loaded into AgentCore Policy.",
   b="Target (E1). Loads the hub policies, then each spoke's, straight from the signed bundles. The Executor loads them; it never edits them. Today no AIGP code creates Cedar policies."),
 "x-route": dict(l="Disable route", r=["executor", "superuser"], g="", t=True, n="Route model-b fallback disabled at the Gateway, as Control asked.",
   b="Target (E3). Applies a Control intervention at the shared Gateway: a route-scoped disable override in AppConfig that the request interceptor reads within 60 s, audited with the request id. Same in demo and production. Today overrides are stored but never read (gap 1)."),
 "x-revoke": dict(l="Revoke credential", r=["executor", "superuser"], g="", t=True, n="Credential for ticket-create revoked in AgentCore Identity.",
   b="Target (E3). Revokes a workload credential in AgentCore Identity and disables its Gateway client, as Control asked; the next call with it is refused at the Gateway. Same in demo and production."),
 "x-wire": dict(l="Wire telemetry", r=["executor", "superuser"], g="", t=True, n="onboarding-agent telemetry wired to the approved sinks.",
   b="Target (E4, P13, to be built: OBS-1). CloudWatch centralization rules and cross-account observability, AgentCore Observability and X-Ray, plus cost allocation tags and CUR 2.0. Only the sinks Control approved."),
 "x-views": dict(l="Create views", r=["executor", "superuser"], g="", t=True, n="Platform-wide view created as CloudWatch dashboards, with LoB and use-case filters.",
   b="Target (E4, P13, to be built: OBS-1). One platform-wide view of every use case as CloudWatch dashboards and AgentCore Observability, with LoB and use-case filters from the cost allocation tags. Execute reads it under Observe. Same in demo and production."),
 "o-health": dict(l="CloudWatch ↗", r=["executor", "superuser"], g="", t=True, n="Opened the CloudWatch dashboard and alarms for the current filter.",
   b="Target (P13, to be built: OBS-1). Opens the CloudWatch dashboard and alarms in the AWS console for the current filter, in demo and production. AIGP shows only the summary: status, alarms, golden metrics (CloudWatch alarms and dashboards, AWS Health). Today health comes from the reference adapter only."),
 "o-cost": dict(l="Cost Explorer ↗", r=["executor", "superuser"], g="", t=True, n="Opened Cost Explorer, with the current filter.",
   b="Target (P13, to be built: OBS-1). Spend platform-wide, per LoB, use case, agent and principal: Cost Explorer, CUR 2.0, AWS Budgets. Today the Console records cost per use case; the reconciler charges expired holds in full."),
 "o-trace": dict(l="X-Ray ↗", r=["executor", "superuser"], g="", t=True, n="Opened X-Ray / Transaction Search for the current filter.",
   b="Target (P13, to be built: OBS-1). A high-level trace summary only, then links to X-Ray / Transaction Search and CloudWatch Logs Insights. Today the trace ID is a hash of the request ID, so spans are not joined end to end (gap 15)."),
 "o-logs": dict(l="Logs Insights ↗", r=["executor", "superuser"], g="", t=True, n="Opened CloudWatch Logs Insights for the current filter.", b="Target (P13, to be built: OBS-1). Opens CloudWatch Logs Insights with the filtered log groups."),
 "o-quality": dict(l="AgentCore Observability ↗", r=["executor", "superuser"], g="", t=True, n="Opened the evaluation results in AgentCore Observability.",
   b="Target. Online eval scores and drift from AgentCore Evaluations (online), shown in AgentCore Observability, against the quality bars Control set. Demo: evaluations are off by default, so a use case shows scores only where Control turned them on. Production: evaluations are on by default."),
 "o-acobs": dict(l="AgentCore Observability ↗", r=["executor", "superuser"], g="", t=True, n="Opened AgentCore Observability for the current filter: sessions, traces and spans per agent.",
   b="Opens AgentCore Observability (the CloudWatch GenAI observability view) for the current filter: agent sessions, traces, spans, token use and latency. Same in demo and production."),
 # Observe (Execute, #822)
 "o-inspect": dict(l="onboarding-agent", r=["executor", "superuser"], g="fleet:read", b="GET /v1/operations/resources/{ref} (fleet:read or execute:read). Loads persisted events and evidence for one authorized resource. The trace ID is a hash of the request ID, so there is no end-to-end correlation yet (gap 15)."),
 "ag-triage": dict(l="Apply", r=["executor", "superuser"], g="", t=True, ag="triage", n="Draft finding loaded. Raise it to send it.",
   b="Observability Triage agent (P9). Correlates health, cost and trace anomalies and drafts a root cause and a finding. It connects to AWS DevOps Agent, which investigates across CloudWatch, X-Ray and AgentCore Observability. It never changes anything." + AG_NOTE),
 "o-raise": dict(l="Raise finding", r=["executor", "superuser"], g="", t=True, n="Finding raised to the Platform Controller and the Executor.",
   b="Target (v10). One of the two Observe actions, with Human review. Sent through EventBridge and SNS. The finding reports; it changes no platform state."),
}

# ---------------------------------------------------------------- journeys
# s screen, tab sub-view, hot = action or nav key to click, d = what you do, w = what happens behind,
# t = target step, gaps, done = flags already true on this screen, m = open modal, cab = open cabinet,
# ag = (agent key, proposal text): an AIGP agent event card the persona applies.
# ho = hand-off shown after the step: (today text, target text); either may be None.
def st(title, s, hot, d, w, tab=None, t=False, gaps=(), done=(), m=None, cab=None, ax=None, err=None, ho=None, ag=None, u=None):
    # u: the user signed in for this step when it is not the persona's default (a second Executor approves)
    return dict(title=title, s=s, tab=tab, hot=hot, d=d, w=w, t=t, gaps=list(gaps), done=list(done), m=m, cab=cab, ax=ax, err=err, ho=ho, ag=ag, u=u)

XD = ["x-shared", "x-pol"]
XE = ["x-prepare", "ag-iam-x", "x-gate", "ag-plan", "x-gate-ok", "x-ready", "x-approve"]
XP = XE + ["x-apply", "x-execute"]
BT = ["b-create", "b-link", "b-cont", "b-mem", "ag-review", "b-ci", "ag-iam-b", "b-package"]
SUBS = {"controller": [("c1", "Universal controls"), ("c2", "Spoke controls"), ("c3", "Candidate reviews")],
        "executor": [("ov", "Overview"), ("e1", "Execute universal"), ("sp", "Execute spoke"), ("e2", "Deploy lifecycle"), ("dw", "Durable workflows"), ("ob", "Observe")]}
AS_W = "Each persona has its own assistant agent. It reads AIGP config and data, read only, scoped to your persona and your scopes. Each answer ends with a suggested change that you apply yourself."

# The control catalog (v5): one tab per control, each with Edit, then Enforce.
CTLS = [("identity", "Identity", "Approved IdPs, workload identity, on-behalf-of rules, and the identity detail every call carries: user, agent, use case and request."),
        ("models", "Models", "Approved models by ARN (foundation-model and inference-profile ARNs, with Region), with cost, routing, fallback and quota policies. Each ARN is validated before Enforce."),
        ("tools", "Tools and agents", "Approved tools and agents by ARN (Gateway target, Lambda, MCP server, Agent Registry record), each with a KMS signature. Each ARN is validated before Enforce. Retrieval is a tool like any other: Control approves the retrieval tool and its data classification. Agents are Gateway targets too, so every agent-to-agent (A2A) call goes through the shared Gateway."),
        ("mcp", "MCP servers", "Shared MCP servers for the hub, by ARN or endpoint (hosted on AgentCore Runtime, or an existing endpoint). Control approves each into the hub catalog, sets per-tool policies (Cedar or Dogwood), the Registry lifecycle, and which spokes or use cases may use it. Spokes add their own servers, never contradicting the hub. Execution attaches each as a Gateway target."),
        ("memory", "Memory", "Hub memory rules: multi-tenancy namespaces, access controls, retention and encryption with a use-case KMS key."),
        ("kms", "KMS", "KMS as an approved service, the KMS setup and key policy baseline, and where encryption is required. Build creates the use-case keys; Execution enforces encryption at the gate. Demo: one key per use case, rotation off. Production: the same one key, rotation on."),
        ("storage", "Storage", "Encryption, retention, residency and deletion: KMS, S3 Object Lock and lifecycle, DynamoDB PITR, AWS Backup."),
        ("sinks", "Sinks", "What must be logged and kept, and where: CloudWatch, AgentCore Observability, X-Ray, CloudTrail, S3 audit archive."),
        ("policies", "Policies", "The enforcement types Control defines: Cedar policies, Dogwood policies, Bedrock Guardrails (Guardrails tab) and custom interceptors."),
        ("guardrails", "Guardrails", "Amazon Bedrock Guardrails defined at the hub: content filters, denied topics, sensitive information (PII), prompt attack and contextual grounding. Spokes only add to them. Execution enforces them on every model route, and Dogwood policies can read their scores. Build inherits them, view only."),
        ("interceptors", "Interceptors", "Custom interceptors by Lambda ARN, with interception points (REQUEST, RESPONSE) and order. No coding. AIGP's own request and response interceptors chain them: hub first, then spoke, in list order."),
        ("budgets", "Budgets and resilience", "Budgets and quotas at five levels (account, LoB, use case, agent, session), with the action on breach; circuit-breaker, timeout and retry rules. Execution enforces them; Build inherits them."),
        ("quality", "Quality bars", "Evaluators, datasets and thresholds per risk tier, run by AgentCore Evaluations. Evaluations are off by default in demo and on by default in production."),
        ("security", "Security standards", "The standards AWS Security Agent checks code against in Build, and the Evidence Review agent judges at review."),
        ("cicd", "CI/CD baseline", "The steps every release must pass, set once at the hub. CI (in Build): the required gates (tests, contract and config checks, security, IAM analysis, evaluations in production), then package and sign. CD (in Execution): the stages, the hook-up flow steps per stage, promotion approval, rollback and retirement rules. Spokes may add steps or tighten a hub step, never remove or weaken one; the deterministic contradiction check enforces this."),
        ("practices", "AIGP best practices", "Contracts, config and the other AIGP best practices. Control sets which are enforced hub-wide and which per spoke; the Build Review agent checks the code against them.")]

def _c1():
    out = [st("Ask the Controller assistant", "assistant", "nav:cov", "Read the answers, then click Overview in the menu.", AS_W, ax=("console", 1)),
           st("Overview", "cov", "nav:catalog", "Read every current control (hub and spokes), the history and the waiting approvals, then click Universal controls.",
              "The Overview is the current setup: hub v6, every spoke bundle and the version history. Waiting approvals link to Candidate reviews.")]
    for i, (k, n, w) in enumerate(CTLS):
        if k == "policies":
            out.append(st(n, "catalog", "ag-policy", "Read the Policy Drafting agent's proposal, then click Apply.", w + " " + ACT["ag-policy"]["b"], tab=k,
                          ag=("policy", "Add a universal rule: refuse any tool call whose signature is not in the catalog. Add the Bedrock Guardrail 'pii-strict' to every model route. No contradictions.")))
        elif k == "practices":
            out.append(st(n, "catalog", "ctl-edit", "Read the practices, then click Edit to make 'contract tests for every tool' hub-wide.", w + " " + ACT["ctl-edit"]["b"], tab=k))
        else:
            out.append(st(n, "catalog", "tab:" + CTLS[i + 1][0], f"Read the {n.lower()} control, then click the {CTLS[i + 1][1]} tab.", w, tab=k))
    out.append(st("Enforce and propagate", "catalog", "ctl-enforce", "Check the propagation, then click Enforce.", ACT["ctl-enforce"]["b"], tab="practices", done=["ctl-edit"],
                  ))
    out.append(st("Re-check open use cases", "catalog", "ctl-recheck", "Click See the re-check to read which open use cases still pass hub v7.", ACT["ctl-recheck"]["b"], tab="practices", done=["ctl-edit", "ctl-enforce"],
                  ho=(None, "Hub v7 is pushed to Build and to Execution. Spoke Controllers inherit it.")))
    return out

J = {
 "admin": [
  st("Ask the Admin assistant", "assistant", "nav:users", "Read the answers, then click Users in the menu.", AS_W, ax=("console", 1)),
  st("Add a user", "users", "adm-add", "Enter the email, then click Add user.", ACT["adm-add"]["b"]),
  st("Assign a persona", "users", "adm-persona", "Pick Builder and scope Retail Banking for ben@example.com, then click Assign persona.", ACT["adm-persona"]["b"], done=["adm-add"]),
  st("Disable a user", "users", "adm-disable", "Click Disable for raj-old@example.com.", ACT["adm-disable"]["b"], done=["adm-add", "adm-persona"]),
  st("Personas and scopes", "personas", "adm-scope", "Check which spokes each group is assigned to, then click Save assignments.", ACT["adm-scope"]["b"]),
  st("Identity providers", "idp", "nav:settings", "Read the providers, then click Settings in the menu.",
     "Cognito is the connected identity provider. IAM Identity Center, Okta, Entra ID and generic SAML or OIDC are listed as To be implemented."),
  st("Console settings", "settings", "adm-set", "Check profile, retention defaults and branding, then click Save settings.", ACT["adm-set"]["b"],
     ho=(None, "Users, personas and scopes are set. The Platform Controller sets the controls next.")),
 ],
 "controller:c1": _c1(),
 "controller:c2": [
  st("Create the spoke", "spokes", "sp-create", "Check the Cognito group, Console scope, owner and stages, then click Create spoke.", ACT["sp-create"]["b"], tab="identity"),
  st("Registry: hub", "registry", "tab:spoke", "Read the hub registry, then click the Retail Banking tab.", "AWS Agent Registry holds the hub entries every spoke can use, with signatures and owners.", done=["sp-create"], tab="hub"),
  st("Pick from the hub Registry", "registry", "sp-pick", "Read the hub entries the spoke picked and its own entries, then click Save selection.", "A spoke registry lists the hub entries it picked plus its own entries. Builders in the spoke see only these. " + ACT["sp-pick"]["b"], done=["sp-create"], tab="spoke"),
  st("Expand the hub", "spokes", "sp-edit", "Read the locked hub rows, then click Add to allow model-c for Retail Banking claims documents.",
     "A spoke inherits every hub control and may add to it, but never contradict it. Inherited hub rows are locked; each control has an Add button. " + ACT["sp-edit"]["b"], done=["sp-create"], tab="models"),
  st("Run the contradiction check", "spokes", "sp-check", "Click Check against hub.", ACT["sp-check"]["b"], tab="models", done=["sp-create", "sp-edit"]),
  st("Read the agent's explanation", "spokes", "ag-spoke", "The deterministic check failed. Read the Contradiction Check agent's explanation, then click Apply.", ACT["ag-spoke"]["b"], tab="models", done=["sp-create", "sp-edit", "sp-check"],
     ag=("contra", "The check failed because hub v6 blocks model-c for customer data, and claims documents are customer data. Suggested fix: allow model-c only for public product documents. That narrows the hub instead of reversing it.")),
  st("Spoke budgets", "spokes", "tab:guardrails", "Read the locked hub budgets and the spoke's tighter budget, then click the Guardrails tab.",
     "Spoke budgets and quotas sit inside the hub limits: the spoke may only make them tighter. Execution enforces them; Build inherits them.", done=["sp-create", "sp-edit", "sp-check", "ag-spoke"], tab="budgets"),
  st("Spoke guardrails", "spokes", "tab:mcp", "Read the hub guardrail (locked) and the spoke's added denied topic, then click the MCP servers tab.",
     "The spoke adds guardrails on top of the hub guardrail pii-strict v3, for example a denied topic. It never removes or weakens a hub filter. Execution enforces them on every model route.", done=["sp-create", "sp-edit", "sp-check", "ag-spoke"], tab="guardrails"),
  st("Spoke MCP servers", "spokes", "tab:cicd", "Read the hub's shared MCP servers (locked) and the spoke's own server, then click the CI/CD baseline tab.",
     "A spoke adds its own MCP servers (here claims-mcp, built by the spoke's Builders) to the spoke catalog, by ARN or endpoint, with per-tool policies and the use cases that may use it. It never contradicts the hub's shared servers. Execution attaches each one as a Gateway target in Execute spoke.", done=["sp-create", "sp-edit", "sp-check", "ag-spoke"], tab="mcp"),
  st("Spoke CI/CD additions", "spokes", "tab:models", "Read the locked hub steps, the spoke's added and tightened steps, and the refused removal, then click the Models tab.",
     "A spoke may add CI/CD steps or tighten a hub step (raise a threshold, add a check). The hub steps are locked. Removing or weakening a hub step is refused by the deterministic contradiction check, and the Contradiction Check agent explains why. Build runs the resolved CI and Execution runs the resolved CD.", done=["sp-create", "sp-edit", "sp-check", "ag-spoke"], tab="cicd"),
  st("Re-check and confirm", "spokes", "sp-enforce", "The deterministic check now passes, so Confirm spoke unlocks. Click it.", ACT["sp-enforce"]["b"], tab="models", done=["sp-create", "sp-edit", "sp-check", "ag-spoke"],
     ho=(None, "Spoke bundle retail-banking v3 is pushed to Build and Execution.")),
 ],
 "controller:c3": [
  st("Open candidate reviews", "cov", "nav:qualify", "Read the waiting approvals, then click Candidate reviews.",
     "Build hands over a signed, immutable package plus a conformance report."),
  st("Read the agent's review", "qualify", "ag-evidence", "Read the Evidence Review agent's draft, then click Apply.", ACT["ag-evidence"]["b"], tab="evidence",
     ag=("evidence", "onboarding-agent 1.4.0 meets 9 of 9 hub and spoke rules. Tier 2 quality bar met via eval 0.91 against 0.85. AWS Security Agent: no high-risk findings. Package signed and immutable.")),
  st("Approve the evidence", "qualify", "ev-approve", "Read the conformance evidence, then click Accept evidence.", ACT["ev-approve"]["b"], tab="evidence", done=["ag-evidence"]),
  st("Approve or reject", "qualify", "q-qualify", "Approve now appears. Click Approve.", ACT["q-qualify"]["b"], tab="cand", done=["ag-evidence", "ev-approve"]),
  st("Register the release", "qualify", "q-register", "Click Register release.", ACT["q-register"]["b"], tab="cand", done=["ag-evidence", "ev-approve", "q-qualify"],
     ho=(None, "The approval is pushed to Execution. The Executor can deploy this exact release.")),
  st("Keep watching the evidence", "qualify", "ev-finding", "On Evidence approval, read the running release's evidence, then click Record a finding.", ACT["ev-finding"]["b"] + " " + ACT["ev-approve"]["b"],
     tab="evidence", done=["ag-evidence", "ev-approve", "q-qualify", "q-register"], ho=(None, "If a rule needs tightening, change it in Universal or Spoke controls and Enforce again.")),
 ],
 "builder": [
  st("Ask the Builder assistant", "assistant", "nav:usecases", "Read the answers, then click My use cases in the menu.", AS_W, ax=("console", 1)),
  st("My use cases", "usecases", "nav:build", "Read your use cases, then click Onboard a build.", "You see only the use cases in your scope (spoke Retail Banking)."),
  st("Use case", "build", "b-create", "Pick the spoke, name the use case, then click Create use case.", ACT["b-create"]["b"], tab="usecase"),
  st("Point at the repository", "build", "b-link", "Pick the repository, then click Link repository.", ACT["b-link"]["b"], tab="repo", done=BT[:1]),
  st("Hub and spoke rules", "build", "b-cont", "Read how the rules inherit (view only), then click Continue.",
     "Build reads the hub and the spoke bundle from AppConfig and Agent Registry, and cannot use anything else. The use case gets the hub, plus the spoke additions.", tab="inherited", done=BT[:2], ax=("build", 1)),
  st("Memory", "build", "b-mem", "Read the locked Controller strategies, then click Add strategy.", ACT["b-mem"]["b"], tab="memory", done=BT[:3]),
  st("Agent review", "build", "ag-review", "Read the Build Review agent's findings, then click Apply.", ACT["ag-review"]["b"], tab="review", done=BT[:4],
     ag=("review", "4 findings against hub v6 and spoke retail-banking v2. Contracts: doc-search has no contract test. Config: tracing is not bound to the approved sink. Best practice: doc-search is pinned to 2.0.0, the catalog has 2.1.0. AWS Security Agent: no high-risk issues. The fixes are listed as a patch for you to apply.")),
  st("Requested proofs", "build", "b-ci", "Apply the fixes in your repository, then click Run the gates.",
     "This is CI, and CI is in Build. It runs the resolved CI baseline: the hub gates Control set, plus the spoke's additions, none removed or weakened. The gates, evaluations, security checks, IAM analysis, then package and sign. Control asks for specific proofs: contract tests, the tier 2 evaluation (on in production, off by default in demo), the security review, the budget binding and the IAM analysis. CodeBuild, CodePipeline, AgentCore Evaluations, AWS Security Agent and IAM Access Analyzer produce them, or the build fails. An MCP server is packaged and proved the same way: hosted on AgentCore Runtime or an existing endpoint registered, signed, then gated (a spoke server by the spoke's Builders, a shared one by a platform or shared-services team).", tab="proofs", done=BT[:5], ax=("build", 2)),
  st("IAM analysis", "build", "ag-iam-b", "Read the IAM Review agent's explanation of the Access Analyzer findings, then click Apply.", ACT["ag-iam-b"]["b"], tab="proofs", done=BT[:6],
     ag=("iam", "IAM analysis of onboarding-agent 1.4.0: ValidatePolicy passed. CheckNoNewAccess passed. CheckAccessNotGranted failed: the runtime role allows s3:PutBucketPolicy, a hub-denied action. Unused access: dynamodb:Scan was never used. The denied action blocks the build in demo and production; the unused action is report-only in demo. Draft fix: drop both actions and scope s3:GetObject to the use-case bucket. You apply the fix in your repository.")),
  st("Package and keys", "build", "b-package", "Check the artifacts and use-case keys, then click Sign and package.", ACT["b-package"]["b"], tab="bundle", done=BT[:7]),
  st("Submit", "build", "b-nominate", "Click Submit to Control.", ACT["b-nominate"]["b"], tab="nominate", done=BT, ax=("build", 3)),
  st("Build an MCP server", "build", "b-mcp", "Back on Use case, click Build an MCP server to start a spoke MCP server through the same steps.", ACT["b-mcp"]["b"], tab="usecase", done=BT + ["b-nominate"],
     ho=(None, "Your package is with Control for review, with its conformance report and proofs. An MCP server follows the same path to the spoke or hub catalog.")),
 ],
 "executor:ov": [
  st("Ask the Executor assistant", "assistant", "nav:xov", "Read the answers, then click Overview in the menu.", AS_W, ax=("console", 1)),
  st("Overview", "xov", "x-views", "Read what is enforced now, the pinned bundle versions and the waiting plans, then click Create views.",
     "The Overview shows the hub and spoke shared services and controls, per spoke, the bundle versions the gate pins, and the plans waiting for approval. " + ACT["x-views"]["b"]),
  st("Create the platform views", "xov", "nav:xuni", "Check that the three platform views show Created, then click Execute universal in the menu.",
     ACT["x-views"]["b"], done=["x-views"], ho=(None, "Observe can now watch every use case, platform-wide.")),
 ],
 "executor:e1": [
  st("Deploy the shared platform", "xuni", "x-shared", "Check that the plan matches the hub bundle, then click Deploy shared platform.", ACT["x-shared"]["b"], tab="shared"),
  st("Load hub policies", "xuni", "x-pol", "Click Load hub policies.", ACT["x-pol"]["b"], tab="shared", done=["x-shared"]),
  st("Disable a route", "xuni", "x-route", "Read the call checks, then click Disable route.", ACT["x-route"]["b"] + " Every model, tool, MCP server and agent-to-agent (A2A) call goes through the shared Gateway: identity, tool signature, policy, model route, budget, guardrails.",
     tab="enforce", done=XD),
  st("Revoke a credential", "xuni", "x-revoke", "Click Revoke credential.", ACT["x-revoke"]["b"], tab="enforce", done=XD + ["x-route"]),
  st("Pause one use case", "xuni", "x-pause-ok", "Fill the reason and duration, then click Pause traffic.", ACT["x-pause-ok"]["b"],
     tab="enforce", done=XD + ["x-route", "x-revoke"], m="pause", ax=("governed", 3),
     ho=(None, "Control's interventions are applied. The Executor never changes policies, catalogs or limits.")),
 ],
 "executor:sp": [
  st("Pinned spoke bundles", "xov", "nav:xspoke", "Read the bundle versions the gate pins per spoke, then click Execute spoke in the menu.",
     "The Overview shows, per spoke, the bundle versions the gate pins. Each spoke bundle is KMS-signed; it inherits hub v6 and only adds rules that do not contradict it.", done=XD),
  st("Load spoke policies", "xspoke", "x-spol", "Check each spoke's bundle, then click Load spoke policies.", ACT["x-spol"]["b"], done=XD),
  st("Check the spokes are enforced", "xspoke", "nav:lifecycle", "Check that every spoke shows Enforced, then click Deploy lifecycle in the menu.",
     "Spoke policies, guardrails and shared services are loaded into AgentCore Policy, Bedrock Guardrails and the shared Gateway, never edited here. Each spoke MCP server (for example claims-mcp) is attached as a Gateway target for that spoke only. Spoke interventions apply the same way as for the hub.",
     done=XD + ["x-spol"], ho=(None, "The shared platform runs hub v6 and every spoke bundle. Approved use cases can now be deployed.")),
 ],
 "executor:e2": [
  st("Prepare the exact plan", "lifecycle", "x-prepare", "Click Prepare deployment.", ACT["x-prepare"]["b"], tab="nominated", done=XD, ax=("exec", 1)),
  st("IAM analysis in the preflight", "lifecycle", "ag-iam-x", "Read the IAM Review agent's explanation of the preflight's Access Analyzer findings, then click Apply.", ACT["ag-iam-x"]["b"], tab="nominated", done=XD + XE[:1],
     ag=("iam", "The read-only preflight ran the IAM analysis on the plan: ValidatePolicy and CheckNoNewAccess passed. External access: the hook-up role trusts an account outside the organization. Draft fix: limit the trust policy to the AIGP account. The plan cannot be approved until the checks pass.")),
  st("Check plan against bundles", "lifecycle", "x-gate", "Click Check plan against bundle.", ACT["x-gate"]["b"], tab="nominated", done=XD + XE[:2]),
  st("When the gate refuses", "lifecycle", "ag-plan", "Read the refusal and the Deployment Planning agent's draft fix, then click Apply.", ACT["ag-plan"]["b"], tab="nominated", done=XD + XE[:3],
     ag=("plan", "The deployment parameters add a fallback model route called from us-east-1. Hub v6 and spoke v2 allow calls from us-west-2 only, and DynamoDB state has no approved use-case KMS key. Draft fix: drop the route, keep us-west-2 only, and encrypt the state with alias/onboarding-agent-data. The gate refuses the plan as it is.")),
  st("Remove the deviation", "lifecycle", "x-gate-ok", "Click Remove the deviation and re-check.",
     "The deployment parameters add a fallback model route called from us-east-1. Hub v6 and spoke v2 allow calls from us-west-2 only, and DynamoDB state has no approved use-case KMS key. The gate refused the plan with an AIGP refusal: a short reason, a docs link and the request id. The Executor cannot widen a bundle; only Control can. " + ACT["x-gate-ok"]["b"],
     tab="nominated", done=XD + XE[:4]),
  st("Check readiness and effects", "lifecycle", "x-ready", "Click Readiness checks and read what will change.", ACT["x-ready"]["b"], tab="nominated", done=XD + XE[:5]),
  st("Approve the exact plan", "lifecycle", "x-approve", "You are signed in as kim, a second Executor: lee prepared this plan and cannot approve it. Click Approve exact plan.",
     ACT["x-approve"]["b"] + " Only a Control-approved release that matches the bundles can be approved.",
     tab="nominated", done=XD + XE[:6], ax=("exec", 2), u="kim", ho=(None, f"The dev stage window ({WINDOW_H['demo']} h in demo, {WINDOW_H['production']} h in production) starts now. The hook-up flow runs inside it.")),
  st("Hook-up: one flow per stage", "lifecycle", "x-apply", "Read the stages and the flow, then click Run the hook-up flow.", ACT["x-apply"]["b"], tab="apply", done=XD + XE),
  st("Promote", "lifecycle", "x-execute", "Click Promote.", "CD is in Execution: the per-stage hook-up flow and this promotion. " + ACT["x-execute"]["b"], tab="apply", done=XD + XP[:-1], ax=("exec", 3)),
  st("Follow the timeline and proof", "lifecycle", "cab:lineage", "Read the timeline, then open the Lineage cabinet on the right edge.",
     "Registered, Prepared, Approved, Hooked up, Promoted, Verified. Verified means evidence matched; only a current runtime observation shows the agent is running now.", tab="executing", done=XD + XP),
  st("Roll back a release", "lifecycle", "x-rollback", "Click Roll back to 1.3.0.", ACT["x-rollback"]["b"], tab="executing", done=XD + XP),
  st("Retire a nomination", "lifecycle", "x-retire", "On Retiring, click Apply nomination retirement.", ACT["x-retire"]["b"], tab="retiring", done=XD + XP + ["x-rollback"]),
  st("Wire telemetry to the sinks", "lifecycle", "x-wire", "On Observability wiring, click Wire telemetry.", ACT["x-wire"]["b"], tab="observe", done=XD + XP + ["x-rollback", "x-retire"],
     ho=(None, "Lifecycle stays with Execution. Control defines and approves; it does not run the lifecycle.")),
 ],
 "executor:dw": [
  st("Retry a failed run", "temporal", "x-wf-retry", "Find the failed run, then click Retry.", ACT["x-wf-retry"]["b"], done=XD + XP),
  st("Cancel a run", "temporal", "x-wf-cancel", "Click Cancel for onboarding-agent/a19.", ACT["x-wf-cancel"]["b"], done=XD + XP + ["x-wf-retry"]),
  st("Drain new starts", "temporal", "x-wf-drain", "Click Drain new starts for retail-banking (Step Functions).", ACT["x-wf-drain"]["b"], done=XD + XP + ["x-wf-retry", "x-wf-cancel"],
     ho=(None, "Runs waiting for a human go to Observe › Human review.")),
 ],
 "executor:ob": [  # #822: the old Observer journey, now an Execute sub-journey
  st("Open Platform view", "assistant", "nav:platform", "Read the answers, then click Platform view in the menu.", AS_W, ax=("console", 1)),
  st("Platform view", "platform", "o-health", "Read the top-line summary, then click CloudWatch.", ACT["o-health"]["b"]),
  st("Logs and traces", "logs", "o-trace", "Read the latest log lines and trace rows, then click X-Ray.", ACT["o-trace"]["b"], done=["o-health"]),
  st("Agent sessions", "logs", "o-acobs", "Click AgentCore Observability to see the agent sessions and spans.", ACT["o-acobs"]["b"], done=["o-health", "o-trace"]),
  st("Cost", "cost", "o-cost", "Read the spend, then click Cost Explorer.", ACT["o-cost"]["b"], done=["o-health", "o-trace"]),
  st("Quality", "quality", "o-quality", "Read the scores against the bar, then click AgentCore Observability.", ACT["o-quality"]["b"], done=["o-health", "o-trace", "o-cost"]),
  st("A task arrives", "hitl", "h-open", "A run asks for a human. Click Open the task.", ACT["h-open"]["b"], done=["o-health", "o-trace", "o-cost", "o-quality"]),
  st("Human review", "hitl", "h-approve", "Read the run waiting for a human, then click Approve.", ACT["h-approve"]["b"], done=["o-health", "o-trace", "o-cost", "o-quality", "h-open"]),
  st("Investigate with an agent", "findings", "ag-triage", "Read the Observability Triage agent's draft, then click Apply.", ACT["ag-triage"]["b"], done=["o-health", "o-trace", "o-cost", "o-quality"],
     ag=("triage", "onboarding-agent: 41 retries on doc-search in the last hour, and cost per request up 3x. AWS DevOps Agent root cause: the retry rule is too loose for this tool. Draft finding for the Platform Controller.")),
  st("Raise a finding", "findings", "o-raise", "Check the draft finding, then click Raise finding.", ACT["o-raise"]["b"], done=["o-health", "o-trace", "o-cost", "o-quality", "ag-triage"],
     ho=(None, "Your finding is with the Platform Controller and the Executor.")),
 ],
 "superuser": [
  st("See every menu", "assistant", "nav:users", "Read the answers, then click Users in the menu.", "Super user (console-superuser) sees every persona menu. Each action still needs its own grant, and every action is recorded.", ax=("console", 1)),
 ],
}

# One assistant agent per persona (v5). Example questions and answers, scoped to the persona and its scopes.
ASSIST = {
 "admin": ("Owner (platform) assistant", "all users · all scopes", [
   ("Who controls the Retail Banking scope?", "Retail Banking has a spoke Controller line: raj@example.com. The universal (hub) Controller, ana@example.com, controls everything, including Retail Banking."),
   ("Can I connect Okta for sign-in?", "Okta is listed as To be implemented. Cognito is the connected provider. I can draft a request for the platform team; I cannot connect a provider."),
   ("Which users have not signed in for 90 days?", "One: raj-old@example.com (Builder, Payments). Proposal: disable the user. You decide on the Users screen.")]),
 "controller": ("Control assistant", "hub · all spokes", [
   ("Which controls apply to Retail Banking?", "All " + str(len(CTLS)) + " hub v6 controls, plus 5 spoke additions in retail-banking v2: step-up sign-in for account data, no customer data to model-b, a USD 2,000 / day budget (throttle at 90%), the claims-mask interceptor after the hub interceptors, and PII redaction in memory. None contradicts the hub."),
   ("What is waiting for my approval?", "Candidate onboarding-agent 1.4.0 (Retail Banking) and a spoke rule change from Payments. The Evidence Review agent has a draft for the candidate; the decision is yours."),
   ("What happens if I tighten the timeout?", "Enforce publishes hub v7. The Build Review agent re-checks 3 open use cases, and the Deployment Planning agent drafts update plans for 7 running ones for the Executor to approve.")]),
 "builder": ("Build assistant", "spoke Retail Banking · onboarding-agent", [
   ("Why did my build fail?", "The gate refused commit 4f2a9c1: tracing is not bound to the approved sink (hub: sinks), and doc-search has no contract test (hub: AIGP best practices). Proposal: bind OpenTelemetry to the approved sink and add the contract test. You change the code in your repository."),
   ("Which models can I use?", "In Retail Banking: model-a (us.anthropic.claude-haiku-5-5, primary) and model-b (us.anthropic.claude-opus-5-5, fallback), both called from us-west-2. model-b must not receive customer data (spoke addition). model-c is allowed for public product documents only."),
   ("What proofs does Control want for tier 2?", "Contract tests for every tool, the tier 2 evaluation at 0.85 or higher, an AWS Security Agent review with no high findings, and a budget binding.")]),
 "executor": ("Execute assistant", "all spokes · dev and prod", [
   ("What changed in hub v6?", "Budgets and resilience: the tool timeout went from 30 s to 20 s. The gate pins v6 now. The Deployment Planning agent drafted update plans for 7 use cases; each needs an approval from an Executor who did not prepare it."),
   ("Why was my plan refused?", "The plan adds a fallback route to model-a called from us-east-1. Hub v6 allows calls from us-west-2 only. The refusal carries a reason, a docs link and the request id. Proposal: remove the route from the deployment parameters and prepare again. Only Control can widen the bundle."),
   ("Is anything paused?", "No. The last pause was onboarding-agent for incident-1234; it expired 2 days ago."),
   ("What waits for my review?", "One run: onboarding-agent refund approval (hitl:7c1), waiting 12 minutes. You can approve, reject or escalate it in Human review.")]),
}

def step_of(jk, hot):
    return next(i for i, s in enumerate(J[jk]) if s["hot"] == hot)

# ---------------------------------------------------------------- static HTML parts
def chip(kind, text):
    return f'<span class="chip {kind}">{text}</span>'

ROLE_TABLE = [
 ("Admin", "admin", "none (Cognito, outside the Console)",
  chip("tgt", "🎯") + " Outside the planes: runs the Console. Users and access screen: sign-in, users, personas, scopes, settings (P7). Today users are managed in Cognito.",
  "n/a", "n/a"),
 ("Platform Controller", "controller", "<code>console-admin</code>",
  chip("part", "🟡") + " Profiles: save universal controls; Create draft → Resolve effective → Run simulation → Activate. " + chip("lack", "❌") + " No version history, impact or rollback screen, although the APIs exist. " + chip("tgt", "🎯") + " C1 hub setup (identity, models, tools (retrieval included), MCP servers, memory, storage, sinks, policies, budgets, quality bars, security standards) and the signed hub bundle; C2 spoke setup (Cognito groups, Console-enforced scope) and spoke bundles (P11, to be built: CTL-2); C3 candidate review, approve and register (P1), evidence approval.",
  chip("ok", "✅") + " No Build access: no <code>build:read</code>, so Build reads are denied (separation of duties, by design: <code>roles.json</code> CON-1).",
  chip("ok", "✅") + " No Execute access: no <code>execute:read</code>; Execute reads, Prepare and Approve are denied (<code>hosted-e2e/journey.spec.ts:58-75</code>)."),
 ("Builder", "builder", "<code>console-builder</code>",
  chip("ok", "✅") + " Sees the locked \"Universal controls (locked)\" panel; cannot change them. Sets the required evaluations today (gap 5).",
  chip("part", "🟡") + " Full compose → validate → CI → nominate path. " + chip("lack", "❌") + " <code>api.testSystem</code> is never called (gap 25); 🎯 fix: a \"Check composition\" button. " + chip("tgt", "🎯") + " Creates a use case, reads hub and spoke rules (view only), links the repo, gets Build Review agent findings (P12, to be built: BLD-4), proves, packages signed artifacts. No coding. " + chip("lack", "❌") + " Hand-off: \"Nominate for execution\" goes straight to an Executor; " + chip("tgt", "🎯") + " submits to Control with conformance evidence.",
  chip("ok", "✅") + " Cannot approve or deploy (by design)."),
 ("Executor", "executor", "<code>console-operator</code>",
  "Cannot change policies, catalogs or limits; no <code>control:read</code>.",
  "n/a",
  chip("part", "🟡") + " Prepare → Approve exact plan → Execute approved plan → verification evidence; Retire a nomination. " + chip("tgt", "🎯") + " E1 shared platform and hub and spoke policies; E2 hook-up, dedicated services, the gate refuses a plan that deviates from the bundles (P10), roll back; E3 enforce and apply Control's interventions; E4 populate the observability plane (P13, to be built: OBS-1). " + chip("lack", "❌") + " The preparer can approve (gap 8). <code>console-operator</code> holds <code>execute:resilience</code>. Human review: Approve / Reject / Escalate; needs a configured adopter resolver."),
 ("Super user", "superuser", "<code>console-superuser</code>. History: <code>console-observer</code> and <code>console-viewer</code> were removed in #822; their reads moved to Execute (<code>console-operator</code>)",
  chip("ok", "✅") + " Sees every Control screen; each action still needs its own grant.",
  chip("ok", "✅") + " Sees every Build screen; each action still needs its own grant.",
  chip("ok", "✅") + " Sees every Execute screen, the platform-wide views included; each action still needs its own grant."),
]

def role_table():
    rows = "".join(
        f'<tr><th scope="row">{n}<br><span class="con-mu">today: {t}</span><br><button type="button" class="con-link" data-con-walk="{k}">Walk this journey</button></th>'
        f'<td>{c}</td><td>{b}</td><td>{x}</td></tr>' for n, k, t, c, b, x in ROLE_TABLE)
    return ('<div class="con-tw"><table class="con-roles"><caption class="cap">Five personas (owner-approved). Today\'s roles come from the hosted role table '
            '(<code>roles.json</code>): <code>console-admin</code> (Control), <code>console-builder</code> (Build), <code>console-operator</code> (Execute), '
            '<code>console-identity-admin</code> (Owner (platform)) and <code>console-superuser</code> (Super user). The shared pool adds '
            '<code>aigp-console-sandbox-operator</code>. There is no Monitor role.</caption>'
            '<thead><tr><th scope="col">Persona</th><th scope="col"><span class="con-pl ctl"></span>Control plane</th>'
            '<th scope="col"><span class="con-pl bld"></span>Build plane</th><th scope="col"><span class="con-pl exe"></span>Execution plane</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')

def persona_table():
    """Target access by persona: group -> grants -> menu, from ROLES (the Personas landing button opens it)."""
    names = dict(re.findall(r"(\w+):'([^']*)'", re.search(r"var NAMES=\{([^}]*)\}", JS).group(1)))
    rows = "".join(
        f'<tr><th scope="row">{E(r["name"])}</th><td><code>{E(r["group"])}</code></td>'
        f'<td>{" ".join(f"<code>{E(g)}</code>" for g in r["grants"]) or "none: runs the Console, outside the planes"}</td>'
        f'<td>{E(" · ".join(names.get(k, k) for k in r["menu"][0][2]))}</td></tr>' for r in ROLES.values() if r.get("menu"))
    return ('<div class="con-tw"><table class="con-roles"><caption class="cap">Each persona is one Cognito group in the existing AIGP pool. '
            'The group maps to server-owned grants, and the Console builds the menu from them. Separation of duties: the Executor who '
            'prepares a plan cannot approve it; a second Executor does.</caption>'
            '<thead><tr><th scope="col">Persona</th><th scope="col">Cognito group</th><th scope="col">Grants</th><th scope="col">Menu</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>')

def ag_text(s):
    return f' <i>{E(AGENTS[s["ag"][0]]["name"])} proposes:</i> {E(s["ag"][1])}' if s["ag"] else ""

def jkeys(k):
    return [(f"{k}:{c}", n) for c, n in SUBS[k]] if k in SUBS else [(k, "")]

def journeys_text():
    out = []
    for k, sub in ((jk, n) for p in PERSONAS for jk, n in jkeys(p)):
        li = "".join(
            f'<li><b>{E(s["title"])}</b>. {E(how(s["d"]))} <span class="con-mu">{E(how(s["w"]))}</span>'
            f'{ag_text(s)}</li>' for s in J[k])
        out.append(f'<h4>{ROLES[k.split(":")[0]]["name"]}{" · " + sub if sub else ""}</h4><ol>{li}</ol>')
    return "".join(out)

DVP = [
 ("Deployment approval", "KMS-signed proof, same path as prod (v15, v23); today's unsigned digest (<code>issuer:aigp-demo-unsigned</code>, item D) is a defect", "KMS-signed proof (<code>KmsApprovalIssuer</code>)",
  chip("lack", "❌") + " Same screen. The proof type is not shown.", "Proof type in Execute lineage (gap 24)", "<code>demo_mode.py</code> <code>DemoApprovalIssuer</code>; <code>work.py:235-236</code>; <code>Execution.tsx:406-408</code>"),
 ("Profile banner", "n/a", "n/a", chip("tgt", "🎯") + " No banner exists (gap 24).", "Mock-up (e): demo banner over the top bar", "no hardening reference in <code>src/</code>"),
 ("Log retention", "7 days", "30 days", chip("lack", "❌") + " Not shown. \"Workspace maintenance\" archives unused board entries; it is not log retention and is the same in both.", "Stated in the banner", "item C; <code>WorkspaceActivity.tsx:67-110</code>"),
 ("Data on teardown", "Deleted", "Retained", chip("lack", "❌") + " Not shown.", "Stated in the banner", "item A"),
 ("Onboarding provenance", "KMS + DSSE/SLSA (v23); today's HMAC demo key (item 4) is a defect", "KMS + DSSE/SLSA", chip("lack", "❌") + " Same screen, and hidden from standard roles anyway.", "unchanged in this design", "item 4"),
 ("Durable workflows", "Same in both", "Same in both", "n/a: the menu item needs a <code>temporal:read</code> grant, and native data needs <code>AIGP_CONSOLE_TEMPORAL_FACTORY</code>. Neither depends on the profile.", "Executor gets <code>temporal:read</code> (CON-1, owner Q5)", "<code>EnterpriseShell.tsx:44</code>; <code>temporal_connections.py:155-157</code>"),
 ("Top-bar label", "\"Local development\" or \"Console {version}\"", "Same", "n/a: this follows the sign-in mode (<code>development</code> vs <code>oidc</code>), not the profile.", "unchanged", "<code>EnterpriseShell.tsx:244</code>"),
]

def dvp_table():
    rows = "".join(f'<tr><th scope="row">{a}</th><td>{d}</td><td>{p}</td><td>{s}</td><td>{t}</td><td class="con-ev">{e}</td></tr>' for a, d, p, s, t, e in DVP)
    return ('<div class="con-tw"><table class="con-dvp"><thead><tr><th scope="col">Area</th><th scope="col">Demo profile</th>'
            '<th scope="col">Production profile</th><th scope="col">What the user sees today</th><th scope="col">🎯 Target on screen</th>'
            f'<th scope="col">Evidence</th></tr></thead><tbody>{rows}</tbody></table></div>')

# v28: the ten key screens, each rendered from its guided step in the profile it shows (demo or production).
_D, _P = "demo", "production"
MOCKS = [
 ("Admin", "Console settings", "The profile is read only (from the profile file); retention and branding are saved to Parameter Store.", _D, f"admin::{step_of('admin', 'adm-set')}"),
 ("Platform Controller", "Hub guardrails", "Demo: off by default, and Control can turn them on per hub or spoke.", _D, f"controller:c1:{step_of('controller:c1', 'tab:interceptors')}"),
 ("Platform Controller", "Hub guardrails", "Production: on by default, pinned on every model route.", _P, f"controller:c1:{step_of('controller:c1', 'tab:interceptors')}"),
 ("Platform Controller", "Spoke contradiction check", "The deterministic check fails; the Contradiction Check agent explains and drafts a fix. It never applies.", _P, f"controller:c2:{step_of('controller:c2', 'ag-spoke')}"),
 ("Builder", "IAM analysis", "Demo: advisory findings are report-only; a hub-denied action, a validation error or a missing permissions boundary still blocks. The IAM Review agent explains the findings and drafts the fix.", _D, f"builder::{step_of('builder', 'ag-iam-b')}"),
 ("Builder", "Package and keys", "Production: key rotation on, and the full release chain.", _P, f"builder::{step_of('builder', 'b-package')}"),
 ("Executor", "Deployment gate refusal", "The Deployment Planning agent drafts the fix for a plan the gate refuses; the Executor applies it.", _D, f"executor:e2:{step_of('executor:e2', 'ag-plan')}"),
 ("Executor", "Enforce every call", "Demo: policy engine LOG_ONLY, guardrails off by default. Interventions: disable route, revoke credential, pause.", _D, f"executor:e1:{step_of('executor:e1', 'x-route')}"),
 ("Executor", "Approve the exact plan", "Production: a second Executor approves; the 4 h stage window starts.", _P, f"executor:e2:{step_of('executor:e2', 'x-approve')}"),
 ("Executor", "Human review", "A task arrives from a running use case; the Executor approves, rejects or escalates it.", _D, f"executor:ob:{step_of('executor:ob', 'h-approve')}"),
]

def mocks_list():
    # The JS fills each .con-gv with the real shell() render for its preset and profile; the card scales it down.
    def card(who, t, d, pr, go):
        pl = "Production" if pr == _P else "Demo"
        return (f'<figure class="con-gc"><div class="con-gv" data-con-snap="{go}" data-con-prof="{pr}" aria-hidden="true" inert></div>'
                f'<figcaption><b>{E(who)}: {E(t)} · {pl}</b><span class="con-mu">{E(d)}</span>'
                f'<button type="button" class="con-btn" data-con-mock="{go}" data-con-prof="{pr}">Open in the prototype ({pl.lower()})</button></figcaption></figure>')
    return f'<h4 class="con-gh">Ten key screens, demo and production</h4><div class="con-gal">{"".join(card(*m) for m in MOCKS)}</div>'

NAV_BA = '''<div class="con-ba" aria-label="Navigation before and after">
<div><h4>Current</h4><ul><li class="g">Start and inspect</li><li>Welcome</li><li>Dashboards</li><li class="g">Govern and build</li><li>Control</li><li>Application onboarding</li><li>Blueprint catalogue</li><li>Build</li><li class="g">Operate</li><li>Execute</li><li>Durable workflows</li><li>Observability</li><li>Human review <span class="con-mu">(drawn in Control violet)</span></li><li class="g">Platform library</li><li>Releases</li></ul></div>
<div class="con-arrow" aria-hidden="true">→</div>
<div><h4>🎯 Target (v5 and v6 menus, per persona)</h4><ul><li class="g">Everyone</li><li>Assistant</li><li class="g">Owner (platform)</li><li>Users</li><li>Personas and scopes</li><li>Identity providers</li><li>Settings</li><li class="g ctl">Control</li><li>Overview</li><li>Universal controls</li><li>Spoke controls</li><li>Registry</li><li>Candidate reviews</li><li class="g bld">Build</li><li>My use cases</li><li>Onboard a build</li><li>Releases</li><li class="g exe">Execute</li><li>Overview</li><li>Execute universal</li><li>Execute spoke</li><li>Deploy lifecycle</li><li>Durable workflows</li><li class="g obs">Execute › Observe</li><li>Platform view</li><li>Logs and traces</li><li>Cost</li><li>Quality</li><li>Human review</li><li>Findings</li></ul><p class="con-mu">Each persona sees only its own sections. Application onboarding is split into Builder › Onboard a build and Executor › Deploy lifecycle; Human review moves to Execute › Observe; Dashboards and Observability merge into Platform view and Logs and traces.</p></div>
</div>'''

CSS = r'''
#tab-console{--c-ink:#232f3e;--c-or:#ff9900;--c-ctl:#6741ae;--c-bld:#006b70;--c-exe:#9f4c08;--c-fl:#414d5c;--c-bd:#d5dbdb;--c-mu:#414d5c;--c-lk:#0972d3;--c-bg:#f2f3f3;--c-tg:#034b8c}
#tab-console td,#tab-console th{width:auto}
#tab-console .con-pv{display:flex;flex-wrap:wrap;gap:4px 14px;align-items:baseline;margin:8px 0;font-size:12px;color:var(--c-mu)}
#tab-console .con-pv b{color:var(--c-ink);font-weight:600}
#tab-console .con-agt{margin:4px 0 0;font-size:12px;color:var(--c-mu)}
#tab-console .con-sw{display:inline-flex;align-items:center;gap:8px;margin:8px 12px 0 0;padding:4px 10px 4px 4px;border:1px solid var(--c-bd);border-radius:999px;background:#fff;font:inherit;font-size:13px;color:var(--c-ink);cursor:pointer}
#tab-console .con-sw i{position:relative;width:28px;height:16px;border-radius:8px;background:#8d99a8;transition:background .15s ease-out}
#tab-console .con-sw i:after{content:"";position:absolute;top:2px;left:2px;width:12px;height:12px;border-radius:50%;background:#fff;transition:transform .15s ease-out}
#tab-console .con-sw[aria-checked=true] i{background:var(--c-bld)}
#tab-console .con-sw[aria-checked=true] i:after{transform:translateX(12px)}
#tab-console .con-sw:focus-visible{outline:2px solid var(--c-lk);outline-offset:2px}
#tab-console>.lede{font-size:15px;color:var(--c-mu);margin:0 0 16px;max-width:68ch}#tab-console>.lede b{color:#161d26}
.con-via{display:block;font-weight:600;color:var(--c-tg);margin-bottom:2px}
.con-acs{display:flex;flex-wrap:wrap;align-items:baseline;gap:4px 14px;font-size:13px;margin:0 0 10px;padding:8px 12px;border:1px solid #e9ebed;border-radius:8px;background:#fafafa}
.con-acs .con-acc{margin:0;flex:1 1 320px}.con-acs .con-grants{margin:0}.con-acs details>summary{cursor:pointer;color:var(--c-lk)}
.con-mkb{margin-left:auto}
.con-shot>.con-frame{max-height:560px;overflow:auto}
@media (max-width:600px){.con-shot>.con-frame{max-height:620px}}
.con-gh{margin:4px 0 10px;font-size:15px}
.con-gal{display:grid;grid-template-columns:minmax(0,1fr);gap:16px;margin:0 0 20px}
.con-gc{margin:0;border:1px solid #d5dbdb;border-radius:10px;overflow:hidden;background:#fff}
.con-gv{position:relative;height:250px;overflow:hidden;border-bottom:1px solid #e9ebed;background:#f2f3f3;pointer-events:none}
.con-gv>.con-frame{position:absolute;left:0;top:0;width:1000px;transform-origin:0 0;transform:scale(.42)}
/* gallery frames are always 1000px wide: keep the desktop layout at every viewport */
.con-gv .con-body,.con-gv .con-body.navon,.con-gv .con-body.nonav{grid-template-columns:186px minmax(0,1fr) 34px}.con-gv .con-side,.con-gv .con-body.navon .con-side{display:block;grid-column:auto}
.con-gc figcaption{display:flex;flex-direction:column;align-items:flex-start;gap:6px;padding:10px 12px;font-size:13px}
.con-dl{display:flex;flex-wrap:wrap;gap:6px 24px;margin:20px 0 0;font-size:13.5px}
@media print{#tab-console .drawer-src{display:block!important}}
#tab-console .con-mu{color:var(--c-mu)}
#tab-console .con-tw{overflow-x:auto}
#tab-console ::selection{background:#ffe0a8}
.con-lede{font-size:15px;color:var(--c-mu);margin:0 0 20px;max-width:68ch;line-height:1.55}
.con-lede b{color:#161d26}
.con-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
/* calm control row */
.con-ctl{display:flex;flex-wrap:wrap;gap:12px 20px;align-items:center;margin:0 0 20px}
.con-who{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.con-lbl{font-size:13px;color:var(--c-mu)}
.con-seg{display:inline-flex;gap:2px;padding:3px;border-radius:10px;background:#f2f3f3}
.con-seg button{font:inherit;font-size:13.5px;padding:5px 14px;border:0;border-radius:8px;background:transparent;color:#414d5c;cursor:pointer}
.con-seg button[aria-pressed=true]{background:#fff;color:#161d26;font-weight:600;box-shadow:0 1px 3px rgba(0,7,22,.14)}
.con-seg button:hover:not([aria-pressed=true]){color:#161d26}
.con-set{position:relative;margin-left:auto}
.con-set>summary{cursor:pointer;font-size:13px;color:var(--c-lk);padding:6px 4px;list-style:none;border-radius:6px}
.con-set>summary::-webkit-details-marker{display:none}
.con-set>summary::after{content:"";display:inline-block;width:5px;height:5px;margin-left:8px;border-right:1.5px solid currentColor;border-bottom:1.5px solid currentColor;transform:translateY(-3px) rotate(45deg)}
.con-setp{position:absolute;right:0;top:calc(100% + 6px);z-index:20;background:#fff;border:1px solid var(--c-bd);border-radius:10px;box-shadow:0 6px 20px rgba(0,7,22,.14);padding:16px;display:flex;flex-direction:column;gap:14px;min-width:300px}
.con-setp>span{display:flex;flex-direction:column;gap:6px}
.con-setp p{margin:0;font-size:12px}
/* the journey canvas */
.con-wrap{display:grid;grid-template-columns:minmax(0,1fr);gap:24px;align-items:start}
.con-wrap.pan{grid-template-columns:minmax(0,1fr) 360px}
.con-canvas{min-width:0;display:flex;flex-direction:column;gap:16px}
.con-rail{display:flex;list-style:none;margin:0;padding:0;align-items:center}
.con-rail li{flex:1 1 0;display:flex;align-items:center;min-width:0}
.con-rail li:last-child{flex:0 0 auto}
.con-rail li:not(:last-child)::after{content:"";flex:1;height:2px;background:#d5dbdb;margin:0 3px;border-radius:1px}
.con-rail li.done:not(:last-child)::after{background:var(--c-lk)}
.con-rail button{all:unset;box-sizing:border-box;flex:none;width:26px;height:26px;border-radius:50%;display:grid;place-items:center;font-size:11.5px;font-weight:700;color:#5f6b7a;background:#fff;border:1.5px solid #c6c6cd;cursor:pointer;font-variant-numeric:tabular-nums;transition:background .2s,border-color .2s}
.con-rail button:hover{border-color:var(--c-lk);color:var(--c-lk)}
.con-rail li.done button{background:#f2f8fd;border-color:var(--c-lk);color:var(--c-lk)}
.con-rail li.cur button{background:var(--c-lk);border-color:var(--c-lk);color:#fff;box-shadow:0 0 0 4px #d3e6f9}
.con-rail li.tg button{border-style:dashed}
.con-rail li.tg.done button,.con-rail li.tg.cur button{border-style:solid}
.con-rail button:focus-visible{outline:2px solid var(--c-lk);outline-offset:3px}
.con-pos{font-size:13px;color:var(--c-mu);margin:-6px 0 0;font-variant-numeric:tabular-nums}
.con-mk{font-size:11.5px;color:var(--c-tg);background:#f2f8fd;border-radius:6px;padding:1px 7px;margin-left:8px;white-space:nowrap;font-weight:600}
/* event-card timeline */
.con-feed{list-style:none;margin:0;padding:0 0 0 18px;position:relative;display:flex;flex-direction:column;gap:6px}
.con-feed::before{content:"";position:absolute;left:5px;top:10px;bottom:10px;width:2px;background:#e9ebed}
.con-e{position:relative}
.con-e::before{content:"";position:absolute;left:-17px;top:13px;width:10px;height:10px;border-radius:50%;background:#fff;border:2px solid var(--c-pc,#8c8c94)}
.con-e[data-p=control]{--c-pc:var(--c-ctl);--c-ps:#f1ebfb}.con-e[data-p=build]{--c-pc:var(--c-bld);--c-ps:#e9f5f5}.con-e[data-p=execute]{--c-pc:var(--c-exe);--c-ps:#fff2e5}.con-e[data-p=fleet],.con-e[data-p=releases]{--c-pc:#165da4;--c-ps:#eaf2fc}
.con-eh{all:unset;box-sizing:border-box;display:flex;gap:10px;align-items:baseline;width:100%;padding:8px 12px;border-radius:8px;background:#fff;border:1px solid #e9ebed;cursor:pointer;font-size:13.5px;line-height:1.4}
.con-eh:hover{border-color:#c6c6cd}
.con-eh:focus-visible{outline:2px solid var(--c-lk);outline-offset:2px}
.con-tag{flex:none;font-size:11px;font-weight:700;color:var(--c-pc,#414d5c);background:var(--c-ps,#f2f3f3);border-radius:5px;padding:1px 7px}
.con-et{flex:1;min-width:0;color:#161d26}
.con-en{flex:none;font-size:12px;color:var(--c-mu);font-variant-numeric:tabular-nums}
.con-eb{padding:8px 12px 4px;font-size:13px;color:#414d5c;max-width:72ch}
.con-eb p{margin:0 0 6px}
.con-ho{display:flex;gap:10px;align-items:baseline;padding:8px 12px;border-radius:8px;border:1px dashed #a6c3e5;background:#f8fbfe;font-size:13px;color:#033160}
.con-ho b{flex:none}
.con-older{all:unset;cursor:pointer;font-size:12.5px;color:var(--c-lk);padding:2px 0 4px}
.con-older:focus-visible{outline:2px solid var(--c-lk);outline-offset:2px}
/* the current step */
.con-pager{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:10px 0 0;padding:8px 0;border-top:1px solid #e9ebed}.con-pg{font:inherit;font-size:13px;padding:6px 14px;border:1px solid #d5dbdb;border-radius:16px;background:#fff;cursor:pointer;color:#0972d3}.con-pg:hover{border-color:#0972d3}.con-pg:disabled{opacity:.4;cursor:default}.con-pg:focus-visible{outline:2px solid #0972d3;outline-offset:2px}.con-pgn{font-size:12px;color:#5f6b7a}@media print{.con-pager{display:none}}
.con-now{border:1px solid #d5dbdb;border-radius:12px;background:#fff;box-shadow:0 1px 3px rgba(0,7,22,.08);overflow:hidden}
.con-nowh{display:flex;flex-wrap:wrap;gap:12px 24px;align-items:center;padding:18px 20px}
.con-nowt{flex:1 1 320px;min-width:0}
#tab-console .con-nowt h3{margin:0;font-size:19px;line-height:1.3;text-wrap:balance}
.con-nowt p{margin:6px 0 0;font-size:14px;color:#414d5c;max-width:68ch;line-height:1.5}
.con-nowa{display:flex;gap:14px;align-items:center;flex-wrap:wrap}
.con-btn{font:inherit;font-size:14px;font-weight:700;padding:7px 18px;border-radius:20px;border:2px solid var(--c-lk);background:#fff;color:var(--c-lk);cursor:pointer}
.con-btn.p{background:var(--c-lk);color:#fff}
.con-btn.p:hover{background:#033160;border-color:#033160}
.con-btn:disabled{opacity:.45;cursor:default}
.con-btn:focus-visible,.con-seg button:focus-visible,.con-link:focus-visible,.con-set>summary:focus-visible{outline:2px solid var(--c-lk);outline-offset:2px}
.con-link{all:unset;color:var(--c-lk);cursor:pointer;font-size:13px;text-decoration:underline;text-underline-offset:3px;text-decoration-color:#a6c3e5}
.con-link:hover{text-decoration-color:currentColor}
.con-quiet{padding:0 20px 14px;font-size:13px;color:#414d5c}
.con-quiet p{margin:0 0 6px}
#tab-console .con-now{padding:0;margin:0}
#tab-console .con-start{padding:28px 24px;margin:0}
.con-shot{border-top:1px solid #e9ebed;background:#f8f9f9;padding:16px}
.con-start{border:1px solid #d5dbdb;border-radius:12px;background:#fff;padding:28px 24px;display:flex;flex-direction:column;gap:12px;align-items:flex-start}
#tab-console .con-start h3{margin:0;font-size:20px}
.con-start p{margin:0;color:#414d5c;font-size:14px;max-width:62ch;line-height:1.5}
.con-start .con-nowa{margin-top:6px}
.con-grants{font-size:12.5px}
.con-grants summary{cursor:pointer;color:var(--c-lk)}
.con-grants code{font-size:11.5px;background:#f2f3f3;border-radius:4px;padding:1px 5px;margin:4px 4px 0 0;display:inline-block}
.con-grants code.add{background:#eaf2fc;color:var(--c-tg)}
.con-grants p{margin:6px 0 0}
.con-explore{font-size:13px;color:var(--c-mu);margin:0}
.con-explain{border:1px solid var(--c-bd);border-radius:8px;padding:10px 12px;font-size:13px;background:#fff;margin:0 20px 14px}
.con-explain p{margin:0 0 4px}
/* the side panel: Logical / Technical */
.con-panel{position:sticky;top:12px;max-height:calc(100vh - 24px);overflow:auto;background:#fff;border:1px solid #d5dbdb;border-radius:12px;box-shadow:0 4px 16px rgba(0,7,22,.10);padding:16px 18px;font-size:13px}
.con-panel[hidden]{display:none}
.con-panel header{display:flex;justify-content:space-between;align-items:flex-start;gap:8px;margin-bottom:12px}
#tab-console .con-panel h4{margin:0;font-size:16px;line-height:1.35}
#tab-console .con-panel h5{margin:14px 0 4px;font-size:12px;color:var(--c-mu);font-weight:700}
.con-panel p{margin:0 0 6px;line-height:1.5}
.con-panel .con-seg{margin-bottom:4px}
.con-panel .con-pre{white-space:pre-wrap;word-break:break-word}
/* --- the console frame --- */
.con-stage{padding:14px;min-width:0}
.con-frame{position:relative;border:1px solid #aab7b8;border-radius:8px;overflow:hidden;background:#fff;box-shadow:0 2px 8px rgba(0,7,22,.12);font-size:13px;color:#16191f}
.con-banner{display:flex;gap:10px;align-items:center;padding:7px 12px;font-size:12.5px;background:#fff1cc;color:#5f4300;border-bottom:1px solid #e6cf86}
.con-banner.prod{background:#e9f7ea;color:#034a07;border-color:#9fd3a3}
.con-banner b{white-space:nowrap}
.con-banner{flex-wrap:wrap;row-gap:4px}.con-banner>*{white-space:nowrap}.con-banner>span:not(.con-tgb){white-space:normal;flex:1 1 220px;min-width:0}
.con-top{display:flex;align-items:center;gap:12px;background:var(--c-ink);color:#fff;padding:0 12px;height:40px}
.con-top .brand{font-weight:800;letter-spacing:.02em}
.con-top .sp{flex:1}
.con-top .u{font-size:12px;color:#d1d5db}
.con-top .u b{color:#fff}
.con-rule{height:3px;background:var(--c-or)}
.con-body{display:grid;grid-template-columns:186px minmax(0,1fr) 34px;min-height:380px}
.con-side{background:#fff;border-right:1px solid #e9ebed;padding:10px 0;font-size:12.5px}
.con-side .b{padding:0 12px 8px;border-bottom:1px solid #e9ebed;margin-bottom:6px}
.con-side .b strong{display:block}
.con-side .b span{font-size:11px;color:var(--c-mu)}
.con-side h5{margin:10px 12px 2px;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--c-mu)}
.con-side h5.ctl{color:var(--c-ctl)}.con-side h5.bld{color:var(--c-bld)}.con-side h5.exe{color:var(--c-exe)}
.con-side ul{list-style:none;margin:0;padding:0}
.con-side li button{all:unset;box-sizing:border-box;display:flex;align-items:center;gap:7px;width:100%;padding:4px 12px;cursor:pointer;border-left:3px solid transparent}
.con-side li button:hover{background:#f2f8fd}
.con-side li button[aria-current=page]{border-left-color:var(--c-or);font-weight:700;background:#f4f4f4}
.con-side li button:focus-visible{outline:2px solid var(--c-lk);outline-offset:-2px}
.con-side li button[data-na]{color:#8c8c94;cursor:not-allowed;position:relative}
.con-side li button[data-na]:hover{background:none}
#tab-console [data-na]{position:relative}
#tab-console [data-na]:hover::after,#tab-console [data-na]:focus::after{content:attr(data-na);position:absolute;left:8px;top:100%;z-index:5;background:#232f3e;color:#fff;font-size:11px;font-weight:400;line-height:1.3;padding:4px 6px;border-radius:4px;white-space:normal;width:max-content;max-width:220px}
.con-vo{white-space:nowrap;font-size:10.5px;color:var(--c-mu);border:1px solid #d5dbdb;border-radius:8px;padding:0 5px;margin-left:auto}
.con-acc{font-size:13px}
.con-side .hid{margin:10px 12px 0;font-size:11px;color:var(--c-mu);line-height:1.35}
.con-side .scope{margin:12px 12px 0;font-size:11px;color:var(--c-mu)}
.con-pm{width:9px;height:9px;border-radius:2px;flex:none;background:var(--c-fl)}
.con-pm.control{background:var(--c-ctl)}.con-pm.build{background:var(--c-bld)}.con-pm.execute{background:var(--c-exe)}.con-pm.releases{background:#8c8c94}
.con-pl{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:6px;vertical-align:0}
.con-pl.ctl{background:var(--c-ctl)}.con-pl.bld{background:var(--c-bld)}.con-pl.exe{background:var(--c-exe)}
.con-main{padding:10px 16px 18px;min-width:0;background:#fff}
.con-crumb{font-size:12px;color:var(--c-mu);margin-bottom:6px}
.con-crumb a{color:var(--c-lk)}
.con-ws{display:flex;flex-wrap:wrap;gap:6px 22px;align-items:flex-end;padding:8px 10px;border:1px solid #e9ebed;border-radius:8px;margin-bottom:10px;background:#fbfbfb}
.con-ws .kl{font-size:11px;font-weight:700;color:var(--c-mu);display:block}
.con-sel{display:inline-block;border:1px solid #8c8c94;border-radius:6px;padding:2px 26px 2px 8px;background:#fff;position:relative;min-width:120px}
.con-sel::after{content:"";position:absolute;right:9px;top:50%;width:6px;height:6px;border-right:1.5px solid #414d5c;border-bottom:1.5px solid #414d5c;transform:translateY(-70%) rotate(45deg)}
.con-h1{font-size:19px;font-weight:700;margin:2px 0 0}
.con-desc{color:var(--c-mu);margin:2px 0 10px}
.con-tabs{display:flex;flex-wrap:wrap;gap:0;border-bottom:1px solid #d5dbdb;margin:6px 0 10px}
.con-tabs button{all:unset;padding:6px 12px;cursor:pointer;font-weight:600;color:#414d5c;border-bottom:3px solid transparent;font-size:12.5px}
.con-tabs button[aria-selected=true]{color:var(--c-lk);border-bottom-color:var(--c-lk)}
.con-tabs button:focus-visible{outline:2px solid var(--c-lk);outline-offset:-2px}
.con-box{border:1px solid #e9ebed;border-radius:8px;padding:10px 12px;margin:0 0 10px;box-shadow:0 1px 2px rgba(0,7,22,.06)}
.con-box h6{margin:0 0 6px;font-size:13.5px}
.con-kv{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:6px 16px}
.con-kv>div>span:first-child{display:block;font-size:11px;font-weight:700;color:var(--c-mu)}
.con-kv code,.con-t code,.con-dig{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:11.5px}
.con-acts{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0;align-items:center}
.con-a{font:inherit;font-size:12.5px;font-weight:700;padding:4px 14px;border-radius:16px;border:1.5px solid var(--c-lk);background:#fff;color:var(--c-lk);cursor:pointer;position:relative}
.con-a.p{background:var(--c-lk);color:#fff}
.con-a.warn{border-color:#d91515;color:#d91515}
.con-a.warn.p{background:#d91515;color:#fff}
.con-a[aria-disabled=true]{border-color:#c6c6cd;color:#8c8c94;background:#fff;cursor:not-allowed}
.con-a:focus-visible{outline:2px solid var(--c-lk);outline-offset:2px}
.con-help{display:block;font-size:11.5px;color:var(--c-mu);margin-top:2px;max-width:60ch}
.con-tg{}
.con-tgb{display:inline-block;font-size:10.5px;font-weight:700;color:var(--c-tg);background:#eaf2fc;border:1px solid #a6c3e5;border-radius:8px;padding:0 6px;margin-left:6px;vertical-align:1px}
.con-hot{box-shadow:0 0 0 2px #fff,0 0 0 4px var(--c-lk)!important;animation:conPulse 1.2s cubic-bezier(.16,1,.3,1) 2}
@keyframes conPulse{0%{box-shadow:0 0 0 2px #fff,0 0 0 4px rgba(9,114,211,1)}60%{box-shadow:0 0 0 2px #fff,0 0 0 10px rgba(9,114,211,0)}100%{box-shadow:0 0 0 2px #fff,0 0 0 4px rgba(9,114,211,1)}}
@media (prefers-reduced-motion:reduce){.con-hot{animation:none}}
.con-note{padding:6px 10px;border-radius:6px;margin:0 0 10px;font-size:12.5px;display:flex;gap:8px;align-items:flex-start}
.con-note.ok{background:#e9f7ea;color:#035e09;border:1px solid #9fd3a3}
.con-note.info{background:#f2f8fd;color:#033160;border:1px solid #a6c3e5}
.con-note.err{background:#fff0f0;color:#a50e0e;border:1px solid #f2a9a9}
.con-note.warn{background:#fff7e0;color:#6b4d03;border:1px solid #e6cf86}
.con-t{width:100%;border-collapse:collapse;font-size:12px;margin:4px 0 8px}
#tab-console .con-t th{background:#f2f3f3;color:#414d5c;font-weight:700;border-bottom:1px solid #d5dbdb;padding:5px 7px;text-align:left}
#tab-console .con-t td{padding:5px 7px;border-bottom:1px solid #e9ebed;font-size:12px}
.con-life{display:flex;flex-wrap:wrap;list-style:none;padding:0;margin:4px 0 10px;gap:0}
.con-life li{font-size:11.5px;padding:3px 10px 3px 16px;background:#f2f3f3;color:#414d5c;clip-path:polygon(0 0,calc(100% - 8px) 0,100% 50%,calc(100% - 8px) 100%,0 100%,8px 50%);margin-right:-4px;font-weight:600}
.con-life li:first-child{clip-path:polygon(0 0,calc(100% - 8px) 0,100% 50%,calc(100% - 8px) 100%,0 100%);padding-left:10px}
.con-life li.d{background:#d9f0da;color:#035e09}
.con-life li.c{background:#033160;color:#fff}
.con-s{white-space:nowrap;display:inline-block;font-size:11px;font-weight:700;padding:0 7px;border-radius:9px;border:1px solid}
.con-s.ok{background:#e9f7ea;color:#035e09;border-color:#9fd3a3}
.con-s.no{background:#f2f3f3;color:#414d5c;border-color:#d5dbdb}
.con-s.bad{background:#fff0f0;color:#a50e0e;border-color:#f2a9a9}
.con-s.pend{background:#f2f8fd;color:#033160;border-color:#a6c3e5}
.con-cabs{background:#fafafa;border-left:1px solid #e9ebed;display:flex;flex-direction:column;align-items:center;gap:4px;padding-top:8px}
.con-cabs button{all:unset;width:26px;height:26px;display:grid;place-items:center;border-radius:6px;cursor:pointer;color:#414d5c}
.con-cabs button:hover,.con-cabs button[aria-expanded=true]{background:#e9ebed;color:#161d26}
.con-cabs button:focus-visible{outline:2px solid var(--c-lk)}
.con-cabs svg{width:16px;height:16px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.con-drawer{position:absolute;right:34px;top:43px;bottom:0;width:300px;background:#fff;border-left:1px solid #d5dbdb;box-shadow:-4px 0 12px rgba(0,7,22,.12);padding:12px 14px;z-index:3;overflow:auto}
.con-drawer h6{margin:0 0 8px;font-size:14px;display:flex;justify-content:space-between;align-items:center}
.con-x{all:unset;cursor:pointer;width:22px;height:22px;display:grid;place-items:center;border-radius:4px}
.con-x:hover{background:#f2f3f3}.con-x:focus-visible{outline:2px solid var(--c-lk)}
.con-scrim{position:absolute;inset:0;background:rgba(35,47,62,.45);display:grid;place-items:center;z-index:4;padding:14px}
.con-dlg{background:#fff;border-radius:10px;width:min(520px,100%);box-shadow:0 8px 24px rgba(0,7,22,.3);overflow:hidden}
.con-dlg header{display:flex;justify-content:space-between;align-items:center;padding:10px 14px;border-bottom:1px solid #e9ebed;font-weight:700;font-size:15px}
.con-dlg .bd{padding:12px 14px}
.con-dlg footer{display:flex;justify-content:flex-end;gap:8px;padding:10px 14px;border-top:1px solid #e9ebed}
.con-f{display:grid;grid-template-columns:90px 1fr;gap:6px 10px;align-items:center;margin-bottom:8px}
.con-f label{font-weight:700;font-size:12px}
.con-f input[type=text]{font:inherit;font-size:12.5px;border:1px solid #8c8c94;border-radius:6px;padding:3px 7px}
.con-f fieldset{border:0;padding:0;margin:0;display:flex;gap:12px;align-items:center;font-size:12.5px}
.con-tl{list-style:none;padding:0;margin:4px 0;border-left:2px solid #d5dbdb}
.con-tl li{position:relative;padding:3px 0 6px 14px;font-size:12px}
.con-tl li::before{content:"";position:absolute;left:-6px;top:7px;width:10px;height:10px;border-radius:50%;background:#037f0c;border:2px solid #fff}
.con-tl li.p::before{background:#c6c6cd}
.con-strip{display:flex;flex-wrap:wrap;gap:4px;margin:4px 0 10px;list-style:none;padding:0}
.con-strip li{font-size:11.5px;font-weight:700;padding:2px 9px;border-radius:10px;border:1px solid #d5dbdb;color:#414d5c;background:#fff}
.con-strip li.d{background:#037f0c;color:#fff;border-color:#037f0c}
.con-strip li.c{background:#f2f8fd;border-color:var(--c-lk);color:#033160}
.con-grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px}
.con-dest{border:1px solid #e9ebed;border-radius:8px;padding:10px;display:flex;flex-direction:column;gap:6px}
.con-dest b{display:flex;align-items:center;gap:6px}
.con-dest p{margin:0;color:var(--c-mu);font-size:12px;flex:1}
.con-locked{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(auto-fill,minmax(180px,1fr));gap:6px}
.con-locked li{border:1px solid #e9ebed;border-radius:6px;padding:5px 8px;font-size:12px;display:flex;justify-content:space-between;align-items:center;gap:6px}
.con-locked .con-s{flex:none}
.con-pre{background:#0f1b2a;color:#e9ebed;border-radius:6px;padding:8px 10px;font-size:11px;overflow:auto;margin:6px 0 0}
.con-skel{height:10px;border-radius:4px;background:linear-gradient(90deg,#eceef0,#f6f7f8,#eceef0);margin:6px 0}
.con-cap{font-size:12px;color:var(--c-mu);margin:8px 0 0}
/* v5: assistant chat, inheritance diagram, propagation */
.con-chat{display:flex;flex-direction:column;gap:10px;margin:4px 0 12px}
.con-q,.con-ans{max-width:78%;padding:8px 12px;border-radius:10px;font-size:12.5px;line-height:1.5}
.con-q{align-self:flex-end;background:#f2f8fd;border:1px solid #a6c3e5}
.con-ans{align-self:flex-start;background:#fff;border:1px solid #d5dbdb;box-shadow:0 1px 2px rgba(0,7,22,.06)}
.con-q span,.con-ans span{display:flex;align-items:center;gap:5px;font-size:11px;font-weight:700;color:var(--c-mu);margin-bottom:2px}
.con-ans span svg{color:var(--c-lk)}
.con-q p,.con-ans p{margin:0}
.con-ask{display:flex;gap:8px;align-items:center;border:1px solid #8c8c94;border-radius:18px;padding:4px 4px 4px 14px;color:#8c8c94;font-size:12.5px}
.con-ask span{flex:1}
.con-inh{display:flex;align-items:stretch;gap:6px;flex-wrap:wrap;margin:6px 0}
.con-inn{flex:1 1 170px;border:1.5px solid;border-radius:8px;padding:8px 10px;font-size:12px}
.con-inn ul{margin:4px 0;padding-left:16px}
.con-inn.hub{border-color:var(--c-ctl);background:#f7f3fd}.con-inn.spk{border-color:#8e6cc9;background:#fbf9fe}.con-inn.uc{border-color:var(--c-bld);background:#f0f8f8}
.con-ina{display:flex;flex-direction:column;justify-content:center;align-items:center;font-size:18px;color:var(--c-mu)}
.con-ina span{font-size:10.5px}
.con-prop{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:8px}
.con-prop>div{border:1px solid #e9ebed;border-radius:6px;padding:6px 8px}
.con-prop b.bld{color:var(--c-bld)}.con-prop b.exe{color:var(--c-exe)}
.con-prop p{margin:2px 0 0;font-size:12px;color:var(--c-mu)}
.con-edit{margin:6px 0;padding:4px 8px;border-left:3px solid var(--c-or);background:#fff7e8;font-size:12px}
.con-box h6 svg{width:16px;height:16px;vertical-align:-3px;color:var(--c-lk)}
/* AIGP agent proposal card */
.con-agent{margin:0 20px 16px;padding:14px 16px;border:1px solid #c6d4e8;border-radius:10px;background:#f8fbfe;display:flex;flex-direction:column;gap:6px;box-shadow:0 1px 2px rgba(0,7,22,.06)}
.con-agh{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:13.5px;color:#033160}
.con-agh svg{flex:none;width:16px;height:16px;color:var(--c-lk)}
.con-agp{margin:0;font-size:14px;line-height:1.5;color:#161d26;max-width:68ch}
.con-agr{margin:0;font-size:12.5px;color:var(--c-mu)}
.con-agent .con-acts{margin:4px 0 0;gap:14px}
.con-e[data-p=agent]{--c-pc:#0972d3;--c-ps:#eaf2fc}
/* bundle gate */
.con-gate{display:flex;flex-direction:column;gap:2px;padding:8px 12px;border-radius:8px;margin:8px 0;font-size:12.5px;border:1px solid}
.con-gate.ok{background:#e9f7ea;color:#035e09;border-color:#9fd3a3}
.con-gate.bad{background:#fff0f0;color:#a50e0e;border-color:#f2a9a9}
.con-gate span{color:inherit;opacity:.92}
.con-today{font-size:12.5px;color:#414d5c;background:#f8f9f9;border:1px solid #e9ebed;border-radius:8px;padding:8px 12px;margin:0;line-height:1.5}
.con-today-r{font-size:12.5px;color:var(--c-mu);margin:-6px 0 0!important}
.con-side h5.obs,.con-ba li.g.obs{color:#165da4}
.con-rail{overflow-x:auto;padding:5px 4px;scrollbar-width:thin}
.con-pm.console{background:#8c8c94}
/* sections below the prototype */
.con-sec{margin-top:0}
.con-refh{font-size:15px;margin:32px 0 8px;color:var(--c-mu)}
.con-ref{border-top:1px solid var(--c-bd);padding:4px 0}
.con-ref:last-of-type{border-bottom:1px solid var(--c-bd)}
.con-ref>summary{cursor:pointer;list-style:none;display:flex;align-items:center;gap:8px;padding:8px 0}
.con-ref>summary::-webkit-details-marker{display:none}
.con-ref>summary::before{content:"▸";color:var(--c-mu);transition:transform .15s}
.con-ref[open]>summary::before{transform:rotate(90deg)}
.con-ref>summary h3{margin:0;font-size:16px}
.con-ref>summary:focus-visible{outline:2px solid var(--c-lk);outline-offset:2px}
.con-ref[open]{padding-bottom:16px}
.con-l1{margin:0 0 4px}
.con-l1 .k{display:inline;margin:0 4px 0 0}
.con-more{margin:2px 0 6px;font-size:12.5px}
.con-more>summary{cursor:pointer;color:var(--c-lk);font-size:12px}
.con-more p{margin:4px 0}
.con-sec h3{font-size:17px;margin:0 0 6px}
.con-roles th[scope=row]{white-space:nowrap}
#tab-console .con-roles caption{font-weight:400;text-align:left;caption-side:top}
.con-side li button.con-hot{border-radius:4px}
.con-ba p{font-size:12px;margin:6px 0 0}
.con-jgrid{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px}
.con-jcol{border:1px solid var(--c-bd);border-radius:8px;padding:8px 10px;background:#fff}
.con-jcol h4{margin:0 0 4px;font-size:14px}
.con-jcol ol{margin:0;padding-left:20px;font-size:12.5px}
.con-jl{all:unset;cursor:pointer;color:#161d26;line-height:1.5}
.con-jl:hover{color:var(--c-lk);text-decoration:underline}
.con-jl:focus-visible{outline:2px solid var(--c-lk)}
.con-mocks{list-style:none;padding:0;margin:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:10px}
.con-mocks li{display:flex;gap:10px;border:1px solid var(--c-bd);border-radius:8px;padding:8px 10px;background:#fff}
.con-mocks p{margin:4px 0;font-size:12.5px;color:var(--c-mu)}
.con-ml{font-weight:800;font-size:15px;color:var(--c-ink)}
.con-ba{display:grid;grid-template-columns:1fr auto 1fr;gap:12px;align-items:start;max-width:620px;margin-top:10px}
.con-ba ul{list-style:none;padding:8px 10px;margin:0;border:1px solid var(--c-bd);border-radius:8px;font-size:12.5px;background:#fff}
.con-ba li{padding:1px 0 1px 10px}
.con-ba li.g{padding-left:0;margin-top:6px;font-size:11px;font-weight:700;text-transform:uppercase;letter-spacing:.05em;color:var(--c-mu)}
.con-ba li.g.ctl{color:var(--c-ctl)}.con-ba li.g.bld{color:var(--c-bld)}.con-ba li.g.exe{color:var(--c-exe)}
.con-ba h4{margin:0 0 4px;font-size:13px}
.con-arrow{font-size:22px;color:var(--c-mu);padding-top:120px}
.con-text h4{margin:10px 0 4px}
.con-text ol{font-size:12.5px;padding-left:20px}
.con-text li{margin-bottom:4px}
.con-ev{font-size:11.5px}
#con-view[data-cview=today] .con-tonly-hide{display:none}
/* Per-persona views: the full navigation stays visible on wide screens; the Menu button only matters on phones. */
@media (min-width:601px){.con-menu{display:none}}
.con-menu{all:unset;display:inline-flex;align-items:center;gap:6px;font-size:12px;color:#d1d5db;cursor:pointer;padding:4px 6px;border-radius:4px}
.con-menu:hover{color:#fff}.con-menu:focus-visible{outline:2px solid #fff}
.con-menu svg{width:14px;height:14px;stroke:currentColor;stroke-width:1.8;fill:none;stroke-linecap:round}
#tab-console ::selection{background:#d3e6f9}
@media (max-width:980px){.con-wrap.pan{grid-template-columns:minmax(0,1fr)}.con-panel{position:fixed;left:8px;right:8px;bottom:8px;top:auto;max-height:70vh;z-index:30;box-shadow:0 -6px 24px rgba(0,7,22,.22)}.con-jgrid{grid-template-columns:repeat(2,minmax(0,1fr))}.con-body{grid-template-columns:150px minmax(0,1fr) 30px}}
@media (max-width:600px){.con-jgrid{grid-template-columns:1fr}.con-body,.con-body.nonav{grid-template-columns:minmax(0,1fr) 30px}.con-side{display:none}.con-body.navon .con-side{display:block;grid-column:1/-1}.con-shot{padding:8px}.con-nowh{padding:16px}.con-rail button{width:19px;height:19px;font-size:9.5px;border-width:1px}.con-agent{margin:0 12px 12px;padding:12px}.con-rail li:not(:last-child)::after{margin:0 1px}.con-set{margin-left:0}.con-setp{left:0;right:auto}.con-en{display:none}.con-top{gap:8px;padding:0 8px}.con-top>*{flex:none;white-space:nowrap;overflow-wrap:normal}.con-top .u{flex:0 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis}.con-side li button{padding:10px 12px}.con-ws .con-seg{flex-wrap:wrap}.con-menu{padding:8px 6px}}
@media print{.con-setp{position:static;box-shadow:none}.con-ctl,.con-bar,.con-cabs,.con-nowa,.con-panel,.con-older{display:none}.con-hot{box-shadow:none!important;animation:none}.con-text{display:block!important}#tab-console details>*{display:block}.con-feed .con-e{break-inside:avoid}}
/* ===== v7 presentation layer (DESIGN.md: Cloudscape world, plane colours as accents only). Overrides the rules above; no content lives here. */
#con-view,.con-gal{--c-r1:6px;--c-r2:10px;--c-r3:14px;--c-sh1:0 1px 2px rgba(0,7,22,.05);--c-sh2:0 1px 3px rgba(0,7,22,.06),0 4px 14px rgba(0,7,22,.06);--c-sh3:0 2px 6px rgba(0,7,22,.08),0 12px 32px rgba(0,7,22,.10);--c-hair:#e9ebed;--c-soft:#f2f8fd;--c-ease:cubic-bezier(.2,.8,.2,1);--c-t:.16s}
.con-frame .con-ans span svg,.con-frame .con-box h6 svg,.con-agh svg,.con-rail svg{width:14px;height:14px;flex:none;display:inline-block}
#con-view button,#con-view summary,.con-gal button{transition:background-color var(--c-t) var(--c-ease),border-color var(--c-t) var(--c-ease),color var(--c-t) var(--c-ease),box-shadow var(--c-t) var(--c-ease)}
#con-view :focus-visible,.con-gal :focus-visible{outline:2px solid var(--c-lk);outline-offset:2px;border-radius:4px}
/* control row */
.con-ctl{gap:10px 16px;margin:0 0 16px}
.con-btn{font-size:13.5px;padding:7px 16px;border-width:1.5px;border-radius:999px;line-height:1.3}
.con-btn:not(.p):hover{background:var(--c-soft)}
.con-btn.p{box-shadow:0 1px 2px rgba(9,114,211,.25)}
.con-mkb{font-weight:600;border-color:#d5dbdb;color:#16191f}.con-mkb:hover{border-color:var(--c-lk);color:var(--c-lk)}
.con-setp{border-radius:var(--c-r2);box-shadow:var(--c-sh3);border-color:var(--c-hair)}
.con-seg{border-radius:12px;padding:3px;background:#f2f3f3;box-shadow:inset 0 0 0 1px var(--c-hair)}
.con-seg button{border-radius:9px;padding:5px 14px}
#con-subw .con-seg{flex-wrap:wrap}
/* persona access strip */
.con-acs{border:0;border-radius:var(--c-r2);background:#f8f9f9;padding:10px 14px;margin:0 0 4px}
/* journey rail: 40px tap targets, 22px dots */
.con-rail{padding:2px 0;scroll-behavior:smooth}
.con-rail li:not(:last-child)::after{height:1px;margin:0;background:#d5dbdb}
.con-rail li.done:not(:last-child)::after{background:var(--c-lk);height:2px}
.con-rail button{width:40px;height:40px;border:0!important;background:none!important;box-shadow:none!important;position:relative;isolation:isolate;font-size:11px;color:#5f6b7a}
.con-rail button::before{content:"";position:absolute;inset:9px;border-radius:50%;background:#fff;border:1.5px solid #c6c6cd;z-index:-1;transition:all var(--c-t) var(--c-ease)}
.con-rail li.tg button::before{border-style:dashed}
.con-rail button:hover{color:var(--c-lk)}.con-rail button:hover::before{border-color:var(--c-lk)}
.con-rail li.done button{color:#fff}.con-rail li.done button::before{background:var(--c-lk);border:1.5px solid var(--c-lk)}
.con-rail li.cur button{color:#fff;font-weight:700}.con-rail li.cur button::before{inset:7px;background:var(--c-lk);border:1.5px solid var(--c-lk);box-shadow:0 0 0 4px #d3e6f9}
.con-rail button:focus-visible{outline-offset:-2px;border-radius:50%}
.con-pos{margin:-4px 0 0;font-size:12.5px}
/* activity feed: quiet rows, not stacked cards */
.con-feed{gap:2px;padding-left:20px}
.con-feed::before{left:6px;width:1px;background:#d5dbdb}
.con-e::before{left:-18px;top:14px;width:9px;height:9px;border-width:2px;box-shadow:0 0 0 3px #fff}
.con-eh{border:1px solid transparent;border-radius:var(--c-r1);padding:8px 10px;background:transparent}
.con-eh:hover,.con-eh[aria-expanded=true]{background:#f8f9f9;border-color:var(--c-hair)}
.con-tag{border-radius:999px;padding:1px 8px;font-weight:600}
.con-eb{padding:6px 10px 8px}
.con-ho{border:1px solid #d3e6f9;border-radius:var(--c-r1);background:var(--c-soft);margin:4px 0}
/* current step card */
.con-now,.con-start{border:1px solid var(--c-hair);border-radius:var(--c-r3);box-shadow:var(--c-sh2)}
.con-nowh{padding:20px 22px 16px;gap:12px 24px}
#tab-console .con-nowt h3{font-size:20px;letter-spacing:-.005em}
.con-nowt p{color:#414d5c}
.con-pager{margin:0;padding:10px 22px;border-top:1px solid var(--c-hair);background:#fcfcfd}
.con-pg{font-weight:600;border-color:transparent;background:transparent;border-radius:999px;padding:7px 14px;min-height:36px}
.con-pg:hover:not(:disabled){background:var(--c-soft);border-color:transparent}
.con-pg:disabled{opacity:1;color:#8c8c94;cursor:not-allowed}
.con-pgn{font-variant-numeric:tabular-nums}
.con-agent{border:1px solid #b9d7f5;border-radius:var(--c-r2);background:#f7fbff;box-shadow:0 1px 2px rgba(9,114,211,.08),0 6px 18px rgba(9,114,211,.08);margin:0 0 16px;padding:14px 16px}
.con-explain{border-radius:var(--c-r2);border-color:var(--c-hair);background:#fcfcfd;margin:0 22px 16px}
.con-shot{background:#f4f5f6;padding:18px;border-top:1px solid var(--c-hair)}
/* the console frame */
.con-frame{border:1px solid #d5dbdb;border-radius:var(--c-r2);box-shadow:var(--c-sh2)}
.con-banner{font-size:12px;padding:6px 14px}
.con-top{height:42px;padding:0 14px;gap:14px}
.con-top .brand{letter-spacing:.04em}
.con-rule{height:2px}
.con-side{padding:12px 0;border-right-color:var(--c-hair)}
.con-side .b{padding:0 14px 10px}
.con-side h5{margin:14px 14px 4px;font-size:10.5px;letter-spacing:.07em}
.con-side li button{padding:6px 12px 6px 11px;margin:1px 8px;width:calc(100% - 16px);border-left:0;border-radius:var(--c-r1)}
.con-side li button:hover{background:#f4f5f6}
.con-side li button[aria-current=page]{background:var(--c-soft);color:var(--c-tg);font-weight:700;box-shadow:inset 3px 0 0 var(--c-lk)}
.con-side li button[data-na]{color:#8c8c94}
.con-side .scope{margin:16px 14px 0;padding-top:10px;border-top:1px solid var(--c-hair)}
.con-main{padding:14px 20px 20px}
.con-crumb{font-size:12px;margin-bottom:8px}
.con-h1{font-size:20px;letter-spacing:-.005em}
.con-desc{margin:4px 0 14px;max-width:72ch;line-height:1.5}
.con-ws{border:0;background:#f8f9f9;border-radius:var(--c-r2);padding:10px 12px;gap:8px 24px;margin-bottom:14px}
.con-sel{border-color:#8c8c94;border-radius:var(--c-r1);padding:4px 28px 4px 10px;min-height:20px}
.con-tabs{gap:2px;margin:8px 0 14px;border-bottom-color:var(--c-hair)}
.con-tabs button{padding:8px 12px;border-bottom-width:2px;border-radius:var(--c-r1) var(--c-r1) 0 0;color:#5f6b7a}
.con-tabs button:hover{color:#16191f;background:#f8f9f9}
.con-tabs button[aria-selected=true]{color:var(--c-tg);background:transparent}
.con-box{border:1px solid var(--c-hair);border-radius:var(--c-r2);padding:14px 16px;margin:0 0 14px;box-shadow:var(--c-sh1);background:#fff}
.con-box h6{font-size:14px;margin:0 0 10px;display:flex;align-items:center;gap:6px;flex-wrap:wrap}
.con-kv{gap:10px 20px}
.con-kv>div>span:first-child{font-weight:600;color:#5f6b7a;margin-bottom:2px}
.con-acts{gap:10px;margin:12px 0 0}
.con-a{padding:5px 16px;border-radius:999px;border-width:1.5px;min-height:30px;line-height:1.3}
.con-a:not(.p):not([aria-disabled=true]):hover{background:var(--c-soft)}
.con-a.p:not([aria-disabled=true]):hover{background:#033160;border-color:#033160}
.con-a.warn:not(.p):not([aria-disabled=true]):hover{background:#fff0f0}
.con-a.warn.p:not([aria-disabled=true]):hover{background:#a50e0e;border-color:#a50e0e}
.con-a[aria-disabled=true]{background:#f2f3f3;border-color:#f2f3f3;color:#5f6b7a}
/* tables */
.con-t{font-size:12.5px;margin:4px 0 10px;font-variant-numeric:tabular-nums}
#tab-console .con-t th{background:transparent;color:#5f6b7a;font-weight:700;font-size:11.5px;border-bottom:1px solid #d5dbdb;padding:7px 10px}
#tab-console .con-t td{padding:8px 10px;border-bottom:1px solid #f0f1f2;font-size:12.5px;vertical-align:top}
#tab-console .con-t tbody tr:last-child td{border-bottom:0}
#tab-console .con-t tbody tr:hover td{background:#fafbfb}
.con-s{border-radius:999px;padding:1px 8px;font-weight:600}
.con-note{border-radius:var(--c-r2);padding:8px 12px;margin:0 0 14px}
.con-gate{border:1px solid;border-radius:var(--c-r2);padding:10px 14px;gap:4px;margin:12px 0}
.con-strip li,.con-life li{font-weight:600}
.con-strip li{border-radius:999px;padding:3px 10px}
.con-locked li{border-color:var(--c-hair);border-radius:var(--c-r1);padding:8px 10px}
.con-dest,.con-prop>div{border-color:var(--c-hair);border-radius:var(--c-r2);padding:12px}
.con-inn{border-width:1px;border-top-width:3px;border-radius:var(--c-r2);padding:10px 12px}
.con-pre{border-radius:var(--c-r1);padding:12px 14px;line-height:1.6;font-size:11.5px;background:#0f1b2a}
.con-edit{border:1px solid #f5d9a8;border-radius:var(--c-r1);padding:6px 10px}
/* forms */
.con-f{gap:8px 12px}
.con-f label{font-weight:600}
.con-f input[type=text]{border-radius:var(--c-r1);padding:6px 10px;min-height:20px;transition:border-color var(--c-t),box-shadow var(--c-t)}
.con-f input[type=text]:focus{outline:none;border-color:var(--c-lk);box-shadow:0 0 0 3px #d3e6f9}
/* assistant chat */
.con-chat{gap:12px;margin:6px 0 14px}
.con-q,.con-ans{padding:10px 14px;border-radius:var(--c-r3);line-height:1.55}
.con-q{border:0;background:var(--c-soft);border-bottom-right-radius:4px}
.con-ans{border-color:var(--c-hair);border-bottom-left-radius:4px;box-shadow:var(--c-sh1)}
.con-ask{border-color:#c6c6cd;border-radius:999px;padding:4px 4px 4px 16px;min-height:32px;background:#fff;box-shadow:var(--c-sh1)}
/* cabinets, drawer, dialog */
.con-cabs{background:#fcfcfd;border-left-color:var(--c-hair);gap:6px}
.con-cabs button{width:28px;height:28px;border-radius:var(--c-r1)}
.con-cabs button[aria-expanded=true]{background:var(--c-soft);color:var(--c-lk)}
.con-drawer{top:44px;box-shadow:-8px 0 24px rgba(0,7,22,.10);border-left-color:var(--c-hair);padding:14px 16px}
.con-scrim{background:rgba(22,29,38,.40);backdrop-filter:blur(1.5px)}
.con-dlg{border-radius:var(--c-r3);box-shadow:var(--c-sh3)}
.con-dlg header,.con-dlg footer{padding:12px 16px;border-color:var(--c-hair)}.con-dlg .bd{padding:14px 16px}
.con-panel{border-color:var(--c-hair);border-radius:var(--c-r3);box-shadow:var(--c-sh3);padding:18px 20px}
@media (prefers-reduced-motion:no-preference){.con-drawer{animation:conSlide .22s var(--c-ease)}.con-dlg{animation:conRise .2s var(--c-ease)}.con-panel:not([hidden]){animation:conFade .18s var(--c-ease)}}
@keyframes conSlide{from{transform:translateX(16px);opacity:0}}@keyframes conRise{from{transform:translateY(8px);opacity:0}}@keyframes conFade{from{opacity:0}}
/* gallery drawer */
.con-gal{gap:18px}
.con-gc{border-color:var(--c-hair);border-radius:var(--c-r3);box-shadow:var(--c-sh1);transition:box-shadow var(--c-t) var(--c-ease),border-color var(--c-t) var(--c-ease)}
.con-gc:hover,.con-gc:focus-within{box-shadow:var(--c-sh2);border-color:#d5dbdb}
.con-gv{border-bottom-color:var(--c-hair);background:#f4f5f6}
.con-gc figcaption{padding:12px 14px 14px;gap:6px}
.con-gc figcaption b{font-size:14px}
.con-gc .con-btn{margin-top:4px;font-size:13px;padding:6px 14px}
.con-gh{font-size:13px;letter-spacing:.02em;color:#5f6b7a}
@media (prefers-reduced-motion:reduce){#con-view *,.con-gal *{transition:none!important;animation:none!important;scroll-behavior:auto!important}}
/* phones: 40px tap targets, one-row scrolling tab strips */
@media (max-width:600px){
 .con-tabs{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;-webkit-overflow-scrolling:touch;mask-image:linear-gradient(90deg,#000 88%,transparent)}
 .con-tabs::-webkit-scrollbar{display:none}
 .con-tabs button{flex:none;min-height:40px;box-sizing:border-box;display:inline-flex;align-items:center;white-space:nowrap}
 #con-view .con-link{display:inline-flex;align-items:center;min-height:40px}
 .con-seg button{min-height:40px}
 .con-a,.con-btn,.con-pg{min-height:40px}
 .con-eh{min-height:40px;align-items:center}
 .con-cabs button{width:30px;height:40px}
 .con-nowh{padding:16px}.con-pager{padding:6px 12px}.con-agent{margin:12px}.con-explain{margin:0 12px 12px}.con-shot{padding:10px}
 .con-main{padding:12px 14px 16px}.con-box{padding:12px}
 .con-rail button{width:40px;height:40px;font-size:10.5px;border-width:0}
 .con-rail li{flex:1 0 auto}.con-rail li:not(:last-child)::after{min-width:6px}
 .con-tabs{padding:4px 4px 0}
 #tab-console .con-t td code{overflow-wrap:anywhere}
}

/* ===== v7.1: one toolbar row, the Console frame as the hero */
#tab-console>.lede,#con-view>.lede{font-size:13px;margin:0 0 10px;color:#5f6b7a}
.con-bar{position:sticky;top:var(--hdr,0px);z-index:15;display:flex;flex-wrap:wrap;align-items:center;gap:8px 14px;padding:8px 10px;margin:0 0 12px;background:rgba(255,255,255,.92);backdrop-filter:saturate(1.4) blur(8px);border:1px solid var(--c-hair);border-radius:var(--c-r3);box-shadow:var(--c-sh1)}
.con-bar .con-who{flex:none}.con-bar .con-lbl{display:none}
.con-bard{flex:1 1 360px;display:flex;align-items:center;gap:8px 12px;min-width:0}
.con-bari{display:flex;align-items:center;gap:6px;margin-left:auto}
.con-bar .con-set{margin-left:0}
.con-prog{flex:1 1 160px;display:flex;align-items:center;gap:10px;min-width:0}
.con-bpos{flex:none;font-size:12.5px;font-weight:600;color:#16191f;font-variant-numeric:tabular-nums}
.con-pbar{flex:1;height:4px;border-radius:999px;background:#e9ebed;overflow:hidden;min-width:60px}
.con-pbar i{display:block;height:100%;border-radius:inherit;background:var(--c-lk);transition:width .32s var(--c-ease)}
.con-ib{all:unset;box-sizing:border-box;display:inline-grid;place-items:center;width:32px;height:32px;border-radius:var(--c-r1);color:#414d5c;cursor:pointer}
.con-ib:hover:not(:disabled){background:#f2f3f3;color:#16191f}.con-ib:active:not(:disabled){transform:scale(.94)}
.con-ib:disabled{color:#c6c6cd;cursor:not-allowed}
.con-ib svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.con-pgs{display:inline-flex;gap:2px;flex:none}.con-pg.nx svg{transform:rotate(180deg)}
#con-view .con-pg{border:0;padding:0;min-height:0;background:none}
.con-pop{position:relative;flex:none}
.con-tb{font:inherit;font-size:12.5px;font-weight:600;color:#414d5c;background:#fff;border:1px solid #d5dbdb;border-radius:999px;padding:5px 12px;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.con-tb.con-ib{padding:0;width:32px;border-color:transparent;background:transparent}
.con-tb:hover,.con-tb[aria-expanded=true]{border-color:var(--c-lk);color:var(--c-lk)}
.con-tb.con-ib[aria-expanded=true]{background:var(--c-soft)}
.con-cnt{font-size:11px;min-width:18px;padding:0 5px;border-radius:999px;background:#f2f3f3;color:#414d5c;text-align:center;font-variant-numeric:tabular-nums}
.con-popp{position:absolute;right:0;top:calc(100% + 8px);z-index:30;width:min(460px,calc(100vw - 32px));max-height:min(70vh,560px);overflow:auto;background:#fff;border:1px solid var(--c-hair);border-radius:var(--c-r2);box-shadow:var(--c-sh3);padding:12px 14px;display:flex;flex-direction:column;gap:10px;font-size:13px}
.con-popp header{display:flex;align-items:center;justify-content:space-between;gap:8px}
.con-popp .con-acc,.con-popp p{margin:0}
.con-histp .con-rail{margin:0 -4px}
@media (prefers-reduced-motion:no-preference){.con-popp{animation:conPop .16s var(--c-ease)}}
@keyframes conPop{from{opacity:0;transform:translateY(-4px)}}
/* the hero: instruction strip + Console frame on a calm grey canvas */
.con-now{border:0;border-radius:var(--c-r3);background:#f2f3f3;box-shadow:none;overflow:visible}
.con-nowh{padding:14px 16px 12px;gap:10px 20px}
#tab-console .con-nowt h3{font-size:17px;font-weight:700}
.con-nowt p{margin:2px 0 0;font-size:13.5px}
.con-shot{background:transparent;border-top:0;padding:0 10px 10px}
.con-shot>.con-frame{max-height:max(520px,calc(100vh - 230px));box-shadow:0 1px 2px rgba(0,7,22,.06),0 8px 28px rgba(0,7,22,.08);border-color:#dfe3e6}
/* The frame scrolls inside: a sticky fade marks more content below, and bottom room keeps the last line clear of it at the end. */
.con-shot>.con-frame::after{content:"";position:sticky;bottom:0;display:block;height:28px;margin-top:-28px;background:linear-gradient(rgba(255,255,255,0),#fff 85%);pointer-events:none;z-index:2}
.con-shot>.con-frame .con-main{padding-bottom:36px}
.con-explain{margin:0 16px 12px;background:#fff}
.con-quiet{padding:0 16px 12px}
.con-start{border:0;background:#f2f3f3;box-shadow:none}
.con-in{animation:conStep .28s var(--c-ease)}
@keyframes conStep{from{opacity:0;transform:translateY(6px)}}
.con-hot{animation:conPulse 1.6s var(--c-ease) 3}
@keyframes conPulse{0%{box-shadow:0 0 0 2px #fff,0 0 0 4px rgba(9,114,211,1)}70%{box-shadow:0 0 0 2px #fff,0 0 0 11px rgba(9,114,211,0)}100%{box-shadow:0 0 0 2px #fff,0 0 0 4px rgba(9,114,211,1)}}
.con-a:active:not([aria-disabled=true]),.con-btn:active:not(:disabled),.con-tb:active{transform:translateY(1px)}
/* typography: page title 20/700 · section 14/700 · body 13/400 · meta 12/400 */
.con-tabs button,.con-tag,.con-s,.con-strip li,.con-life li{font-weight:600}
.con-btn,.con-a{font-weight:600}
.con-crumb,.con-cap,.con-help{font-size:12px}
/* plane map, restyled to the same language */
.con-frame .ov-map{border-color:var(--c-hair);border-radius:var(--c-r2);box-shadow:none;padding:10px;background:#fcfcfd}
.con-frame .ov-lane{border-radius:var(--c-r1);border-color:var(--c-hair)}
.con-frame .ov-lane>header{border-radius:var(--c-r1) var(--c-r1) 0 0}
.con-frame .ov-lane.is-live{border:1px solid var(--ov-b);box-shadow:0 1px 2px rgba(0,7,22,.05)}
.con-frame .ov-lane.is-live>header{background:var(--ov-s);color:var(--ov-c);box-shadow:inset 0 2px 0 var(--ov-c)}
.con-frame .ov-lane.is-live>header b,.con-frame .ov-lane.is-live>header span{color:var(--ov-c)}
.con-frame .ov-ghost li{border-radius:999px}
.con-frame .ov-link svg{width:12px;height:16px}.ov-x svg{width:16px;height:16px}
.con-frame .ov-n{border-radius:var(--c-r1);border-color:var(--c-hair);transition:background-color var(--c-t) var(--c-ease),border-color var(--c-t) var(--c-ease),box-shadow var(--c-t) var(--c-ease)}
.con-frame .ov-n:hover{box-shadow:0 1px 3px rgba(0,7,22,.08)}
.con-frame .ov-run{border-radius:999px;padding:6px 12px}
.con-frame .ov-panel{border-color:var(--c-hair);border-radius:var(--c-r2);box-shadow:var(--c-sh3)}
.con-frame .ov-ph{border-top-width:2px;border-radius:var(--c-r2) var(--c-r2) 0 0}
@container (min-width:821px){.con-frame .ov.open .ov-body{grid-template-columns:minmax(0,1fr) minmax(340px,440px)}}
.con-frame .ov-t th{background:transparent;font-size:11.5px;color:#5f6b7a}
.con-frame .ov-t td{min-width:10ch;overflow-wrap:break-word}
.con-frame .ov-t td:first-child{min-width:12ch}
@media (max-width:600px){
 .con-bar{position:static;padding:6px;gap:6px}
 .con-bar .con-who{flex:1 1 100%;min-width:0}
 .con-bard{flex-basis:100%;order:2}
 .con-bari{order:1}
 .con-ib,.con-tb.con-ib{width:40px;height:40px}
 .con-tb{min-height:40px}
 .con-popp{position:fixed;left:8px;right:8px;top:auto;bottom:8px;width:auto;max-height:70vh}
 .con-shot{padding:0 6px 6px}
 .con-shot>.con-frame{max-height:75vh}
 .con-nowh{padding:12px}
 /* phone toolbar: progress on its own row, sub-journey tabs on one row, banner text under its label */
 .con-bard{flex-wrap:wrap}.con-prog{flex-basis:100%}
 #con-subw .con-seg{flex-wrap:nowrap;overflow-x:auto;max-width:100%;scrollbar-width:none}
 #con-subw .con-seg button{flex:1 0 auto;white-space:nowrap;padding:6px 8px;font-size:12px}
 .con-banner>span:not(.con-tgb){flex-basis:100%}
 /* phone menu: one scrolling row of items, so the chat stays in view inside the frame */
 .con-body.navon .con-side{display:flex;gap:6px;overflow-x:auto;padding:8px;border-right:0;border-bottom:1px solid #e9ebed;scrollbar-width:thin}
 .con-body.navon .con-side .b,.con-body.navon .con-side h5,.con-body.navon .con-side .scope,.con-body.navon .con-side .hid{display:none}
 .con-body.navon .con-side ul{display:contents}
 .con-body.navon .con-side li{flex:none}
 .con-body.navon .con-side li button{white-space:nowrap;padding:6px 10px;border:1px solid #e9ebed;border-radius:999px}
}
'''

JS = r'''
(function(){
var P=document.getElementById('con-view'); if(!P) return;
var D=__DATA__, ROLES=D.roles, ACT=D.act, J=D.journeys, AG=D.agents, SUBS=D.subs;
var app=P.querySelector('#con-app'), bard=P.querySelector('#con-bard'), AGX='', wrap=P.querySelector('#con-wrap'), stage=P.querySelector('#con-stage'), pan=P.querySelector('#con-panel'), live=P.querySelector('#con-live');
var S={role:'admin',mode:'guide',view:'target',i:0,scr:'assistant',tab:null,done:{},m:null,cab:null,explain:null,started:false,fin:false,all:false,ex:null,pan:null,pv:'logical',nav:false,sub:{controller:'c1',executor:'ov'}};
function jk(){return SUBS[S.role]?S.role+':'+S.sub[S.role]:S.role;}
function scope(){return S.obf||'all';}
var NAMES={assistant:'Assistant',users:'Users',personas:'Personas and scopes',idp:'Identity providers',settings:'Settings',cov:'Overview',catalog:'Universal controls',spokes:'Spoke controls',registry:'Registry',qualify:'Candidate reviews',usecases:'My use cases',build:'Onboard a build',releases:'Releases',xov:'Overview',xuni:'Execute universal',xspoke:'Execute spoke',lifecycle:'Deploy lifecycle',temporal:'Durable workflows',platform:'Platform view',logs:'Logs and traces',hitl:'Human review',cost:'Cost',quality:'Quality',findings:'Findings'};
var PLANE_T={assistant:'console',users:'console',personas:'console',idp:'console',settings:'console',cov:'control',catalog:'control',spokes:'control',registry:'control',qualify:'control',usecases:'build',build:'build',releases:'releases',xov:'execute',xuni:'execute',xspoke:'execute',lifecycle:'execute',temporal:'execute',platform:'fleet',logs:'fleet',hitl:'fleet',cost:'fleet',quality:'fleet',findings:'fleet'};
var PLANE_G=PLANE_T;
function menu(){return [['Start','',['assistant']]].concat(R().menu);}
function esc(s){return String(s).replace(/[&<>"]/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
var FP=null; // a gallery snapshot forces its own profile
function prof(){return FP||((window.AIGP&&AIGP.profile)?AIGP.profile.get():'demo');}
// v21: the stage window and the policy/guardrail captions follow the profile.
function win(){return D.win[prof()]||D.win.demo;}
function pf(t){var d=prof()!=='production';return t.replace('{PE}',d?'LOG_ONLY in demo':'ENFORCE').replace('{GR}',d?'Demo: guardrails are off by default; Control can turn them on per hub or spoke.':'Production: guardrails are on by default.');}
function tgt(){return true;} // v4 rule: target design only
function who(){return tgt()?'executor':'operator';}
function R(){var r=ROLES[S.role], s=step(); return s&&s.u?Object.assign({},r,{user:s.u}):r;}
function sections(){return [].concat.apply([],menu().map(function(g){return g[2];}));}
function lab(a){return tgt()&&a.tl?a.tl:a.l;}
function nt(a){return tgt()&&a.tn?a.tn:a.n;}
function step(){return S.mode==='guide'&&J[jk()]?J[jk()][S.i]:null;}
function hot(){var s=step(); return s?s.hot:null;}
function can(k){var a=ACT[k]; return !a||a.r.indexOf(S.role)>=0;}
// v6: the menu shows only the persona's sections; in-screen actions it cannot run say who can.
function na(o){return 'Not available to '+R().name+': '+ROLES[o].name;}
function off(o){return ' aria-disabled="true" data-na="'+esc(na(o))+'"';}
function srn(o){return '<span class="con-sr">. '+esc(na(o))+'</span>';}
function vo(s){return R().ro.indexOf(s)>=0;}
function tb(){return '';}
// button for an action; target actions vanish in "today only" view
function A(k,cls,label){var a=ACT[k]; if(!a) return ''; if(a.t&&!tgt()) return '';
 var dis=!can(k)||(S.dis&&S.dis[k]); var h=hot()===k?' con-hot':'';
 var o=!can(k)&&S.role!=='superuser'&&a.r.filter(function(x){return x!=='superuser';})[0];
 return '<button type="button" class="con-a '+(cls||'')+(a.t?' con-tg':'')+h+'" data-k="'+k+'"'+(o?off(o):dis?' aria-disabled="true"':'')+'>'+esc(label||lab(a))+(o?srn(o):'')+'</button>';}
function tabs(list,cur,label){return '<div class="con-tabs" role="tablist" aria-label="'+esc(label)+'">'+list.map(function(t){
 if(t[2]===1&&!tgt()||t[2]===2&&tgt()) return ''; var h=hot()==='tab:'+t[0]?' con-hot':'', tg=t[2]===1;
 return '<button type="button" role="tab" class="'+(tg?'con-tg':'')+h+'" aria-selected="'+(t[0]===cur)+'" data-k="tab:'+t[0]+'">'+esc(!tgt()&&t[3]?t[3]:t[1])+'</button>';}).join('')+'</div>';}
// v21, v24, v28: the values that differ between Demo and Production, shown where they apply.
var PV={gr:['Guardrails','off by default · Control can turn on','on by default'],ev:['Evaluations','off by default · Control can turn on','on by default'],pe:['Policy engine','LOG_ONLY','ENFORCE'],
 iam:['IAM analysis','advisory findings report-only','blocking'],win:['Stage window','8 h','4 h'],keys:['Keys','one per use case · rotation off','one per use case · rotation on'],rel:['Release','KMS signing only','full release chain (SBOM, SLSA, Object Lock)'],
 ic:['Custom interceptors','chained, fail-closed','chained, fail-closed'],ret:['Retention','7-day logs · data deleted with the stack','30-day logs · data retained']};
function pvs(keys){var p=prof()==='production'?2:1; return '<p class="con-pv" role="note"><span class="con-lbl">'+(p===2?'Production':'Demo')+' values</span>'+keys.map(function(k){var v=PV[k];return '<span><b>'+v[0]+'</b> '+v[p]+'</span>';}).join('')+'</p>';}
// a hub or spoke switch whose default follows the profile; Control may flip it (guardrails, evaluations)
function sw(k,label){var on=S.tg&&k in S.tg?S.tg[k]:prof()==='production'; return '<button type="button" class="con-sw" role="switch" aria-checked="'+on+'" data-k="tg:'+k+'"><i aria-hidden="true"></i>'+esc(label)+': '+(on?'on':'off')+'</button>';}
function note(kind,txt){return '<div class="con-note '+kind+'" role="status">'+txt+'</div>';}
function life(items,cur){return '<ol class="con-life">'+items.map(function(x,i){return '<li class="'+(i<cur?'d':i===cur?'c':'')+'">'+esc(x)+'</li>';}).join('')+'</ol>';}
function dn(k){return !!S.done[k];}
function head(t,d){return '<h1 class="con-h1" tabindex="-1">'+esc(t)+'</h1><p class="con-desc">'+esc(d)+'</p>';}
function dig(s){return '<code class="con-dig">'+s+'</code>';}

/* ------------------------------------------------ screens */
var SCR={};
// v19: an AIGP refusal carries a short reason, a docs link and the request id; AWS errors pass through unchanged
function refusal(code,why,rid){return '<span class="con-cap" style="display:block">AIGP refusal <code>'+code+'</code>: '+why+' · request id <code>'+rid+'</code> · docs <code>docs/errors.md#'+code.toLowerCase()+'</code></span>';}
function done1(keys){var last=null; keys.forEach(function(k){if(dn(k)&&ACT[k].n) last=nt(ACT[k]);}); return last?note('ok',esc(last)):'';}
function hb(k,label,cls){return '<button type="button" class="con-a '+(cls||'')+(hot()===k?' con-hot':'')+'" data-k="'+k+'">'+esc(label)+'</button>';}
function tbl(h,rows){return '<table class="con-t"><thead><tr>'+h.map(function(x){return '<th>'+x+'</th>';}).join('')+'</tr></thead><tbody>'+rows.map(function(r){return '<tr>'+r.map(function(x){return '<td>'+x+'</td>';}).join('')+'</tr>';}).join('')+'</tbody></table>';}
function ok(t){return '<span class="con-s ok">'+t+'</span>';}
function nos(t){return '<span class="con-s no">'+t+'</span>';}

/* everyone: the persona's assistant agent */
SCR.assistant=function(){var a=D.assist[S.role==='superuser'?'controller':S.role];
 var o=head(a[0],'Ask about your plane: config, use cases, setup and dashboards. Answers are scoped to '+a[1]+'.');
 o+='<div class="con-chat" role="log" aria-label="'+esc(a[0])+' conversation">'+a[2].map(function(x){return '<div class="con-q"><span>'+esc(R().user)+'</span><p>'+esc(x[0])+'</p></div><div class="con-ans"><span>'+SPARK+' '+esc(a[0])+'</span><p>'+esc(x[1])+'</p></div>';}).join('')+'</div>';
 o+='<p class="con-cap">Reads (read only): Console state table, manifest bucket, observations, signed hub and spoke bundles, registry.</p>';
 o+='<div class="con-ask"><span>Ask the '+esc(a[0])+'…</span><button type="button" class="con-a p" data-k="noop">Send</button></div>';
 return o+'<p class="con-cap">The assistant suggests changes; it has no act buttons. You apply every change yourself, on its own screen.</p><p class="con-mu">Later: may apply changes with your approval (roadmap)</p>';};

/* Admin */
SCR.users=function(){var o=head('Users','Add users, disable them, and assign a persona and a scope. Users live in the AIGP Cognito user pool (existing); there is no new pool.');
 var pend=dn('adm-add')&&!dn('adm-persona');
 o+='<div class="con-box"><h6>Add a user</h6><div class="con-f"><label for="con-ue">Email</label><input id="con-ue" type="text" value="ben@example.com"></div><div class="con-acts">'+(dn('adm-add')?ok('Added'):A('adm-add','p'))+'</div></div>';
 var rows=[['ana@example.com','Platform Controller','Hub',ok('Active'),''],['raj@example.com','Platform Controller','Retail Banking',ok('Active'),''],['lee@example.com','Executor','All spokes',ok('Active'),''],['sam@example.com','Super user','Platform-wide',ok('Active'),''],
  ['raj-old@example.com','Builder','Payments',dn('adm-disable')?nos('Disabled'):ok('Active'),dn('adm-disable')?'':A('adm-disable','warn')]];
 if(dn('adm-add')) rows.push(['ben@example.com',pend?'<span class="con-sel">Builder</span>':'Builder',pend?'<span class="con-sel">Retail Banking</span>':'Retail Banking',ok(pend?'Invited':'Active'),pend?A('adm-persona','p'):'']);
 o+=tbl(['User','Persona','Scope','State',''],rows);
 return done1(['adm-add','adm-persona','adm-disable'])+o;};
SCR.personas=function(){var o=head('Personas and scopes','A persona sets what a user can do. A spoke assignment sets what they see. You assign; the Platform Controller creates the spokes.');
 o+='<div class="con-box"><h6>Personas</h6>'+tbl(['Persona','Cognito group','Menu'],[['Owner (platform)','aigp-admin','admin'],['Control','aigp-platform-controller','controller'],['Build','aigp-builder','builder'],['Execute','aigp-executor','executor'],['Super user','console-superuser','superuser']].map(function(r){return [r[0],'<code>'+r[1]+'</code>','Assistant, '+ROLES[r[2]].menu[0][2].map(function(k){return NAMES[k];}).join(', ')];}))+'</div>';
 o+='<div class="con-box"><h6>Spoke assignments</h6>'+tbl(['Spoke (created by the Controller)','Use cases','Environments','Controller line'],[['Hub (universal)','all','dev, test, prod','<b>Hub</b> · ana@example.com · controls everything'],['Retail Banking','onboarding-agent, claims-triage, 2 more','dev, test, prod','<b>Spoke: Retail Banking</b> · raj@example.com'],['Payments','fraud-check, 3 more','dev, test, prod','<b>Spoke: Payments</b> · mia@example.com'],['HR','hr-faq','dev, test, prod','<b>Hub</b> · no spoke Controller']])
  +'<p class="con-cap">The Platform Controller creates each spoke end to end in Spoke controls: Cognito group, Console scope, owner and controls. Here you only assign users and groups to spokes.</p><div class="con-acts">'+(dn('adm-scope')?ok('Saved'):A('adm-scope','p'))+'</div></div>';
 return done1(['adm-scope'])+o;};
SCR.idp=function(){var o=head('Identity providers','How users sign in to the Console.');
 o+=tbl(['Provider','Protocol','State'],[['Amazon Cognito (AIGP user pool)','OIDC with PKCE',ok('Connected')]].concat([['AWS IAM Identity Center','SAML 2.0'],['Okta','SAML 2.0, OIDC'],['Microsoft Entra ID','SAML 2.0, OIDC'],['Other SAML or OIDC provider','SAML 2.0, OIDC']].map(function(r){return [r[0],r[1],'<span class="con-s pend">To be implemented</span>'];})));
 return o+'<p class="con-cap">Cognito is the one connectable provider. The others are listed with their AIGP plan.</p>';};
SCR.settings=function(){var box='<div class="con-box">', o=head('Settings','Console profile, retention defaults and branding.');
 o+='<h6>Console settings'+tb(1)+'</h6><div class="con-kv"><div><span>Profile</span>'+(prof()==='production'?'Production':'Demo')+' <span class="con-vo">read only · hardening.toml</span></div><div><span>Retention default</span><span class="con-sel">'+(prof()==='production'?'30':'7')+' days</span></div><div><span>Branding</span><span class="con-sel">Enterprise logo</span></div></div><p class="con-cap">Save writes retention and branding to Parameter Store. The profile changes only through a redeploy.</p><div class="con-acts">'+(dn('adm-set')?'<span class="con-s ok">Saved</span>':A('adm-set','p'))+'</div></div>';
 return done1(['adm-set'])+o;};

/* Platform Controller */
var V='<span class="con-s ok">Validated</span>';
var CAT={identity:['Identity',['Rule','Approved'],[['IdPs','Cognito (existing AIGP pool); IAM Identity Center, Okta, Entra ID, other SAML or OIDC: to be implemented'],['Workload identity','AgentCore Identity'],['On-behalf-of','required for user-facing tools'],['Every call carries','user, agent, use case, request']],'Cognito, AgentCore Identity, IAM'],
 models:['Models by ARN, Regions and route policies',['Model','ARN','Route policy','Format · Region · exists'],[['model-a','<code>arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-haiku-5-5</code>','primary · called from us-west-2 · quota 200 rpm · cost cap',V],['model-b','<code>arn:aws:bedrock:us-west-2:111122223333:inference-profile/us.anthropic.claude-opus-5-5</code>','fallback for model-a · called from us-west-2',V],['model-c','<code>arn:aws:bedrock:us-west-2::foundation-model/…</code>','blocked: not approved for customer data',V]],'Bedrock foundation models and inference profiles, IAM policies, Gateway route policies'],
 tools:['Tools and agents by ARN',['Entry','ARN','Version · owner · signature','Format · Region · exists'],[['doc-search (retrieval tool, Gateway target)','<code>arn:aws:bedrock-agentcore:us-west-2:111122223333:gateway/…</code>','2.1.0 · team:knowledge · KMS-signed',V],['ticket-create (Lambda)','<code>arn:aws:lambda:us-west-2:111122223333:function:ticket-create</code>','1.0.3 · team:support · KMS-signed',V],['summarise (Agent Registry record)','<code>arn:aws:bedrock-agentcore:us-west-2:111122223333:…</code>','0.4.0 · team:platform · KMS-signed',V]],'Agent Registry, AgentCore Gateway targets, Lambda, KMS'],
 mcp:['MCP servers · shared (hub)',['Server','ARN or endpoint','Tools · allowed for','Format · Region · exists'],[['calendar-mcp (AgentCore Runtime)','<code>arn:aws:bedrock-agentcore:us-west-2:111122223333:runtime/…</code>','calendar-read, calendar-book · every spoke',V],['hr-directory-mcp (existing endpoint)','<code>https://mcp.hr.example.com/mcp</code>','person-lookup · Retail Banking, Payments',V]],'AgentCore Runtime, AgentCore Gateway targets, Agent Registry, AgentCore Policy (per-tool Cedar or Dogwood)'],
 memory:['Memory · hub rules',['Rule','Approved'],[['Multi-tenancy','namespace per tenant and actor: <code>/tenant/{tenantId}/actor/{actorId}/</code>'],['Access controls','IAM conditions on namespace and actor'],['Retention','event expiry 30 days (default; allowed 7–365 days)'],['Long-term record expiry','<code>recordExpiryDurationDays</code> must match within SEMANTIC + USER_PREFERENCE, and within SUMMARIZATION + EPISODIC'],['Allowed strategies','SEMANTIC, USER_PREFERENCE, SUMMARIZATION, EPISODIC, custom overrides, self-managed'],['Encryption','customer managed use-case key (created by Build)']],'AgentCore Memory, IAM, KMS'],
 kms:['KMS · defined by Control',['Rule','Approved'],[['Approved service','AWS KMS, customer managed keys'],['KMS setup','key policy baseline: use-case runtime roles may use; the deployment role may create; no cross-account use'],['Platform signing key','<code>alias/control-signing</code> (asymmetric) · Build pipeline role: Sign; deployment gate: Verify'],['Encryption required for','runtime, memory, DynamoDB state, S3 artifacts, logs'],['Use-case keys','created and rotated by Build (Onboard a build, Package); Execution refuses resources without them']],'AWS KMS key policies'],
 storage:['Storage',['Rule','Approved'],[['Encryption','KMS customer key'],['Retention','audit 1 year · state 30 days'],['Residency','EU Regions only'],['Deletion','on retire, after retention']],'KMS, S3 (Object Lock, lifecycle), DynamoDB PITR, AWS Backup'],
 sinks:['Observability sinks',['Sink','Must carry'],[['CloudWatch','logs, alarms'],['AgentCore Observability, X-Ray','traces'],['CloudTrail','every control action'],['S3 audit archive','policy decisions, kept 1 year']],'CloudWatch, AgentCore Observability, X-Ray, CloudTrail, S3'],
 budgets:['Budgets, quotas and resilience',['Scope','Rule','Limit','On breach'],[['Account 111122223333','Budget','USD 5,000 / day','warn at 80% · refuse at 100%'],['LoB Retail Banking','Budget','USD 2,000 / day','throttle at 90% · refuse at 100%'],['Use case onboarding-agent','Budget','USD 50 / day','warn at 80% · refuse at 100%'],['Agent onboarding-agent/answerer (workload identity)','Budget','USD 20 / day','throttle at 90% · refuse at 100%'],['Every session','Budget (AIGP hold + Dogwood <code>sum</code> session policy)','USD 5 / session','refuse the call'],['Every use case','Quota','200 requests per minute','throttle'],['Every tool call','Circuit breaker','open after 5 failures in 1 min','refuse until reset'],['Every tool call','Timeout and retries','30 s · 2 retries','refuse']],'AWS Budgets actions, Service Quotas, AppConfig, Gateway admission, AgentCore Policy (Dogwood). Five budget levels, the same in demo and production (only the amounts differ): account → LoB → use case → agent → session. Agent limits are keyed on workload identity; session limits use the AIGP budget hold plus a Dogwood <code>sum</code> session policy. Enforced by Execution, inherited by Build (view only)'],
 quality:['Quality bars',['Risk tier','Evaluators','Threshold'],[['Tier 1','correctness, safety','0.90'],['Tier 2','correctness, safety, grounding','0.85'],['Tier 3','correctness','0.75']],'AgentCore Evaluations'],
 security:['Security standards',['Standard','AWS Security Agent'],[['No secrets in code','code review'],['Every call authenticated','code review'],['Least privilege (no IAM *)','code review'],['Encryption at rest and in transit','design review'],['No PII in logs or prompts','code review'],['Prompt-injection defenses; tools only through the Gateway','design review'],['No public endpoints or unapproved egress','design review'],['No critical or high CVEs; approved package sources only','code review'],['OWASP Top 10, OWASP Top 10 for LLM applications','design and code review']],'AWS Security Agent (requirements)']};
CAT.policies=['Policies',['Policy','Type','Mode','Applies to'],[['Refuse tool calls without a catalog signature','Cedar','ACTIVE','every call'],['No public endpoints or unapproved egress','Cedar','ACTIVE','every use case'],['Permit disburse only if approve_claim happened within 1 h (<code>formerly within</code>)','Dogwood','LOG_ONLY','payment tools'],['Session spend: forbid when <code>sum</code> of call cost in the session exceeds USD 5','Dogwood','ACTIVE','every session'],['pii-strict','Bedrock Guardrail','n/a','every model route']],'AgentCore Policy (policy engine {PE} on the shared Gateway; each policy keeps its own ACTIVE or LOG_ONLY mode), Bedrock Guardrails. Test a new policy as LOG_ONLY, then Enforce sets it ACTIVE. Forbid wins'];
CAT.guardrails=['Bedrock Guardrails · hub guardrail pii-strict v3',['Filter','Setting','Applies to'],[['Content filters','hate, insults, sexual, violence, misconduct: HIGH on input and output','every model route'],['Denied topics','legal advice; competitor pricing','every model route'],['Sensitive information (PII)','names, account numbers, card numbers: ANONYMIZE in output, BLOCK in input','every model route'],['Prompt attack','HIGH on input','every model route'],['Contextual grounding','grounding 0.75 · relevance 0.75','answers from the retrieval tool (doc-search)']],'Amazon Bedrock Guardrails (versioned; applied on Converse and InvokeModel, or with ApplyGuardrail). Execution enforces the pinned version on every model route; Dogwood policies can read the Guardrails score as an information provider. Spokes add filters and topics, never remove or weaken the hub\'s. {GR}'];
CAT.interceptors=['Custom interceptors by Lambda ARN',['Order','Lambda ARN','Interception points','Format · Region · exists'],[['1','<code>arn:aws:lambda:us-west-2:111122223333:function:pii-redact</code>','REQUEST',V],['2','<code>arn:aws:lambda:us-west-2:111122223333:function:audit-tag</code>','REQUEST, RESPONSE',V],['3','<code>arn:aws:lambda:us-west-2:111122223333:function:response-scrub</code>','RESPONSE',V]],'Lambda (synchronous invoke, 6 MB payload limit). A Gateway takes one REQUEST and one RESPONSE interceptor, and AIGP uses both, so AIGP\'s interceptors invoke these Lambdas: hub first, then spoke, in list order. Execution grants AIGP\'s interceptor role lambda:InvokeFunction on each ARN. Lambdas must be idempotent (the Gateway may retry) and stay under 6 MB. Spokes add interceptors after these and never remove or reorder them'];
var PTYPES='<div class="con-box"><h6>Policy types</h6>'+tbl(['Type','Runs in'],[['Cedar policies','AgentCore Policy: permit and forbid rules'],['Dogwood policies','AgentCore Policy: extends Cedar with session-aware temporal conditions (<code>formerly within</code>, <code>since within</code>, <code>count</code>, <code>sum</code>) and information providers (a Guardrails score)'],['Bedrock Guardrails','every model route (Guardrails tab)'],['Custom interceptors','AgentCore Gateway (Interceptors tab)']])+'</div>';
CAT.cicd=['CI/CD baseline · hub v6',['Part','Step','Rule'],[['CI · gate','Unit and contract tests','required · every tool'],['CI · gate','Config check','config from AppConfig, nothing hardcoded'],['CI · gate','Security review','AWS Security Agent · no high findings'],['CI · gate','IAM analysis','IAM Access Analyzer · denied actions, validation and the boundary block in both; advisory findings report-only in demo'],['CI · gate','Evaluations','Tier 2 ≥ 0.85 · off by default in demo, on in production'],['CI · package','Package and sign','KMS signature with <code>alias/control-signing</code>'],['CD · stages','dev → test → prod','one account; spokes may add stages'],['CD · flow','Preflight → Apply → Read back → Test call','every stage, on its own role'],['CD · promotion','Signed approval per stage','test → prod by an Executor who is not the preparer'],['CD · rollback','Previous approved release','through the same plan, gate and approval'],['CD · retirement','Retire after drain','tear down after retention']],'CodePipeline and CodeBuild (CI, run by Build), AWS Step Functions (CD, run by Execution), AWS AppConfig (signed baseline). Build runs the resolved CI and Execution runs the resolved CD: hub plus spoke'];
CAT.practices=['AIGP best practices',['Practice','Checked by','Enforced'],[['Contract tests for every tool','Build Review agent','per spoke'],['Config from AppConfig, nothing hardcoded','Build Review agent','hub-wide'],['Typed contracts on every agent boundary','Build Review agent','hub-wide'],['Tracing bound to an approved sink','Build Review agent','hub-wide']],'Build Review agent, CodeBuild'];
var EDITS={cicd:'Security review: no high findings → no medium or high findings',guardrails:'Contextual grounding: 0.75 → 0.85',policies:'disburse-after-approval: LOG_ONLY → ACTIVE',interceptors:'Add interceptor 4: prompt-shield (request, fail-closed)',practices:'Contract tests for every tool: per spoke → hub-wide',budgets:'Tool timeout: 30 s → 20 s',models:'model-b quota: 200 → 150 requests per minute'};
function propag(on){return '<div class="con-box"><h6>What Enforce pushes</h6><div class="con-prop"><div><b>Bundle</b><p>A new signed bundle version (KMS, versioned S3, AppConfig) plus an event.</p></div><div><b class="bld">Build</b><p>The Build Review agent re-checks open use cases. A rejection goes back to the Builder with reasons.</p></div><div><b class="exe">Execution</b><p>The gate pins the new version. The Deployment Planning agent drafts update plans; the Executor approves them, and the approver is not the preparer. Urgent tightening applies at once through E3.</p></div></div>'
 +(on?'<p class="con-cap">'+ok('Pushed')+' 3 open use cases re-checked · 7 update plans drafted for the Executor</p>'+(dn('ctl-recheck')?tbl(['Open use case','Re-check on hub v7','Back to'],[['onboarding-agent 1.4.0',ok('Passes'),'none'],['claims-triage 1.3.0',ok('Passes'),'none'],['hr-faq 0.9.0','<span class="con-s bad">Rejected</span> · no contract test for person-lookup','Builder, with the reason']]):'<div class="con-acts">'+A('ctl-recheck')+'</div>'):'<p class="con-cap">Nothing is pushed until you Enforce.</p>')+'</div>';}
SCR.cov=function(){var o=head('Overview','The current setup: every control in force, hub and spokes, its history, and what waits for you.');
 o+='<div data-ov-plane="control"></div>';
 o+='<div class="con-acts">'+hb('nav:qualify','Open candidate reviews')+'</div>';
 return o;};
SCR.catalog=function(){var t=CAT[S.tab]?S.tab:'identity', c=CAT[t], o=head('Universal controls · hub v6','One tab per control. Edit changes the underlying control; Enforce publishes it to Build and Execution.');
 o+=tabs(D.ctls,t,'Controls');
 S.dis={'ctl-enforce':!dn('ctl-edit')};
 o+='<div class="con-box"><h6>'+c[0]+'</h6>'+tbl(c[1],c[2])+(t==='models'||t==='tools'||t==='interceptors'?'<p class="con-cap">Every ARN is validated (format, Region allowed, resource exists) before Enforce. Enforce refuses an unvalidated row.</p>':'')+(t==='models'&&prof()==='demo'?'<p class="con-cap">Demo: one Region, us-west-2. Primary model-a (us.anthropic.claude-haiku-5-5) and fallback model-b (us.anthropic.claude-opus-5-5) are US cross-Region inference profiles, both called from us-west-2.</p>':'')+(t==='interceptors'?tbl(['AIGP rule (not an AWS field)','Value'],[['Order','enforced by AIGP'],['Fail-closed','AIGP denies on error, timeout or invalid output'],['Input to each Lambda','AIGP passes only what the hub allows: no raw tokens unless the hub permits it']]):'')+'<p class="con-cap">AWS: '+pf(c[3]).replace(/\.$/,'')+'.</p>'+({guardrails:sw('hub-gr','Hub guardrail pii-strict v3')+pvs(['gr']),quality:sw('hub-ev','Evaluations for this hub')+pvs(['ev']),policies:pvs(['pe','gr']),interceptors:pvs(['ic']),kms:pvs(['keys','rel']),storage:pvs(['ret','keys']),sinks:pvs(['ret']),cicd:pvs(['ev','iam','rel','win']),security:pvs(['iam'])}[t]||'')+(dn('ctl-edit')?'<p class="con-edit">Draft change: '+esc(EDITS[t]||'updated '+c[0])+'</p>':'')
  +'<div class="con-acts">'+(dn('ctl-edit')?'<span class="con-s pend">Draft saved</span>':A('ctl-edit'))+(dn('ctl-enforce')?ok('Enforced · hub v7'):A('ctl-enforce','p'))+'</div></div>';
 if(t==='policies') o+=PTYPES;
 if(dn('ctl-edit')) o+=propag(dn('ctl-enforce'));
 return done1(['ag-policy','ctl-edit','ctl-enforce'])+o;};
function spv(t){return {guardrails:sw('sp-gr','Guardrails for Retail Banking')+pvs(['gr']),cicd:pvs(['ev','iam','win']),budgets:'',mcp:pvs(['iam','rel'])}[t]||'';}
SCR.spokes=function(){var t=CAT[S.tab]?S.tab:'identity', c=CAT[t], fixed=dn('ag-spoke'), o=head('Spoke controls · Retail Banking','The same controls, per spoke. A spoke inherits every hub row and may add to it, never contradict it.');
 o+='<div class="con-ws"><div><span class="kl">Spoke</span><span class="con-sel">Retail Banking</span></div><div><span class="kl">Controller line</span>raj@example.com</div><div><span class="kl">Bundle</span>retail-banking v2 · on hub v6</div></div>';
 if(tgt()) o+='<div class="con-box con-tg"><h6>Create the spoke · end to end</h6><div class="con-kv"><div><span>Cognito group</span><code>aigp-spoke-retail</code></div><div><span>Console scope</span>Retail Banking: its use cases, environments dev, test, prod</div><div><span>Owner</span>raj@example.com</div><div><span>Controls</span>inherits hub v6; additions below</div><div><span>Stages</span>hub dev → test → prod (locked); the spoke may add stages, never override or remove them</div></div><p class="con-cap">The Admin then assigns users to this spoke. The Admin does not create spokes.</p><div class="con-acts">'+(dn('sp-create')?ok('Created'):A('sp-create','p'))+'</div></div>';
 o+=tabs(D.ctls,t,'Controls');
 var rows=c[2].slice(0,t==='cicd'?99:3).map(function(r){return [r.slice(0,2).join(' · '),'<span class="con-s no">locked · hub</span>'];});
 var add={identity:'Step-up sign-in for account data',models:'No customer data to model-b',budgets:'USD 2,000 / day for the spoke · throttle at 90%; agent and session limits under it (USD 20 / day per agent, USD 5 / session)',guardrails:'Denied topic: investment advice (spoke guardrail retail-extra)',interceptors:'4 claims-mask · REQUEST · after the hub interceptors',mcp:'claims-mcp (spoke MCP server, AgentCore Runtime) · claims-read · Retail Banking only',memory:'PII redaction in memory',cicd:'CI gate added: claims-data contract tests · Security review tightened to no medium findings'}[t];
 if(add) rows.push([add,'<span class="con-s pend">spoke addition</span>']);
 if(t==='models'&&dn('sp-edit')) rows.push([fixed?'Allow model-c for public product documents only':'Allow model-c for claims documents','<span class="con-s pend">spoke addition · draft</span>']);
 S.dis={'sp-check':!dn('sp-edit'),'sp-enforce':!dn('sp-check')||(t==='models'&&!fixed)}; var bad=dn('sp-check')&&t==='models'&&!fixed;
 o+='<div class="con-box"><h6>'+c[0]+'</h6>'+tbl(['Rule','Source'],rows)+spv(t)+'<div class="con-acts">'+(dn('sp-edit')?'<span class="con-s pend">Draft saved</span>':A('sp-edit'))+A('sp-check')+(dn('sp-enforce')?ok('Enforced · retail-banking v3'):A('sp-enforce','p'))+'</div>';
 if(dn('sp-check')){
  o+='<div class="con-gate '+(bad?'bad':'ok')+'" role="status"><b>'+(bad?'Deterministic check failed':'Deterministic check passed')+'</b><span>'+(bad?'"Allow model-c for claims documents" reverses the hub rule "model-c: not approved for customer data". Claims documents are customer data.':'Every spoke addition narrows or adds to hub v6. Nothing reverses it.')+'</span></div>';
  o+='<div class="con-box"><h6>'+SPARK+' Contradiction Check agent · advisory · '+(bad?'conflict found':'no conflict')+'</h6><p>'+(bad?'The hub blocks model-c for customer data, so a spoke cannot allow it for claims. Automated-reasoning finding: overly permissive (customer data can reach model-c). Suggested fix: allow model-c only for public product documents.':'No spoke addition widens or reverses a hub rule. Automated reasoning: no overly permissive, overly restrictive or unsatisfiable findings.')+'</p>'+(bad?'<div class="con-acts">'+A('ag-spoke','p','Apply suggested fix')+'</div>':'')+'</div>';}
 o+='<p class="con-cap">Confirm spoke unlocks when the deterministic check passes. The agent only explains.</p>';
 o+='</div>';
 if(t==='cicd') o+='<div class="con-gate bad" role="status"><b>Refused: deterministic check failed</b><span>A draft that removes the hub gate "IAM analysis" or lowers "Evaluations" below 0.85 is refused. A spoke may add or tighten a hub step, never remove or weaken one.</span></div><div class="con-box"><h6>'+SPARK+' Contradiction Check agent · advisory</h6><p>Hub v6 requires IAM analysis on every release, so removing it would let unchecked IAM policies reach production. Suggested fix: keep the hub gate and add your claims-data check after it. The agent explains; the deterministic check decides.</p></div><p class="con-cap">Build runs the resolved CI and Execution runs the resolved CD: hub v6 plus retail-banking v3.</p>';
 if(t==='memory') o+='<div class="con-box"><h6>Use-case memory · onboarding-agent</h6>'+tbl(['Memory','Strategy','Set by'],[['Short-term','session events, expiry 30 days','Controller'],['Long-term','SEMANTIC · records 365 days','Controller'],['Long-term','USER_PREFERENCE · records 365 days','Controller'],['Long-term','SUMMARIZATION · records 90 days','Controller'],['Long-term','EPISODIC, custom override or self-managed','Builder may add, within the hub rules']])+'<p class="con-cap">The Builder may add strategies but cannot remove or weaken these.</p></div>';
 if(dn('sp-edit')) o+=propag(dn('sp-enforce'));
 return done1(['sp-edit','ag-spoke','sp-enforce'])+o;};
var STAGES=['draft','candidate','approved','deployed','deprecated','retired'];
SCR.registry=function(){var t=S.tab||'hub', f=S.rf||'all', so=S.rs||'name', o=head('Registry','Approved tools (retrieval included), MCP servers, agents and models, at hub and spoke level, with each entry\'s lifecycle stage, in AWS Agent Registry.');
 o+=tabs([['hub','Hub'],['spoke','Retail Banking'],['payments','Payments']],t,'Registry view');
 var seg=function(l,k,list,cur){return '<div><span class="kl">'+l+'</span><span class="con-seg" role="group" aria-label="'+l+'">'+list.map(function(x){return '<button type="button" data-k="reg:'+k+':'+x[0]+'" aria-pressed="'+(cur===x[0])+'">'+x[1]+'</button>';}).join('')+'</span></div>';};
 o+='<div class="con-ws">'+seg('Filter','f',[['all','All']].concat(STAGES.map(function(x){return [x,x];})),f)+seg('Sort','s',[['name','Name'],['stage','Stage'],['kind','Kind']],so)+'</div>';
 var hub=[['doc-search','retrieval tool','2.1.0','team:knowledge'],['calendar-mcp','MCP server','1.2.0','team:platform'],['ticket-create','tool','1.0.3','team:support'],['summarise','skill','0.4.0','team:platform'],['model-a','model','us-west-2','platform']];
 var rows=t==='hub'?hub.map(function(r){return r.concat(['Hub',ok('KMS-signed')]);}):
  t==='spoke'?[['doc-search','retrieval tool','2.1.0','team:knowledge','Picked from hub'],['model-a','model','us-west-2','platform','Picked from hub'],['calendar-mcp','MCP server','1.2.0','team:platform','Picked from hub'],['claims-mcp','MCP server','0.2.0','team:retail','Spoke entry'],['claims-lookup','tool','0.3.0','team:retail','Spoke entry'],['onboarding-agent','agent release','1.3.0','team:knowledge','Spoke release']].map(function(r){return r.concat([ok('KMS-signed')]);}):
  [['ticket-create','tool','1.0.3','team:support','Picked from hub'],['fraud-score','tool','2.2.0','team:payments','Spoke entry'],['fraud-score','tool','2.1.0','team:payments','Spoke entry'],['chargeback-bot','agent release','0.2.0','team:payments','Spoke release']].map(function(r){return r.concat([ok('KMS-signed')]);});
 var stg={'doc-search':'deployed','ticket-create':'deployed','summarise':'approved','model-a':'deployed','calendar-mcp':'deployed','claims-mcp':'candidate','claims-lookup':'candidate','onboarding-agent':'deployed','fraud-score':'deployed','fraud-score2.1.0':'deprecated','chargeback-bot':'draft'};
 if(t==='hub') rows.push(['ticket-create','tool','0.9.0','team:support','Hub',ok('KMS-signed')],['summarise','skill','0.3.0','team:platform','Hub',ok('KMS-signed')]);
 rows=rows.map(function(r){var g=stg[r[0]+r[2]]||(r[2]==='0.9.0'?'retired':r[2]==='0.3.0'?'deprecated':stg[r[0]]); return r.slice(0,5).concat([g,r[5]]);});
 var sel=f==='all'?rows:rows.filter(function(r){return r[5]===f;}), ci={name:0,kind:1,stage:5}[so];
 sel.sort(function(a,b){return so==='stage'?STAGES.indexOf(a[5])-STAGES.indexOf(b[5]):a[ci]<b[ci]?-1:a[ci]>b[ci]?1:0;});
 o+=sel.length?tbl(['Entry','Kind','Version','Owner','Level','Stage','Signature'],sel.map(function(r){return r.slice(0,5).concat(['<span class="con-s '+({deployed:'ok',approved:'ok',deprecated:'pend',retired:'no'}[r[5]]||'pend')+'">'+r[5]+'</span>',r[6]]);})):'<p class="con-cap">No entries at stage '+esc(f)+' in this view.</p>';
 o+='<p class="con-cap">Stages: '+STAGES.join(' → ')+'.</p>';
 if(t==='spoke') o+='<div class="con-acts">'+(dn('sp-pick')?ok('Selection saved · Builders in Retail Banking see only these'):A('sp-pick','p'))+'</div>';
 return o+'<p class="con-cap">Builders in a spoke see only that spoke\'s registry.</p>';};
SCR.qualify=function(){var t=S.tab==='cand'?'cand':'evidence', ev=dn('ev-approve'), o=head('Candidate reviews','Approve the candidate\'s evidence first, then approve and register the candidate.');
 o+=tabs([['evidence','1 Evidence approval'],['cand','2 Candidate approval']],t,'Review steps');
 var K='<div class="con-kv"><div><span>Candidate</span><code>candidate:onboarding-agent@1.4.0</code></div><div><span>Digest</span>'+dig('sha256:e03…')+'</div><div><span>Bundles</span><code>hub@v6 + retail-banking@v2</code></div><div><span>Submitted by</span>builder:ben</div></div>';
 if(t==='evidence'){
  o+='<div class="con-box con-tg"><h6>Evidence for onboarding-agent 1.4.0'+tb(1)+'</h6>'+K
  +'<table class="con-t"><caption class="con-cap" style="text-align:left">Conformance evidence: where and how it meets each rule</caption><thead><tr><th>Rule</th><th>Met via</th><th>State</th></tr></thead><tbody>'+[['Signed, immutable artifacts','ECR and S3 digests, KMS signature, SBOM, provenance'],['Identity on every call','AgentCore Identity: user, agent, use case, request'],['Models from the catalog','model-a · us-west-2'],['Signed tools only','doc-search 2.1.0, KMS-signed'],['Logging and tracing','OpenTelemetry to the approved sinks'],['Budget binding','USD 50 / day'],['Spoke retail-banking v2','no customer data to model-b: met'],['Quality bar, tier 2','eval 0.91 against 0.85']].map(function(r){return '<tr><td>'+r[0]+'</td><td>'+r[1]+'</td><td><span class="con-s ok">Meets</span></td></tr>';}).join('')+'</tbody></table>'
  +(dn('ag-evidence')?'<p class="con-cap">Draft review attached by the Evidence Review agent. It advises; you decide.</p>':'')
  +'<div class="con-acts">'+(ev?'<span class="con-s ok">Evidence approved</span>'+hb('tab:cand','Go to candidate approval','p'):A('ev-approve','p'))+A('ev-finding')+'</div></div>';
  o+='<div class="con-box con-tg"><h6>Running release onboarding-agent 1.3.0 · last 7 days'+tb(1)+'</h6><table class="con-t"><thead><tr><th>Evidence</th><th>Source</th><th>Reading</th></tr></thead><tbody><tr><td>Policy decisions</td><td>Policy decision logs</td><td>1,204 allowed · 3 denied (ADMISSION_DENIED)</td></tr><tr><td>Budget</td><td>CloudWatch</td><td>USD 31 of 50 / day peak</td></tr><tr><td>Quality in production</td><td>Evaluations (online)</td><td>0.89 against 0.85</td></tr><tr><td>Control actions</td><td>CloudTrail</td><td>bundle v6 published by ana</td></tr><tr><td>Finding from Observe</td><td>EventBridge, SNS</td><td>retry rule too loose on doc-search</td></tr></tbody></table></div>';
  var en=ev?'ev-approve':dn('ev-finding')?'ev-finding':dn('ag-evidence')?'ag-evidence':null; if(en) o=note('ok',esc(ACT[en].n))+o; return o;}
 o+='<div class="con-box con-tg"><h6>Candidate from Build'+tb(1)+'</h6>'+K+'<div class="con-kv"><div><span>Evidence</span>'+(ev?ok('Approved'):nos('Not approved'))+'</div></div>'
  +(ev?'<div class="con-acts">'+(dn('q-qualify')?'<span class="con-s ok">Approved</span>'+(dn('q-register')?'<span class="con-s ok">Registered</span>':A('q-register','p')):A('q-qualify','p')+A('q-reject'))+'</div>':'<p class="con-cap">Approve appears only after the evidence is approved.</p><div class="con-acts">'+hb('tab:evidence','Go to evidence approval','p')+'</div>')+'</div>';
 var qn=dn('q-register')?'q-register':dn('q-qualify')?'q-qualify':dn('q-reject')?'q-reject':null; if(qn) o=note('ok',esc(ACT[qn].n))+o;
 return o;};

/* Builder */
SCR.usecases=function(){var o=head('My use cases','Use cases in your scope: spoke Retail Banking.');
 o+='<div data-ov-plane="build"></div>';
 o+=tbl(['Use case','Spoke','Running','In onboarding','Owner'],[['onboarding-agent','Retail Banking','1.3.0 · prod','1.4.0','team:knowledge'],['claims-triage','Retail Banking','0.9.2 · prod','none','team:claims'],['branch-faq','Retail Banking','none','0.1.0','team:knowledge']]);
 return o+'<div class="con-acts">'+hb('nav:build','Onboard a build','p')+'</div>';};
var BSTEPS=[['usecase','1 Use case'],['repo','2 Repository'],['inherited','3 Hub and spoke rules'],['memory','4 Memory'],['review','5 Agent review'],['proofs','6 Proofs'],['bundle','7 Package'],['nominate','8 Submit']];
SCR.build=function(){var t=BSTEPS.some(function(x){return x[0]===S.tab;})?S.tab:'usecase', o=head('Onboard a build','Bring your code. Prove it against the hub and spoke rules. Package it signed and immutable. Submit it to Control.');
 o+='<div class="con-stepper">'+tabs(BSTEPS,t,'Onboarding steps')+'</div>';
 var B='<div class="con-box">';
 if(t==='usecase') o+=B+'<h6>What you build</h6><div class="con-kv"><div><span>Kind</span><span class="con-seg" role="group" aria-label="Kind"><button type="button" data-k="noop" aria-pressed="'+!dn('b-mcp')+'">Use case</button><button type="button" data-k="noop" aria-pressed="'+dn('b-mcp')+'">MCP server</button></span></div>'+(dn('b-mcp')?'<div><span>MCP server</span>claims-mcp · spoke Retail Banking · AgentCore Runtime</div><div><span>Tools</span>claims-lookup, claims-status · schemas reviewed</div>':'')+'</div>'+(dn('b-create')&&!dn('b-mcp')?'<div class="con-acts">'+A('b-mcp')+'</div>':'')+(dn('b-mcp')?'<p class="con-cap">The same eight steps follow: repository, rules, review, proofs, package and submit to Control for the spoke catalog.</p>':'')+'</div>'+B+'<h6>Use case</h6><div class="con-kv"><div><span>Spoke</span><span class="con-sel">Retail Banking</span></div><div><span>Use case</span>onboarding-agent</div><div><span>Owner</span>team:knowledge</div><div><span>Registered in</span>AWS Agent Registry</div></div><div class="con-acts">'+(dn('b-create')?ok('Created'):A('b-create','p'))+'</div></div>';
 if(t==='repo') o+=B+'<h6>Repository</h6><div class="con-kv"><div><span>Connection</span>AWS CodeConnections · GitHub</div><div><span>Repository</span>example-org/onboarding-agent</div><div><span>Branch</span>main · 4f2a9c1</div></div><p class="con-cap">There is no code editor here. You change code in your repository.</p><div class="con-acts">'+(dn('b-link')?ok('Linked'):A('b-link','p'))+'</div></div>';
 if(t==='inherited') o+=B+'<h6>How the rules inherit <span class="con-vo">view only</span></h6><div class="con-inh">'
  +'<div class="con-inn hub"><b>Hub v6 · universal</b><ul><li>15 controls</li><li>Gateway ENFORCE · signed tools only</li><li>Tier 2 quality bar 0.85</li><li>Contract tests for every tool</li></ul></div><div class="con-ina" aria-hidden="true">→<span>inherits</span></div>'
  +'<div class="con-inn spk"><b>Spoke retail-banking v2</b><ul><li>+ no customer data to model-b</li><li>+ USD 2,000 / day</li><li>+ denied topic: investment advice</li><li>+ PII redaction in memory</li></ul><span class="con-mu">expands the hub, never contradicts it</span></div><div class="con-ina" aria-hidden="true">→<span>inherits</span></div>'
  +'<div class="con-inn uc"><b>onboarding-agent · effective</b><ul><li>hub + spoke rules</li><li>model-a, model-b · us-west-2</li><li>doc-search 2.1.0 (retrieval tool) · calendar-mcp (shared MCP server)</li></ul></div></div>'+tbl(['Inherited','Value','Enforced by'],[['Budget','USD 50 / day · warn 80% · refuse 100% (LoB USD 2,000, account USD 5,000)','Execution'],['Guardrails','pii-strict v3 (hub: content filters, denied topics, PII, prompt attack, contextual grounding) · + investment-advice denied topic (spoke)','Execution, on every model route'],['Interceptors','pii-redact, audit-tag, response-scrub (hub) · claims-mask (spoke)','Execution, at the Gateway']].map(function(r){return [r[0]+' <span class="con-vo">view only</span>',r[1],r[2]];}))+'<p class="con-cap">From AppConfig and Agent Registry. The build fails on anything else, or on a missing binding.</p><div class="con-acts">'+A('b-cont','p')+'</div></div>';
 if(t==='memory'){var ad=dn('b-mem'), L='<span class="con-s no">locked · Controller</span>'; o+=B+'<h6>Memory for onboarding-agent</h6>'+tbl(['Memory','Strategy','Source'],[['Short-term','session events, expiry 30 days',L],['Long-term','SEMANTIC · records 365 days',L],['Long-term','USER_PREFERENCE · records 365 days',L],['Long-term','SUMMARIZATION · records 90 days',L]].concat(ad?[['Long-term','EPISODIC · records 90 days (matches SUMMARIZATION)','<span class="con-s pend">Builder addition</span>']]:[]))+'<p class="con-cap">Namespace <code>/tenant/{tenantId}/actor/{actorId}/</code>, encrypted with <code>alias/onboarding-agent-memory</code>. You can add strategies within the hub rules; you cannot remove or weaken the Controller\'s.</p><div class="con-acts">'+(ad?ok('Strategy added'):A('b-mem','p'))+'</div></div>';}
 if(t==='review') o+=B+'<h6>Build Review agent findings</h6>'+tbl(['Area','Finding','Rule','Suggested fix'],[['Contracts','doc-search has no contract test','Hub: AIGP best practices','add the contract test'],['Config','tracing not bound','Hub: sinks','bind OpenTelemetry to the approved sink'],['Best practices','doc-search pinned to 2.0.0','Hub: tools and agents','pin 2.1.0'],['Security (AWS Security Agent)','no high-risk issues','Hub: security standards','none']].map(function(r){return r.slice(0,3).concat([r[3]+(dn('ag-review')&&r[3]!=='none'?' <span class="con-s ok">in the patch</span>':'')]);}))+'<p class="con-cap">The agent never writes into your repository. You apply the fixes there.</p></div>';
 if(t==='proofs'){var ran=dn('b-ci'); o+=B+'<h6>Proofs Control asks for</h6><p class="con-cap">The resolved CI baseline: hub v6 gates plus retail-banking v3 additions.</p>'+tbl(['Proof','Produced by','State'],[['Contract tests for every tool','CodeBuild'],['Tier 2 evaluation, 0.85 or higher',prof()==='production'?'AgentCore Evaluations':'AgentCore Evaluations · off by default in demo'],['Security review, no high findings','AWS Security Agent'],['Budget binding, USD 50 / day','AWS Budgets'],['IAM analysis: validation, custom checks, external and unused access','IAM Access Analyzer']].map(function(r){return r.concat([ran?ok('Passed'):nos('Not run')]);}))+pvs(['ev','iam'])+'<div class="con-acts">'+(ran?'':A('b-ci','p'))+'</div></div>';}
 if(t==='bundle'){var pk=dn('b-package'); o+=B+'<h6>Package</h6>'+tbl(['Artifact','Stored in','Immutability','Signature'],[['Container image onboarding-agent:1.4.0','Amazon ECR','tag immutability'],['IaC template','Amazon S3',prof()==='production'?'Object Lock':'none in demo'],prof()==='production'&&['SBOM','Amazon S3','Object Lock'],prof()==='production'&&['Provenance (SLSA)','Amazon S3','Object Lock'],['Hook-up kit: template, parameters, IAM and KMS policies, lint and guard results, digests','Amazon S3',prof()==='production'?'Object Lock':'none in demo']].filter(Boolean).map(function(r){return r.concat([pk?ok('KMS-signed'):nos('Not signed')]);}))
  +'<div class="con-gate '+(pk?'ok':'bad')+'" role="status"><b>'+(pk?'Gate check passed':'Gate refuses this package as it is')+'</b><span>'+(pk?(prof()==='production'?'Signature valid, ECR tag immutability on, S3 Object Lock on, SBOM and SLSA provenance present.':'Signature on the kit and bundles valid. Demo: no SBOM, SLSA provenance or Object Lock.'):'The gate accepts only a KMS-signed package.')+'</span></div>'+tbl(['Use-case key','Encrypts','Rotation'],[['<code>alias/onboarding-agent-data</code>','runtime, DynamoDB state, S3 artifacts'],['<code>alias/onboarding-agent-memory</code>','AgentCore Memory'],['<code>alias/onboarding-agent-logs</code>','CloudWatch Logs']].map(function(r){return r.concat([pk?ok(prof()==='production'?'Created · rotation on':'Created · one use-case key, rotation off'):nos('Not created')]);}))+'<div class="con-kv">'+pvs(['rel','keys'])+'<div><span>Signing key</span><code>alias/control-signing</code> · stays with Control; Build calls Sign with it (the Build pipeline role may only Sign)</div></div><div class="con-acts">'+(pk?'':A('b-package','p'))+'</div></div>';}
 if(t==='nominate') o+=B+'<h6>Submit to Control</h6><div class="con-kv"><div><span>Candidate</span><code>candidate:onboarding-agent@1.4.0</code></div><div><span>Digest</span>'+dig('sha256:e03…')+'</div><div><span>Signature</span>KMS-signed</div><div><span>Bundles</span><code>hub@v6 + retail-banking@v2</code></div></div><div class="con-acts">'+(dn('b-nominate')?ok('Submitted to Control'):A('b-nominate','p'))+'</div></div>';
 return done1(['b-create','b-link','b-mem','ag-review','b-ci','b-package','b-nominate'])+o;};
SCR.releases=function(){var t=S.tab||'platform'; var o=head('Releases','Inspect platform packages, deployed agent systems, and '+(tgt()?'platform capabilities.':'the platform capability portfolio.'));
 o+=tabs([['platform','AIGP platform'],['agents','Deployed agents'],['caps','Capabilities']],t,'Release views');
 if(!tgt()) o+=note('warn','Today the third tab and this description use an internal code name instead of "Capabilities" (gap 23). CON-2 renames them.');
 if(t==='platform') o+='<table class="con-t"><thead><tr><th>Package</th><th>Version</th><th>Signature</th></tr></thead><tbody><tr><td>aigp-sdk</td><td>sample 2026.10</td><td><span class="con-s ok">Verified</span></td></tr></tbody></table>';
 else if(t==='agents') o+='<table class="con-t"><thead><tr><th>Agent system</th><th>Version</th><th>Deployed by</th><th>State</th></tr></thead><tbody><tr><td>onboarding-agent</td><td>1.4.0</td><td>'+who()+':lee</td><td><span class="con-s ok">Verified</span></td></tr></tbody></table><p class="con-cap">Verified is deployment evidence, not live status.</p>';
 else o+='<p>Capability domains with ownership, adoption and evidence. Public API names stay in code font.</p>';
 return o;};


/* Executor: E1-E4 */
function exe(sec){var TB={xuni:['shared','enforce'],lifecycle:['nominated','apply','executing','retiring','observe']}[sec], t=TB.indexOf(S.tab)>=0?S.tab:TB[0], isOp=can('x-prepare');
 var o=head(NAMES[sec],{xuni:'Deploy and run the shared platform and the hub policies. Apply Control\'s interventions at the shared Gateway.',lifecycle:'Prepare the exact plan, pass the gate, have a second Executor approve it, run the hook-up flow per stage, promote, then run the lifecycle.'}[sec]);
 if(sec==='lifecycle') o+='<p class="con-cap">Runs the resolved CD baseline from Control: hub v6 stages, flow steps, promotion, rollback and retirement rules, plus the retail-banking v3 additions.</p>'+pvs(['iam','win','keys']);
 var stg=['Registered','Prepared','Approved','Hooked up','Promoted','Verified'], n=dn('x-execute')?5:dn('x-apply')?4:dn('x-approve')?3:dn('x-prepare')?2:1;
 if(sec==='lifecycle') o+='<ol class="con-strip" aria-label="Execution stages">'+stg.map(function(x,i){return '<li class="'+(i<n?'d':i===n?'c':'')+'">'+x+'</li>';}).join('')+'</ol>';
 o+=sec==='xuni'?tabs([['shared','Shared platform and hub policies'],['enforce','Enforcement and interventions']],t,'Execute universal views'):tabs([['nominated','Exact plan and approval'],['apply','Hook-up flow'],['executing','Running'],['retiring','Retiring'],['observe','Observability wiring']],t,'Lifecycle stages');
 if(t==='apply'){var fl=dn('x-apply'), ap=dn('x-approve'), pr=dn('x-execute'); S.dis={'x-apply':!ap,'x-execute':!fl};
  o+='<div class="con-box"><h6>Hook-up flow for onboarding-agent 1.4.0 · deterministic · after approval</h6><ol class="con-strip" aria-label="Hook-up flow">'+['Preflight (live facts)','Apply: bind shared services, deploy dedicated services','Read back','Test call'].map(function(x){return '<li class="'+(fl?'d':'')+'">'+x+'</li>';}).join('')+'</ol>'
   +tbl(['Stage','Environment','Digest','Approval and flow'],[['1','<code>environment:dev</code>',dig('sha256:7b0…'),fl?ok('Approved · flow passed'):ap?'<span class="con-s pend">Approved · '+win()+' h window open</span>':nos('Waiting for approval')],['2','<code>environment:test</code>',dig('sha256:7b0…'),pr?'<span class="con-s pend">Promoted · flow running</span>':nos('Waiting for dev')],['3','<code>environment:prod</code>',dig('sha256:7b0…'),'<span class="con-s pend">Own signed approval: an Executor who is not the preparer</span>']])
   +'<p class="con-cap">Stage list from hub v6 (dev, test, prod, in one account). A spoke may add stages, never override or remove the hub\'s. The same signed digest runs at every stage.</p>'
   +'<div class="con-kv"><div><span>Package</span><code>candidate:onboarding-agent@1.4.0</code></div><div><span>Signature</span>KMS-signed · verified</div><div><span>Release approved by</span>controller:ana</div><div><span>Stage approval</span>'+(ap?'executor:kim · KMS-signed · '+win()+' h window':'not yet')+'</div></div>'
   +'<ul class="con-locked">'+['Gateway targets, interceptors (lambda:InvokeFunction for AIGP\'s interceptor role), AgentCore Identity, IAM','AgentCore Runtime, Memory, Secrets Manager, DynamoDB state, isolated VPC','Encryption: use-case keys from Build'].map(function(x){return '<li>'+x+'<span class="con-s '+(fl?'ok':'no')+'">'+(fl?'Applied, read back':'In the flow\'s apply state')+'</span></li>';}).join('')+'</ul>'
   +'<p class="con-cap">The window covers approval → apply → read back. A retry reuses the approval; a failed step does not restart the window. On a failed step, the Deployment Planning agent explains it and drafts the fix; it is never the gate.</p>'
   +'<div class="con-acts">'+(fl?ok('Flow done in dev'):A('x-apply','p'))+(pr?ok('Promoted to test'):A('x-execute'))+'</div></div>';
  var an=pr?'x-execute':fl?'x-apply':null; if(an) o=note('ok',esc(ACT[an].n))+o; return o;}
 if(!isOp) o+=note('info','Read only for '+esc(R().name)+': Prepare, Approve and Execute stay disabled. Separation of duties is by design.');
 function gate(ok,txt){return '<div class="con-gate '+(ok?'ok':'bad')+'" role="status"><b>'+(ok?'Plan matches bundle v6':'Refused: plan deviates from bundle v6')+'</b><span>'+txt+'</span>'+(ok?'':refusal('AIGP_PLAN_DEVIATES','plan adds, changes or omits what bundle v6 defines','req-5ad1c…'))+'</div>';}
 if(t==='shared'){
  o+='<div class="con-box con-tg"><h6>Shared platform · deployed once'+tb(1)+'</h6><table class="con-t"><thead><tr><th>Shared service</th><th>From bundle v6</th><th>State</th></tr></thead><tbody>'+[['AgentCore Gateway and Lambda interceptors','routes, admission, settlement'],['Policy Engine','universal policies (the hub)'],['Bedrock Guardrails','pii-strict v3 (the hub), pinned on every model route'],['Agent Registry','approved tools and agents'],['Bedrock inference profiles','model-a · us-west-2'],['MCP servers and tools (Gateway targets)','calendar-mcp, hr-directory-mcp, doc-search (retrieval)'],['CloudWatch sinks','logs, traces, audit']].map(function(r){return '<tr><td>'+r[0]+'</td><td>'+r[1]+'</td><td><span class="con-s '+(dn('x-shared')?'ok':'no')+'">'+(dn('x-shared')?'Deployed':'Planned')+'</span></td></tr>';}).join('')+'</tbody></table>'
   +gate(true,'Nothing added, changed or omitted. CloudFormation change set checked before deploy.')
   +'<div class="con-acts">'+(dn('x-shared')?'<span class="con-s ok">Shared platform deployed</span>':A('x-shared','p'))+'</div></div>';
  if(dn('x-shared')) o+='<div class="con-box con-tg"><h6>Policies from the signed bundles <span class="con-vo">view only</span>'+tb(1)+'</h6><ul class="con-locked">'+['Hub v6: universal policies'].map(function(x){return '<li>'+x+'<span class="con-s '+(dn('x-pol')?'ok':'no')+'">'+(dn('x-pol')?'Loaded':'Not loaded')+'</span></li>';}).join('')+'</ul><p class="con-cap">Loaded into AgentCore Policy, never edited here. The bundles are view only.</p><div class="con-acts">'+(dn('x-pol')?'':A('x-pol','p'))+'</div></div>';
  var sn=dn('x-pol')?'x-pol':dn('x-shared')?'x-shared':null; if(sn) o=note('ok',esc(ACT[sn].n))+o; return o;}
 if(t==='enforce'){
  o+='<div class="con-box con-tg"><h6>Checked on every call at the shared Gateway'+tb(1)+'</h6><table class="con-t"><thead><tr><th>Check</th><th>From</th><th>State</th></tr></thead><tbody>'+[['Identity','AgentCore Identity'],['Tool signature','hub catalog'],['A2A','agent-to-agent calls to agents registered as Gateway targets'],['Policy','AgentCore Policy, hub + spoke'],['Model route','hub + spoke routes'],['Interceptors','AIGP interceptors chain hub then spoke Lambda ARNs'],['Budget','account, LoB, use case, agent (workload identity) and session (AIGP hold + Dogwood sum): Gateway admission, AWS Budgets actions'],['Guardrails','Bedrock Guardrails pii-strict v3 (hub) + spoke additions, on every model route; Dogwood reads the score']].map(function(r){var d=prof()==='demo', st=d&&r[0]==='Policy'?'<span class="con-s pend">Policy engine LOG_ONLY (demo)</span>':d&&r[0]==='Guardrails'?'<span class="con-s pend">Off by default (demo) · Control can turn on</span>':'<span class="con-s ok">Enforced</span>';return '<tr><td>'+r[0]+'</td><td>'+r[1]+'</td><td>'+st+'</td></tr>';}).join('')+'</tbody></table></div>';
  o+=pvs(['pe','gr','ic']); o+='<div class="con-box con-tg"><h6>Interventions from Control'+tb(1)+'</h6><ul class="con-locked"><li>Disable route model-b fallback'+(dn('x-route')?'<span class="con-s ok">Applied</span>':A('x-route','p'))+'</li><li>Revoke credential for ticket-create'+(dn('x-revoke')?'<span class="con-s ok">Applied</span>':A('x-revoke'))+'</li><li>Pause onboarding-agent (incident-1234)'+(dn('x-pause-ok')?'<span class="con-s bad">Paused · 14 min left</span>':A('x-pause','warn'))+'</li></ul></div>';
  var en=dn('x-pause-ok')?'x-pause-ok':dn('x-revoke')?'x-revoke':dn('x-route')?'x-route':null; if(en) o=note(en==='x-pause-ok'?'warn':'ok',esc(ACT[en].n))+o; return o;}
 if(t==='observe'){
  o+='<div class="con-box con-tg"><h6>Telemetry for onboarding-agent'+tb(1)+'</h6><ul class="con-locked">'+['Logs and metrics: CloudWatch centralization, cross-account','Traces: AgentCore Observability, X-Ray','Cost: cost allocation tags, CUR 2.0'].map(function(x){return '<li>'+x+'<span class="con-s '+(dn('x-wire')?'ok':'no')+'">'+(dn('x-wire')?'Wired':'Not wired')+'</span></li>';}).join('')+'</ul><div class="con-acts">'+(dn('x-wire')?'':A('x-wire','p'))+'</div></div>';
  var on=dn('x-wire')?'x-wire':null; if(on) o=note('ok',esc(ACT[on].n))+o; return o;}
 if(t==='nominated'){
  var gateOk=!tgt()||dn('x-gate-ok');
  S.dis={'x-approve':!dn('x-ready')||!gateOk,'x-gate-ok':!dn('x-gate')};
  o+='<table class="con-t"><caption class="con-cap" style="text-align:left">'+(tgt()?'Control-approved releases':'Nominated candidates')+'</caption><thead><tr><th>Candidate</th><th>'+(tgt()?'Approved by':'Nominated by')+'</th><th>Target</th><th>State</th></tr></thead><tbody><tr><td><code>candidate:onboarding-agent@1.4.0</code></td><td>'+(tgt()?'controller:ana':'builder:ben')+'</td><td>dev</td><td><span class="con-s ok">'+(tgt()?'Registered':'Certified')+'</span></td></tr></tbody></table>';
  if(tgt()&&dn('ag-plan')&&!dn('x-prepare')) o+=note('info','Draft plan from the Deployment Planning agent is loaded. Prepare it to get the exact plan.');
  o+='<div class="con-acts">'+(dn('x-prepare')?'<span class="con-s ok">Prepared</span>':A('x-prepare','p'))+'</div>';
  if(dn('x-prepare')){
   o+='<div class="con-box"><h6>Deployment review</h6><div class="con-kv"><div><span>Exact plan</span>'+dig('plan_digest sha256:'+(dn('x-gate-ok')?'7b0…':'5ad…'))+'</div><div><span>Prepared by</span>'+who()+':lee</div><div><span>Prepared operation</span>CloudFormation change set'+(prof()==='production'?' (adopter worker, not shipped)':' (reference adapter)')+'</div></div>'
    +(tgt()?'<p class="con-help con-tg">The exact plan is the full list of changes below, fingerprinted. Approval covers this list only; any change needs a new approval.</p>':'');
   if(tgt()){o+='<div class="con-tg" style="margin-top:8px">';
    if(!dn('x-gate')) o+='<div class="con-acts">'+A('x-gate')+'</div>';
    else if(!dn('x-gate-ok')) o+=gate(false,'Adds a fallback model route to model-a called from us-east-1 (from the deployment parameters). Bundle v6 allows calls from us-west-2 only. DynamoDB state is encrypted with an AWS owned key, not the approved <code>alias/onboarding-agent-data</code>. The Executor cannot widen the bundle; only Control can, by publishing again.')+'<div class="con-acts">'+A('x-gate-ok','p')+'</div>';
    else o+=gate(true,'Nothing added, changed or omitted.');
    var kg=dn('x-gate-ok'); if(dn('x-gate')) o+='<table class="con-t"><caption class="con-cap" style="text-align:left">KMS enforcement: the gate refuses any resource without the approved key</caption><thead><tr><th>Resource</th><th>Approved key</th><th>State</th></tr></thead><tbody>'+[['AgentCore Runtime','alias/onboarding-agent-data',1],['AgentCore Memory','alias/onboarding-agent-memory',1],['DynamoDB state','alias/onboarding-agent-data',kg],['CloudWatch log group','alias/onboarding-agent-logs',1]].map(function(r){return '<tr><td>'+r[0]+'</td><td><code>'+r[1]+'</code></td><td>'+(r[2]?ok('Approved key'):'<span class="con-s bad">Refused: AWS owned key</span>')+'</td></tr>';}).join('')+'</tbody></table>';
    o+='</div>';}
   o+='<div class="con-acts">'+A('x-ready')+'</div>';
   if(dn('x-ready')) o+='<table class="con-t"><caption class="con-cap" style="text-align:left">Readiness checks</caption><tbody><tr><td>Required readiness reports</td><td><span class="con-s ok">Readiness passed</span></td></tr><tr><td>Coverage</td><td><span class="con-s ok">Readiness and coverage complete</span></td></tr></tbody></table><table class="con-t"><caption class="con-cap" style="text-align:left">Provider effects</caption><thead><tr><th>Resource</th><th>Action</th><th>Replacement</th></tr></thead><tbody><tr><td>AgentRuntime onboarding-agent</td><td>Modify</td><td>No</td></tr><tr><td>GatewayTarget doc-search</td><td>Add</td><td>n/a</td></tr></tbody></table><p class="con-cap">Removals blocked.</p>';
   var sod=tgt()&&!dn('x-approve');
   o+='<div class="con-acts">'+(dn('x-approve')?'<span class="con-s ok">Approved · '+win()+' h window open for dev</span>':A('x-approve','p'))+'</div>';
   if(sod&&dn('x-ready')) o+='<div class="con-note info con-tg"><span><b>Separation of duties:</b> executor:lee prepared this plan, so lee sees "Waiting for a second Executor to approve". '+(R().user==='kim'?'You are signed in as kim, so you can approve it.':'Here executor:kim approves.')+'</span></div>';
   o+='<div class="con-kv"><div><span>Approval proof</span>'+(tgt()?'<span class="con-tg">KMS-signed (demo and production)</span>':'<span class="con-mu">not shown today</span>')+'</div>'+(dn('x-approve')?'<div><span>Approved by</span>executor:'+(tgt()?'kim':'lee')+'</div>':'')+'</div></div>';
   if(dn('x-approve')) o=note('ok','Approved by executor:kim. The '+win()+' h window for dev starts now; run the hook-up flow on the Hook-up flow tab.')+o; else if(dn('x-gate-ok')&&tgt()) o=note('ok',esc(ACT['x-gate-ok'].n))+o;}
  return o;}
 if(t==='executing'){
  if(!dn('x-execute')) return o+'<div class="con-box"><h6>Execution timeline and evidence</h6><p>No verified agent releases exist in this environment.</p><p class="con-cap">Empty state: nothing has been executed in this scope yet.</p></div>';
  if(tgt()){var paused=dn('x-pause-ok')&&!dn('x-restore'), rb=dn('x-rollback');
   o+='<div class="con-box con-tg"><h6>Lifecycle and traffic'+tb(1)+'</h6><div class="con-kv"><div><span>onboarding-agent</span>'+(paused?'<span class="con-s bad">Paused · 14 min left</span>':'<span class="con-s ok">Serving '+(rb?'1.3.0':'1.4.0')+'</span>')+'</div></div><div class="con-acts">'+(rb?'<span class="con-s ok">Rolled back to 1.3.0</span>':A('x-rollback'))+A('x-pause','warn')+'</div>';
   if(dn('x-pause-ok')) o+='<table class="con-t"><caption class="con-cap" style="text-align:left">Active pauses</caption><thead><tr><th>Target</th><th>Level</th><th>Reason</th><th>Time left</th><th></th></tr></thead><tbody>'+(dn('x-restore')?'<tr><td colspan="5">No active pauses.</td></tr>':'<tr><td>onboarding-agent</td><td>Use case</td><td>incident-1234</td><td>14 min</td><td>'+A('x-restore')+'</td></tr>')+'</tbody></table>';
   o+='</div>';
   if(dn('x-restore')) o=note('ok',esc(ACT['x-restore'].n))+o; else if(dn('x-pause-ok')) o=note('warn',esc(ACT['x-pause-ok'].n))+o; else if(rb) o=note('ok',esc(ACT['x-rollback'].n))+o;}
  o+='<div class="con-box"><h6>Execution timeline and evidence</h6><ul class="con-tl">'+[['Registered','controller:ana · candidate digest sha256:e03…'],['Prepared',who()+':lee · plan_digest sha256:'+(tgt()?'7b0…':'5ad…')+' · preflight and IAM analysis passed'],['Approved',(tgt()?'executor:kim':'operator:lee')+' · KMS-signed · opens the '+win()+' h stage window'],['Hooked up','dev flow: preflight, apply, read back, test call'],['Promoted','dev → test · same digest'],['Verified','plan and receipt unchanged']].map(function(r){return '<li><b>'+r[0]+'</b> · <span class="con-mu">'+r[1]+'</span></li>';}).join('')+'</ul></div>';
  o+='<div class="con-box"><h6>Deployment health</h6><div class="con-kv"><div><span>Runtime observation</span><span class="con-s no">No current observation</span></div><div><span>Observation provenance</span>reference adapter</div></div><p class="con-cap">A verified deployment does not prove the agent is running now. Only a current observation does.</p></div>';
  return o;}
 if(dn('x-retire')) o=note('ok',esc(ACT['x-retire'].n))+o;
 return o+'<div class="con-box"><h6>Retire this nomination</h6><div class="con-f"><label for="con-rr">Retirement reason</label><input id="con-rr" type="text" value="superseded by 1.5.0"></div><div class="con-acts">'+(dn('x-retire')?'<span class="con-s ok">Retired</span>':A('x-retire'))+'</div><p class="con-cap">Retire only withdraws a nomination. It does not stop a running agent; that needs Pause traffic.</p></div><p class="con-cap">Retired nomination history: '+(dn('x-retire')?'1.4.0 nomination withdrawn: superseded by 1.5.0.':'No nomination withdrawals are recorded.')+'</p>';}
SCR.xuni=function(){return exe('xuni');}; SCR.lifecycle=function(){return exe('lifecycle');};
SCR.xov=function(){var o=head('Overview','What is enforced now: hub and spoke shared services and controls, the pinned bundle versions, and the plans waiting.');
 o+='<div data-ov-plane="exec"></div>';
 o+='<div class="con-box"><h6>Platform views · CloudWatch dashboards</h6><ul class="con-locked">'+['Platform-wide: all use cases','Filter: LoB (Cognito group)','Filter: use case'].map(function(x){return '<li>'+x+(dn('x-views')?ok('Created'):nos('Planned'))+'</li>';}).join('')+'</ul><div class="con-acts">'+(dn('x-views')?'':A('x-views','p'))+'</div></div>';
 return done1(['x-views'])+o;};
SCR.xspoke=function(){var ld=dn('x-spol'), o=head('Execute spoke','Load and enforce each spoke\'s policies and shared services, straight from its signed bundle.');
 o+='<p class="con-cap">Spoke bundles <span class="con-vo">view only</span></p>'+tbl(['Spoke','Bundle','Spoke policies','Spoke guardrails (added to hub pii-strict v3)','Spoke shared services','State'],[['Retail Banking','retail-banking v2 · KMS-signed','no customer data to model-b; PII redaction in memory','denied topic: investment advice','claims-lookup and claims-mcp Gateway targets'],['Payments','payments v4 · KMS-signed','step-up sign-in; model-c public documents only','PII: card numbers BLOCK in output','fraud-score Gateway target']].map(function(r){return r.concat([ld?ok('Enforced'):nos('Not loaded')]);}));
 o+='<p class="con-cap">Loaded into AgentCore Policy, Bedrock Guardrails and the shared Gateway, never edited here. Spoke interventions apply the same way as for the hub.</p><div class="con-acts">'+(ld?'':A('x-spol','p'))+'</div>';
 return done1(['x-spol'])+o;};
SCR.temporal=function(){var o=head('Durable workflows','Long-running use-case runs on the durable workflow engine: running, waiting for a human, failed and retried.');
 o+='<div class="con-ws"><div><span class="kl">Engine</span>AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)</div><div><span class="kl">Drain scope</span>retail-banking</div></div>';
 o+=tbl(['Run','Use case','State','Since',''],[['claims-triage/7f3','claims-triage',dn('x-wf-retry')?'<span class="con-s pend">Retried · running</span>':'<span class="con-s bad">Failed · tool timeout</span>','09:12',dn('x-wf-retry')?'':A('x-wf-retry','p')],['onboarding-agent/a21','onboarding-agent','<span class="con-s pend">Waiting for a human</span>','10:42','<span class="con-mu">in Human review</span>'],['onboarding-agent/a19','onboarding-agent',dn('x-wf-cancel')?nos('Cancelled'):ok('Running'),'10:30',dn('x-wf-cancel')?'':A('x-wf-cancel')],['fraud-check/c02','fraud-check',ok('Completed · retried once'),'08:55','']]);
 o+='<div class="con-acts">'+(dn('x-wf-drain')?'<span class="con-s pend">Draining</span>':A('x-wf-drain','warn'))+'<span class="con-help">Drain lets running runs finish and starts no new ones. Retry, Cancel and Drain need <code>execute:durable</code>.</span></div>';
 return done1(['x-wf-retry','x-wf-cancel','x-wf-drain'])+o;};

/* Observe (Execute): platform-wide, view only except Human review and Raise finding (v10) */
var SCOPE={all:['Platform · 3 LoBs · 11 use cases',['1 alarm in ALARM','USD 1,140 today · top: Retail Banking','52,400 requests · 0.3% errors','9 of 11 above their bar']],
 uc:['Use case · onboarding-agent',['2 alarms OK · p95 1.8 s · 99.6% success','USD 12.40 today · budget USD 50 / day','1,204 requests · 3 denied · 41 retries on doc-search','0.89 online · bar 0.85']],
 lob:['LoB · Retail Banking · 4 use cases',['1 needs attention: claims-triage','USD 318 today · LoB budget USD 2,000 / day','18,930 requests · 0.4% errors','3 of 4 above their bar']]};
function obsBar(acc){var sc=SCOPE[scope()]; return '<div class="con-ws"><div><span class="kl">Filter</span><span class="con-seg" role="group" aria-label="Filter">'+[['all','All'],['lob','LoB: Retail Banking'],['uc','Use case: onboarding-agent']].map(function(f){return '<button type="button" data-k="obf:'+f[0]+'" aria-pressed="'+(scope()===f[0])+'">'+f[1]+'</button>';}).join('')+'</span></div><div><span class="kl">Showing</span><span class="con-sel">'+esc(sc[0])+'</span></div><div><span class="kl">Access</span><span class="con-vo">'+(acc||'view only')+'</span></div></div>';}
function obs(t,d,body,keys,acc){return done1(keys)+head(t,d)+obsBar(acc)+body+'<p class="con-cap">A summary here, then the AWS service console for the detail.</p>';}
SCR.platform=function(){var sc=SCOPE[scope()][1]; return obs('Platform view','Every use case on the platform. Filter by LoB or use case.',
 '<div class="con-grid2">'+[['Health',0,'o-health'],['Cost',1],['Traces',2],['Quality',3]].map(function(c){return '<div class="con-dest"><b>'+c[0]+'</b><p>'+esc(sc[c[1]])+'</p>'+(c[2]?'<span>'+A(c[2])+'</span>':'')+'</div>';}).join('')+'</div>'
 +tbl(['LoB','Use cases','Alarms','Spend today'],[['Retail Banking','4','1 · claims-triage','USD 318'],['Payments','4','0','USD 602'],['HR','3','0','USD 220']]),['o-health']);};
SCR.cost=function(){return obs('Cost','Spend per LoB, use case, agent and principal.',tbl(['Use case','LoB','Today','Budget','Trend'],[['claims-triage','Retail Banking','USD 190','USD 400 / day','up 18%'],['fraud-check','Payments','USD 410','USD 600 / day','flat'],['onboarding-agent','Retail Banking','USD 12.40','USD 50 / day','up 3x per request']])+'<div class="con-acts">'+A('o-cost')+'</div>',['o-cost']);};
SCR.logs=function(){return obs('Logs and traces','The latest log lines and trace rows, then the AWS consoles for more.',
 '<div class="con-box"><h6>Latest log lines</h6><pre class="con-pre">10:42:07 INFO  onboarding-agent gateway  tool=doc-search status=200 latency=412ms\n10:42:06 WARN  onboarding-agent gateway  tool=doc-search retry=3 reason=timeout\n10:42:05 INFO  claims-triage runtime  step=classify tokens=1830\n10:42:04 INFO  onboarding-agent policy   decision=ALLOW rule=signed-tools-only\n10:42:02 DENY  onboarding-agent policy   decision=DENY reason=ADMISSION_DENIED</pre></div>'
 +'<div class="con-box"><h6>Trace rows · span tree summary</h6>'+tbl(['Trace','Root span','Spans','Duration','Status'],[['1-6728a1…','onboarding-agent › invoke','gateway › policy › doc-search ×4 › model-a','2.9 s','<span class="con-s bad">3 retries</span>'],['1-6728a0…','claims-triage › classify','gateway › policy › model-a','1.4 s',ok('ok')],['1-67289f…','fraud-check › score','gateway › fraud-score','0.6 s',ok('ok')],['1-67289e…','onboarding-agent › invoke','gateway › policy (DENY)','0.1 s','<span class="con-s no">denied</span>']])+'</div>'
 +'<div class="con-acts"><span class="con-lbl">Open in</span>'+A('o-logs','','CloudWatch Logs Insights ↗')+A('o-trace')+A('o-acobs')+'</div>',['o-logs','o-trace','o-acobs']);};
SCR.hitl=function(){var d=dn('h-approve')?'h-approve':dn('h-reject')?'h-reject':dn('h-escalate')?'h-escalate':null, o=head('Human review','Runs waiting for a human. You act here (approve, reject or escalate) and in Findings (raise a finding).');
 o+=tbl(['Run','Use case','Asks','Waiting','Source',''],[['hitl:7c1','onboarding-agent','Refund of EUR 240 above the auto limit','12 min','run onboarding-agent/a21 · EventBridge',dn('h-open')||d?ok('Opened'):A('h-open','p')]]);
 if(dn('h-open')||d) o+='<div class="con-box"><h6>Decide on hitl:7c1</h6><div class="con-f"><label for="con-hr">Reason</label><input id="con-hr" type="text" value="Within policy after manual check"></div><div class="con-acts">'+(d?ok({'h-approve':'Approved','h-reject':'Rejected','h-escalate':'Escalated'}[d]):A('h-approve','p')+A('h-reject','warn')+A('h-escalate'))+'</div></div>';
 return done1(['h-open','h-approve','h-reject','h-escalate'])+o;};
SCR.quality=function(){return obs('Quality','Online evaluation scores against the quality bars Control set.',tbl(['Use case','Tier','Online score','Bar'],[['onboarding-agent','2','0.89','0.85 '+ok('Above')],['claims-triage','1','0.87','0.90 <span class="con-s bad">Below</span>'],['fraud-check','1','0.93','0.90 '+ok('Above')]])+'<div class="con-acts">'+A('o-quality')+'</div>',['o-quality']);};
SCR.findings=function(){return obs('Findings','Findings you raise go to the Platform Controller and the Executor. Raising one changes no platform state.',
 '<div class="con-box"><h6>Draft finding</h6>'+(dn('ag-triage')?'<p>Retry rule too loose for doc-search: 41 retries in the last hour, cost per request up 3x. Root cause from AWS DevOps Agent. To: Platform Controller, Executor.</p>':'<p class="con-cap" style="margin:0">No draft yet. The Observability Triage agent can investigate with AWS DevOps Agent.</p><div class="con-acts">'+A('ag-triage','','Investigate')+'</div>')+'<div class="con-acts">'+(dn('o-raise')?ok('Raised'):A('o-raise','p'))+'</div></div>'
 +tbl(['Raised','Finding','To','State'],[['28 Oct','claims-triage below its quality bar','Platform Controller','Open']]),['ag-triage','o-raise'],'view and Raise finding');};

/* ------------------------------------------------ cabinets, dialogs */
var ICON={assistant:'<path d="M12 3l1.8 4.7L18 9l-4.2 1.3L12 15l-1.8-4.7L6 9l4.2-1.3z"/><path d="M18 15l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',architecture:'<circle cx="6" cy="12" r="2.5"/><circle cx="18" cy="6" r="2.5"/><circle cx="18" cy="18" r="2.5"/><path d="M8.3 11l7.4-3.8M8.3 13l7.4 3.8"/>',guides:'<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>',lineage:'<circle cx="11" cy="11" r="6.5"/><path d="M16 16l5 5"/>',details:'<path d="M3 7h7l2 2h9v10H3z"/>'};
function cabTitle(k){return {assistant:'AIGP assistant',architecture:'Architecture cabinet',guides:'Guides cabinet',lineage:'Lineage cabinet',details:tgt()?'Capability details':'Capability details (code-named today, gap 23)'}[k];}
function cabBody(k){
 if(k==='lineage'){var p=prof(); return '<p>Immutable lineage for the selected deployment.</p><ul class="con-tl"><li>Candidate '+dig('sha256:e03…')+'</li><li>Control profile @v4 '+dig('sha256:9f1…')+'</li><li>Plan '+dig('sha256:5ad…')+'</li></ul>'
  +'<div class="con-kv"><div><span>Approval proof</span>'+(tgt()?'<span class="con-tg" style="padding:1px 4px">'+'KMS-signed (KmsApprovalIssuer), demo and production'+'</span>':'')+'</div></div><p class="con-cap">Follows the page profile switch: '+(p==='production'?'Production':'Demo')+'.</p>';}
 if(k==='assistant') return '<p><b>Work through the next decision</b></p><p class="con-cap">Empty state. The assistant proposes scoped changes; you review them and press the normal Apply.</p>'+(tgt()?'<p class="con-cap con-tg">Five AIGP agents show their proposals as event cards in the journey: '+Object.keys(AG).map(function(k){return AG[k].name;}).join(', ')+'. They advise; humans and gates decide.</p>':'');
 if(k==='architecture') return '<p>How this workspace connects to Gateway, Registry and Routing.</p><p><a href="#" data-ax-lane="console" data-ax-step="1">See it in the architecture</a></p>';
 if(k==='guides') return '<p>Short guides for the current workspace.</p>';
 return '<p>Ownership, adoption and evidence for one platform capability.</p>';}
function modal(){if(!S.m||!tgt()) return '';
 if(S.m==='rollback') return '<div class="con-scrim"><div class="con-dlg" role="dialog" aria-modal="true" aria-labelledby="con-dt"><header><span id="con-dt">Roll back to v3?</span><button type="button" class="con-x" data-k="close" aria-label="Close">✕</button></header><div class="bd"><p><b>Impact:</b> 2 systems must rebind, 1 candidate must recertify.</p><p><b>Blockers:</b> none.</p><p class="con-mu">Running candidates bound to the current version must be recertified.</p></div><footer><button type="button" class="con-a" data-k="close">Cancel</button>'+A('ctl-rollback-ok','p')+'</footer></div></div>';
 return '<div class="con-scrim"><div class="con-dlg" role="dialog" aria-modal="true" aria-labelledby="con-dt"><header><span id="con-dt">Pause traffic</span><button type="button" class="con-x" data-k="close" aria-label="Close">✕</button></header><div class="bd">'
  +'<div class="con-f"><label for="con-pl">Level</label><span class="con-sel" id="con-pl">Use case</span><span></span><span class="con-mu" style="font-size:11.5px">Use case / Agent. Platform only with a platform scope grant.</span>'
  +'<label for="con-pt">Target</label><span class="con-sel" id="con-pt">onboarding-agent</span>'
  +'<label for="con-pr">Reason</label><input id="con-pr" type="text" value="incident-1234: wrong answers on policy questions" required>'
  +'<label>Duration</label><fieldset><legend class="con-mu" style="position:absolute;left:-9999px">Duration</legend><label><input type="radio" name="con-du" checked> 15 min</label><label><input type="radio" name="con-du"> 1 h</label><label><input type="radio" name="con-du"> 4 h</label><span class="con-mu">required</span></fieldset></div>'
  +note('warn','<span>Paused at the Gateway. New requests are refused until restore or expiry. Drain is treated as disable (owner Q2).</span>')
  +'</div><footer><button type="button" class="con-a" data-k="close">Cancel</button>'+A('x-pause-ok','warn p')+'</footer></div></div>';}

/* ------------------------------------------------ shell */
function shell(){var r=R(), secs=sections(), p=prof(), o='';
 o+=p==='production'?'<div class="con-banner prod" role="note"><b>Production profile</b><span>Approvals are KMS-signed. Policy engine ENFORCE, guardrails and evaluations on, IAM analysis blocks, key rotation on, the full release chain, '+win()+' h stage window. Logs are kept 30 days, data is retained on teardown.</span></div>'
  :'<div class="con-banner" role="note"><b>⚠ Demo profile</b><span>– approvals are KMS-signed as in production. Policy engine LOG_ONLY, guardrails off by default, advisory IAM findings report-only, '+win()+' h stage window. Agents use real data (S3, the retrieval tool). Evaluations off by default, one key per use case without rotation, KMS signing without the release chain. Logs are kept 7 days, data is deleted with the stack.</span><button type="button" class="con-link" data-k="why">Why?</button></div>';
 var hk=hot()||'', navOn=S.nav||hk.indexOf('nav:')===0;
 o+='<div class="con-top"><button type="button" class="con-menu" data-k="menu" aria-expanded="'+navOn+'"><svg viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4h12M2 8h12M2 12h12"/></svg>Menu</button><span class="brand">AIGP</span><span class="sp"></span><span class="u">Console 2.4.0</span><span class="u"><b>'+r.user+'</b> · '+esc(r.name)+' ▾</span></div><div class="con-rule"></div>';
 o+='<div class="con-body'+(navOn?' navon':' nonav')+'"><nav class="con-side" aria-label="AIGP workspaces (prototype)"><div class="b"><strong>AIGP</strong><span>Enterprise agent platform</span></div>';
 menu().forEach(function(grp){
  o+='<h5 class="'+grp[1]+'">'+grp[0]+'</h5><ul>'+grp[2].map(function(s){return '<li><button type="button" data-k="nav:'+s+'"'+(S.scr===s?' aria-current="page"':'')+' class="'+(hot()==='nav:'+s?'con-hot':'')+'"><span class="con-pm '+PLANE_T[s]+'"></span>'+NAMES[s]+(vo(s)?' <span class="con-vo">view only</span>':'')+'</button></li>';}).join('')+'</ul>';});
 o+='<p class="scope">Scope: '+esc(D.assist[S.role==='superuser'?'controller':S.role][1])+'</p></nav>';
 var scr=S.scr; if(secs.indexOf(scr)<0) scr='assistant';
 o+='<div class="con-main" id="con-main">';
 o+='<p class="con-crumb">AIGP › '+NAMES[scr]+'</p>'+AGX;
 if(['build','lifecycle'].indexOf(scr)>=0) o+='<div class="con-ws" aria-label="Selected use case"><div><span class="kl">Selected use case</span><span class="con-sel">Onboarding agent</span></div><div><span class="kl">Spoke</span>Retail Banking</div><div><span class="kl">Environment</span>dev</div></div>';
 S.dis={}; o+=SCR[scr]();
 o+='<p class="con-cap" style="margin-top:14px">Sample data. Names, versions and digests are illustrative.</p></div>';
 o+='<div class="con-cabs" role="toolbar" aria-label="Cabinets">'+['architecture','guides','lineage','details'].map(function(k){var h=hot()==='cab:'+k?' con-hot':'';return '<button type="button" class="'+h+'" data-k="cab:'+k+'" aria-label="'+cabTitle(k)+'" title="'+cabTitle(k)+'" aria-expanded="'+(S.cab===k)+'"><svg viewBox="0 0 24 24" aria-hidden="true">'+ICON[k]+'</svg></button>';}).join('')+'</div></div>';
 if(S.cab) o+='<aside class="con-drawer" aria-label="'+cabTitle(S.cab)+'"><h6>'+cabTitle(S.cab)+'<button type="button" class="con-x" data-k="close-cab" aria-label="Close cabinet">✕</button></h6>'+cabBody(S.cab)+'</aside>';
 o+=modal();
 return o;}

/* ------------------------------------------------ journey canvas */
function gapl(gs){return gs.map(function(g){return '<a href="#gap-'+g+'">gap '+g+'</a>';}).join(', ');}
// First sentence for compact text; the rest goes to the panel.
function first(t){var m=String(t).match(/^(.+?[.!?])\s+(?=[A-Z0-9"“(`])/); return m?[m[1],t.slice(m[0].length)]:[t,''];}
var CHECK='<svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2.5 6.5l2.2 2.2 4.8-5" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>';
function plane(s){return PLANE_T[s]||'fleet';}
function scrName(s){return NAMES[s]||s;}
function evHead(s){var a=ACT[s.hot]; return (a&&a.n&&(!a.t||tgt()))?first(nt(a))[0]:s.title;}
function hoTxt(s){return s.ho?(tgt()?(s.ho[1]||s.ho[0]):s.ho[0])||'':'';}
function mk(){return '';}
function grantsHTML(){var r=R();
 if(!r.grants.length) return '<p class="con-grants con-mu">Signed in as '+esc(r.user)+'. Admin runs the Console itself, outside the planes.</p>';
 return '<details class="con-grants"><summary>Signed in as '+esc(r.user)+' · '+r.grants.length+' grants'+'</summary><div>'+r.grants.map(function(g){return '<code>'+g+'</code>';}).join('')+r.add.map(function(g){return '<code>'+g+'</code>';}).join('')+'</div></details>';}
function railHTML(){var js=J[jk()], n=S.fin?js.length:S.i;
 return '<ol class="con-rail" aria-label="'+esc(R().name)+' journey progress">'+js.map(function(s,i){var d=S.started&&i<n, c=S.started&&!S.fin&&i===S.i;
  return '<li class="'+(d?'done':'')+(c?' cur':'')+'"><button type="button" data-step="'+i+'" title="'+esc(s.title)+'" aria-label="Step '+(i+1)+': '+esc(s.title)+(d?', done':'')+'"'+(c?' aria-current="step"':'')+'>'+(d?CHECK:(i+1))+'</button></li>';}).join('')+'</ol>';}
function accHTML(){return '<p class="con-acc"><b>Menu for this persona:</b> '+sections().map(function(s){return esc(scrName(s))+(vo(s)?' (view only)':'');}).join(', ')+'. Nothing else is in the menu.</p>';}
function feedHTML(n){if(!n) return ''; var js=J[jk()], from=S.all||n<=4?0:n-3, o='';
 if(from>0) o+='<button type="button" class="con-older" data-k="older">Show '+from+' earlier event'+(from>1?'s':'')+'</button>';
 o+='<ol class="con-feed" aria-label="Activity so far">';
 for(var i=from;i<n;i++){var s=js[i], open=S.ex===i;
  var ag=s.ag&&tgt()?AG[s.ag[0]]:null;
  o+='<li class="con-e" data-p="'+(ag?'agent':plane(s.s))+'"><button type="button" class="con-eh" data-k="ex:'+i+'" aria-expanded="'+open+'"><span class="con-tag">'+esc(ag?ag.name:scrName(s.s))+'</span><span class="con-et">'+esc(evHead(s))+mk(s.t)+'</span><span class="con-en">Step '+(i+1)+'</span></button>';
  if(open) o+='<div class="con-eb"><p>'+esc(first(s.w)[0])+'</p><button type="button" class="con-link" data-k="pan:'+i+'">Inspect: Logical and Technical</button></div>';
  o+='</li>'; var h=hoTxt(s); if(h) o+='<li class="con-ho" role="note"><b>Hand-off</b><span>'+esc(h)+'</span></li>';}
 return o+'</ol>';}
function primLabel(s){var h=s.hot; if(s.t&&!tgt()) return 'Skip to the next step';
 if(h.indexOf('nav:')===0) return 'Open '+scrName(h.slice(4)); if(h.indexOf('cab:')===0) return 'Open the '+cabTitle(h.slice(4));
 if(ACT[h]) return ACT[h].ag?'Apply the proposal':lab(ACT[h]); return '';}
var CHEV='<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 3L5 8l5 5"/></svg>', INFO='<svg viewBox="0 0 20 20" aria-hidden="true"><circle cx="10" cy="10" r="7.5"/><path d="M10 9v5M10 6.2v.3"/></svg>';
// One toolbar row: progress, Previous / Next, History and access popovers.
function barHTML(){var js=J[jk()]; if(S.mode!=='guide'||!js) return '<span class="con-bpos">Explore freely</span>';
 var n=S.fin?js.length:S.i, at=S.fin?js.length:S.i+1;
 var o='<div class="con-prog"><span class="con-bpos">'+(S.fin?'All '+js.length+' steps done':'Step '+at+' of '+js.length)+'</span><span class="con-pbar" role="progressbar" aria-label="Journey progress" aria-valuemin="0" aria-valuemax="'+js.length+'" aria-valuenow="'+n+'"><i style="width:'+(at/js.length*100)+'%"></i></span></div>'
  +'<span class="con-pgs"><button type="button" class="con-ib con-pg" data-con-go="-1" aria-label="Previous step" title="Previous step"'+(S.i>0||S.fin?'':' disabled')+'>'+CHEV+'</button><button type="button" class="con-ib con-pg nx" data-con-go="1" aria-label="'+(S.i===js.length-1?'Finish':'Next step')+'" title="'+(S.i===js.length-1?'Finish':'Next step')+'"'+(S.fin?' disabled':'')+'>'+CHEV+'</button></span>';
 o+='<span class="con-pop"><button type="button" class="con-tb" data-k="hist" aria-expanded="'+!!S.hist+'">History <span class="con-cnt">'+n+'</span></button>'
  +(S.hist?'<div class="con-popp con-histp" role="region" aria-label="'+esc(jname())+' history"><header><b>'+esc(jname())+'</b><button type="button" class="con-link" data-k="reset">Reset</button></header>'+railHTML()+(n?feedHTML(n):'<p class="con-cap">No steps done yet.</p>')+'</div>':'')+'</span>';
 o+='<span class="con-pop"><button type="button" class="con-ib con-tb" data-k="acc" aria-expanded="'+!!S.acc+'" aria-label="What this persona can access, and grants" title="What this persona can access, and grants">'+INFO+'</button>'
  +(S.acc?'<div class="con-popp con-accp" role="region" aria-label="Access and grants"><header><b>'+esc(jname())+'</b></header><p class="con-mu">'+esc(D.intro[jk()]||'')+'</p>'+accHTML()+grantsHTML()+'</div>':'')+'</span>';
 return o;}
function nowHTML(){var js=J[jk()], s=js[S.i], lab=primLabel(s);
 var o='<section class="con-now" aria-labelledby="con-nt"><div class="con-nowh"><div class="con-nowt"><h3 id="con-nt" tabindex="-1">'+esc(s.title)+mk(s.t)+'</h3><p>'+esc(s.d)+'</p></div>'
  +'<div class="con-nowa">'
  +'<button type="button" class="con-link" data-k="pan:'+S.i+'" aria-expanded="'+(S.pan===S.i)+'">What happens behind it</button>'
  +(s.ag&&tgt()?'':'<button type="button" class="con-btn p" data-con-go="1" id="con-prim"'+(lab?'':' data-auto="1"')+'>'+esc(lab||'Continue')+'</button>')+'</div></div>';
 if(s.t&&!tgt()) o+='<div class="con-quiet"><p>🎯 Not in the Console today. <button type="button" class="con-link" data-view="target">Show with target design</button> to see it.</p></div>';
 AGX=s.ag&&tgt()?agentHTML(s):'';
 if(S.explain&&S.explain!==s.hot) o+=expl();
 o+='<div class="con-shot"><div class="con-frame">'+shell()+'</div></div></section>'; AGX=''; return o;}
var SPARK='<svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path d="M12 3l1.8 4.7L18 9l-4.2 1.3L12 15l-1.8-4.7L6 9l4.2-1.3z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>';
// AIGP agent event card: a proposal the persona must Apply. Agents advise; humans and gates decide.
function agentHTML(s){var g=AG[s.ag[0]];
 return '<div class="con-agent" role="group" aria-label="'+esc(g.name)+' proposal"><div class="con-agh">'+SPARK+'<b>'+esc(g.name)+'</b><span class="con-mu">proposes</span></div>'
  +'<p class="con-agp">'+esc(s.ag[1])+'</p><p class="con-agr"><b>Reviews, suggests, drafts. Never applies.</b> You Apply; humans and gates decide. It never '+esc(g.never)+'.</p>'
  +'<p class="con-agr">Read only: it sees '+esc(D.assist[S.role==='superuser'?'controller':S.role][1])+' and nothing else. <span class="con-via">Connects to '+esc(g.via)+'.</span></p>'
  +'<p class="con-agt">'+(prof()==='production'?'Production: runs on AgentCore Runtime; every model and tool call goes through the Gateway.':'Demo: runs in the Console backend (Strands Agents SDK in the Console API Lambda), with your persona and scope in its prompt and a read-only IAM role.')+'</p>'
  +'<div class="con-acts"><button type="button" class="con-btn p" id="con-prim" data-k="'+s.hot+'">Apply</button><button type="button" class="con-link" data-k="pan:'+S.i+'">Why this proposal</button></div></div>';}
var NEXTR={admin:'controller',controller:'builder',builder:'executor',executor:'superuser',superuser:'admin'};
// Next journey: the next sub-journey of the same persona, else the next persona's first one.
function nextJ(){var l=SUBS[S.role], i=l?l.map(function(x){return x[0];}).indexOf(S.sub[S.role]):-1;
 if(i>=0&&i<l.length-1) return {role:S.role,sub:l[i+1][0],name:R().name+' · '+l[i+1][1]};
 var nx=NEXTR[S.role], nl=SUBS[nx]; return {role:nx,sub:nl?nl[0][0]:null,name:ROLES[nx].name+(nl?' · '+nl[0][1]:'')};}
function jname(){var l=SUBS[S.role]; if(!l) return R().name+' journey'; var c=S.sub[S.role]; return R().name+' · '+l.filter(function(x){return x[0]===c;})[0][1];}
// Persona comes from the shell (AIGP.persona); the fragment never shows its own persona picker.
function goRole(role,sub){if(sub) S.sub[role]=sub; var E=window.AIGP&&AIGP.persona; if(E&&E.get()!==role) E.set(role); if(E&&sub&&E.setSub) E.setSub(sub); if(S.role!==role||sub) setRole(role);}
function shellSub(){return window.AIGP&&AIGP.persona&&AIGP.persona.sub;}
// The shell's persona header owns the sub-journey switch; this one is only a fallback for previews without it.
function subHTML(){var w=document.getElementById('con-subw'), l=SUBS[S.role]; if(!w) return; var sh=document.querySelector('.ph-sj[data-persona="'+S.role+'"]'); if(!l||S.mode!=='guide'||(sh&&sh.offsetParent)){w.innerHTML=''; return;}
 var lab='Journey';
 w.innerHTML='<span class="con-lbl" id="con-l-sub">'+lab+'</span><span class="con-seg" role="group" aria-labelledby="con-l-sub">'+l.map(function(x){return '<button type="button" data-k="sub:'+x[0]+'" aria-pressed="'+(S.sub[S.role]===x[0])+'">'+esc(x[1])+'</button>';}).join('')+'</span>';}
function endHTML(){var js=J[jk()], nx=nextJ(), h=''; js.forEach(function(s){if(hoTxt(s)) h=hoTxt(s);});
 return '<section class="con-start" aria-labelledby="con-nt"><h3 id="con-nt" tabindex="-1">'+esc(jname())+' complete</h3><p>'+esc(h||'Every step is in the activity above. Open any event to inspect it.')+'</p>'
  +'<div class="con-nowa"><button type="button" class="con-btn p" data-k="walk:'+nx.role+':'+(nx.sub||'')+'" id="con-prim">Walk '+esc(nx.name)+'</button><button type="button" class="con-link" data-k="reset">Start again</button></div></section>';}
function exploreHTML(){var js=J[jk()];
 return '<section class="con-now" aria-labelledby="con-nt"><div class="con-nowh"><div class="con-nowt"><h3 id="con-nt" tabindex="-1">'+(js?'Explore freely as '+esc(R().name):'All sections (*)')+'</h3><p>'+(js?'Click anything in the Console. Each action explains itself here, and grey buttons say why they are disabled.':'Mock-up (a): a wildcard grant shows every section. There is no journey for this view. Pick a persona to walk one.')+'</p></div>'
  +'<div class="con-nowa">'+(js?'<button type="button" class="con-btn" data-k="guide">Back to the guided journey</button>':'')+'</div></div>'+(js?'':'<div class="con-quiet">'+grantsHTML()+'</div>')+expl()
  +'<div class="con-shot"><div class="con-frame">'+shell()+'</div></div></section>';}
function expl(){if(!S.explain) return ''; var a=ACT[S.explain]; if(!a) return '';
 var why=can(S.explain)?'':'<p><b>Disabled for '+esc(R().name)+'.</b> '+(a.g?'Needs '+esc(a.g)+', which this role does not hold.':'Not available to this role.')+'</p>';
 return '<div class="con-explain" role="status"><p><b>You clicked '+esc(a.ag?AG[a.ag].name+': Apply':lab(a))+'</b>'+(a.g?' <code>'+esc(a.g)+'</code>':'')+'</p>'+why+'<p>'+esc(a.b)+'</p></div>';}
function panelHTML(){var js=J[jk()]; if(S.pan==null||!js) return ''; var s=js[S.pan], a=ACT[s.hot]||null, tech=S.pv==='technical', h=hoTxt(s);
 var o='<header><h4 id="con-pt">Step '+(S.pan+1)+': '+esc(s.title)+'</h4><button type="button" class="con-x" data-k="pan-x" aria-label="Close panel">✕</button></header>'
  +'<span class="con-seg" role="group" aria-label="Panel view"><button type="button" data-k="pv:logical" aria-pressed="'+!tech+'">Logical</button><button type="button" data-k="pv:technical" aria-pressed="'+tech+'">Technical</button></span>';
 if(!tech){o+='<h5>What you do</h5><p>'+esc(s.d)+'</p><h5>What happens behind it</h5><p>'+esc(s.w)+'</p>';
  if(h) o+='<h5>Hand-off</h5><p>'+esc(h)+'</p>';
  if(s.ax) o+='<h5>Architecture</h5><p><a href="#" data-ax-lane="'+s.ax[0]+'" data-ax-step="'+s.ax[1]+'">See it in the architecture</a></p>';}
 else{o+='<h5>Screen</h5><p>'+esc(scrName(s.s))+(s.tab?' · tab <code>'+esc(s.tab)+'</code>':'')+'</p>';
  if(a) o+='<h5>Action</h5><p>'+esc(a.l)+(a.g?' · needs <code>'+esc(a.g)+'</code>':' · no API call')+'</p><h5>Route and checks</h5><p>'+esc(a.b)+'</p>';
  o+='<h5>Request context (sample)</h5><pre class="con-pre">'+esc(JSON.stringify({principal:R().user,group:R().group,workspace_role:R().label,screen:s.s,tab:s.tab||null,action:s.hot,grant:(a&&a.g)||null,request_id:'req-7f3c2…',traceparent:'00-4bf92f…-00f067…-01'},null,2))+'</pre>'+'<h5>Errors (sample)</h5><pre class="con-pre">'+esc(JSON.stringify({aigp_refusal:{code:'AIGP_GRANT_MISSING',reason:'needs '+((a&&a.g)||'a grant')+', which this role does not hold',docs:'docs/errors.md#aigp_grant_missing',request_id:'req-7f3c2…'},aws_error:{passed_through:'unchanged, for example AccessDeniedException from AgentCore Gateway',request_id:'the AWS request id',traceparent:'00-4bf92f…-00f067…-01'}},null,2))+'</pre>';}
 return o;}

/* ------------------------------------------------ state */
function load(i){var js=J[jk()]; S.i=Math.max(0,Math.min(i,js.length-1)); var s=js[S.i]; S.fin=false;
 S.scr=s.s; S.tab=s.tab; S.done={}; s.done.forEach(function(k){S.done[k]=1;}); S.m=s.m; S.cab=s.cab; S.explain=null; S.ex=null; S.nav=false;
 if(S.pan!=null) S.pan=S.i;}
function render(focus){P.dataset.cview=S.view; var pn=document.getElementById('con-pname'); if(pn) pn.textContent=R().name; subHTML();
 P.querySelectorAll('[data-con-role]').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.conRole===S.role);});
 P.querySelectorAll('[data-con-mode]').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.conMode===S.mode);});
 P.querySelectorAll('[data-con-view]').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.conView===S.view);});
 P.querySelectorAll('[data-con-prof]').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.conProf===prof());});
 var js=J[jk()], o='';
 if(S.mode!=='guide'||!js){o=exploreHTML(); S.pan=null;}
 else{o=(tgt()?'':'<p class="con-today" role="note">Today view: the Console has five persona groups. <code>console-admin</code> is Control, <code>console-builder</code> Build, <code>console-operator</code> Execute (which absorbed the old Observer reads in #822), <code>console-identity-admin</code> Owner (platform) and <code>console-superuser</code> Super user. There is no Observer group (removed in #822).</p>'); o+=S.fin?endHTML():nowHTML();}
 bard.innerHTML=barHTML();
 stage.innerHTML=o; window.AIGP_OV&&AIGP_OV.mountAll(stage,S);
 var pk=jk()+':'+S.i+':'+S.fin, mn=stage.querySelector('.con-shot .con-main'); if(mn&&S.pk!==pk) mn.classList.add('con-in'); S.pk=pk;
 // keep the current step and the selected tab visible in their horizontal strips
 app.querySelectorAll('.con-rail .cur,.con-tabs [aria-selected=true]').forEach(function(c){var b=c.parentNode; if(b.scrollWidth>b.clientWidth) b.scrollLeft=c.offsetLeft-b.offsetLeft-(b.clientWidth-c.offsetWidth)/2;});
 var pb=stage.querySelector('#con-prim[data-auto]'), hh=stage.querySelector('.con-shot .con-hot');
 if(pb&&hh){var t=hh.textContent.replace('🎯','').trim(); pb.textContent=hh.getAttribute('role')==='tab'?'Open the '+t+' tab':t;}
 pan.innerHTML=panelHTML(); pan.hidden=S.pan==null; wrap.classList.toggle('pan',!pan.hidden);
 var s=js&&S.started&&!S.fin&&S.mode==='guide'?js[S.i]:null; live.textContent=s?'Step '+(S.i+1)+' of '+js.length+': '+s.title:'';
 var dlg=stage.querySelector('[role=dialog]');
 if(dlg){var f=dlg.querySelector('.con-hot')||dlg.querySelector('input,button'); if(f) f.focus();}
 else if(focus==='pan'){var x=pan.querySelector('.con-x'); if(x) x.focus();}
 else if(focus){var p=stage.querySelector('#con-prim'); if(p) p.focus({preventScroll:true});
  var c=stage.querySelector('.con-now,.con-start'); if(c&&c.scrollIntoView){var rc=c.getBoundingClientRect(); if(rc.top<0||rc.top>innerHeight*.6) c.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});}}}
function next(d){var js=J[jk()]; if(!js) return; if(S.fin&&d<0){load(S.i); render(true); return;} if(S.mode!=='guide'){S.mode='guide'; load(0); render(true); return;}
 if(d>0&&S.i===js.length-1){S.fin=true; S.pan=null; S.explain=null;} else load(S.i+d); render(true);}
function reset(){S.started=true; S.fin=false; S.all=false; S.pan=null; S.pv='logical'; load(0); S.pan=null;}
function setRole(k){S.role=k; if(J[jk()]){if(S.mode==='guide') reset(); else {S.scr='assistant'; S.tab=null; S.done={}; S.m=null; S.cab=null; S.explain=null;}}
 else {S.mode='explore'; S.scr='assistant'; S.tab=null; S.done={}; S.m=null; S.cab=null; S.explain=null;} render();}
function explore(k){var a=ACT[k], m;
 if(k.indexOf('nav:')===0){S.scr=k.slice(4); S.nav=false; S.tab=null; S.m=null; S.cab=null; return;}
 if(k.indexOf('tab:')===0){S.tab=k.slice(4); ['ctl-edit','ctl-enforce','sp-edit','sp-check','ag-spoke','sp-enforce'].forEach(function(x){delete S.done[x];}); return;}
 if(k.indexOf('cab:')===0){m=k.slice(4); S.cab=S.cab===m?null:m; return;}
 if(k==='close'){S.m=null; return;} if(k==='close-cab'){S.cab=null; return;} if(k==='menu'){S.nav=!S.nav; return;}
 if(k==='why'){AIGP.openTab&&AIGP.openTab('capabilities'); return;}
 if(!a) return; S.explain=k; if(!can(k)||(S.dis&&S.dis[k])) return;
 if(k==='ctl-rollback'){S.m='rollback'; return;} if(k==='x-pause'){S.m='pause'; return;}
 if(k==='b-cont-setup'){S.tab='setup';}
 S.done[k]=1; if(k==='ctl-rollback-ok'||k==='x-pause-ok') S.m=null;}
// canvas-level controls; returns true when handled
function meta(k){var v;
 if(k==='hist'||k==='acc'){var w=k==='hist'; S.hist=w?!S.hist:false; S.acc=w?false:!S.acc; render(); var t=app.querySelector('[data-k="'+k+'"]'); if(t) t.focus(); return true;}
 if(k==='reset'){S.hist=false; reset(); render(true); return true;}
 if(k==='older'){S.all=true; render(); return true;}
 if(k==='guide'){S.mode='guide'; S.started=true; load(S.i); render(true); return true;}
 if(k.indexOf('walk:')===0){var w=k.split(':'); goRole(w[1],w[2]||null); reset(); S.started=true; render(true); return true;}
 if(k.indexOf('tg:')===0){S.tg=S.tg||{}; var tk=k.slice(3); S.tg[tk]=!(tk in S.tg?S.tg[tk]:prof()==='production'); render(); var tb=app.querySelector('[data-k="'+k+'"]'); if(tb) tb.focus(); return true;}
 if(k.indexOf('obf:')===0){S.obf=k.slice(4); render(); return true;}
 if(k.indexOf('reg:')===0){var g=k.split(':'); S['r'+g[1]]=g[2]; render(); return true;}
 if(k.indexOf('sub:')===0){S.sub[S.role]=k.slice(4); if(shellSub()&&AIGP.persona.setSub) AIGP.persona.setSub(S.sub[S.role]); {reset(); S.started=true;} render(true); return true;}
 if(k.indexOf('ex:')===0){v=+k.slice(3); S.ex=S.ex===v?null:v; render(); var b=app.querySelector('[data-k="ex:'+v+'"]'); if(b) b.focus(); return true;}
 if(k.indexOf('pan:')===0){v=+k.slice(4); S.pan=S.pan===v?null:v; render(S.pan==null?null:'pan'); return true;}
 if(k==='pan-x'){S.pan=null; render(); var p=stage.querySelector('[data-k="pan:'+S.i+'"]'); if(p) p.focus(); return true;}
 if(k.indexOf('pv:')===0){S.pv=k.slice(3); render(); var q=pan.querySelector('[data-k="'+k+'"]'); if(q) q.focus(); return true;}
 return false;}

/* ------------------------------------------------ events (scoped to this tab) */
app.addEventListener('click',function(e){var el=e.target.closest('[data-k],[data-step],[data-con-go],[data-view],[data-con-role],[data-con-mode],[data-con-view],[data-con-prof]'); if(!el||!app.contains(el)) return;
 if(el.dataset.conRole){setRole(el.dataset.conRole); return;}
 if(el.dataset.conMode){S.mode=el.dataset.conMode; if(S.mode==='guide'){if(!J[jk()]) S.role='admin'; S.started=true; load(S.i);} else S.explain=null; render(); return;}
 if(el.dataset.conView||el.dataset.view){S.view=el.dataset.conView||el.dataset.view; if(S.mode==='guide'&&J[jk()]&&!S.fin) load(S.i); render(); return;}
 if(el.dataset.conProf){if(window.AIGP&&AIGP.profile) AIGP.profile.set(el.dataset.conProf); render(); return;}
 if(el.dataset.step){S.hist=false; S.mode='guide'; S.started=true; load(+el.dataset.step); render(true); return;}
 if(el.dataset.conGo){S.hist=false; S.acc=false; next(+el.dataset.conGo); return;}
 var k=el.dataset.k; e.preventDefault(); if(!k||k==='noop') return; if(el.dataset.na&&k.indexOf('nav:')===0) return;
 if(meta(k)) return;
 var special=k==='close'||k==='close-cab'||k==='why'||k==='menu'||k.indexOf('cab:')===0;
 if(S.mode==='guide'&&J[jk()]){
  if(k===hot()){next(1); return;}
  if(special){explore(k); render(); return;}
  if(ACT[k]){S.explain=k; render(); return;}
  S.mode='explore'; explore(k); render(); return;}
 explore(k); render();});
var setm=P.querySelector('.con-set');
document.addEventListener('click',function(e){if(setm.open&&!setm.contains(e.target)) setm.open=false;
 if((S.hist||S.acc)&&e.target.isConnected&&!e.target.closest('#con-view .con-pop')){var k=S.hist?'hist':'acc'; S.hist=S.acc=false; render();}});
app.addEventListener('keydown',function(e){if(e.key!=='Escape'||P.hidden) return;
 if(S.hist||S.acc){var k=S.hist?'hist':'acc'; S.hist=S.acc=false; render(); var t=app.querySelector('[data-k="'+k+'"]'); if(t) t.focus(); e.stopPropagation(); return;}
 if(setm.open){setm.open=false; setm.querySelector('summary').focus(); e.stopPropagation(); return;}
 if(S.m){var g=S.mode==='guide'&&J[jk()]&&J[jk()][S.i].m; S.m=null; if(g) load(S.i-1); render(true); e.stopPropagation();}
 else if(S.cab){S.cab=null; render(); e.stopPropagation();}
 else if(S.pan!=null){meta('pan-x'); e.stopPropagation();}});
// focus trap inside the dialog
app.addEventListener('keydown',function(e){if(e.key!=='Tab') return; var d=stage.querySelector('[role=dialog]'); if(!d) return; var f=[].slice.call(d.querySelectorAll('button,input')).filter(function(x){return !x.disabled;}); if(!f.length) return; var a=f[0],z=f[f.length-1];
 if(e.shiftKey&&document.activeElement===a){z.focus(); e.preventDefault();} else if(!e.shiftKey&&document.activeElement===z){a.focus(); e.preventDefault();}});
document.addEventListener('aigp:profile',function(){S.tg={}; render();});
// links below the prototype
// Drawer content moves out of this view, so listen on the document.
// role(r,sub) is goRole for the live prototype, or a silent setter for gallery snapshots.
function preset(m,role){S.started=true; S.all=false; S.fin=false; S.explain=null; S.pan=null;
 var q=m.split(':'); role(q[0],q[1]); S.mode='guide'; S.view='target'; load(+q[2]);}
function snap(m,pr){var keep=JSON.parse(JSON.stringify(S)), h='';
 try{FP=pr||null; S.tg={}; preset(m,function(r,sub){S.role=r; if(sub) S.sub[r]=sub;}); S.nav=true; var s=step(); AGX=s&&s.ag?agentHTML(s):''; h=shell();} finally{S=keep; FP=null; AGX='';}
 return h.replace(/ (id|for|aria-labelledby)="[^"]*"/g,'');}
function fitGal(){document.querySelectorAll('.con-gv').forEach(function(v){var w=v.clientWidth; if(w&&v.firstChild) v.firstChild.style.transform='scale('+(w/1000)+')';});}
function fillGal(){document.querySelectorAll('.con-gv[data-con-snap]').forEach(function(v){v.innerHTML='<div class="con-frame">'+snap(v.dataset.conSnap,v.dataset.conProf)+'</div>'; window.AIGP_OV&&AIGP_OV.mountAll(v,{});}); fitGal();}
document.addEventListener('click',function(e){var b=e.target.closest('[data-con-walk],[data-con-mock]'); if(!b) return;
 if(window.AIGP&&AIGP.drawer) AIGP.drawer.close();
 if(b.dataset.conWalk){goRole(b.dataset.conWalk); S.mode='guide'; reset(); load(0);}
 else {if(b.dataset.conProf&&window.AIGP&&AIGP.profile) AIGP.profile.set(b.dataset.conProf); preset(b.dataset.conMock,goRole);}
 S.explain=null; render(true); app.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'});});
document.addEventListener('aigp:drawer',function(){fitGal();}); window.addEventListener('resize',fitGal);
document.addEventListener('aigp:profile',fillGal);
window.addEventListener('beforeprint',function(){P.querySelectorAll('details').forEach(function(d){d.open=true;});});
function shellP(){var p=window.AIGP&&AIGP.persona&&AIGP.persona.get(); return ROLES[p]?p:'admin';}
function takeSub(p,sub){if(SUBS[p]&&sub&&SUBS[p].some(function(x){return x[0]===sub;})) S.sub[p]=sub;}
document.addEventListener('aigp:persona',function(e){var d=e.detail||{}, p=d.persona; if(!ROLES[p]) p='admin'; takeSub(p,d.sub); if(p!==S.role) setRole(p); else render();});
document.addEventListener('aigp:subjourney',function(e){var d=e.detail||{}; if(d.persona!==S.role) return; var was=S.sub[S.role]; takeSub(S.role,d.sub); if(was===S.sub[S.role]) return; if(S.mode==='guide'){var st=S.started; reset(); S.started=st;} render();});
// Preview fallback before the shell drawer exists: a drawer button toggles its source in place.
document.addEventListener('click',function(e){var b=e.target.closest('#con-view [data-drawer]'); if(!b||(window.AIGP&&AIGP.drawer)) return; var n=document.getElementById(b.dataset.drawer); if(n){n.hidden=!n.hidden; fitGal();}});
// The sticky step bar sits below the shell header: use the shell's --hdr if it sets one, else measure .top.
(function(){var t=document.querySelector('.top'), r=document.documentElement; if(!t||getComputedStyle(r).getPropertyValue('--hdr').trim()) return;
 function fit(){r.style.setProperty('--hdr',t.getBoundingClientRect().height+'px');} fit(); if(window.ResizeObserver) new ResizeObserver(fit).observe(t); else addEventListener('resize',fit);})();
S.role=shellP(); if(shellSub()) takeSub(S.role,AIGP.persona.sub()); reset(); render(); fillGal();
})();
'''

INTRO = {
 "admin": "Manage users, personas and scopes in the Console UI, check the identity providers, and set Console defaults.",
 "controller:c1": "Read the current setup, then walk every universal control: Edit, then Enforce, and see it reach Build and Execution.",
 "controller:c2": "Expand the hub for one spoke without contradicting it. The deterministic check is the gate.",
 "controller:c3": "Review a candidate with the Evidence Review agent, approve its evidence first, then approve and register the candidate, and keep watching the evidence.",
 "builder": "Onboard a build: use case, repository, hub and spoke rules, agent review, proofs, a signed immutable package, submit.",
 "executor:ov": "See what is enforced now, the pinned bundle versions and the waiting plans, and create the platform views.",
 "executor:e1": "Deploy and run the shared platform and the hub policies, and apply Control's interventions at the shared Gateway.",
 "executor:sp": "Load and enforce each spoke's policies and shared services from its signed bundle.",
 "executor:e2": "Prepare the exact plan, pass the gate, have a second Executor approve it (the window starts), run the hook-up flow per stage, promote, and run the lifecycle.",
 "executor:dw": "Watch the long-running runs on the durable workflow engine (AWS Step Functions Standard, the backend of the durable port in demo and prod; Temporal on the roadmap), and retry, cancel or drain them.",
 "executor:ob": "Watch health, cost, traces and quality platform-wide, filter by LoB or use case, and raise a finding.",
 "superuser": "See every persona menu; each action still needs its own grant.",
}

# v4 rule (JOURNEYS-MODEL.md): the Console shows the target design only; status lives in Gaps.
# The raw ACT / J texts keep their today notes for the Gaps view; only the shipped copy is scrubbed.
_STATUS = re.compile(r"\b[Tt]oday\b|\bgap \d|not built|to be built|not in the Console|not provisioned|\byet\b|Lacking")
def how(t):
    """Drop today/status sentences and target tags from one text; keep how it works."""
    if not isinstance(t, str):
        return t
    out = []
    for p in re.split(r"(?<=[.!?])\s+(?=[A-Z\"])", t):
        p = re.sub(r"^Target(?: \([^)]*\))?[.:]\s*", "", p)
        p = re.sub(r"\s*\((?:P\d+[^)]*|WP-[^)]*|🎯[^)]*|gap \d+[^)]*|rule \d+[^)]*|E\d)\)", "", p)
        p = re.sub(r"[🎯✅❌🟡]\s?", "", p)
        if p.strip() and not _STATUS.search(p):
            out.append(p.strip())
    return " ".join(out)
def scrub(x):
    if isinstance(x, dict):
        return {k: scrub(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [scrub(v) for v in x]
    return how(x)

def drawer(i, title, body):
    return f'<div class="drawer-src" id="{i}" data-title="{E(title)}" hidden>{body}</div>'

ROLES_NOTE = ('<p class="con-cap">Planes follow the agreed plane model and personas: Control defines and approves, Build uses only what Control approved, Execution deploys against the hub and spoke bundles and cannot deviate and watches through the approved sinks. Human review counts as Execution because the code puts it in the Operate group. Onboarding, catalog and durable screens need <code>onboarding:read</code>, <code>marketplace:read</code> and <code>temporal:read</code>; no standard role has them (<code>EnterpriseShell.tsx:43-45</code>, <code>console.yaml:753</code>). Two role tables disagree: the hosted table gives <code>console-operator</code> (Executor) <code>execute:retire</code> and <code>hitl:decide</code>; the shared-pool table does not (<a href="#gap-18">gap 18</a>). <code>console-admin</code> (Platform Controller) has no <code>build:read</code> or <code>execute:read</code> (<code>roles.json</code>, CON-1 separation of duties); the live hosted test shows its Build and Execute reads denied with 403 (<code>hosted-e2e/journey.spec.ts:58-75</code>).</p>')
DVP_NOTE = ('<p class="con-cap"><b>Today the Console looks the same in both profiles.</b> The web code never reads the active profile; no file under <code>src/</code> mentions it. In the prototype, the page profile switch changes only 🎯 target elements: the banner, the approval proof in lineage and the log-retention line.</p>')
MK_NOTE = ('<p class="con-cap">Console gaps: Pause traffic (<a href="#gap-16">16</a>), version history (<a href="#gap-17">17</a>), two role tables (<a href="#gap-18">18</a>), navigation (<a href="#gap-22">22</a>), jargon (<a href="#gap-23">23</a>), profile banner (<a href="#gap-24">24</a>), unused <code>api.testSystem</code> (<a href="#gap-25">25</a>). Separation of duties on approval: <a href="#gap-8">gap 8</a>. Pause traffic waits for <a href="#gap-1">gap 1</a>. '
           'The Console already uses hidden slide-in cabinets (assistant, Architecture, Guides, Lineage, capability details) and the Certified → Verified stage strip; the prototype keeps both. 🎯 Target also adds the five AIGP agents as proposal cards, each with the AWS service it connects to, and a Logical / Technical toggle on Execute and Control (not drawn here).</p>')

def build():
    data = json.dumps({"roles": ROLES, "act": scrub(ACT), "journeys": scrub(J), "intro": scrub(INTRO), "agents": AGENTS, "subs": SUBS, "assist": scrub(ASSIST), "ctls": [[k, n] for k, n, _ in CTLS], "win": WINDOW_H}, ensure_ascii=False)
    js = JS.replace("__DATA__", data)
    out = f'''<style>{CSS}{OV_CSS}</style>
<div class="view" data-view="console" id="con-view">
<h2 class="con-sr">Console</h2>
<p class="lede">Walk the Console as <b id="con-pname">Admin</b>. Agents propose; you Apply.</p>
<div id="con-app">
<div class="con-bar" id="con-bar" role="toolbar" aria-label="Journey">
 <span class="con-who" id="con-subw"></span>
 <div class="con-bard" id="con-bard"></div>
 <span class="con-bari"><button type="button" class="con-ib con-mkb" data-drawer="con-h-mk" aria-label="UI mock-ups: 10 key screens, demo and production" title="UI mock-ups: 10 key screens, demo and production"><svg viewBox="0 0 20 20" aria-hidden="true"><rect x="3" y="3" width="6" height="6" rx="1.5"/><rect x="11" y="3" width="6" height="6" rx="1.5"/><rect x="3" y="11" width="6" height="6" rx="1.5"/><rect x="11" y="11" width="6" height="6" rx="1.5"/></svg></button>
 <details class="con-set"><summary>View options</summary><div class="con-setp">
 <span><span class="con-lbl" id="con-l-mode">Mode</span><span class="con-seg" role="group" aria-labelledby="con-l-mode"><button type="button" data-con-mode="guide" aria-pressed="true">Guided journey</button><button type="button" data-con-mode="explore" aria-pressed="false">Explore freely</button></span></span>
 <p class="con-mu">Demo or Production: use the switch in the page header.</p></div></details></span>
</div>
<div class="con-wrap" id="con-wrap"><div class="con-canvas" id="con-stage"></div><aside class="con-panel" id="con-panel" aria-labelledby="con-pt" hidden></aside></div>
<p class="con-sr" id="con-live" aria-live="polite"></p>
</div>
<noscript><p>The interactive prototype needs JavaScript. Print the page to see every step as text.</p></noscript>
<p class="con-dl"><button type="button" class="con-link" data-drawer="con-h-mk">UI mock-ups (rendered screens)</button></p>
{drawer("con-h-j", "All Console steps as text", journeys_text())}
{drawer("con-h-mk", "UI mock-ups: rendered Console screens", mocks_list())}
{drawer("con-h-roles", "Access by persona", persona_table())}
</div>
<script>{OV_JS}</script>
<script>{js}</script>
'''
    OUT.write_text(out)
    print("wrote", OUT, len(out))

if __name__ == "__main__":
    build()
