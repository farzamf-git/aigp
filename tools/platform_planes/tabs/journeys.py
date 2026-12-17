"""Generate tabs/journeys.html: end-to-end journey map plus per-role drill-downs.

Facts come from docs/platform-planes.md (platform operator journey, plane Journey sections,
infrastructure by tier, Console UI journeys) and apps/console/web/src. Run: python3 journeys.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from jmap import WINDOW_H, WINDOW_RULE, dump, render  # noqa: E402

SAME = {"same": "Same in both profiles."}
# v21 owner decisions (JOURNEYS-MODEL.md): demo vs prod values these steps show.
IAM_DIFF = {"demo": "Validation errors, a missing permissions boundary and a hub-denied action (CheckAccessNotGranted) block. The advisory findings (unused, external and new access) are report-only, and the IAM Review agent explains them.",
            "production": "Blocking: validation, the boundary, the custom checks and unused or external access findings fail the step until fixed."}
WIN_DIFF = {"demo": f"Stage window {WINDOW_H['demo']} h by default (the top of the 1–8 h range).",
            "production": f"Stage window {WINDOW_H['production']} h by default."}
# v24: approved demo relaxations these steps show.
EVAL_DIFF = {"demo": "Evaluations are off by default; Control can turn them on.", "production": "Evaluations are on by default."}
KEY_DIFF = {"demo": "One customer-managed key per use case for data, memory and logs; key rotation and Secrets Manager rotation off. Encryption and the gate's key check stay.",
            "production": "The same one key per use case, with key rotation and Secrets Manager rotation on."}
REL_DIFF = {"demo": "KMS signs the kit and bundles, and the gate verifies them. No SBOM, SLSA provenance, Object Lock or release attestation.",
            "production": "The full release chain: KMS signature, immutable objects (ECR tag immutability, S3 Object Lock), SBOM, SLSA provenance and release attestation."}
MCP_TODAY = "No MCP server catalog entry type, build path or Gateway target attachment exists; the Agent Registry is an SDK adapter only (P4)."
BUDGET_SAME = {"same": "Same five levels in both profiles (account → LoB → use case → agent → session); only the amounts differ."}
OK, PART, LACK, TGT, NA = ("ok", ""), ("part", ""), ("lack", ""), ("tgt", ""), ("na", "")


def both(st):
    return {"demo": st, "production": st}


# the 5 personas since #822 (Console labels); Observer's steps sit under Execute
LANES = {
    "ad": ("Owner (platform)", "#232f3e"),
    "pc": ("Control", "#6741ae"),
    "bu": ("Build", "#006b70"),
    "ex": ("Execute", "#9f4c08"),
    "su": ("Super user", "#0972d3"),
}

GW_INFRA = ("permanent", "Gateway, policy engine, routing table (shared)", "`Retain` (fixed); routing table PITR follows the parameter (with the generated override file)", "`Retain`; PITR on")
STATE_INFRA = ("permanent", "`ConsoleStateTable` (all control state: drafts, profiles, activations, `control_events`, governance, fences)", "`Delete`, PITR off, KMS", "`Retain`, PITR on, KMS")
BINDING_INFRA = ("use-case", "Service binding tables (`BudgetLedger`, `GatewayCorrelation`, `ObservationProjection`)", "`Delete`, PITR off, deletion protection off (with the generated override file)", "`Retain`, PITR on, protected")

O = {}  # today's facts per old stage; the new stages below merge them so no fact is dropped  # noqa: E741

# ---------------- Platform operator ----------------
O["po-profile"] = dict(
    lane="po", title="Choose profile",
    screen="Terminal, outside the Console: `production/switch.sh demo|production`",
    action="Set `mode` in `production/hardening.toml`, commit it, then re-run `uv run --no-sync pytest -q` and `python3 tools/local_ci.py`. Restart any local Console with the generated env.",
    behind="`switch.sh` writes `production/generated/console.env` (local Console) and `production/generated/parameters/<template>.txt` (override files for the other templates). Every switchable difference lives as data in `hardening.toml`; code reads the values, not the mode name.",
    evidence="Committed `hardening.toml`, the generated env and parameter files, and a gate run.",
    status=both(OK),
    diff={"demo": "`switch.sh demo` lowers only retention: `Delete` policy, PITR off, 7-day logs. Every test path and gate step and KMS-signed approvals are as in production (v23); demo KMS-signs the kit and bundles without the SLSA release chain, uses one key per use case without rotation, and leaves evaluations off by default (v24).",
          "production": "`switch.sh production`: the hook points to the KMS approval issuer. `Retain`, PITR on, versioning `Enabled`, 30-day logs, table deletion protection, KMS-signed approvals, KMS/DSSE/SLSA provenance."},
    pains=["The repository is set to `mode = \"demo\"` today.",
           "Today the demo profile also skips 13 test paths and 4 gate steps, uses the HMAC demo key and an unsigned approval proof (items 1, 2, 4, D): a defect, to fix to the production behaviour (v23).",
           "Two contributor rules (items 3 and E) live in `CONTRIBUTING.md`, not in the profile file.",
           "The Console never shows which profile is active: no profile banner (gap 24)."],
    ax=[("release", 1, "local gate")], refs="`production/switch.sh`, `hardening.toml:4`")

O["po-shared"] = dict(
    lane="po", title="Bootstrap shared services",
    screen="Terminal: the reviewed bootstrap sequence (`shared-gateway-bootstrap.md`)",
    action="Deploy the Gateway execution role (bootstrap → pinned → final), then `shared-services.yaml` and `shared-interceptors.yaml`, each with its generated override file.",
    behind="AgentCore Gateway with the policy engine (Cedar) in `ENFORCE`, a request and a response interceptor, a reconciler every 5 minutes (expired holds are charged in full, never released) and the `RequestRouting` table. `shared_gateway_bootstrap.py` validates the receipt offline and makes no AWS calls.",
    evidence="A closed bootstrap receipt for each transition.",
    status=both(OK),
    diff={"demo": "Same sequence; the templates take demo values only through the generated override file (7-day logs, routing table PITR off).",
          "production": "Same sequence; a fresh closed receipt for each transition; retained resources need an owned teardown plan. 30-day logs, PITR on."},
    pains=["`host.py` applies the profile only to `console.yaml`. These templates take production defaults unless deployed with `--parameter-overrides $(cat production/generated/parameters/<template>.txt)`, and a hand deploy has no downgrade guard.",
           "Guard files exist in `apps/console/infra/guard/`, but no gate step runs them. `shared-services.guard:14` requires TTL on, while `shared-services.yaml:125` keeps TTL off on purpose (gap 20).",
           "Tiers are implicit: no template has an `aigp:lifecycle-tier` tag and there is no Guard rule per tier (gap 19)."],
    infra=[GW_INFRA,
           ("permanent", "Gateway execution role (staged bootstrap → pinned → final)", "`Retain`", "`Retain`"),
           ("permanent", "Gateway interceptors: 2 interceptors + 1 scheduled reconciler (every 5 minutes)", "Functions have no `DeletionPolicy` and are deleted with the stack; log groups and versions `Retain`; 7-day logs (with the generated override file)", "Same; 30-day logs"),
           ("permanent", "Coordination read verifier (`VerifierLog`)", "`Delete`, 7-day logs (with the generated override file)", "`Retain`, 30-day logs")],
    place="Platform account today (shared Gateway). Only the Policy Engine ships; no AIGP code creates Cedar policies. Publishing route policy from Control is gap 2.",
    ax=[("governed", 0, "governed request")],
    refs="`shared_gateway_bootstrap.py:1-5,128`, `shared-services.yaml:104-171`, `shared-interceptors.yaml:50-80,149-250,263-266`, `coordination-read-verifier.yaml:57,77`")

O["po-identity"] = dict(
    lane="po", title="Set up identity",
    screen="Terminal: `shared_identity.py plan` / `deploy`, or the built-in pool",
    action="Choose the built-in Console Cognito pool (`CreateCognito=true`) or connect the shared AIGP pool.",
    behind="`shared_identity.py plan/deploy` adds the Console client and groups to the shared pool. The pool itself is never edited.",
    evidence="The `shared-identity` stack with its client and groups.",
    status=both(OK),
    diff={"demo": "Built-in Console Cognito pool or the shared pool.", "production": "Shared AIGP pool through `shared_identity.py plan/deploy`."},
    infra=[("permanent", "Shared identity client and groups", "Deleted with the stack (no `DeletionPolicy`)", "Same"),
           ("permanent", "Console Cognito pool (`Retain`); its client and resource server have no `DeletionPolicy`", "Deleted with the stack", "Deleted with the stack")],
    ax=[("console", 1, "sign in")], refs="`shared_identity.py:1-4,118`, `console.yaml:98`")

O["po-console"] = dict(
    lane="po", title="Host the Console",
    screen="Terminal: `uv run python apps/console/infra/tools/host.py bootstrap | plan | deploy | configure --account ID`",
    action="Create the artifact bucket, review the plan, deploy the Console stack, then configure it.",
    behind="`bootstrap` creates the artifact bucket (always `Retain`). `plan` and `deploy` pass the profile values to `console.yaml` and pin every deploy artifact by S3 VersionId. `configure` installs only a signed, published SDK release (`verified_release` and `codeartifact-outputs.json`) in both profiles; a local run does not need it.",
    evidence="Stack plan, deploy result and the verified SDK release.",
    status=both(OK),
    diff={"demo": "`host.py` passes the demo values. It refuses to lower `Retain`, PITR or deletion protection on an existing stack: deploy the demo profile to a new stack.",
          "production": "Same commands with production values: `Retain`, PITR on, 30-day logs, versioning `Enabled`."},
    pains=["Hosting needs a signed SDK release in both profiles; there is no profile value that accepts pinned local wheels (gap 27).",
           "`host.py` maps only `AIGP_CONSOLE_APPROVAL_ISSUER` to a stack parameter. A hosted stack needs its `OnboardingFactory` parameter set by hand (`console.yaml:180`).",
           "The downgrade guard (`refuse_protection_downgrade`, `host.py:127-139,973`) covers only the Console stack."],
    infra=[("permanent", "Console artifact bucket", "`Retain`, versioned", "`Retain`, versioned"),
           ("permanent", "Console edge, API, state, events", "Tables, buckets and log groups `Delete`; 7-day logs; PITR off; web bucket versioning Suspended; manifest bucket versioning `Enabled`", "`Retain`; 30-day logs; PITR on; versioning `Enabled`"),
           ("permanent", "Console KMS keys, Cognito pool, secrets", "`Retain`", "`Retain`"),
           ("permanent", "SDK package repository (CodeArtifact)", "Required for a hosted Console; not needed for local runs", "Required for a hosted Console"),
           ("permanent", "Durable workflow backend: AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)", "On (Step Functions Standard)", "On (Step Functions Standard)"),
           ("temporary", "Temporal validation host (`temporal-validation.yaml`, one EC2 instance, `aigp:validation-id` tag)", "Per validation; `Delete`", "Per validation; `Delete`"),
           ("temporary", "Hosted validation accounts (`validate_hosted.py`)", "Per run", "Per run")],
    ax=[("console", 1, "Console sign-in"), ("release", 3, "signed SDK release")],
    refs="`host.py:465-490,888-903,1070-1074`, `build_bundle.py:45`")

O["po-roles"] = dict(
    lane="po", title="Grant roles",
    screen="Terminal: `account.py --group admin|builder|operator|observer|viewer|sandbox-operator`",
    action="Create each person with a group and explicit scopes.",
    behind="Groups map to server-owned action and scope pairs. The Console builds each person's menu from those grants.",
    evidence="Group membership in Cognito, and the menu each person sees.",
    status=both(OK), diff=SAME,
    pains=["Two role tables disagree: the hosted table gives `console-operator` `execute:retire` and `hitl:decide`; the shared-pool table does not (gap 18).",
           "No standard role sees the onboarding screen (`/onboarding`), Blueprint catalogue or Durable workflows (they need `onboarding:read`, `marketplace:read`, `temporal:read`) (gap 18).",
           "`console-operator` holds `execute:resilience` (CON-1); overrides are still not enforced (gap 1)."],
    handoff=["Shared-pool groups: `aigp-console-admin`, `-builder`, `-operator`, `-observer`, `-viewer`, `-sandbox-operator`. The built-in pool uses `console-*` names without `sandbox-operator`.",
             "There is no Monitor role and no Observer group: `console-observer` and `console-viewer` are removed (#822), their reads run in Execute (`console-operator`), and Super user (`console-superuser`) reads everything."],
    infra=[("permanent", "Shared identity client and groups", "Deleted with the stack (no `DeletionPolicy`)", "Same")],
    ax=[("console", 2, "API call with a JWT")], refs="`account.py:65`, `shared-identity.yaml:41-58`, `console.yaml:1391-1409`")

O["po-first"] = dict(
    lane="po", title="First use case",
    screen="Console › Govern and build › today's onboarding screen (`/onboarding`), or the reference worker",
    action="Bring in the first use case.",
    behind="Either the reference worker (SSM marker and encrypted SQS path) or the onboarding API.",
    evidence="A registered use case with its service binding.",
    status={"demo": PART, "production": OK},
    diff={"demo": "Reference worker, or demo onboarding, which stops at compile (gap 11).",
          "production": "Approved native adapters through `platform_onboarding:configure`."},
    pains=["Demo onboarding stops at compile (gap 11).", "There is no hello-world onboarding path (gap 12)."],
    hook=dict(tag="onboarding", title="Full onboarding journey", text="Register → source manifest → validate → compile → plan → approve → apply → bind → first governed call.", tab="onboard", btn="Open Use-case onboarding"),
    infra=[("use-case", "Application service binding (client, tables, secrets)", "Tables `Delete`, PITR off, protection off (with the generated override file); client, KMS key and secrets `Retain`", "`Retain`, protection on"),
           ("use-case", "Application adapter layer", "`Retain`", "`Retain`"),
           ("use-case", "Managed knowledge base (optional, `aigp:application-id` tag)", "Keys and source bucket `Retain`; the knowledge base is deleted with the stack (not profile-driven)", "Same"),
           ("temporary", "Native-acceptance identities, groups and the owned validation stack", "Deleted by the cleanup commands", "Deleted by the cleanup commands")],
    ax=[("onboard", 5, "onboarding")], refs="`apps/console/README.md` Boundaries, `platform-registration.md:144`, `native_acceptance.py:490-525`")

O["po-teardown"] = dict(
    lane="po", title="Tear down",
    screen="Terminal: SDK guarded teardown (`sdk/delivery/.../deployment/teardown.py`)",
    action="Remove use-case and platform stacks with owned, tag-checked deletes.",
    behind="`delete-stack` needs the exact account, ARN, name and ownership tags.",
    evidence="An owned teardown plan and its delete results.",
    status=both(PART),
    diff={"demo": "`DataDeletionPolicy=Delete` lets stack deletion remove data. Retained KMS keys (about $1 per month per key), the Cognito pool and secrets keep costing. Empty the buckets first; `ConsoleManifestBucket` is always versioned, so delete every object version too.",
          "production": "Retained data stays; `delete-stack` needs the exact account, ARN, name and ownership tags."},
    pains=["No single platform-teardown command (gap 21).",
           "The SDK checks lowercase `project` / `workload` / `application` tags, while the templates use `aigp:*` keys.",
           "A teardown refusal per tier waits for owner Q13: SDK teardown sweeps AgentCore resources, not Console stacks (gap 19)."],
    infra=[("permanent", "Stay `Retain` in both profiles: KMS keys (`ConsoleKey`, `ConsoleCandidateKey`, `ConsoleApprovalKey`, `SourceSigningKey`), Cognito pools, the Gateway resource server, binding machine clients, Secrets Manager secrets, `AWS::Lambda::Version` resources, interceptor log groups, every shared-services resource", "`Retain`", "`Retain`")],
    refs="`teardown.py:279-290`, `native-acceptance.md:43-47`")

# ---------------- Admin (Control) ----------------
O["ad-baseline"] = dict(
    lane="ad", title="Set the universal baseline",
    screen="Control (`/control`) › Configure controls › Enterprise baseline",
    action="Click **Save universal controls**.",
    behind="The enterprise baseline narrows every profile: `assert_profile_governance` allows narrowing only.",
    evidence="Saved baseline in `ConsoleStateTable`. Builders see it as the locked \"Universal controls (locked)\" panel in Build.",
    status=both(OK),
    diff={"demo": "Same logic; history is deleted with the stack.", "production": "Same logic; history is retained with PITR."},
    pains=["No hub-and-spoke inheritance: any parent profile returns 422 (gap 13)."],
    target="Hub baseline policies reach spokes through service-managed StackSets; the Agent Registry is shared with AWS RAM.",
    infra=[STATE_INFRA], ax=[("control", 1, "Control lane")], refs="`enterprise.py:107-132`, `ControlBuild.tsx:244`")

O["ad-draft"] = dict(
    lane="ad", title="Draft and simulate",
    screen="Control › Configure controls › Application profile",
    action="Click **Create draft** → **Resolve effective** → **Run simulation**.",
    behind="Creates `profile@version`; the enterprise baseline check narrows it; the simulation returns findings `BOUND`, `REQUIRED_PROFILE_MISSING`, `UNIVERSAL_CONTROL_REQUIRED`.",
    evidence="A versioned draft and its simulation findings.",
    status=both(OK), diff=SAME,
    pains=["Evaluations are not Control-owned: they come from the Builder's manifest, which can set them to `()` (gap 5).",
           "At least seven enforcement-mode vocabularies: `ControlMode` defaults to `enforce`; SDK settings default to `LOG_ONLY` or `observe` (gap 3).",
           "\"Resolve effective\" is jargon on screen (gap 23)."],
    ax=[("control", 1, "draft and narrow")], refs="`services.py:64-185`, `ControlBuild.tsx:250-251`, `hosted-e2e/journey.spec.ts:87-96`")

O["ad-impact"] = dict(
    lane="ad", title="Check impact",
    screen="No screen: the impact API exists (`main.py:1238`) but no client calls it",
    action="Ask which systems and candidates a change affects.",
    behind="The impact API returns affected systems and candidates to recertify.",
    evidence="Impact list (API only).",
    status=both(("part", "API only")), diff=SAME,
    pains=["The rollback, impact and events APIs exist; none is in `api.ts`, so the Admin never sees them (gap 17)."],
    ax=[("control", 1, "Control lane")], refs="`main.py:1238`, `main.py:1263`, `main.py:1283`")

O["ad-activate"] = dict(
    lane="ad", title="Activate the profile",
    screen="Control › Application profile › **Activate**",
    action="Activate the exact digest. The screen warns: \"Existing builds must rebind and recertify.\"",
    behind="Fences the scope and writes the activation and a `ControlEvent`. A release is refused when its controls change.",
    evidence="Activation record and a `ControlEvent` with the profile digest.",
    status=both(OK),
    diff={"demo": "History is lost when the stack is deleted (`ConsoleStateTable` `Delete`, PITR off).",
          "production": "History retained (`Retain`, PITR on)."},
    pains=["Activation records the profile; nothing publishes it to the runtime (gap 2)."],
    handoff=["To Builder: the active profile digest. Every build binds it; existing builds rebind and recertify."],
    infra=[STATE_INFRA], ax=[("control", 2, "activate")], refs="`services.py:187-320`, `console.yaml:343-370`, `EnterpriseShell.tsx:112`")

O["ad-history"] = dict(
    lane="ad", title="History and rollback",
    screen="No screen (mock-up c in the UI tab). The rollback API exists (`main.py:1263`).",
    action="See earlier versions and roll back.",
    behind="Rollback works in the service (`services.py:187-320`); only the screen is missing.",
    evidence="Rollback activation and `ControlEvent` (API only).",
    status=both(("lack", "no screen")),
    diff={"demo": "History is lost when the stack is deleted.", "production": "History retained with PITR."},
    pains=["No control version history or rollback screen (gap 17)."],
    ax=[("control", 2, "activate")], refs="`main.py:1263`; absent from `api.ts`")

O["ad-reach"] = dict(
    lane="ad", title="Controls reach live traffic",
    screen="Nothing to click: this should follow activation automatically",
    action="Expect the active profile to govern live traffic.",
    behind="Today nothing publishes the profile. Live traffic runs on whatever the shared stack was deployed with.",
    evidence="None. Nothing proves a control is live (gap 14).",
    status=both(LACK), diff={"same": "❌ Lacking in both profiles (gap 2)."},
    pains=["No control bundle publication (gap 2).", "At least seven enforcement-mode vocabularies (gap 3).", "No control-health assurance (gap 14)."],
    target="On activation, publish a resolved bundle (profile ref, digest, mode, owner configurations) through AWS AppConfig hosted configuration with a JSON-schema validator and alarm-based rollback, or through S3 with a KMS-signed digest. The runtime refuses a digest mismatch. Keep the Gateway in `ENFORCE`, deny `UpdateGateway` by IAM policy, alarm on a mode change.",
    infra=[GW_INFRA], ax=[("control", 3, "controls should reach traffic")], refs="`services.py` `activate()` publishes nothing")

O["ad-qualify"] = dict(
    lane="ad", title="Qualify and register",
    screen="No screen: the step does not exist today",
    action="Control qualifies and registers the release.",
    behind="In the target, Control checks that the exact candidate passed the required gates and evals, then registers it as allowed. The release-manager role does not exist yet.",
    evidence="None today.",
    status=both(("lack", "not built")), diff={"same": "❌ Missing in both profiles."},
    pains=["No separate step: Build nominates straight to an Operator.", "Evaluation requirements are Builder-set, not Control-owned (gap 5)."],
    target="🎯 Plane-model target P1: Builder submits → Control qualifies and registers → Operator approves deployment. The registry lifecycle (publish, curate, approve, deprecate) is P4.",
    handoff=["From Builder: a signed candidate.", "To Operator: a qualified, registered release."],
    ax=[("control", None, "Control lane")])

O["ad-respond"] = dict(
    lane="ad", title="Respond to evidence",
    screen="No screen: Dashboards show evidence; no response actions exist",
    action="Act on evidence: roll back, disable a route, revoke.",
    behind="In the target, Control collects traces, cost and policy decisions and acts on them. Today it has dashboards only.",
    evidence="Dashboards only; no audit retention (gap 7).",
    status=both(("lack", "dashboards only")), diff={"same": "❌ No response actions in both profiles."},
    pains=["No audit retention for decision records (gap 7).", "Operator overrides are not enforced (gap 1)."],
    target="🎯 Plane-model target P6: response actions (roll back, disable route, revoke, tighten, record exception).",
    ax=[("control", None, "Control lane")])

# ---------------- Builder (Build) ----------------
O["bu-template"] = dict(
    lane="bu", title="Start from a template",
    screen="Team repository: development CLI (SDK). Console › Blueprint catalogue (`/catalogue`) only with `marketplace:read`.",
    action="Pick one of two guides and generate an editable project.",
    behind="The generator renders an editable project from locked assets and never deploys. Only two prose-only templates exist (`request-service`, `review-workflow`), each a single `GUIDE.md`.",
    evidence="A generated project in the team repository.",
    status=both(PART),
    diff={"demo": "Locked assets (\"deliberately unapproved\").", "production": "Same, with assets approved through the publisher review."},
    pains=["No runnable pattern templates or scaffold (gap 10).", "The Blueprint catalogue is hidden from every standard role (gap 18)."],
    target="Templates for assistant, guided workflow, event automation and multi-agent, and a `--pattern` option on the development CLI (gap 10).",
    refs="`development/__main__.py:42`, `templates.py:1-5,30-35`, `generator.py:1-5`")

O["bu-code"] = dict(
    lane="bu", title="Write agent code",
    screen="Team repository",
    action="Write the agent, tools and adapters.",
    behind="The generator leaves an application-owned `compose` stub.",
    evidence="Team source code.",
    status=both(LACK), diff={"same": "❌ Hand-written by the team in both profiles."},
    pains=["Teams hand-write adoption code; AIGP ships no runnable pattern (gap 10)."],
    refs="`generator.py:147-170`")

O["bu-evals"] = dict(
    lane="bu", title="Write evaluations",
    screen="Team repository: SDK evaluation framework",
    action="Write the evaluation dataset and suite.",
    behind="SDK runner and evaluators; cases are written by the team.",
    evidence="Evaluation results attached to the candidate.",
    status=both(OK),
    diff={"same": "In-process suite plus managed AgentCore or Bedrock evaluation jobs owned by the team, in demo and production (v23)."},
    pains=["The Builder chooses which evaluations are required (gap 5)."],
    target="Control sets the required evaluators, datasets and thresholds per risk tier; Build runs them (gap 5).",
    infra=[("temporary", "Evaluation runs (in-process suite, AgentCore batch jobs); no template", "In-process only", "AgentCore or Bedrock jobs, owned by the team")],
    ax=[("build", 1, "bind and test")], refs="`execution/suite.py:89`, `providers/agentcore/jobs.py:70`, `reference.py:166-172`")

O["bu-compose"] = dict(
    lane="bu", title="Compose and bind controls",
    screen="Build (`/build`) › Use case and delivery: **Apply delivery setup** → Compose: **Bind active controls**",
    action="Bind the system to the active Control profile ref and digest. Inherited controls appear as \"Universal controls (locked)\".",
    behind="Console Build stores the manifest with the profile ref and digest.",
    evidence="Saved manifest (**Save manifest**) bound to profile ref + digest.",
    status=both(OK),
    diff={"same": "KMS + DSSE/SLSA provenance in both (v23). Today the demo uses the HMAC demo key (item 4): a defect, to fix to the production behaviour (v23)."},
    pains=["Users see the internal code name after each capability label on screen (gap 23)."],
    handoff=["From Admin: the active profile digest."],
    ax=[("build", 1, "bind controls")], refs="`services.py:356,365-395`, `ControlBuild.tsx:347,527,578`")

O["bu-validate"] = dict(
    lane="bu", title="Validate",
    screen="Build › CI and evaluations: **Validate system**",
    action="Validate. If it fails, go back to Compose.",
    behind="Checks the binding; returns `CONTROL_BINDING_STALE` when the profile changed.",
    evidence="Validation result.",
    status=both(OK), diff=SAME,
    ax=[("build", 1, "bind and test")], refs="`services.py:356`, `ControlBuild.tsx:578,620`")

O["bu-try"] = dict(
    lane="bu", title="Try the agent",
    screen="No screen",
    action="Check the composition before CI.",
    behind="`api.testSystem` is defined (a local composition check only) but never called.",
    evidence="None.",
    status=both(LACK), diff=SAME,
    pains=["`api.testSystem` is never called; add a Builder \"Check composition\" button (gap 25)."],
    ax=[("build", 1, "bind and test")], refs="`api.ts:201`, `main.py:107-108`")

O["bu-ci"] = dict(
    lane="bu", title="Submit to CI",
    screen="Build › CI and evaluations: **Submit to CI**",
    action="Submit the bound system to CI.",
    behind="CI dispatch: EventBridge → SQS → worker Lambda. The release gate refuses candidates without evaluation and checks.",
    evidence="A CI job, or a local candidate when no dispatcher is configured.",
    status={"demo": PART, "production": OK},
    diff={"same": "Dispatched to the team's CI worker and signed, in demo and production (v23). Today, with no dispatcher configured, Build makes an unsigned local candidate (`services.py:505`): a defect, to fix to the production behaviour (v23)."},
    pains=["Synthetic local pass: the local candidate claims `console-local-validation` passed 1/1 with score 1.0 (gap 4)."],
    infra=[("permanent", "Console eventing (EventBridge → SQS → worker Lambda), shared with Execute and onboarding", "Same in both", "Same in both")],
    ax=[("build", 2, "submit to CI")], refs="`services.py:505-521`, `ci/release/candidates.py:50-118`, `console.yaml:422-457,1138`")

O["bu-worker"] = dict(
    lane="bu", title="CI worker builds",
    screen="Team CI (outside the Console)",
    action="Run tests, evaluations and the image build, then `produce_release_candidate`.",
    behind="The SDK release gate (`produce_release_candidate`) checks evaluations and checks before it makes a candidate.",
    evidence="A release candidate with its evaluation results.",
    status={"demo": ("part", "reference only"), "production": ("lack", "hand-written")},
    diff={"demo": "Reference worker only (reference adoption). Every gate step and test path runs, as in production (v23); today's skip of 4 gate steps and 13 test paths (items 1, 2) is a defect.",
          "production": "❌ Hand-written by the team (gap 9). Release receipts and package builds required."},
    pains=["No generic CI worker: only the reference adoption can be certified (gap 9).",
           "Weak artifact contract: `artifact_ref` and `artifact_digest` are optional and the hosted artifact is a JSON manifest (gap 6)."],
    infra=[("use-case", "ECR repository for runtime images", "Created at run time by the SDK, not by a template", "Same, plus managed signing and Inspector scan"),
           ("use-case", "CI runner (CodeBuild or other)", "❌ No template", "❌ No template (unverified whether AgentCore deploy tooling creates one)")],
    ax=[("build", 2, "submit to CI")], refs="`reference.py:225-251`, `deployment/ecr.py:23`, `oci.py:244-260`, `deployment/codebuild.py`")

O["bu-sign"] = dict(
    lane="bu", title="Sign and store",
    screen="Automatic at certify (worker)",
    action="Nothing; the candidate is signed and stored.",
    behind="The worker signs it with the KMS candidate key and writes `candidates/*` to `ConsoleManifestBucket` (shared Console storage).",
    evidence="A KMS-signed candidate in the versioned store.",
    status=both(OK),
    diff={"demo": "Manifest bucket versioning `Enabled`, `Delete` policy.",
          "production": "Versioning `Enabled`, `Retain` policy."},
    infra=[("permanent", "Candidate signing key (`ConsoleCandidateKey`, KMS ECC P-256, SIGN_VERIFY)", "`Retain`", "`Retain`"),
           ("permanent", "Manifest bucket, shared (`ConsoleManifestBucket`; candidates at `candidates/*`)", "Versioning `Enabled`, `Delete` policy", "Versioning `Enabled`, `Retain` policy")],
    ax=[("build", 3, "sign and nominate")], refs="`console.yaml:373-376,390-391,949-980`, `reference.py:305-311`")

O["bu-nominate"] = dict(
    lane="bu", title="Nominate",
    screen="Build › Review bundle (**Save manifest** / **Download configuration bundle**) → Nominate: **Nominate for execution**",
    action="Nominate the signed candidate to a target.",
    behind="`assert_candidate_governance`; requires a signed, certified candidate.",
    evidence="A nomination record for the target.",
    status=both(OK), diff={"same": "✅ Requires a signed candidate in both profiles."},
    pains=["The Builder cannot approve or activate (by design).", "No qualification step: today the candidate goes straight to an Operator."],
    target="Submit the candidate to Control for qualification, not straight to an Operator (P1).",
    handoff=["Today, to Operator: the nominated candidate appears in Execute › Nominated."],
    ax=[("build", 3, "sign and nominate")], refs="`enterprise.py:184-212`, `hosted-e2e/journey.spec.ts:110-151`, `hosted-e2e/ui.spec.ts:266`, `ControlBuild.tsx:613,628`")

# ---------------- Operator (Execution) ----------------
O["op-prepare"] = dict(
    lane="op", title="Prepare the plan",
    screen="Execute (`/execute`) › Nominated tab: **Prepare deployment** → Readiness checks / Provider effects",
    action="Prepare a deployment plan for the nominated candidate.",
    behind="Queued to the worker Lambda (EventBridge → SQS), which creates a CloudFormation change set (`cloudformation_review.py`).",
    evidence="An exact plan with its `plan_digest`.",
    status=both(OK),
    diff={"demo": "The reference adapter runs a CloudFormation change set.", "production": "The adopter's worker."},
    pains=["\"exact plan\" is jargon on screen (gap 23)."],
    handoff=["From Builder: the nominated, signed candidate."],
    ax=[("exec", 1, "review the plan")], refs="`work.py:159`, `cloudformation_review.py:83,142-379`, `Execution.tsx:368`")

O["op-approve"] = dict(
    lane="op", title="Approve deployment",
    screen="Execute › **Approve exact plan**",
    action="Approve deploying a qualified release to an environment: the exact `plan_digest`, valid for the stage window (4 h by default; retries reuse it; one-click re-approval on expiry).",
    behind="The Console API's approval issuer creates a proof bound to the digest; the worker only verifies it.",
    evidence="An approval proof bound to `plan_digest`.",
    status=both(("part", "no separation of duties")),
    diff={"same": "KMS-signed approval proof (`KmsApprovalIssuer`) on the same path in demo and production (v15, v23). Today's demo issuer (`issuer:aigp-demo-unsigned`, item D) is a defect. The screen does not show the proof type."},
    pains=["No separation of duties: hosted e2e prepares and approves with the same `console-operator` user. Refuse it in both profiles (gap 8).",
           "The proof type is not shown in lineage (gap 24)."],
    target="The approver is not the preparer (gap 8), and only a Control-qualified release can be approved (P1).",
    infra=[("permanent", "Approval key (`ConsoleApprovalKey`, KMS ECC P-256, SIGN_VERIFY)", "`Retain`; created but unused (item D)", "`Retain`; signs every approval")],
    ax=[("exec", 2, "signed approval")], refs="`work.py:219-243`, `console.yaml:981-991`, `demo_mode.py:33-42`, `reference.py:188-189`, `Execution.tsx:406-408`")

O["op-execute"] = dict(
    lane="op", title="Execute",
    screen="Execute › **Execute approved plan** → Being executed: Execution timeline and evidence",
    action="Run the approved plan.",
    behind="The queued worker re-checks the digest, then executes the change set; a stale or mismatched approval is refused.",
    evidence="Execution receipt and timeline.",
    status=both(OK), diff=SAME,
    infra=[("use-case", "Reference workload stack (SSM release marker + SQS queue), platform account; other runtimes are adopter-owned", "Created by the change set", "Same"),
           ("permanent", "Console eventing and worker Lambda (shared)", "Same in both", "Same in both")],
    ax=[("exec", 3, "execute and promote")], refs="`work.py:245-281,364-378`, `reference.py:145-157`, `Execution.tsx:410`")

O["op-verify"] = dict(
    lane="op", title="Verify evidence",
    screen="Execute › Being executed; the Certified → Verified stage strip; Lineage cabinet",
    action="Confirm the state is `verified`.",
    behind="The result must be `verified`, with plan and receipt unchanged.",
    evidence="Verified state with plan and receipt.",
    status={"demo": OK, "production": PART},
    diff={"demo": "✅ Verified with plan and receipt unchanged.", "production": "🟡 Same; signature checks for each provider are the adopter's job (code comment)."},
    ax=[("exec", 3, "execute and promote")], refs="`work.py:363-366,512-543`, `Execution.tsx:27`")

O["app-live"] = dict(
    lane="app", title="Live governed traffic",
    screen="No screen: the use case's callers send requests through the shared Gateway",
    action="Callers get a machine token and call the use case.",
    behind="The Gateway enforces Control's rules. Gateway checks the JWT → request interceptor admits (budget reservation) or denies (403 `BUDGET_EXCEEDED`, 409 `REQUEST_REPLAY`, else 403 `ADMISSION_DENIED`; the Gateway answers the caller) → Cedar policy decides (`ENFORCE`) → the target runs → response interceptor settles the ledger and writes observations → the reconciler (every 5 minutes) charges expired holds in full.",
    evidence="Observations rows (read by Dashboards), interceptor logs and budget ledger entries.",
    status=both(("part", "not profile-driven")),
    diff={"demo": "Interceptor logs 7 days (with the generated override file); binding tables `Delete`.",
          "production": "30-day logs; `Retain`. Decision records need audit retention (gap 7)."},
    pains=["Runs on the controls the shared stack was deployed with, not the active profile (gap 2).",
           "Executor overrides change no traffic (gap 1).",
           "No end-to-end correlation: the trace ID is a hash of the request ID (gap 15).",
           "About 620 lines of SDK interceptors are not deployed (gap 26).",
           "Gateway controls cover only Gateway traffic: direct Bedrock calls bypass them unless routed through Gateway inference targets. A direct call is a defect in demo and prod alike: every model call must go through Gateway inference targets (v23)."],
    infra=[GW_INFRA,
           ("permanent", "Gateway interceptors and reconciler (shared) log groups", "`Retain`; 7-day logs", "`Retain`; 30-day logs"),
           ("use-case", "Service binding tables (`BudgetLedger` reservations against `finops_profile_ref`, `GatewayCorrelation`, `ObservationProjection`)", BINDING_INFRA[2], BINDING_INFRA[3]),
           ("use-case", "Binding machine client and secret, attribution secret", "`Retain`", "`Retain`")],
    ax=[("exec", 4, "governed Gateway"), ("governed", 1, "request step by step")], refs="`shared_gateway.py:419-545`, `shared-interceptors.yaml:45-77`, `application-service-binding.yaml:125-201`")

O["op-observe"] = dict(
    lane="op", title="Observe",
    screen="Dashboards (`/dashboard`): Fleet architecture, Health & attention → Observability (`/observability`)",
    action="Watch health and evidence after release.",
    behind="Operations dashboard; health comes from the reference adapter only.",
    evidence="Dashboard health and evidence views.",
    status=both(PART),
    diff={"demo": "7-day logs; data deleted on teardown. Neither is shown on screen.", "production": "30-day logs, PITR; data retained. Neither is shown on screen."},
    pains=["Log retention and data-on-teardown are not shown. \"Workspace maintenance\" archives unused board entries; it is not log retention.",
           "No end-to-end correlation (gap 15)."],
    ax=[("console", 6, "logs and alarms")], refs="`main.py:642,1510`, `reference.py:494`, `WorkspaceActivity.tsx:67-110`")

O["op-review"] = dict(
    lane="op", title="Human review",
    screen="Human review (`/hitl`): **Approve** / **Reject** / **Escalate** → **Apply human decision**",
    action="Decide a request that waits for a person.",
    behind="Needs a configured adopter resolver.",
    evidence="The recorded human decision.",
    status=both(PART), diff=SAME,
    pains=["The shared-pool role table does not give `console-operator` `hitl:decide` (gap 18).",
           "Human review sits under Operate but uses the Control color (gap 22)."],
    refs="`OperationsDashboard.tsx:422-432`")

O["op-intervene"] = dict(
    lane="op", title="Pause traffic",
    screen="No screen: the overrides API (drain, disable, probe, restore) has no UI",
    action="Stop a misbehaving use case.",
    behind="The override is saved. The store's `active()` reader has no implementation and no caller, there is no read endpoint, and the Gateway Lambda roles cannot read the store.",
    evidence="A stored override that changes no traffic.",
    status=both(("lack", "stored only")), diff={"same": "❌ Same gap in both profiles."},
    pains=["Operator overrides are not enforced (gap 1).", "No \"Pause traffic\" screen; ship it only after gap 1 (gap 16).", "`console-operator` holds `execute:resilience`; overrides are still not enforced (gap 1)."],
    target="Agent: a Cedar `forbid`. Use case: an AWS AppConfig flag through the AppConfig Lambda extension cache. Platform: shared route closure plus an IAM policy. EXE-2: an interceptor check with a cached read (5 s refresh, 60 s staleness, then deny). A fail-closed read on every request risks an outage and adds latency.",
    ax=[("governed", 3, "request interceptor")], refs="`main.py:1541-1564`, `fleet.py:20-24,78`")

O["op-retire"] = dict(
    lane="op", title="Retire or roll back",
    screen="Execute › Retiring: **Apply nomination retirement** (visual form or JSON, \"Return to visual retirement\")",
    action="Withdraw a nomination, or prepare a rollback plan.",
    behind="Retirement withdraws the nomination; a rollback goes through a new prepared plan.",
    evidence="Retirement record, or a new plan.",
    status=both(OK), diff=SAME,
    pains=["Retire only withdraws a nomination; it does not stop live traffic."],
    handoff=["To the platform operator when the use case is gone for good: teardown."],
    ax=[("exec", 1, "prepared plan")], refs="`Execution.tsx:355,358,362`, `main.py:892`")

# ---------------- Observe (today: the old Observer screens, under Execute since #822) ----------------
O["ob-start"] = dict(
    lane="ex", title="Sign in",
    screen="Welcome (`/`)",
    action="See only the workspaces the role allows.",
    behind="The menu comes from the JWT grants.",
    evidence="The visible workspaces.",
    status=both(OK), diff=SAME,
    pains=["The top-bar label (\"Local development\" or \"Console {version}\") follows the sign-in mode, not the profile; no profile banner (gap 24)."],
    ax=[("console", 1, "sign in")], refs="`EnterpriseShell.tsx:41,244`")

O["ob-dash"] = dict(
    lane="ex", title="Watch dashboards",
    screen="Dashboards (`/dashboard`): Fleet architecture, Health & attention",
    action="Watch fleet health, costs and models.",
    behind="Operations dashboard; health from the reference adapter only.",
    evidence="Read-only dashboard views.",
    status=both(OK), diff=SAME,
    pains=["Health comes from the reference adapter only."],
    handoff=["These views are read-only. If something is wrong, people escalate by hand; the Console has no hand-off for it."],
    ax=[("console", 6, "logs and alarms")], refs="`hosted-e2e/operations.spec.ts:57`")

O["ob-obs"] = dict(
    lane="ex", title="Follow evidence",
    screen="Observability (`/observability`)",
    action="Follow resource events, evidence and connected telemetry.",
    behind="Read-only evidence views.",
    evidence="Events and evidence.",
    status=both(OK), diff=SAME,
    pains=["No end-to-end correlation (gap 15)."],
    ax=[("governed", 6, "response settles and records")], refs="`hosted-e2e/journey.spec.ts:264`")

O["ob-review"] = dict(
    lane="ex", title="Read the review queue",
    screen="Human review (`/hitl`), read-only",
    action="See requests that wait for a human decision.",
    behind="The Operator queue.",
    evidence="Read-only queue.",
    status=both(OK), diff=SAME)

O["ob-releases"] = dict(
    lane="ex", title="Inspect releases",
    screen="Releases (`/releases`)",
    action="Connect packages and agent releases to deployments.",
    behind="Read-only release views.",
    evidence="Release list.",
    status=both(OK), diff=SAME,
    pains=["The Releases tab and portfolio label use the internal code name on screen (gap 23)."],
    ax=[("release", 3, "publish and verify")], refs="`Execution.tsx:538,607`")

O["ob-controls"] = dict(
    lane="ex", title="See active controls",
    screen="No access: the old Observer role had no `control:read` (before #822)",
    action="Check which controls are active.",
    behind="The Control workspace needs `control:read`.",
    evidence="None.",
    status=both(LACK), diff=SAME,
    pains=["Before #822 these views could not see the active controls."],
    ax=[("control", 1, "Control lane")], refs="`EnterpriseShell.tsx:41`")

SRC = 'Source: <a href="platform-planes.md#{a}">platform-planes.md › {t}</a>.'

# ---------------- New stages: the model's journeys, with today's facts merged in ----------------
def ren(t):
    """Old role names in today's facts -> the five personas. Lowercase role ids in code stay."""
    if not isinstance(t, str):
        return t
    t = re.sub(r"\bAdmin\b", "Platform Controller", t)
    t = re.sub(r"\b[Pp]latform operator\b", "Admin", t)
    return re.sub(r"\bOperator\b(?! overrides)", "Executor", t)


S = {}


def st(sid, lane, title, does, aws, status, agent, base=(), pre="", today=None, **kw):
    bs = [O[b] for b in base]
    multi = len(bs) > 1
    d = dict(lane=lane, title=title, action=does, aws=aws, status=status, agent=agent, blbl="Today")
    d["behind"] = ren(" ".join(([pre] if pre else []) + ([today] if today else [])
                               + [(f"**{b['title']}:** " if multi else "") + f"{b['action']} {b['behind']}" for b in bs]))
    d["screen"] = ren(" · ".join(b["screen"] for b in bs)) or kw.pop("screen", "No screen today.")
    d["evidence"] = ren(" ".join(b["evidence"] for b in bs)) or kw.pop("evidence", "None today.")
    if bs and all("same" in b["diff"] for b in bs):
        d["diff"] = {"same": ren(" ".join(b["diff"]["same"] for b in bs))}
    elif bs:
        d["diff"] = {p: ren(" ".join(b["diff"].get(p, b["diff"].get("same", "")) for b in bs)) for p in ("demo", "production")}
    else:
        d["diff"] = kw.pop("diff", SAME)
    d["pains"] = [ren(x) for b in bs for x in b.get("pains", [])] + kw.pop("pains", [])
    d["handoff"] = [ren(x) for b in bs for x in b.get("handoff", [])]
    d["infra"] = [r for b in bs for r in b.get("infra", [])] + kw.pop("infra", [])
    d["refs"] = "; ".join([b["refs"] for b in bs if b.get("refs")] + ([kw.pop("refs")] if "refs" in kw else []))
    d["ax"] = list(dict.fromkeys(a for b in bs for a in b.get("ax", []))) + kw.pop("ax", [])
    tg = [ren(b["target"]) for b in bs if b.get("target")] + ([kw.pop("target")] if "target" in kw else [])
    if tg:
        d["target"] = " ".join(tg)
    for b in bs:
        for k in ("hook", "place"):
            if b.get(k) and k not in d:
                d[k] = b[k]
    d.update(kw)
    S[sid] = d


# Admin: outside the planes (🎯 P7: today users are managed in Cognito, outside the Console)
st("ad-host", "ad", "Host the Console", "Host the Console and choose its profile.",
   "CloudFront, S3, API Gateway, Lambda, AWS WAF, CloudFormation", both(OK), None, ["po-profile", "po-console"],
   target="The np Console stack `aigp-np-console` uses the existing AIGP pool (`CreateCognito=false`). Live checks run as the restricted np live-check role, never as Admin; every role it creates carries the `aigp-np-boundary` permissions boundary (G16).")
st("su-menus", "su", "See every menu", "Sign in as `console-superuser`: the Console shows every persona's menu, read only by default.",
   "Amazon Cognito groups", both(("ok", "on main")), None, screen="Console › any menu", evidence="Every persona menu.", refs="`navigation/personas.ts`")
st("su-act", "su", "Act within grants", "Any action still checks that persona's grant; the menu never grants authority.",
   "Amazon Cognito groups", both(("ok", "on main")), None, evidence="Grant checks on each action.", refs="`navigation/personas.ts`")
st("ad-signin", "ad", "Connect sign-in", "In Console › Identity providers, connect sign-in to Amazon Cognito. Every other IdP (IAM Identity Center, SAML, OIDC) shows as \"AIGP: ToBeImplemented\".",
   "Amazon Cognito", both(("part", "Cognito only")), None, ["po-identity"],
   target="The existing AIGP Cognito pool only (v5, v13); every other IdP is \"to be implemented\". The pool is guarded: a snapshot and a drift check before every live batch, Add-only np changes (one np app client, `spoke-*` groups, the `aigp-np` resource server) through a service role, and `CODEOWNERS` owner review on the pool-protecting files (`shared-identity*.yaml`, `np-live-check-role.yaml`); P0 imports the pool into a `Retain` stack (X-11).")
st("ad-users", "ad", "Manage users", "In Console › Users, add, edit and remove the people who use the Console, in the AIGP Cognito user pool (existing); there is no new pool (v13).", "Amazon Cognito (AIGP Cognito user pool, existing)",
   both(("part", "terminal only")), None, today="`account.py` creates each person in Cognito from a terminal. The Console has no Users and access screen.",
   screen="Terminal: `account.py`", evidence="Cognito users.", refs="`account.py:65`",
   pv={"same": "Same existing AIGP Cognito pool in both profiles; only the groups differ. Access control (persona and spoke scopes, least privilege) is the same."},
   target="A Users and access screen in the Console, owned by the Admin (P7).")
st("ad-personas", "ad", "Assign personas", "In Console › Personas and scopes, put each person in one persona group.", "Amazon Cognito groups",
   both(("part", "today's role names")), None, ["po-roles"],
   target="Before #822 the plan had Admin, Platform Controller, Builder, Executor and Observer (P7, P8). On main (#822, #823, #832): Control (`console-admin`), Build (`console-builder`), Execute (`console-operator`, Observer merged in), Owner (platform) (`console-identity-admin`) and Super user (`console-superuser`).")
st("ad-scopes", "ad", "Assign spokes", "In Console › Personas and scopes, assign each user or group to the spokes the Platform Controller created. The Admin does not create spokes (v10).", "Amazon Cognito groups and Console scopes (Amazon Verified Permissions optional)",
   both(("part", "per person, terminal")), None,
   today="`account.py` grants explicit scopes per person, and groups map to server-owned action and scope pairs. An optional Verified Permissions policy store can authorize Console calls (`AvpPolicyStoreId`). No spokes exist yet (gap 13).",
   screen="Terminal: `account.py`", evidence="Scopes on each person's grants.", refs="`console.yaml:55,643`, `auth.py:160-163`",
   target="Assignments of users and groups to personas and spokes in the Users and access screen; the Controller creates the spokes (P7, v10).")
st("ad-settings", "ad", "Console settings", "Set the Console profile, retention defaults and branding.",
   "AWS AppConfig, Systems Manager Parameter Store", both(TGT), None,
   today="No settings screen. The profile and its retention values come from `production/hardening.toml` through `switch.sh` and `host.py`.",
   target="A Console settings screen backed by AppConfig and Parameter Store (P7).", refs="`hardening.toml:4`")

# Platform Controller C1: set up the hub (today `console-admin`)
EC = "`enterprise_contracts.py:13-27`"
st("pc-identity", "pc", "Identity", "Approve the IdPs (Cognito; others AIGP: ToBeImplemented) and the workload identity rules. Also approve the on-behalf-of rules and the identity detail observability needs (user, agent, use case, request).",
   "Amazon Cognito (existing AIGP pool), AgentCore Identity, IAM", both(PART), None,
   today="The enterprise baseline holds an `identity_profile_ref`. Sign-in is Cognito. The trace ID is a hash of the request ID, so a call does not carry user, agent, use case and request end to end (gap 15).",
   screen="Control (`/control`) › Configure controls › Enterprise baseline", refs=EC)
st("pc-models", "pc", "Models", "Enter each model by ARN (Bedrock foundation-model or inference-profile ARN, with Region); the catalog checks the format, the allowed Region and that the resource exists before Enforce. Then set cost, routing, fallback and quota policies.",
   "Bedrock model access, inference profiles, IAM policies and Gateway route policies, Gateway inference targets", both(LACK), None,
   today="The control profile has no model, Region or endpoint field, and no screen takes a model ARN. Bedrock models are the adopter's; direct Bedrock calls bypass the Gateway unless routed through Gateway inference targets. A direct call is a defect in demo and prod alike: every model call must go through Gateway inference targets (v23).", refs=EC,
   target="Models entered by ARN and validated before Enforce (v7; registry lifecycle P4).",
   pv={"same": "Same in both profiles: models come only through the Control catalog, by ARN."})
st("pc-tools", "pc", "Tools and agents", "Enter tools, skills and agents by ARN (Gateway target, Lambda or Agent Registry record); the catalog validates each ARN before Enforce. Each entry is signed. Retrieval is a tool like any other: approve the retrieval tool (for the demo agent, doc-search) and its data classification. Agents are Gateway targets too, so every agent-to-agent (A2A) call goes through the shared Gateway.",
   "AWS Agent Registry, Gateway target definitions, AWS KMS", both(LACK), None,
   today="The Agent Registry is an SDK adapter only, not provisioned. The baseline holds `contract_profile_refs`; no catalog entry carries a signature, and no screen takes a tool ARN (only the shared Gateway and Policy Engine ARNs are format-checked, in the templates).",
   target="Registry lifecycle: publish, curate, approve, deprecate (P4).", refs=EC)
st("pc-mcp", "pc", "MCP servers", "In the MCP servers tab, approve shared (hub) MCP servers into the hub catalog, by ARN or endpoint (hosted on AgentCore Runtime, or an existing endpoint). Set per-tool policies (Cedar or Dogwood), the Registry lifecycle, and which spokes or use cases may use each server. A platform or shared-services team builds them; Execution attaches each one once per hub as a Gateway target.",
   "AWS Agent Registry, AgentCore Gateway targets, AgentCore Runtime, AgentCore Policy (Cedar, Dogwood), AWS KMS", both(LACK), None,
   today=MCP_TODAY, target="Shared MCP servers as a hub catalog entry type, attached as Gateway targets (v25; registry lifecycle P4).", refs=EC)
st("pc-knowledge", "pc", "Memory", "Memory has two levels. Hub: multi-tenancy (a namespace pattern per tenant and actor), access controls (IAM conditions on namespace and actor), retention (event expiry, default 30 days, within 7 to 365) and the use-case memory key (Build-created, Control baseline). Use case: the Controller sets the short-term memory and the long-term strategies (SEMANTIC, USER_PREFERENCE, SUMMARIZATION, EPISODIC, custom overrides or self-managed), each with its record expiry.",
   "AgentCore Memory, IAM, AWS KMS", both(PART), None,
   today="The baseline holds a `context_profile_ref`. A managed knowledge base is an optional per-use-case template. AgentCore Memory is SDK and adopter only: the memory package models namespaces, strategies, event expiry and KMS, but Control sets none of them, and there is no hub or use-case level (P5).", refs=EC,
   target="Two-level memory: hub rules, then use-case strategies (v7).")
st("pc-storage", "pc", "Storage and keys", "Set encryption, retention, residency and deletion. Define KMS as an approved service, create the KMS setup and the key policy baseline, and set where encryption is required (which resources need a customer-managed key). Build creates the use-case keys; Execution enforces encryption.", "AWS KMS, S3 (Object Lock, lifecycle), DynamoDB PITR, AWS Backup",
   both(PART), None,
   today="Retention, PITR, versioning and deletion policies come from the profile in `production/hardening.toml`, not from Control. KMS keys stay `Retain` in both profiles. Each stack creates its own keys (Console, candidate, approval, one `SourceSigningKey` per binding, Temporal); Control sets no key policy baseline and no encryption rules.",
   diff={"demo": "`Delete`, PITR off, 7-day logs.", "production": "`Retain`, PITR on, 30-day logs, versioning `Enabled`."}, refs="`hardening.toml:4`", pv=KEY_DIFF)
st("pc-obs", "pc", "Observability sinks", "Approve observability systems and sinks; say what must be logged, traced and kept.",
   "CloudWatch, AgentCore Observability, X-Ray, CloudTrail, S3 audit archive", both(PART), None,
   today="The baseline holds `observability_profile_ref` and `health_profile_ref`. Log retention comes from the profile; decision records have no audit retention (gap 7).", refs=EC)
st("pc-policy", "pc", "Policies and safety", "Set the enforcement types: Cedar policies (AgentCore Policy), Dogwood policies (Cedar plus session-aware temporal conditions), Bedrock Guardrails (defined in the Guardrails step), and custom interceptors registered by Lambda ARN (REQUEST and/or RESPONSE point, order; no coding), which AIGP's request and response interceptors chain, hub then spoke, fail-closed. Each policy is shadow-tested LOG_ONLY, then set ACTIVE (Enforce); forbid wins. Control defines, Execution enforces, Build sees and inherits.",
   "AgentCore Policy (Cedar), Dogwood policies, Amazon Bedrock Guardrails, Lambda (custom interceptors), AgentCore Gateway", both(PART), ("policy", "drafts Cedar and Dogwood policies from your intent with AgentCore policy generation; you test them LOG_ONLY first."),
   ["ad-baseline", "ad-draft", "ad-impact"],
   pv={"demo": "The Gateway policy engine runs LOG_ONLY: decisions are logged, nothing is refused. Each policy still shows its own ACTIVE or LOG_ONLY mode.",
         "production": "The Gateway policy engine runs ENFORCE: forbid wins and refusals are real. Each policy shows its own ACTIVE or LOG_ONLY mode."},
   pre="Only the Policy Engine ships in `shared-services.yaml`; no AIGP code creates Cedar policies. The baseline holds `policy_profile_refs` and `guardrail_profile_refs`. `shared-interceptors.yaml` deploys only AIGP's own request and response Lambdas; no Lambda ARN can be entered. Dogwood appears only in the SDK guardrail package.")
st("pc-guardrails", "pc", "Guardrails", "In the Guardrails tab, define the hub Amazon Bedrock Guardrails: content filters, denied topics, sensitive information (PII), prompt attack and contextual grounding. Spokes only add to them. Execution enforces them on every model route, and Dogwood policies can read their scores; Build inherits them, view only.",
   "Amazon Bedrock Guardrails (versioned), AgentCore Policy (Dogwood information provider)", both(PART), None,
   pv={"demo": "Guardrails are off by default; Control can turn them on per hub or spoke.", "production": "Guardrails are on by default."},
   today="Bedrock Guardrails are used only through the SDK guardrail package (`governance/guardrails/managed/bedrock.py`); the baseline holds `guardrail_profile_refs`, and no Control setting defines a guardrail (gap 2).",
   target="Guardrails as a hub control in the signed bundle; Execution pins the version on every model route (v12).")
st("pc-interceptors", "pc", "Interceptors", "Register custom interceptors by Lambda ARN (REQUEST and/or RESPONSE point, order; no coding). AIGP's own request and response interceptors chain them, hub first, then spoke, in list order, and deny the call if one errors, times out or returns invalid output. The Lambdas must be idempotent and stay under 6 MB.",
   "AWS Lambda, AgentCore Gateway (AIGP request and response interceptors)", both(LACK), None,
   today="`shared-interceptors.yaml` deploys only AIGP's own request and response Lambdas; no Lambda ARN can be entered.", target="Custom interceptors by ARN, chained by AIGP (v8, v9).")
st("pc-cost", "pc", "Cost and resilience", "Set budgets and quotas at five levels, account → LoB (spoke) → use case → agent → single session, each with a limit and the action on breach (warn, throttle, refuse). Agent limits are keyed on workload identity; session limits use the AIGP budget hold plus a Dogwood `sum` session policy. Add circuit-breaker, timeout and retry rules. Execution enforces them; Build sees and inherits them.",
   "AWS Budgets, Service Quotas, AWS AppConfig", both(PART), None,
   today="The baseline holds `finops_profile_ref` and `rate_limit_profile_refs`. Budget limits are set in per-use-case config; the request interceptor reserves against them and refuses with 403 `BUDGET_EXCEEDED`.",
   refs=EC + ", `shared_gateway.py:593`", pv=BUDGET_SAME)
st("pc-quality", "pc", "Quality bars", "Set evaluators, datasets and thresholds per risk tier.", "AgentCore Evaluations", both(LACK), None, pv=EVAL_DIFF,
   today="Evaluations are not Control-owned: they come from the Builder's manifest, which can set them to `()` (gap 5).",
   target="Control sets the required evaluators, datasets and thresholds per risk tier; Build runs them (gap 5).")
st("pc-security", "pc", "Security standards", "Set the security standards that design and code reviews check against. No secrets in code; every call authenticated; least privilege (no IAM `*`); encryption at rest and in transit; no PII in logs or prompts; prompt-injection defenses, with tools only through the Gateway; no public endpoints or unapproved egress; no critical or high CVEs, and approved package sources only; OWASP Top 10 and OWASP Top 10 for LLM applications.", "AWS Security Agent (requirements; preview, us-east-1)",
   both(TGT), None, today="Control holds no security standards today.",
   target="AWS Security Agent checks the code against these standards in Build; the Evidence Review agent judges them in C3 (P12, to be built: BLD-4).")
st("pc-practices", "pc", "AIGP best practices", "Set which AIGP best practices (contracts, config, others) are enforced hub-wide and which per spoke.",
   "AWS AppConfig, AWS KMS", both(TGT), None, today="AIGP best practices are not a control area yet.",
   target="AIGP best practices as a control area; the Build Review agent checks the code against them (v5).")
st("pc-cicd", "pc", "CI/CD baseline", "In the CI/CD baseline tab, set the steps every release must pass. CI (run by Build): the required gates (tests, contract and config checks, security, IAM analysis, evaluations in production), then package and sign. CD (run by Execution): the stages, the hook-up flow steps per stage, promotion approval, rollback and retirement rules. Edit, then Enforce.",
   "AWS AppConfig, AWS KMS, CodePipeline and CodeBuild (CI), AWS Step Functions (CD)", both(TGT), None,
   today="Control does not hold a CI/CD baseline; the Builder's manifest chooses the gates (gap 5).",
   target="A hub CI/CD baseline in the signed bundle; Build runs the resolved CI and Execution runs the resolved CD (v26).",
   pv={"same": "Same in both editions: Control sets the baseline at the hub; spokes add or tighten, never remove. Only the approved relaxations differ (evaluations off and advisory IAM findings report-only in demo)."})
st("pc-publish", "pc", "Enforce hub bundle", "Enforce: publish everything above as one signed, versioned hub bundle, including the deploy stage list (dev → test → prod environments in one account).",
   "AWS KMS, S3 (versioned), AWS AppConfig", both(("part", "activates; publishes nothing")), None, ["ad-activate", "ad-reach"])

st("pc-propagate", "pc", "Propagate the change", "Every Enforce or approval publishes a new signed bundle version plus an event to Build and to Execution.",
   "AWS KMS, S3 (versioned), AWS AppConfig, Amazon EventBridge", both(TGT), None,
   today="Nothing pushes approvals, updates or rejections to Build and Execution (gap 2).",
   target="Bundle versions plus events: Build re-checks and rejects with reasons; the Execution gate pins the version (v5).")

st("pc-recheck", "pc", "Re-check open use cases", "After every Enforce, see the re-check of every open use case against the new bundle version: which still pass, and which go back to their Builder with reasons.",
   "Amazon EventBridge, AWS AppConfig", both(TGT), None,
   today="Nothing re-checks open candidates when a bundle changes (gap 2).", target="Build Review re-checks open use cases on every bundle event (v5).")

# Platform Controller C2: set up a spoke (LoB). Nothing exists today: gap 13; target P11
SPOKE = "No spokes: hub-and-spoke inheritance does not exist and any parent profile returns 422 (gap 13)."
st("pc-sp-create", "pc", "Create the spoke", "In Console › Spoke controls, create the spoke (an LoB or department) end to end: its Cognito group, its Console scope, its spoke owner and its controls. The Admin then only assigns users to it (v10).", "Amazon Cognito (groups), Console scopes, AWS AppConfig", both(LACK), None,
   today=SPOKE, refs="`enterprise.py:107-132`", target="Spokes as Cognito groups with Console-enforced scope, and spoke bundles (P11, to be built: CTL-2).")
st("pc-sp-pick", "pc", "Pick from hub Registry", "Pick from the hub Registry what this LoB may use; the picks form the spoke Registry.", "AWS Agent Registry, AWS AppConfig", both(LACK), None,
   today="No catalog exists to pick from (P4), and no spoke to hold the choice (gap 13).", target="Spokes as Cognito groups with Console-enforced scope, and spoke bundles (P11, to be built: CTL-2).")
st("pc-sp-rules", "pc", "Expand the hub", "Each spoke control shows what is already there (inherited hub items, locked) with an Add button. Spokes add, never remove: more interceptors after the hub ones (never removed or reordered), stricter budgets, extra deploy stages (the hub sets the stage list; a spoke may add stages, never override or remove the hub's). Confirm unlocks when the deterministic check passes; the Contradiction Check agent explains, it does not gate.", "AgentCore Policy (Cedar), Lambda (custom interceptors)", both(LACK),
   ("contra", "advisory: runs after the deterministic check, uses the AgentCore automated-reasoning findings and explains any conflict."),
   today=SPOKE + " Today a use-case profile draft is made in Control (`/control`).", refs="`enterprise.py:107-132`",
   target="Spoke rules that inherit the hub and never contradict it (P11, to be built: CTL-2; gap 13).")
st("pc-sp-budget", "pc", "Set spoke budgets", "Edit, then Enforce the spoke's budgets and quotas, inside the hub limits: the LoB level and, under it, its use case, agent and session limits.", "AWS Budgets, Service Quotas, AgentCore Policy (Dogwood)", both(LACK), None, pv=BUDGET_SAME,
   today="Budget limits are set per use case today; there is no spoke level (gap 13).", target="Spokes as Cognito groups with Console-enforced scope, and spoke bundles (P11, to be built: CTL-2).")
st("pc-sp-guard", "pc", "Spoke guardrails", "Edit, then Enforce the spoke's guardrail additions (for example a denied topic) on top of the hub guardrails. A spoke never removes or weakens a hub filter.", "Amazon Bedrock Guardrails", both(LACK), None,
   today="No spoke exists (gap 13), and guardrails are not a Control setting (gap 2).", target="Spoke guardrail additions in the signed spoke bundle (P11, to be built: CTL-2).")
st("pc-sp-mcp", "pc", "Spoke MCP servers", "Edit, then Enforce the spoke's own MCP servers: additions to the spoke catalog only, by ARN or endpoint, never contradicting the hub's shared servers. Set per-tool policies (Cedar or Dogwood) and which of the spoke's use cases may use each. The spoke's Builders build them; Execution attaches them in Execute spoke as Gateway targets.",
   "AWS Agent Registry, AgentCore Gateway targets, AgentCore Policy (Cedar, Dogwood)", both(LACK), None,
   today=MCP_TODAY + " No spoke exists (gap 13).", target="Spoke MCP servers as spoke catalog additions (v25; P11, to be built: CTL-2).")
st("pc-sp-cicd", "pc", "Spoke CI/CD additions", "Edit, then Enforce the spoke's CI/CD additions: add steps, or tighten a hub step (raise a threshold, add a check). The hub steps are locked. Removing or weakening a hub step is refused by the deterministic contradiction check, and the Contradiction Check agent explains why.",
   "AWS AppConfig, AWS KMS", both(LACK), ("contra", "explains why a removed or weakened hub step is refused, and suggests a tightening instead."),
   today="No spoke exists (gap 13), and Control holds no CI/CD baseline (gap 5).", target="Spoke CI/CD additions in the signed spoke bundle; Build and Execution run hub + spoke (v26; P11, to be built: CTL-2).")
st("pc-sp-publish", "pc", "Enforce spoke bundle", "Enforce: publish the signed spoke bundle; it references the hub version it extends.", "AWS KMS, S3 (versioned), AWS AppConfig",
   both(LACK), None, today="Nothing publishes a bundle (gap 2), and no spoke exists (gap 13).", target="Signed, versioned spoke bundles that Build and Execution verify (P11, to be built: CTL-2).")

# Platform Controller C3: approve use cases and their evidence
st("pc-receive", "pc", "Receive the candidate", "Receive the immutable, signed artifacts and a conformance report from Build.", "CodePipeline, Amazon ECR, S3",
   both(("lack", "goes to an Executor")), None, today="No review step: the Builder nominates the signed candidate straight to an Executor (Execute › Nominated).",
   target="The candidate and its conformance report go to the Platform Controller first (P1).")
st("pc-review", "pc", "Review and approve evidence", "In Console › Candidate reviews, evidence approval always comes first: review per hub and spoke rule (met, how, or missing) and approve each evidence item.",
   "AgentCore Evaluations results, AWS Security Agent findings, IAM Access Analyzer results (Build and Execution IAM analysis)", both(("lack", "not built")),
   ("evidence", "drafts the conformance review, per rule: met / how / missing."), ["ad-qualify"])
st("pc-approve", "pc", "Approve or reject", "Candidate approval appears only after the evidence is approved. Approve or reject the candidate. A rejection goes back to the Builder with reasons; an approval propagates to Execution.",
   "CodePipeline manual approval", both(("lack", "not built")),
   ("evidence", "puts its drafted review in front of you when you decide."),
   today="No approval step exists: Build nominates straight to an Executor.", target="Control approves the release, evidence first, in demo and prod (CTL-4): the approver is not the submitter, and the approval fails with 409 if the bundle head moved.")
st("pc-register", "pc", "Register the release", "In Console › Candidate reviews, register the approved release as allowed, at hub or spoke level; Console › Registry then lists it. Each entry shows its lifecycle stage (draft, candidate, approved, deployed, deprecated, retired), with View, Sort and Filter.", "AWS Agent Registry (native approval)", both(LACK), None,
   today="The Agent Registry is an SDK adapter only, not provisioned. The Catalogue keeps its own states (draft, submitted, quarantined, approved, deprecated, revoked), not the target stages.", target="Control registers the release through native AWS Agent Registry approval, in demo and prod (CTL-4), with the lifecycle stages on the registry record.")
st("pc-watch", "pc", "Accept or tighten", "Keep accepting evidence over time (policy decisions, eval scores, audit), or record a finding and tighten the bundles.",
   "CloudTrail, Policy decision logs, AgentCore Evaluations, AgentCore Policy, AWS AppConfig, AWS KMS", both(("lack", "dashboards only")),
   ("evidence", "flags evidence anomalies and drafts the finding; the Policy Drafting agent drafts the tighter rule."), ["ad-respond", "ad-history"])

# Builder: upload, prove, hand over (no coding). Hub and spoke rules are view only
st("bu-create", "bu", "Create the use case", "In Console › Onboard a build, create a new use case in a spoke.", "AWS Agent Registry",
   {"demo": PART, "production": OK}, None, ["po-first"], pre="No spokes exist yet (gap 13).")
st("bu-read", "bu", "See hub-and-spoke rules", "See the rules that apply, and where each comes from. Example: hub \"no IAM `*`\" (inherited, locked) + spoke Retail \"daily budget 50 USD\" (added) = the use case's rule set.",
   "AWS AppConfig, AWS Agent Registry", both(PART), None, ["bu-template"],
   pre="Builders see inherited controls as the locked \"Universal controls (locked)\" panel. There is no catalog of approved models, tools or MCP servers, and no spoke.",
   target="Build reads hub + spoke and sees only the approved catalog, and inherits the enforcement types, interceptors and budgets, view only. The Builder may add memory strategies within the hub rules, never remove or weaken the Controller's (v7).", vo="view only")
st("bu-code", "bu", "Point the repository", "Point the use case at its repository. AIGP writes no use-case code: the Builder brings it, plus the onboarding code (the hook-up kit, IaC, bindings, tests).", "AWS CodeConnections", both(PART), None, ["bu-code"],
   pre="Source is connected at onboarding through the signed source inventory.",
   target="Upload or link the code; Build checks it (rule 4).")
st("bu-mem", "bu", "Add memory strategies", "See the Controller's short-term and long-term memory strategies (locked), and add a long-term strategy within the hub rules (for example EPISODIC). The Builder never removes or weakens the Controller's strategies (v7).",
   "AgentCore Memory", both(LACK), None, today="AgentCore Memory is SDK and adopter only; no Build screen adds a strategy (P5).", target="Builder-added memory strategies within the hub rules (v7).")
st("bu-review", "bu", "Agent review", "The Build Review agent checks the code against contracts, config and the AIGP best practices that Control enforces (hub and spoke), plus AWS Security Agent against the security standards (no secrets in code, least privilege, encryption, no PII in logs or prompts, no critical CVEs, OWASP Top 10 for LLM applications), suggests fixes and lists the required bindings, which the Builder supplies.",
   "AWS Security Agent (preview, us-east-1), CloudWatch, AgentCore Observability, AgentCore Evaluations, AWS Budgets",
   both(("part", "binding only")), ("review", "reviews the code against hub and spoke controls, suggests fixes and lists the bindings the Builder must supply (logging, tracing, evals, budget)."),
   ["bu-compose", "bu-validate", "bu-evals"], pre="Today the Builder binds controls by hand; there is no agent review and no AWS Security Agent hook.",
   target="Build Review agent with an AWS Security Agent hook (P12, to be built: BLD-4).")
st("bu-prove", "bu", "Run CI (Build)", "CI is in Build: run the resolved CI baseline (the hub gates from Control plus the spoke's additions) on the specific proofs the review asks for (contract tests, eval results, security findings); the gate fails the build without them.",
   "CodeBuild, CodePipeline, AgentCore Evaluations, AWS Security Agent", {"demo": ("part", "reference only"), "production": ("lack", "hand-written CI")},
   ("review", "explains why a gate failed and which binding or catalog entry is missing."), ["bu-try", "bu-ci", "bu-worker"],
   target="The gate refuses anything outside the catalog or a missing binding (rule 2).", pv=EVAL_DIFF)
st("bu-mcp", "bu", "Build an MCP server", "Package and prove an MCP server like any other build: host it on AgentCore Runtime, or register an existing endpoint; sign it; prove it through the gates, evaluations, security review and IAM analysis. A spoke server is built by that spoke's Builders, a shared server by a platform or shared-services team. Then submit it to Control for the spoke or hub catalog.",
   "AgentCore Runtime, CodeBuild, AgentCore Evaluations, AWS Security Agent, IAM Access Analyzer, AWS KMS", both(LACK),
   ("review", "reviews the MCP server's code and tool schemas against the hub and spoke controls and lists the proofs it needs."),
   today=MCP_TODAY, target="MCP servers built and proved through the same Build gates (v25).", pv=EVAL_DIFF)
st("bu-iam", "bu", "IAM analysis", "Prove compliance before submit: run the IAM analysis on the candidate's policies with IAM Access Analyzer: policy validation (`ValidatePolicy`), custom policy checks (`CheckNoNewAccess`, `CheckAccessNotGranted` against the hub's denied actions), and external and unused access findings. The results go into the conformance evidence that Control reviews in C3.",
   "IAM Access Analyzer", both(LACK), ("iam", "explains the Access Analyzer findings and drafts least-privilege fixes; it never approves, and the deterministic checks are the gate."),
   today="No IAM Access Analyzer step exists in Build.", target="IAM analysis as a Build gate, with the IAM Review agent (v13).", pv=IAM_DIFF)
st("bu-package", "bu", "Package and keys", "The last CI step in Build. Package containers, infrastructure and the signed hook-up kit (template, parameters, IAM and KMS policies, lint and guard results, digests). Build calls Sign with the Control KMS signing key (`alias/control-signing`, which stays with Control). Create the use-case keys within the Control key policy baseline, wherever Control requires encryption. The gate refuses an unsigned package, and Execution refuses unencrypted or wrongly keyed resources.",
   "Amazon ECR, CodeArtifact, S3, AWS KMS", both(OK), None, ["bu-sign"],
   pv={p: f"Release: {REL_DIFF[p]} Keys: {KEY_DIFF[p]}" for p in ("demo", "production")})
st("bu-submit", "bu", "Submit to Control", "Submit to Control with the conformance report. Build hands over here.",
   "CodePipeline", both(("part", "nominates to an Executor")), None, ["bu-nominate"])

# Executor: bound by the hub and spoke bundles (today `console-operator`)
EX = dict(bound=True)
st("ex-shared", "ex", "Deploy shared services", "Deploy the shared services once per hub or Region.",
   "AgentCore Gateway, Lambda, AgentCore Policy, AWS Agent Registry, Bedrock inference profiles, CloudFormation",
   both(("part", "Gateway, interceptors, Policy Engine")), ("deploy", "drafts the shared-stack plan and checks it against the bundles."), ["po-shared"], **EX)
st("ex-mcp", "ex", "Attach shared MCP servers", "Attach every shared MCP server once per hub as a Gateway target, with the shared tools (the retrieval tool included). Inbound auth, outbound credentials, policy-filtered tool lists, tracing and budgets come through the Gateway.",
   "AgentCore Gateway targets, AgentCore Identity (outbound credentials), AgentCore Policy", both(LACK), ("deploy", "drafts the target plan from the hub catalog and checks it against the hub bundle."),
   today=MCP_TODAY, target="Shared MCP servers attached as Gateway targets once per hub (v25).", **EX)
st("ex-hub", "ex", "Load hub policies", "Load the hub policies into the shared Policy Engine.", "AgentCore Policy", both(LACK),
   ("deploy", "checks the policy load against the hub bundle."),
   today="No AIGP code creates Cedar policies; publishing from Control is gap 2.", **EX)
st("ex-spoke", "ex", "Load spoke policies", "Load each spoke's policies.", "AgentCore Policy", both(LACK),
   ("deploy", "checks each spoke plan against the bundles before approval."),
   today="No spoke exists (gap 13), and no AIGP code creates Cedar policies; publishing from Control is gap 2.", **EX)
st("ex-iam", "ex", "Prepare plan and preflight", "Prepare the exact plan from the signed hook-up kit: the full change list, with one digest. A read-only preflight checks it against the hub and spoke bundles. On every plan, shared and per stage, the preflight also runs the IAM analysis with IAM Access Analyzer: policy validation (`ValidatePolicy`), custom policy checks (`CheckNoNewAccess`, `CheckAccessNotGranted` against the hub's denied actions), and external and unused access findings. In production a failed check fails the preflight, and the plan cannot be approved; in demo the checks report only. The results go into the conformance evidence that Control reviews in C3.",
   "CloudFormation change sets, IAM Access Analyzer, AWS Step Functions", both(LACK), ("iam", "explains the Access Analyzer findings and drafts least-privilege fixes for the Executor; it never approves, and the deterministic checks are the gate."),
   today="No IAM Access Analyzer item exists in any preflight.", target="IAM analysis as a preflight item on every plan, with the IAM Review agent (v13).", pv=IAM_DIFF, **EX)
st("ex-hookup", "ex", "Apply and bind", "After the approval, per stage (dev → test → prod, environments in one account), one Step Functions flow from the signed hook-up kit runs inside the window: preflight (live facts: real ARNs, grants, keys) → apply → read back → test call. This is CD, and CD is in Execution. Apply binds the use case to the shared services (Gateway targets for its tools and MCP servers, the retrieval tool included, and model routes) and deploys its dedicated services. The same signed digest is used at every stage. " + WINDOW_RULE, "CloudFormation change sets, AWS Step Functions, AgentCore Gateway, AgentCore Identity, IAM",
   {"demo": ("part", "reference worker only"), "production": ("ok", "with host adapters")},
   ("deploy", "explains a failed preflight and drafts the fix; it is never the gate, never deviates and never approves."),
   today="Onboarding **Apply approved plan** runs one execution grant for the plan's exact effects; **Reconcile through read-back** verifies the service binding (machine client, tables, secrets). In the demo, onboarding stops at compile (gap 11).",
   screen="Today's onboarding screen (`/onboarding`) › 3 · Review and apply → 4 · Operations", evidence="The verified service binding.",
   diff={"demo": "Reference worker only; demo onboarding does not reach apply (gap 11).", "production": "Apply and bind with host adapters from `platform_onboarding:configure`."}, pv=WIN_DIFF,
   hook=dict(tag="onboarding", title="Apply and bind, step by step", text="Apply → bind and accept → first governed call, in How it works › Onboarding.", tab="onboard", btn="Open Onboarding"),
   refs="`service.py:688-738`, `native-acceptance.md`", ax=[("onboard", 6, "apply and bind")], **EX)
st("ex-dedicated", "ex", "Deploy dedicated services", "In the same flow's apply state, deploy the use case's own runtime, memory, secrets, state and isolated network, encrypted with the use-case keys Build created.",
   "AgentCore Runtime and Memory, Secrets Manager, DynamoDB, AWS KMS, VPC, PrivateLink, Network Firewall",
   both(("part", "binding only")), ("deploy", "drafts the plan for the dedicated stacks."),
   today="The service binding deploys the use case's tables, machine client, its own KMS key (not a Control key) and secrets. The runtime is adopter-owned (AgentCore Runtime and Memory are SDK only), and there is no isolated network (P3).",
   screen="No screen: the service binding stack (`application-service-binding.yaml`)", evidence="The binding stack.",
   infra=[BINDING_INFRA, ("use-case", "Binding machine client and secret, attribution secret", "`Retain`", "`Retain`")],
   refs="`application-service-binding.yaml:125-201`", **EX)
st("ex-release", "ex", "Approve exact plan", "A second Executor approves the exact plan (the same digest); the approver is never the preparer. The deployment gate checks the plan against the bundles and refuses any unencrypted or wrongly keyed resource. " + WINDOW_RULE,
   "CloudFormation change sets, IAM Access Analyzer, CodePipeline", both(("part", "no separation of duties")),
   ("deploy", "explains a refused plan and drafts the fix before approval; it never approves."), ["op-prepare", "op-approve"], pv=WIN_DIFF, **EX)
st("ex-deploy", "ex", "Promote", "CD in Execution: run the resolved CD baseline (hub stages, flow, promotion and rollback rules from Control, plus the spoke's additions). Promote stage by stage: dev → test → prod, each stage with its own signed approval and flow. Test → prod needs a human approval by an Executor who is not the preparer.", "CloudFormation, CodePipeline, Step Functions",
   {"demo": OK, "production": PART}, None, ["op-execute", "op-verify"], **EX)
st("ex-lifecycle", "ex", "Run the lifecycle", "Roll back, pause or drain, retire, tear down, by the rollback and retirement rules of the resolved CD baseline (hub + spoke).", "CloudFormation, Step Functions, AWS AppConfig",
   both(PART), ("deploy", "drafts the rollback, retire or teardown plan."), ["op-retire", "po-teardown"], **EX)
st("ex-rollback", "ex", "Roll back a release", "Roll a use case back to its previous approved release: the same hook-up flow, gate and approval on the previous digest, by the rollback rule of the resolved CD baseline.",
   "AWS Step Functions, CloudFormation change sets, AWS KMS", both(LACK), ("deploy", "drafts the rollback plan; it never approves."),
   today="There is no deployment rollback in the Console.", target="Rollback through the same plan, gate and approval (rule 6).", **EX)
S["ex-lifecycle"]["handoff"] = []  # teardown is now the Executor's own step
st("ex-enforce", "ex", "Enforce every call", "Every model, tool and agent-to-agent (A2A) call goes through the shared Gateway: identity, tool signature, policy, model route, budget, guardrails. Bedrock Guardrails (the hub guardrail plus the spoke additions, at the pinned version) run on every model route, and Dogwood policies can read their scores. AIGP's request and response interceptors chain the registered custom Lambdas (hub, then spoke, in order); AIGP enforces order and fail-closed, and the Lambdas must be idempotent and stay under 6 MB. Grant AIGP's interceptor role `lambda:InvokeFunction` on each ARN, use only approved keys at runtime, and enforce the budgets at all five levels (account, LoB, use case, agent, session) with their breach action.",
   "AgentCore Gateway, AgentCore Policy, Bedrock Guardrails, AWS Budgets actions, AgentCore Identity", both(("part", "not profile-driven")), None, ["app-live"],
   pv={"demo": "Policy engine LOG_ONLY; guardrails off unless Control turned them on; budgets at the same five levels.",
         "production": "Policy engine ENFORCE; guardrails on; budgets at the same five levels."}, **EX)
st("ex-intervene", "ex", "Apply interventions", "Apply Control's interventions: disable a route, revoke a credential, tighten a limit.",
   "AgentCore Gateway, AgentCore Identity, AWS Budgets actions", both(("lack", "stored only")), None, ["op-intervene"], **EX)
st("ex-wire", "ex", "Wire telemetry to sinks", "Wire each use case's telemetry into the approved sinks.",
   "CloudWatch (centralization rules, cross-account observability), AgentCore Observability, X-Ray, cost allocation tags", both(("part", "observations and logs")), None,
   today="The response interceptor writes observations, and log retention comes from the profile. Approved sinks are not a Control setting yet.", **EX)
st("ex-views", "ex", "Create the views", "Create the platform-wide observability view, with LoB and use-case filters.",
   "CloudWatch dashboards, AgentCore Observability, cost allocation tags", both(TGT), None,
   today="Dashboards (`/dashboard`) show the fleet. There is no LoB filter, because no spoke exists (gap 13), and no CloudWatch Omni.",
   target="One platform-wide view with LoB and use-case filters and click-through to CloudWatch, X-Ray and AgentCore Observability (P13, to be built: OBS-1).", **EX)

st("ex-overview", "ex", "See what is enforced", "See what is enforced now: the hub and spoke shared services and controls (per spoke), the pinned bundle versions, and the plans waiting.",
   "AWS AppConfig, CloudFormation, AgentCore Policy, CloudWatch", both(TGT), None,
   today="No Executor overview screen; Execute (`/execute`) lists nominated candidates and plans.", target="An Executor Overview of enforced services, controls and pinned versions (v6).", **EX)
st("ex-sp-mcp", "ex", "Attach spoke MCP servers", "Attach each spoke's own MCP servers as Gateway targets for that spoke only, through the same Gateway path: inbound auth, outbound credentials, policy-filtered tool lists, tracing and budgets.",
   "AgentCore Gateway targets, AgentCore Identity (outbound credentials), AgentCore Policy", both(LACK), ("deploy", "drafts each spoke's target plan and checks it against the spoke bundle."),
   today=MCP_TODAY + " No spoke exists (gap 13).", target="Spoke MCP servers attached as Gateway targets per spoke (v25).", **EX)
st("ex-sp-enforce", "ex", "Enforce spoke policies", "Enforce each spoke's policies and guardrail additions on its use cases' calls, and apply spoke-scoped interventions.",
   "AgentCore Gateway, AgentCore Policy, Amazon Bedrock Guardrails, AWS AppConfig", both(LACK), None,
   today="No spoke exists (gap 13), so nothing enforces spoke policies.", **EX)
st("ex-dw-runs", "ex", "Watch durable runs", "See the long-running use-case runs: running, waiting for a human, failed and retried.",
   "AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)", both(PART), None,
   today="Durable workflows (`/temporal`) exist but are hidden by grants: no standard role holds `temporal:read` (gap 18). Temporal is opt-in.",
   screen="Durable workflows (`/temporal`)", evidence="Workflow run history.",
   infra=[("permanent", "Durable workflow backend: AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)", "On (Step Functions Standard)", "On (Step Functions Standard)")], **EX)
st("ex-dw-act", "ex", "Retry, cancel or drain", "Retry a failed run (Step Functions `RedriveExecution`), cancel a run (`StopExecution`), or drain (no new starts while running executions finish), each with the `execute:durable` grant. Runs waiting for a human go to Human review.",
   "AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap)", both(PART), None, today="No standard role holds the Temporal grants (gap 18).", screen="Durable workflows (`/temporal`)", **EX)

# Observe (Execute since #822): one platform-wide view (v3), filtered by LoB or use case; summaries click through to the AWS console (view only except Human review and Raise finding, v10)
NO_LOB = "No LoB (spoke) exists today (gap 13), so there is no LoB filter."
OBS = [  # (key, title, does, aws, agent). v6 Observe menu: Platform view · Logs and traces · Cost · Quality · Human review · Findings
    ("health", "Platform view", "The top-line summary: health, cost, quality and alarms", "CloudWatch alarms and dashboards, AWS Health",
     ("triage", "correlates health anomalies with traces and cost.")),
    ("trace", "Logs and traces", "The latest few log lines and trace rows (span tree summary) inline, then open CloudWatch Logs Insights, X-Ray or AgentCore Observability", "CloudWatch Logs Insights, X-Ray / Transaction Search, AgentCore Observability",
     ("triage", "correlates traces, cost and health anomalies.")),
    ("cost", "Cost", "Spend per LoB, use case, agent and principal", "Cost Explorer, CUR 2.0, AWS Budgets",
     ("triage", "spots a cost anomaly and links it to the traces behind it.")),
    ("quality", "Quality in production", "Online eval scores and drift", "AgentCore Evaluations (online)",
     ("triage", "drafts a finding when online scores drop, with the traces behind it.")),
    ("hitl", "Human review", "Approve, reject or escalate a run that waits for a human. One of Observe's two actions, with Raise finding", "AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap), Amazon EventBridge",
     None),
    ("raise", "Findings", "Investigate, then raise a finding to the Platform Controller or the Executor", "AWS DevOps Agent, Amazon EventBridge, Amazon SNS",
     ("triage", "drafts a root-cause summary and a finding for you to send.")),
]
OB_BASE = {"health": ["ob-start", "ob-dash", "op-observe"], "trace": ["ob-obs", "ob-releases"], "hitl": ["op-review", "ob-review"], "raise": ["ob-controls"]}
OB_TODAY = {"health": "Dashboards show fleet health. " + NO_LOB,
            "cost": "Dashboards show fleet costs; the per-use-case budget ledger records reservations and settlements. " + NO_LOB,
            "trace": "No platform-wide trace summary; Observability follows events and evidence per resource. Dashboards and Observability are two screens today.",
            "quality": "No online evaluation in production: evaluations run at build time (in-process suite or team-owned jobs).",
            "hitl": "Human review (`/hitl`) sits under Operate today; the Executor role decides.",
            "raise": "The Console has no hand-off for findings: people escalate by hand."}
OB_ST = {"health": ("part", "fleet dashboards"), "cost": ("part", "fleet costs"), "trace": TGT, "quality": TGT, "hitl": ("part", "under Operate"), "raise": LACK}
for key, title, does, aws, agent in OBS:
    kw = dict(screen="Dashboards (`/dashboard`)", evidence="Dashboard views.") if key == "cost" else {}
    tail = "." if key in ("hitl", "raise") else ", for every use case on the platform; filter by LoB or use case. Summary only, then click through to the AWS console."
    st(f"ob-{key}", "ex", title, does + tail,
       aws, both(OB_ST[key]), agent, OB_BASE.get(key, []), today=OB_TODAY[key],
       target="One platform-wide view with LoB and use-case filters and click-through to CloudWatch, X-Ray and AgentCore Observability (P13, to be built: OBS-1).", **dict(vo={"hitl": "approve, reject or escalate", "raise": "raise a finding"}.get(key, "view only")), **kw)

st("ob-task", "ex", "A review task arrives", "A running use case asks for a human: the task arrives in Human review with the run, the question and its timeout.",
   "Amazon EventBridge, AWS Step Functions", both(TGT), None, today="Nothing creates a waiting run for Human review.", vo="open the task",
   target="Runs pause on the AIGP human-review port and send a task to Human review (v10).")

# What AIGP does at each step in the target design (JOURNEYS-MODEL.md v2-v4). Shown as "AIGP does"; today's facts go to Gaps.
AIGP = {
    "su-menus": "Shows every persona's menu to the `console-superuser` group.",
    "su-act": "Checks each action against that persona's grant, so the wider menu adds no authority.",
    "ad-host": "Deploys the Console as one CloudFormation stack: static site on S3 behind CloudFront and AWS WAF, API on API Gateway and Lambda, in the chosen profile.",
    "ad-signin": "Signs people in to the Console through Amazon Cognito; the Identity providers screen lists every other IdP as \"AIGP: ToBeImplemented\".",
    "ad-users": "Lists the Console's people in the Users screen and keeps them in Cognito; no terminal needed.",
    "ad-personas": "Maps each group to exactly one of the five personas; the Console enforces the actions each persona may take.",
    "ad-scopes": "Enforces each group's assigned spokes on every Console call, with Verified Permissions optional. It never creates a spoke.",
    "ad-settings": "Stores the Console profile, retention defaults and branding in AppConfig and Parameter Store and applies them on deploy.",
    "pc-identity": "Records the approved IdPs, workload identity and on-behalf-of rules; every call carries user, agent, use case and request end to end.",
    "pc-models": "Validates each model ARN (format, allowed Region, resource exists), then turns the approved models, Regions and endpoints into IAM policies and Gateway route policies, with cost, fallback and quota rules.",
    "pc-tools": "Validates each tool or agent ARN, then keeps the approved catalog in the Agent Registry; each entry is KMS-signed and has a publish, curate, approve, deprecate lifecycle. The retrieval tool is one of these entries, with its data classification.",
    "pc-mcp": "Validates each MCP server's ARN or endpoint, keeps it in the hub catalog with its per-tool policies, Registry lifecycle and allowed spokes, and hands it to Execution to attach as a Gateway target.",
    "pc-sp-mcp": "Records the spoke's MCP server additions in the spoke catalog and refuses any that contradict the hub's shared servers.",
    "pc-knowledge": "Records the hub memory rules (tenant and actor namespaces, IAM access conditions, event expiry, use-case memory key (Build-created, Control baseline)) and each use case's short-term and long-term memory strategies.",
    "pc-storage": "Records encryption, retention, residency and deletion rules, defines KMS as an approved service, creates the KMS setup and key policy baseline (only approved roles), and records which resources need a customer-managed key.",
    "pc-obs": "Records the approved sinks and what each use case must log, trace and keep, including the audit archive.",
    "pc-policy": "Keeps the Cedar rules, Dogwood policies and the custom interceptor ARNs (interception point and order; AIGP chains them fail-closed) as versioned hub controls, ready to publish.",
    "pc-interceptors": "Validates each Lambda ARN and keeps the ordered list as a versioned hub control; AIGP's interceptors invoke them hub first, then spoke, fail-closed, and Execution grants `lambda:InvokeFunction` on each.",
    "pc-guardrails": "Keeps the hub guardrail (content filters, denied topics, PII, prompt attack, contextual grounding) as a versioned hub control in the signed bundle; Execution pins that version on every model route.",
    "pc-cost": "Records budgets and quotas per account, LoB, use case, agent and session with the breach action, plus circuit-breaker, timeout and retry rules; Execution enforces them at Gateway admission and with AWS Budgets actions.",
    "pc-quality": "Records the required evaluators, datasets and thresholds per risk tier; Build runs them and cannot remove them.",
    "pc-security": "Records the security standards; AWS Security Agent checks code against them in Build, and the Evidence Review agent judges them in C3.",
    "pc-practices": "Records the enforced AIGP best practices per hub and spoke; the Build Review agent checks every use case against them.",
    "pc-propagate": "Publishes a new signed bundle version and an event. Build: the Build Review agent re-checks open use cases and returns rejections with reasons. Execution: the deployment gate pins the new version, the Deployment Planning agent drafts update plans, and the Executor approves them. Urgent tightening applies at once through E3.",
    "pc-recheck": "Re-runs the deterministic Build Review on every open candidate against the new bundle version and sends each rejection back to its Builder with the reason; approved releases change only through a new approval.",
    "ex-rollback": "Re-runs the hook-up flow on the previous approved digest, through the same gate and a fresh approval by an Executor who is not the preparer, then verifies it.",
    "ob-task": "Pauses the run on the human-review port and sends the task through EventBridge to Human review; the run resumes on the Execute decision or times out.",
    "pc-publish": "Signs the hub bundle with KMS, versions it in S3 and AppConfig; Build and Execution verify the signature and digest.",
    "pc-sp-create": "Creates the spoke end to end: the Cognito group, the Console scope, the owner and its controls.",
    "pc-sp-pick": "Builds the spoke Registry from the hub Registry entries you pick.",
    "pc-sp-rules": "Shows the inherited hub items locked, stores the spoke additions, and unlocks Confirm when the deterministic check passes (the Contradiction Check agent is advisory).",
    "pc-sp-budget": "Records the spoke's budgets and quotas (LoB, use case, agent and session) inside the hub limits.",
    "pc-sp-guard": "Records the spoke's guardrail additions on top of the hub guardrail and refuses any that remove or weaken a hub filter.",
    "pc-cicd": "Stores the hub CI gates and CD stages, flow steps, promotion and rollback rules in the signed hub bundle; Build and Execution read the resolved baseline from it.",
    "pc-sp-cicd": "Adds the spoke's CI/CD steps and tightenings to the spoke bundle; the deterministic contradiction check refuses any removed or weakened hub step.",
    "pc-sp-publish": "Signs and versions the spoke bundle; it references the hub version it extends.",
    "pc-receive": "Puts the signed candidate and its conformance report in the Platform Controller's review queue.",
    "pc-review": "Lists every hub and spoke rule with the evidence that meets it, or marks it missing, and records each evidence approval.",
    "pc-approve": "Records the decision, bound to the exact candidate digest; only an approved release can reach Execution.",
    "pc-register": "Registers the approved release in the hub or spoke Agent Registry as allowed and tracks its lifecycle stage.",
    "pc-watch": "Collects policy decisions, eval scores and audit records over time; a finding tightens the bundles and they are published again.",
    "bu-create": "Registers the use case in its spoke; it inherits the hub and spoke bundles.",
    "bu-read": "Shows the hub and spoke rules, view only, each marked inherited (hub) or added (spoke); a spoke can only add, never contradict. The Builder may add memory strategies within the hub rules.",
    "bu-code": "Connects the repository through AWS CodeConnections and pins the revision it checks.",
    "bu-mem": "Adds the Builder's memory strategy to the use case within the hub memory rules, and keeps the Controller's strategies locked.",
    "bu-review": "Runs the Build Review agent (contracts, config, AIGP best practices) and AWS Security Agent on the code, then asks for specific proofs; the Builder applies the fixes in the repo.",
    "bu-prove": "Runs CI in Build: the resolved CI baseline (hub gates plus spoke additions) on the requested proofs; a missing proof, anything outside the Registry or a missing binding fails the build.",
    "bu-package": "Calls Sign with the Control KMS signing key (`alias/control-signing`, kept by Control) on the package and its hook-up kit (production adds the full release chain); creates the use-case keys under the Control key policy baseline (one per use case; rotation off in demo, on in production); the gate verifies signature and keys.",
    "bu-mcp": "Runs the MCP server through the same CI gates as any build (evaluations in production), signs it with KMS and hands it to Control with its conformance report.",
    "bu-iam": "Runs the Access Analyzer validation, custom policy checks and findings on the candidate's policies and adds the results to the conformance evidence; a failed check fails the build in production; the demo reports only.",
    "bu-submit": "Sends the signed candidate and its conformance report to the Platform Controller.",
    "ex-shared": "Deploys the shared Gateway, interceptors, Policy Engine, registry and model routes from the bundles.",
    "ex-mcp": "Adds each shared MCP server and shared tool as a Gateway target once per hub, with inbound auth, outbound credentials and policy-filtered tool lists.",
    "ex-sp-mcp": "Adds each spoke MCP server as a Gateway target scoped to that spoke, verified against the signed spoke bundle.",
    "ex-hub": "Loads the hub's Cedar policies into the shared Policy Engine and verifies them against the signed hub bundle.",
    "ex-spoke": "Loads each spoke's policies and verifies them against the signed spoke bundle.",
    "ex-iam": "Builds the exact plan (change list and digest) from the signed kit, checks it against the bundles, runs the Access Analyzer validation, custom policy checks and findings as a preflight item on the shared plan and every stage plan, and adds the results to the conformance evidence; a failed check fails the preflight in production; the demo reports only.",
    "ex-hookup": "After approval, runs one Step Functions flow per stage (preflight, apply, read back, test call) on the same signed digest, inside the approval window, with one execution grant for its exact effects, then adds the use case's Gateway targets and model routes, with its own workload identity.",
    "ex-dedicated": "Deploys the use case's runtime, memory, secrets and state in an isolated VPC with no direct exits, encrypted with the use-case keys Build created.",
    "ex-release": "Signs the approval of the exact digest (KMS), opens the stage window and refuses an approval by the preparer; the gate refuses any addition, change or omission, or any unencrypted or wrongly keyed resource.",
    "ex-deploy": "Follows the resolved CD baseline (hub + spoke): applies the approved change set per stage, verifies the result and promotes the release; test → prod waits for a human approver who is not the preparer.",
    "ex-lifecycle": "Runs rollback, pause or drain, retire and teardown as approved plans, each verified after it runs.",
    "ex-enforce": "Checks identity, tool signature, policy, model route, budget on every model, tool and A2A call at the shared Gateway, applies the pinned hub and spoke Bedrock Guardrails on every model route, and has AIGP's request and response interceptors chain the registered custom Lambdas in their set order, fail-closed.",
    "ex-intervene": "Applies the intervention at the smallest boundary: a Cedar `forbid` for one agent, an AppConfig flag for one use case, a route closure for the platform.",
    "ex-wire": "Sends each use case's logs, traces, metrics and costs to the approved sinks, tagged by LoB and use case.",
    "ex-overview": "Shows the enforced hub and spoke services and controls, the pinned bundle versions and the waiting plans, from the deployed stacks and AppConfig.",
    "ex-sp-enforce": "Enforces each spoke's Cedar policies and guardrail additions for that spoke's use cases, on top of the hub's.",
    "ex-dw-runs": "Runs long-running use cases on the durable workflow engine, AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap), and lists each run's state.",
    "ex-dw-act": "Retries, cancels or drains runs as recorded actions; runs waiting for a human appear in Human review (Observe).",
    "ex-views": "Builds the platform-wide view as CloudWatch dashboards, with LoB and use-case filters and click-through to CloudWatch, X-Ray and AgentCore Observability.",
    "ob-health": "Summarises health, cost, quality and alarms with LoB and use-case filters, and links each one to CloudWatch.",
    "ob-cost": "Summarises spend by LoB, use case, agent and principal, and links to Cost Explorer.",
    "ob-trace": "Shows the latest few log lines and trace rows inline, then opens CloudWatch Logs Insights, X-Ray or AgentCore Observability for the detail.",
    "ob-hitl": "Records the approve, reject or escalate decision and resumes the waiting run; apart from this and Raise finding, everything stays view only.",
    "ob-quality": "Shows online evaluation scores and drift per use case.",
    "ob-raise": "Sends the finding to the Platform Controller or the Executor through EventBridge and SNS.",
}
assert set(AIGP) == set(S), set(AIGP) ^ set(S)
for k in ("pc-identity", "pc-models", "pc-tools", "pc-mcp", "pc-knowledge", "pc-storage", "pc-obs", "pc-policy", "pc-guardrails", "pc-interceptors", "pc-cost", "pc-quality", "pc-security", "pc-practices"):
    S[k]["action"] = "Edit, then Enforce: " + S[k]["action"][0].lower() + S[k]["action"][1:]
for k, v in AIGP.items():
    S[k]["aigp"] = v
# v24, v28: every step says what it does in demo and in production. Steps without their own value take a relaxation here, or "same".
RET_DIFF = {"demo": "Shorter retention: 7-day logs, PITR off, data deleted with the stack.", "production": "30-day logs, PITR on, data retained."}
PE_DIFF = {"demo": "Policy engine LOG_ONLY: decisions are logged, nothing is refused.", "production": "Policy engine ENFORCE: forbid wins and refusals are real."}
GR_DIFF = {"demo": "Guardrails are off by default; Control can turn them on per hub or spoke.", "production": "Guardrails are on by default."}
MORE_PV = {
    "ad-host": RET_DIFF, "ad-settings": {p: "Profile read only (from the profile file). " + RET_DIFF[p] for p in ("demo", "production")},
    "pc-knowledge": {"demo": "The same hub memory rules as production (namespace, IAM conditions, the use-case key); events kept 7 days.", "production": "The same hub memory rules; events kept 30 days by default (7–365)."},
    "pc-obs": RET_DIFF, "pc-sp-guard": GR_DIFF, "ex-hub": PE_DIFF, "ex-spoke": PE_DIFF,
    "pc-interceptors": {"same": "Same in both profiles: custom interceptors are registered and chained, fail-closed (v28; not a relaxation)."},
    "pc-publish": REL_DIFF, "pc-sp-publish": REL_DIFF, "pc-review": EVAL_DIFF, "ob-quality": EVAL_DIFF,
    "ex-sp-enforce": {p: PE_DIFF[p] + " " + GR_DIFF[p] for p in ("demo", "production")},
    "ex-dedicated": {"demo": "One shared VPC for the use cases; encryption with the one use-case key.", "production": "An isolated VPC per use case with no direct exits; the one use-case key with rotation on."},
    "ex-deploy": WIN_DIFF, "ex-lifecycle": WIN_DIFF, "ex-rollback": WIN_DIFF,
    "ex-wire": {"same": "Same in both profiles: CloudWatch, X-Ray and AgentCore Observability, tagged by LoB and use case."},
    "ex-views": {"same": "Same in both profiles: CloudWatch dashboards with click-through to CloudWatch, X-Ray and AgentCore Observability."},
    "ob-health": {"same": "Same in both profiles: click through to CloudWatch."}, "ob-trace": {"same": "Same in both profiles: click through to CloudWatch Logs Insights, X-Ray and AgentCore Observability."},
}
for k, s in S.items():
    s.setdefault("pv", MORE_PV.get(k, {"same": "Same in both profiles: no approved demo relaxation applies to this step."}))

# ---------------- Journeys ----------------
LOOP = ("Owner (platform) sets up the Console and the personas → Platform Controller publishes the hub bundle, then the spoke bundles → Executor sets up the shared platform → "
        "Builder creates a use case, uploads the code and proves compliance → Platform Controller approves → Executor hooks it up, deploys, enforces and populates observability → "
        "Executor watches the platform-wide view, filters by LoB or use case, and raises findings → Platform Controller accepts the evidence or tightens the bundles.")
H = dict(ad="Personas set → Platform Controller publishes the hub bundle",
         pub="Signed bundles → Executor sets up the shared platform",
         shr="Platform live → Builder creates a use case",
         sub="Candidate → Platform Controller",
         app="Approved release → Executor hooks it up and deploys",
         trf="Views populated → Executor watches",
         obs="Finding → Platform Controller accepts or tightens")
FIND = ("pc", "finding", "A finding goes to the Platform Controller or the Executor.")


def J(jid, label, title, lede, lane, steps, entry, exit_, start=None, sj=None, **kw):
    sj = sj or (jid if jid[0] in "ce" and jid[1:].isdigit() else None)  # the shell's sub-journey ids
    return dict(id=jid, sj=sj, label=label, title=title, lede=lede, lanes=[lane], focus=lane, phases=[("", steps)], handoffs={},
                entry=entry, exit=exit_, start=start, **kw)


PC_PERSONA = dict(outcome={"same": "Signed hub and spoke bundles that define everything allowed, and an approval step for every use case, backed by evidence over time."},
                  notes=["Console sections: Assistant · Overview (every current hub and spoke control, history, waiting approvals) · Universal controls · Spoke controls · Registry (hub and spoke) · Candidate reviews (with evidence approval).",
                         "Each control is one tab in the catalog: Edit changes the underlying control, Enforce publishes it. Approvals, updates and rejections are pushed to Build and Execution.",
                         "The Platform Controller defines and approves; it does not run the lifecycle (that is the Executor).",
                         "The Platform Controller has no Build or Execution sections and no build or deploy actions."])
EX_PERSONA = dict(outcome={"same": "The shared platform and every use case run exactly as the bundles define: plans checked against the bundles, every call enforced, telemetry in the approved sinks."},
                  notes=["Console sections: Assistant · Overview · Execute universal · Execute spoke · Deploy lifecycle · Durable workflows · Observe.",
                         "The Executor never changes policies, catalogs or limits. It deploys and enforces them, and applies Control's interventions.",
                         "Runs waiting for a human in Durable workflows go to Human review under Observe."])
OB_PERSONA = dict(outcome={"same": "One platform-wide view of health, cost, traces and quality, filtered by LoB or use case, with findings sent to the owner."},
                  notes=["Console sections: Assistant · Platform view · Logs and traces · Cost · Quality · Human review · Findings.",
                         "Rule: no full detail in AIGP. Show the summary, then click through to the AWS service console."])
BLOCKS = [
    ("admin", None, [J("ad", "Admin", "Run the Console", "Host the Console, connect sign-in, and assign each person to a persona and to spokes.", "ad",
                       ["ad-host", "ad-signin", "ad-users", "ad-personas", "ad-scopes", "ad-settings"],
                       (None, "a terminal", "Starts AIGP itself: a terminal in the repository."),
                       ("pc", "Console and personas", "Platform Controller: the Console is hosted and the personas are assigned."),
                       start="a terminal (CloudFormation)",
                       persona=dict(outcome={"same": "A hosted Console where each person signs in through Cognito and sees only their persona's actions and scopes."},
                                    notes=["Console sections: Assistant · Users · Personas and scopes (each scope has a Controller line: hub or a named spoke) · Identity providers (Cognito; others \"AIGP: ToBeImplemented\") · Settings."]),
                       source=SRC.format(a="platform-operator-journey", t="Platform setup journey") + ' Tiers: <a href="platform-planes.md#platform-infrastructure-by-tier">Platform infrastructure by tier</a>.')]),
    ("controller", "Platform Controller journeys", [
        J("c1", "C1 Hub", "C1 · Set up the hub", "Edit, then Enforce each control tab; Enforce publishes the signed hub bundle.", "pc",
          ["pc-identity", "pc-models", "pc-tools", "pc-mcp", "pc-knowledge", "pc-storage", "pc-obs", "pc-policy", "pc-guardrails", "pc-interceptors", "pc-cost", "pc-quality", "pc-security", "pc-cicd", "pc-practices", "pc-publish", "pc-propagate", "pc-recheck"],
          ("ad", "persona assigned", "Admin: the Platform Controller persona (today the `console-admin` group)."),
          ("ex", "signed hub bundle", "Executor loads the hub bundle on the shared platform (E1); Builder reads it."),
          start="Console › Universal controls", persona=PC_PERSONA, source=SRC.format(a="control-plane", t="Control plane › Journey")),
        J("c2", "C2 Spoke", "C2 · Set up a spoke", "A spoke (an LoB) inherits the hub and may only add to it. Edit, then Enforce per control.", "pc",
          ["pc-sp-create", "pc-sp-pick", "pc-sp-rules", "pc-sp-budget", "pc-sp-guard", "pc-sp-mcp", "pc-sp-cicd", "pc-sp-publish"],
          (None, "from C1: the hub bundle", "Starts from the published hub bundle (C1)."),
          ("ex", "signed spoke bundle", "Executor loads the spoke policies (E1); Builder reads hub + spoke."),
          start="Console › Spoke controls",
          persona=dict(outcome={"same": "A signed spoke bundle per LoB that expands the hub and never contradicts it."}),
          source="Source: <code>JOURNEYS-MODEL.md</code> v2 › C2."),
        J("c3", "C3 Approve", "C3 · Approve use cases", "In Candidate reviews, approve each candidate's evidence, approve or reject, register it in the Registry, and keep watching.", "pc",
          ["pc-receive", "pc-review", "pc-approve", "pc-register", "pc-watch"],
          ("bu", "candidate + report", "Builder: immutable, signed artifacts plus a conformance report (🎯 P1; today the Builder nominates to an Executor)."),
          ("ex", "approved release", "Executor hooks the approved release up and deploys it (E2)."),
          start="Console › Candidate reviews",
          persona=dict(outcome={"same": "Only use cases whose evidence meets every hub and spoke rule are approved and registered."}),
          source="Source: <code>JOURNEYS-MODEL.md</code> v2 › C3."),
    ]),
    ("builder", None, [J("bu", "Builder", "Onboard a build", "Create the use case, point the repository, see the hub-and-spoke rules, add memory strategies, let the agents review it, run CI (the gates on the requested proofs), package, and submit; an MCP server is built the same way.", "bu",
                         ["bu-create", "bu-code", "bu-read", "bu-mem", "bu-review", "bu-prove", "bu-iam", "bu-package", "bu-mcp", "bu-submit"],
                         ("pc", "hub + spoke bundles", "Platform Controller: the hub and spoke bundles (catalog, policies, bindings), view only."),
                         ("pc", "candidate + report", "Platform Controller: the candidate with its conformance report (🎯 P1; today an Executor gets the nomination)."),
                         start="Console › Onboard a build",
                         persona=dict(outcome={"same": "A signed candidate with a conformance report, built only from the approved catalog."},
                                      notes=["Console sections: Assistant · My use cases · Onboard a build · Releases.",
                                             "AIGP writes no use-case code: the Builder brings it, plus the onboarding code (the hook-up kit, IaC, bindings, tests); point the repository, provide the proofs; Build checks it and hands it to Control."]),
                         source=SRC.format(a="build-plane", t="Build plane › Journey"))]),
    ("executor", "Executor journeys", [  # v6 menu. Old codes land on one journey each: e1 universal, e2 deploy, e3 spoke enforcement, e4 overview; ov/sp/dw are the new codes
        J("ex-ov", "Overview", "Overview", "What is enforced now: hub and spoke shared services and controls, pinned bundle versions, waiting plans, and the platform-wide view (E4).", "ex",
          ["ex-overview", "ex-views"], ("pc", "hub and spoke bundles", "Platform Controller: the signed hub and spoke bundles."),
          ("ex", "platform-wide view", "Observe: the platform-wide view, with LoB and use-case filters."),
          start="Console › Overview", persona=EX_PERSONA, sj="ov e4"),
        J("ex-u", "Execute universal", "Execute universal", "Once per hub or Region: deploy and run the shared platform, attach the shared MCP servers as Gateway targets, load the hub policies, enforce every model, tool and A2A call, apply Control's interventions (E1 hub, E3).", "ex",
          ["ex-shared", "ex-mcp", "ex-hub", "ex-enforce", "ex-intervene"], ("pc", "hub bundle, interventions", "Platform Controller: the signed hub bundle, and interventions (disable a route, revoke a credential, tighten a limit)."),
          ("bu", "shared platform live", "Builder: the shared platform is live; use cases can be created."),
          start="Console › Execute universal", persona=EX_PERSONA, sj="e1", source=SRC.format(a="execution-plane", t="Execution plane › Journey")),
        J("ex-s", "Execute spoke", "Execute spoke", "Load and enforce each spoke's policies, attach its MCP servers as Gateway targets, and enforce its shared services.", "ex",
          ["ex-spoke", "ex-sp-mcp", "ex-sp-enforce"], ("pc", "spoke bundles", "Platform Controller: the signed spoke bundles."),
          ("ex", "enforced traffic", "Observe: enforced traffic leaves evidence in the approved sinks."),
          start="Console › Execute spoke", persona=EX_PERSONA, sj="e3 sp"),
        J("ex-d", "Deploy lifecycle", "Deploy lifecycle", "CD is in Execution: prepare the exact plan with its read-only preflight, approve it (the stage window starts at approval), run the deterministic hook-up flow per stage (apply, read back, test call), promote, run the lifecycle, wire telemetry (E2, E4).", "ex",
          ["ex-iam", "ex-release", "ex-hookup", "ex-dedicated", "ex-deploy", "ex-lifecycle", "ex-rollback", "ex-wire"],
          ("pc", "approved release", "Platform Controller: an approved release (🎯; today the nominated candidate in Execute › Nominated)."),
          ("ex", "live use case", "Observe: the use case is live and its telemetry lands in the approved sinks."),
          start="Console › Deploy lifecycle", persona=EX_PERSONA, sj="e2"),
        J("ex-w", "Durable workflows", "Durable workflows", "Long-running use-case runs on the durable workflow engine (AWS Step Functions, the backend of the durable port in demo and prod; Temporal on the roadmap): watch them, then retry, cancel or drain. Runs waiting for a human go to Human review.", "ex",
          ["ex-dw-runs", "ex-dw-act"], (None, "a live use case", "From Deploy lifecycle: a live use case with long-running runs."),
          ("ex", "runs waiting for a human", "Observe: Human review approves, rejects or escalates the waiting run."),
          start="Console › Durable workflows", persona=EX_PERSONA, sj="dw"),
        J("ex-o", "Observe", "Watch the platform", "One platform-wide view of every use case; filter by LoB or use case, then click through to the AWS service console.", "ex",
                          [x for k, *_ in OBS for x in (["ob-task"] if k == "hitl" else []) + [f"ob-{k}"]], (None, "views populated (E4)", "From Deploy lifecycle: telemetry wired and the platform-wide view created (E4)."), FIND,
                          start="Console › Platform view", persona=OB_PERSONA, sj="ob",
                          source='Source: <a href="platform-planes.md#console-ui-journeys">platform-planes.md › Console UI journeys</a>; <code>JOURNEYS-MODEL.md</code> v3 › 2.'),
    ]),
    ("superuser", None, [J("su", "Super user", "See every persona", "Signs in as `console-superuser` and sees every persona's menu; each action still needs that persona's grant.", "su",
                           ["su-menus", "su-act"], ("ad", "group assigned", "Owner (platform): the `console-superuser` group is assigned."),
                           (None, "any persona's work", "Picks up any persona's journey; the grants decide what it may do."),
                           start="Console › any menu",
                           persona=dict(outcome={"same": "One sign-in that reads everything, with no action beyond its grants."}),
                           source="Source: Console persona labels (<code>navigation/personas.ts</code>, #822).")]),

]

E2E = dict(
    id="e2e", label="Hand-off loop",  # the shell persona header carries the title and lede
    lanes=["ad", "pc", "bu", "ex"], dup=True,
    phases=[("Set up", ["ad-personas"]), ("Bundles", ["pc-publish", "pc-sp-publish"]), ("Shared", ["ex-shared"]),
            ("Build", ["bu-create", "bu-prove", "bu-submit"]), ("Approve", ["pc-review", "pc-approve"]),
            ("Run", ["ex-release", "ex-hookup", "ex-deploy", "ex-enforce", "ex-wire"]), ("Watch", ["ob-health", "ob-hitl", "ob-raise"]), ("Tighten", ["pc-watch"])],
    handoffs={("ad-personas", "pc-publish"): H["ad"], ("pc-sp-publish", "ex-shared"): H["pub"], ("ex-shared", "bu-create"): H["shr"],
              ("bu-submit", "pc-review"): H["sub"], ("pc-approve", "ex-release"): H["app"], ("ex-wire", "ob-health"): H["trf"],
              ("ob-raise", "pc-watch"): H["obs"]},
    persona=dict(outcome={"same": "Every use case goes from the signed bundles, through Build and Control approval, to enforced, observed traffic, and findings tighten the bundles."},
                 notes=["Hand-off loop: " + LOOP,
                        "Pick a persona for its full step list. Dashed lines are hand-offs between people.",
                        "Each step names the AIGP agent that helps, and every persona has its own Assistant (a chatbot agent). Agents propose and explain; people and deterministic gates decide."]),
    source="Source: <code>JOURNEYS-MODEL.md</code> (owner-approved, 3 November 2026): the target design. Status is in Gaps › All 67 gaps.")
BLOCKS.append(("loop", None, [E2E]))

if __name__ == "__main__":
    PLANE_OF = {"ad": "out", "pc": "control", "bu": "build", "ex": "exec", "su": "out"}
    for k, s in S.items():
        s.setdefault("pains", [])
        s.setdefault("plane", PLANE_OF[s["lane"]])
    used = {sid for _, _, js in BLOCKS for j in js for _, ss, *_ in j["phases"] for sid in ss}
    assert used == set(S), set(S) ^ used
    assert all(len(S[k]["title"].split()) <= 4 for k in S), [S[k]["title"] for k in S if len(S[k]["title"].split()) > 4]
    dump(os.path.join(os.path.dirname(os.path.abspath(__file__)), "journeys.html"), render("jr", "journeys", BLOCKS, S, LANES))
