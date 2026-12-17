# AIGP platform planes: Build, Control and Execution

**In plain terms.** AIGP is a shared platform for building, governing and running AI agents. A team brings a use case (for example a document-processing or FinOps assistant). AIGP gives it one governed path from source code to live traffic. Three planes do the work. The **Build plane** turns a use case into a versioned candidate and submits it to Control. The **Control plane** defines the baseline, qualifies and registers releases, constrains live work and acts on evidence: it owns the registry, the evaluation requirements (the target; today the Builder sets them, gap 5) and the definition of policy, budgets and guardrails. The **Execution plane** deploys a qualified release after the Executor approves it, runs the live data plane behind the governed Gateway, enforces Control's rules there, and returns evidence. One rule joins them: Control defines and qualifies, and Execution enforces and returns evidence. Today all three run in one AIGP platform account; the target placement is in [AIGP at a glance](#aigp-at-a-glance). The Console is the web front end over all three. Its 11 screens sit in four navigation groups: Start and inspect (Overview, Dashboards), Govern and build (Control, Onboarding, Catalogue, Build), Operate (Execute, Durable workflows, Observability, Human review) and Platform library (Releases). There is no separate Operations workspace. More in [AIGP at a glance](#aigp-at-a-glance).

**Status:** review of the code on 30 October 2026, branch `cleanup/remove-dead-code`.
**Note:** [platform-planes.html](platform-planes.html) is the interactive companion to this file. Both were rechecked against the code on 2 November 2026.
**Companion files:** [platform-planes.html](platform-planes.html) (visual version and UI mock-ups) ·
[ROADMAP.md](ROADMAP.md) (work packages, milestones and lanes) ·
[production-hardening.md](production-hardening.md) (demo vs production switch).

> **Decision requested**
>
> Fund the demo milestone first, then the production milestone, as set out in the
> [ROADMAP.md](ROADMAP.md). That plan supersedes the hours and work-package numbers that this file used before
> (WP-01 to WP-36, the 46.5–48.5 h funding table and the 137.5–160.5 h gap total). The gap numbers 1–67 below stay the
> single gap list.
>
> | Milestone | Waves | Work packages | Work hours | Clock hours (v29) |
> |---|---|---|---|---|
> | Demo (lean, v21): the full persona loop end to end on real data, on one non-production account, with one minimal onboarding agent | D0 to D3 | 35 (with part 1 of X-11, CON-2 and X-7) | 56.5–83 h | Expected 27.25 clock hours with 6 parallel implementers running non-stop (best case 16.5, pessimistic 37.25; about 1 to 1.5 calendar days); 24–50.5 with 3 (expected 39), 59.5–111.25 with 1 (expected 92); the next wave codes while the current live batch runs |
> | Production-readiness: the same code path on the production profile on np, hardened, staged, signed and simplified (no production deploy) | P0 to P3 | 15, plus part 2 of X-11, CON-2 and X-7 | 22.75–37.25 h | Expected 23.25 clock hours with 6 parallel implementers (best case 11.25, pessimistic 36.25); the same with 3, 25.25–53 with 1 (expected 41.75) |
> | **Total** | | **50** | **79.25–120.25 h** | **about 50.5 clock hours expected with 6 parallel implementers (27.75 to 73.5 best to pessimistic, about 1 to 3 calendar days); 84.75 to 164.25 with 1** |
>
> **In one line (v29):** demo in about 16.5 to 37 clock hours (expected about 27) with 6 coding agents running non-stop and the owner's approvals batched, one session before each live batch. The honest floor is set by first-time live AWS deploys and their KMS and Cognito surprises, not by coding.
>
> 66 of the 67 gaps map to a work package; gap 29 (Control in its own account) is deferred with a reason.
> **v21 (4 November):** PRs auto-merge on green checks and the owner reviews one demo per wave; the demo defers the simplification work, the pool import and the full Console polish to production (v28 brings the five AIGP agents back into the demo); one or two PRs per package (1,500 lines is a soft warning); one batched np live check per wave with independent stacks in parallel; AI-paced estimates. **v22:** five budget levels (account, LoB, use case, agent, session), the same in demo and prod.
> An implementer is whoever builds AIGP (an AI coding assistant or an engineer), never an AIGP runtime agent. A work hour is one AI implementer's time on a package, including its tests and fix-ups. The live batch wall-clock time, the surprise buffer and the owner's final demo are counted in the clock hours, not in the work hours.
> **What sets the remaining time:** AWS deploy and check time (AgentCore Runtime and Memory, the retrieval tool's index sync, the Gateway and its policy engine, Network Firewall: 1–2.5 h per batch) and the fix-forward cycles the history predicts (KMS key-policy conditions, Cognito and OIDC, create-time-only properties: 0.75–1.25 h per cycle, most of them in D1 and P0).
> Owner time: about 11.75 to 13.75 hours in total: the plan, demo agent spec and page review with the bootstrap (3–4 h) before any implementer starts (v17), then 11 batched approval sessions, one before each live batch, each covering that batch's plane-critical PRs, change-set digests and the previous wave's recorded demo, plus the two milestone demos ([plan 8.6](ROADMAP.md)). The non-production Gateway is the **AIGP demo Gateway** `aigp-np-gw`; prod runs the production profile on it, and `aigp-shared-gateway` is never touched.
> **v23 (4 November):** every model call and every tool call goes through the shared Gateway in demo and prod (the model is a Gateway inference target); the only demo relaxations are Guardrails off by default, policy engine `LOG_ONLY`, report-only advisory IAM findings, an 8 h window, one shared VPC and shorter retention. So the demo also runs `dev` → `test` → `prod` as environments in one account, with the human test → prod promotion by an Executor who is not the preparer, exactly like prod (EXE-4 moved from P1 to D2).
> **v24 and v25 (4 November):** every model, tool and A2A call goes through the Gateway; CI is in Build, CD is in Execution, and Control sets the required gates. Three more approved demo relaxations, nine in all: evaluations off by default (on in prod), one customer-managed key per use case without rotation (the same one key with rotation in prod (v32); encryption and the gate's key check stay in both), and KMS-signed kit and bundles without the release chain (the full chain in prod). MCP servers come at two levels: shared (hub) servers attached once per hub in E1 and spoke servers attached per spoke in Execute spoke, each approved in the Control catalog and packaged, signed and proven by Build (gap 32). RAG is a tool only: the retrieval tool is a Gateway target, with no separate RAG or KB layer. +3.5 h in all ([plan section 22](ROADMAP.md)).
> **v26 (4 November):** Control defines the CI and CD baseline at the hub (CI: required gates, packaging and signing; CD: stages, hook-up flow steps, promotion approval, rollback and retirement rules). Spokes may add steps or tighten them, never remove or weaken a hub step; the deterministic contradiction check enforces this. Build runs the resulting CI and Execution the resulting CD. +0.5 h (CTL-3).
> **v27 (4 November):** blueprint clean-up. `shared/aws` merges into `shared/config` (SIM-1); the AgentCore Runtime CDK construct (X-7) and `coordination-read-verifier.yaml` (SIM-2) are deleted. Temporal Cloud and self-run Temporal are both on the roadmap as two options, with the Temporal validation stack kept as the test aid. The reference worker becomes the onboarding agent use case, in a demo and a prod variant; `doc-assistant` and `knowledge-assistant` are this agent, under one name, `onboarding-agent`. The demo gallery stays, trimmed to the entries that demo the target journeys (X-7). +1 h: demo 40.5–63.5 h, production 29.5–47.5 h, total 70–111 h.
> **v28 (4 November):** full coverage per milestone: the demo (D0–D3) delivers every function and journey step the demo shows and prod (P0–P3) everything prod shows; the plan's journey and function coverage table maps all 339 items to a package and wave and the page build fails on a gap ([plan section 23](ROADMAP.md)). Guardrails (CTL-9, with `ApplyGuardrail` in EXE-2), hub memory rules (CTL-8), custom interceptors (EXE-5), rollback and the durable actions (EXE-9) and the five AIGP agents with the preview hooks (X-12) move into D2; the key and storage rules and the gate's key check into D1 (CTL-3, EXE-1). The AIGP agents run on Strands in the Console API Lambda in demo, with direct read tools under a read-only IAM role, catalog models through model profiles and versioned TOML prompts, and on AgentCore Runtime through the Gateway in prod; they never act. Links go to CloudWatch, X-Ray and AgentCore Observability; CloudWatch Omni is on the roadmap. +9.25 h: demo 56.5–83 h, production 22.75–37.25 h, total 79.25–120.25 h.
> Demo vs production (v21): the same pool with different groups and the same access control; models only through the Control catalog; Guardrails and evaluations off by default in demo, on in prod; one key per use case without rotation in demo, the same one key with rotation in prod (v32); KMS signing only in demo, the full release chain in prod; Gateway policy engine `LOG_ONLY` in demo, `ENFORCE` in prod; IAM analysis advisory findings report-only in demo (the IAM Review agent explains; the permissions boundary and denied-actions checks block in both), blocking in prod; onboarding window 8 h in demo, 4 h in prod; the same five budget levels ([plan 5.8](ROADMAP.md)). The blueprints each side uses, and the minimal change each needs, are in [plan 5.7](ROADMAP.md).
> Decided on 4 November (v17 to v19): the existing AIGP pool `us-west-2_EXAMPLE11` has been unmanaged since its stack was deleted on 30 October; DeletionProtection is ACTIVE (set with a full-field resend and a read-back diff); X-11 snapshots it and runs a drift test before every live batch from D0, and imports it under IaC in P0. AWS Gateway errors pass through unchanged, and debugging comes from native logs and traces. The demo models are `us.anthropic.claude-haiku-5-5` (primary) and `us.anthropic.claude-opus-5-5` (fallback), with `amazon.titan-embed-text-v2:0` embeddings and S3 Vectors in us-west-2.
> Open decisions are in [section 18 of the plan](ROADMAP.md); the mapping from the old WP-01 to WP-36 is in
> [section 19](ROADMAP.md).
>
> Owner: ___ · Decision by: ___

This document answers four questions for each plane: what it should do, what it does today, what
is lacking, and what changes between the demo profile and the production profile. It also walks
through the five personas (Admin, Platform Controller, Builder, Executor, Observer) and their
journeys, the AIGP agents that help them, today's platform setup, and a use-case team
(onboard, build, control, execute).

**Status legend:** ✅ Works today · 🟡 Partial · ❌ Lacking · 🎯 Target · n/a not applicable.
**Severity legend (gaps only):** 🔴 High · 🟠 Medium · ⚪ Low.

## Key findings

The work order for these findings is in the [ROADMAP.md](ROADMAP.md) (demo milestone D0 to D3 first). The "Fix cost" column keeps the
review estimates for each gap; the plan's work hours supersede them.

What already works: Control gates Build. Control profiles are versioned and digest-bound, and a
release is refused when its controls change ([Control plane](#control-plane)).

| # | Risk | Consequence | Fix cost |
|---|---|---|---|
| 1 | Active controls are recorded, not published to the runtime ([Control plane](#control-plane)). | Live traffic runs on whatever the shared stack was deployed with, not on the active profile. | 11 h (gaps 2, 3) |
| 2 | Executor overrides are stored, and no request path reads them ([Execution plane](#execution-plane)). | The Executor cannot stop a misbehaving use case from the Console. | 10–12 h, plus 6 h for the screen (gaps 1, 16) |
| 3 | The local path records an evaluation that never ran, and Builders choose their own required evaluations ([Build plane](#build-plane)). | A release record can claim tests that did not run or were never required. | 6.5 h, plus gap 6 (gaps 4–6) |
| 4 | Compile, plan and approve return `503` (apply is not reached) without host adapters, in both profiles. The demo profile only removes the signing ceremony ([Use-case onboarding](#use-case-onboarding)). | A new team cannot finish onboarding in a demo or without its own adapters. | 19 h, plus gap 11 (gaps 9–12) |
| 5 | One file holds every switchable difference. Two contributor rules (items 3, E) live in `CONTRIBUTING.md`. The UI does not show the active profile yet ([Console UI journeys](#console-ui-journeys)). | A user cannot tell a demo stack from a production stack. | 2 h (est.) (gap 24) |

## Scorecard by plane

| Plane | Should do | Today | Biggest gap | Demo vs production | Work packages (work hours) |
|---|---|---|---|---|---|
| Control | Define the baseline, qualify and register releases, constrain live work, act on evidence | 🟡 Versioned, digest-bound profiles gate Build (`control_profiles.py:22-68`, `enterprise.py:135-197`). Active controls are recorded, not distributed. | No control bundle reaches the runtime; evaluations are not Control-owned; no release qualification, catalog by ARN or spokes | Same logic. The demo profile deletes control history with the stack. | CTL-1 to CTL-10 (12–19.5 h) |
| Build | Turn a use case into a versioned candidate from an approved pattern, and submit it to Control | 🟡 The release gate refuses candidates without evaluation and checks (`ci/release/candidates.py:50-118`). No runnable patterns, no generic CI worker. | Synthetic `console-local-validation` pass; teams hand-write adoption code; no Build Review agent; no IAM analysis step | The demo profile skips production-only tests and four gate steps. | BLD-1 to BLD-5 (6.5–11 h) |
| Execution | Deploy only Control-approved releases in the signed control bundle, run the live data plane and enforce Control's rules without deviating | 🟡 Guarded change-set deploys (`cloudformation_review.py:142-379`). Shared Gateway with Cedar in `ENFORCE` and fail-closed interceptors (`shared_gateway.py:419-545`). | Executor overrides are stored, not enforced; the gate does not check the bundles | Demo approvals carry an unsigned digest proof (item D). Data is deleted with the stack. | EXE-1 to EXE-9 (15.5–25 h) |
| Observability | One platform-wide Observer through the sinks Control approved: health, cost, logs and traces, quality, findings | 🟡 Four alarms in `console.yaml` and per-scope Console dashboards over the observations table. | No platform-wide view, no LoB filter, no CloudWatch Omni; no online evaluations; no Raise finding | Same in both profiles. | OBS-1, OBS-2 (2–3 h), on the X-6 agent runner |
| Onboarding | Give a new team one governed path from source to live traffic | 🟡 Careful, fail-closed lifecycle (`onboarding/service.py`). Compile, plan and approve return `503` without host adapters. | No adoptable path: no templates, no hello-world script | The demo profile swaps KMS provenance for an HMAC demo key. The `503` stays in both. | in Build: BLD-3, with the SIM-2 onboarding cut |
| Console | One place for the Admin, Platform Controller, Builder, Executor and Observer journeys | 🟡 The main journey works in hosted e2e on the reference path only (`hosted-e2e/journey.spec.ts:18-192`). No pause, no control history, hidden screens. | No "Pause traffic" or version-history screen; no menu per persona | Looks the same in both profiles. No profile banner. | CON-1 to CON-5 (5–8.5 h; minimal screens in the demo, full polish in P1) |
| Platform infra | Clear permanent, temporary and use-case-specific tiers | 🟡 Templates exist; tiers are implicit | No `aigp:lifecycle-tier` tag; Guard rules not run in the gate | `host.py` applies the profile to `console.yaml`; other templates use the generated override file. | X-0 to X-12 cross-cutting, including X-11 shared identity (snapshot in the demo, import in P0) and X-12 deferred agents (15.5–26 h); simplification SIM-0 to SIM-5, all in production (8.5–13 h) |

Hours per plane are the sums of the work-package estimates in [section 10 of the plan](ROADMAP.md) (65–106 AI-paced work hours in all, v23). The earlier gap-hour total is superseded. Each gap row below keeps its review estimate.

## Consolidated gap table

67 gaps, one list (v11, 3 November 2026: the plane targets P1–P13, the request-path gaps and the v5–v10 items are numbered 28–66; v13 adds gap 67; source: `tools/platform_planes/source/GAPS-REDERIVE.md`). Gaps 1–27 keep their rank by impact; 28–67 are numbered in research order. Each gap appears once, and none is closed. Effort is in engineer-hours from the architecture review; "(est.)" marks estimates made for this document. "in CTL-4 (1.5–2 h)" means the gap has no review estimate and closes inside that work package; the hours are the package's plan estimate, shared with the other gaps it closes. "(scope grew; plan: ...)" on gaps 2, 6, 20 and 22 keeps the old hours, which no longer cover the target, and names the packages that do.

Tags: **Launch** = demo-needed, prod-needed or later. **Blocks** = the version it blocks: Demo (the hosted demo profile showing the target journeys), Prod (the production profile) or Both. For gaps 1–27 the launch tag follows Blocks (inference). **WP** = the work packages that close it, from [section 20 of the implementation plan](ROADMAP.md); "deferred" = no package, with the reason in the plan. Each gap's today-vs-target rows are in the HTML Gaps list.

| # | Gap | Plane | Personas | Severity | Launch | Blocks | WP | Effort | Fix | Details |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | **Operator overrides are not enforced.** The override store's `active()` reader has no implementation and no caller. No role holds `execute:resilience`, there is no read endpoint, and the Gateway Lambda roles cannot read the store. | Execution | Executor, Platform Controller | 🔴 High | demo-needed | Both | EXE-2, CON-1 | 10–12 h | EXE-2: an interceptor check with a cached read (5 s refresh, 60 s staleness, then deny); add a read endpoint. CON-1 grants `execute:resilience` to the Executor (today `console-operator`). Native per-scope mechanisms stay 🎯 Target (see [Target design](#execution-lacking)). | [Execution](#execution-lacking) |
| 2 | **No control bundle publication.** Activation records the profile; nothing publishes it to the runtime. Target widened (v2, v5, v10): a KMS-signed, versioned hub bundle and one spoke bundle per LoB, an event on Enforce or Approve, Build re-checks open use cases, and the deployment gate pins the version. | Control → Execution | Platform Controller, Executor | 🔴 High | demo-needed | Both | CTL-1, EXE-2 | 8 h, hub bundle only (scope grew; plan: in CTL-1 (2–3 h), EXE-2 (4.5–5.5 h)) | On activation, publish a resolved, KMS-signed hub bundle (profile ref, digest, mode, owner configurations); the runtime refuses a digest mismatch. Spoke bundles: gap 40 (CTL-2). The deployment gate that pins the version: gap 39. | [Control](#control-lacking) |
| 3 | **At least seven enforcement-mode vocabularies.** `ControlMode` defaults to `enforce`; SDK settings default to `LOG_ONLY` or `observe`. | Control | Platform Controller | 🔴 High | prod-needed | Prod | CTL-1 | 3 h | One mapping onto the AWS terms: engine mode `ENFORCE` or `LOG_ONLY` on the Gateway association, and `ACTIVE` or `LOG_ONLY` per policy ("Edit, then Enforce" = `LOG_ONLY`, then `ACTIVE`). Refuse a downgrade from `enforce`. v21: the Gateway engine runs `LOG_ONLY` in the demo and `ENFORCE` in prod. | [Control](#control-lacking) |
| 4 | **Synthetic local pass.** The local candidate claims `console-local-validation` passed 1/1 with score 1.0. | Build | Builder | 🔴 High | demo-needed | Both | BLD-2 | 2.5 h | Stop calling `produce_release_candidate` for local candidates (it refuses a non-passed suite) and give them a new `validated` state; nine places check `certified`. | [Build](#build-lacking) |
| 5 | **Evaluations are not Control-owned.** They come from the Builder's manifest, so a Builder can set them to `()`. | Control → Build | Platform Controller, Builder | 🔴 High | demo-needed | Both | CTL-3, BLD-2 | 4 h | Add `evaluation_profile_refs` to the Control profile; mandatory = Control ∪ system. v24: evaluations are off by default in the demo and on by default in prod (an approved relaxation); Control can turn them on per hub or spoke and sets the required CI gates. | [Build](#build-lacking) |
| 6 | **Weak artifact contract.** `artifact_ref` and `artifact_digest` are optional, and the hosted artifact is a JSON manifest. `ReleaseStandard` is not enforced. Target widened (v5): the package is signed (KMS) and immutable (ECR tag immutability, S3 Object Lock), enforced by the gate, with an SBOM and provenance. | Build | Builder | 🔴 High | prod-needed | Prod | BLD-1, X-10, X-4 | 4–6 h (est.) (scope grew; plan: in BLD-1 (2.5–4 h), X-10 (0.5–1 h), X-4 (1.5–2.5 h)) | Require an image or runtime artifact kind; call `ReleaseStandard.validate_candidate` on certify. Immutability infrastructure (ECR tag immutability, S3 Object Lock, SBOM and provenance): X-4 (P0). The hook-up kit digest is gap 53. v24: the demo KMS-signs the kit and bundles and the gate verifies them, with no SBOM, SLSA provenance, Object Lock or release attestation (an approved relaxation); prod runs the full release chain. | [Build](#build-lacking) |
| 7 | **Audit retention.** Interceptor and policy decision records are audit data, but CloudWatch retention (7 or 30 days) covers telemetry only. | Execution (production profile) | Platform Controller, Observer | 🟠 Medium | prod-needed | Prod | CTL-6 | in CTL-6 (1.5–2.5 h) | 🎯 Export decision records to S3 with Object Lock. | [Execution](#execution-lacking) |
| 8 | **No separation of duties on approval.** Today one `separation_of_duties` switch in `hardening.toml` (#821) refuses a preparer approving their own request in production and lets them in demo, where each approval records "off (demo)". v10.4: the test → prod promotion also needs a human approver who is not the preparer. | Execution | Executor | 🟠 Medium | demo-needed | Both | CON-1, EXE-4 | 6 h (CON-1, with gap 18) | Refuse approval and promotion when the approver is the preparer, in both profiles. Stages and promotion: gap 55. | [Execution](#execution-lacking) |
| 9 | **No generic CI worker.** Only the reference adoption can be certified. | Build | Builder | 🟠 Medium | demo-needed | Both | BLD-2 | 6 h | A generic worker that runs the resolved CI baseline (hub gates plus spoke additions, v26), builds, signs and imports the manifest. | [Build](#build-lacking) |
| 10 | **No runnable pattern templates.** Two prose-only guides. v2 binding rule 4 says Build does not write code: the team uploads its own code and proves compliance. | Build | Builder | 🟠 Medium | demo-needed | Demo | BLD-5, BLD-1 | 6 h (the 3 h scaffold is dropped, v15); plan: in BLD-5 (1–2 h), BLD-1 (2.5–4 h) | Reference repositories per pattern (assistant, guided workflow, event automation, multi-agent) that teams copy and own. No `--pattern` scaffold: it would write code for the team, which rule 4 forbids (v15). BLD-1 adds the kit generator; BLD-5 builds the minimal demo agent in the Build-owned `example-agent` repository. | [Build](#build-lacking) |
| 11 | **Demo onboarding stops at compile.** | Onboarding | Builder | 🟠 Medium | demo-needed | Demo | BLD-3, EXE-1 | 4–6 h (est.); plan: in BLD-3 (2.25–3.25 h), EXE-1 (4.5–6.5 h) | A demo factory that also installs a resolver, planner and authority, or composes with `platform_onboarding:configure`. | [Onboarding](#onboarding-lacking) |
| 12 | **No hello-world onboarding path.** | Onboarding | Builder | 🟠 Medium | demo-needed | Demo | BLD-3 | 4 h | BLD-3 option 1: one tested journey on the demo factory, register → demo-signed manifest → source inventory accepted (201), shown in Builder › Onboard a build (v5 removes Application onboarding as a section). BLD-3 (D2) widens it to the first governed call. | [Onboarding](#onboarding-lacking) |
| 13 | **No hub-and-spoke inheritance.** Any parent profile returns 422. This is the profile-resolution part of spokes (P11); the rest is gap 40. | Control | Platform Controller | 🟠 Medium | demo-needed | Both | CTL-2 | 5 h | Resolve one parent level with the existing narrowing rule. | [Control](#control-lacking) |
| 14 | **No control-health assurance.** Nothing proves a control is live. | Control | Platform Controller | 🟠 Medium | prod-needed | Prod | CTL-10 | 6–10 h (est.) | A scheduled check of deployed policy engine and Gateway mode against the active profile, recorded as a `ControlEvent`. | [Control](#control-lacking) |
| 15 | **No end-to-end correlation.** The trace ID is a hash of the request ID. v6: the Observer's Logs and traces open X-Ray, Logs Insights or CloudWatch Omni, which needs a real trace ID. | Execution | Observer, Executor | 🟠 Medium | demo-needed | Both | EXE-2 | 3 h | 🎯 AgentCore Observability for the Gateway; pass `traceparent` through `passRequestHeaders`; never log the `Authorization` header. v19: the Gateway request ID and `traceparent` ride every refusal and error end to end; native logs and traces are on from the first np deploy (X-2, EXE-2). | [Execution](#execution-lacking) |
| 16 | **No "Pause traffic" screen.** | Console | Executor | 🟠 Medium | demo-needed | Both | CON-5 | 6 h | Mock-up (d), in Executor › Deploy lifecycle (v6); urgent tightening sits in Execute universal and Execute spoke. Ship only after gap 1. | [Console](#console-lacking) |
| 17 | **No control version history or rollback screen.** The APIs exist. | Console | Platform Controller | 🟠 Medium | demo-needed | Both | CON-4 | 5 h | Mock-up (c), in Controller › Overview (v5): every current control (hub and spokes), its history and waiting approvals. | [Console](#console-lacking) |
| 18 | **Two role tables disagree.** The hosted table gives `console-operator` `execute:retire` and `hitl:decide`; the shared-pool table does not. No standard role sees onboarding, catalog or durable screens. | Console | Admin, Observer, Executor | 🟠 Medium | demo-needed | Both | CON-1 | in gap 8 (CON-1, 6 h total) | One role table for both pools that follows the five personas (gap 36): Admin, Platform Controller, Builder, Executor, Observer. `hitl:decide` (Human review) goes to the Observer (v6), not the Executor; the Controller does not see Build (v5). CON-1 applies it to the existing AIGP pool; no new pool (v13); X-11 brings the orphaned pool under IaC first. | [Console](#console-lacking) |
| 19 | **Infra tiers are implicit.** | Platform infra | Executor | 🟠 Medium | prod-needed | Prod | X-5 | 4 h | Tag every template with `aigp:lifecycle-tier`, one Guard rule per tier. X-5 also gives data stacks termination protection, a stack policy and a server-side Guard hook; the guarded teardown is X-2. | [Platform infra](#platform-infrastructure-by-tier) |
| 20 | **Guard rules are not run.** The TTL rule disagrees with the template, which keeps TTL off on purpose. No `application-service-binding.guard` exists. Commit `e9bcbf5f` fixed the console guard's per-bucket versioning check. | Platform infra | Executor | 🟠 Medium | prod-needed | Prod | X-1 | 3 h, plus a findings buffer (scope grew; plan: in X-1 (2–3 h)) | Add a `cfn-policy` gate step (`tools/check_cfn.py`, cfn-lint + cfn-guard) to `tools/local_ci.py`; fix the TTL rule; add the binding guard (ONBOARDING-STEP10). | [Platform infra](#platform-infrastructure-by-tier) |
| 21 | **No single platform-teardown command.** | Platform infra | Executor | 🟠 Medium | demo-needed | Demo | X-2 | in X-2 (2.5–4 h) | One command over the SDK guarded teardown, with the template tag keys. X-2 builds the teardown as data from tags minus the X-11 do-not-delete list, so the shared AIGP pool (unmanaged since 30 Oct, deletion protection on since 4 Nov, v18) and its app clients are never selected. | [Platform journey](#platform-operator-journey) |
| 22 | **Navigation is not per persona.** v5 and v6 replace plane-aligned navigation with a left menu per persona that shows only that persona's sections. Mock-up (b) is stale. | Console | All five | ⚪ Low | demo-needed | Demo | CON-2 | 2 h (scope grew; plan: in CON-2 (2–3.5 h)) | A left menu per persona, Assistant first. The per-persona sections are gaps 58–60. | [Console](#console-lacking) |
| 23 | **Jargon on screen.** | Console | All five | ⚪ Low | demo-needed | Demo | CON-2 | 4 h | Remove the internal code-name labels; explain "exact plan" and "Resolve effective". | [Console](#console-lacking) |
| 24 | **No profile banner.** | Console | All five | ⚪ Low | demo-needed | Both | CON-2 | 2 h (est.) | Mock-up (e); show the approval proof type in lineage. | [Console](#console-lacking) |
| 25 | **`api.testSystem` is never called.** | Console | Builder | ⚪ Low | demo-needed | Demo | BLD-3 | 1 h (est.) | A Builder "Check composition" button. | [Console](#console-lacking) |
| 26 | **Undeployed SDK interceptors** (about 620 lines). | Execution | Executor | ⚪ Low | prod-needed | Prod | SIM-3, EXE-5, X-7 | 1 h to decide; plan: in SIM-3 (1–1.5 h), EXE-5 (1.5–2.5 h), X-7 (1.5–2 h) | SIM-3 (P0) merges them into one interceptor pipeline; EXE-5 (P1) chains custom interceptors by ARN inside AIGP's two interceptors (v9, gap 44); X-7 removes what stays unused. | [Execution](#execution-lacking) |
| 27 | **Hosting needs a signed SDK release in both profiles.** | Platform infra | Admin | ⚪ Low | demo-needed | Demo | X-2, X-10 | in X-2 (2.5–4 h), X-10 (0.5–1 h) | A profile value that accepts pinned local wheels (`production-hardening.md`, optional row 2). | [Optional capabilities](#optional-capabilities-for-a-use-case) |
| 28 | **Release qualification in Control: evidence approval, then candidate approval, then registration.** No Control review route: the Builder nominates straight to Execute (`enterprise.py:197`, `/v1/execute/nominations` at `main.py:575`); any holder of `onboarding:approve` approves. Was P1. | Control | Platform Controller, Builder | 🔴 High | demo-needed | Both | CTL-4 | in CTL-4 (1.5–2 h) | C3 steps 1–4: the Builder submits immutable signed artifacts and a conformance report; Control approves the evidence first, then the candidate, then registers the release (v8). | [Control](#control-lacking) |
| 29 | **Control in its own account.** All stacks deploy to one platform account (`host.py`, one `--account`). Was P2. | Control | Platform Controller | 🟠 Medium | later | Prod | deferred | deferred (no package) | A dedicated control (shared-services) account. Deferred: stages are environments in one account (v10.2); revisit with cross-account observability. | [Control](#control-lacking) |
| 30 | **Agent Island: per-workload runtime, isolated network, every call through the Gateway.** No AgentCore Runtime, Memory or VPC resource in any template except Temporal's VPC; the binding stack is a Cognito client, 3 tables, a KMS key and 2 secrets. Was P3. | Execution | Executor, Builder | 🔴 High | prod-needed | Prod | EXE-8 | in EXE-8 (1.5–2.5 h) | E2.2 dedicated services: runtime, memory, secrets, state and an isolated network (VPC, PrivateLink, Network Firewall). v24: every model, tool and A2A call leaves the island only through the Gateway (A2A on the request path in EXE-2, demo and prod). | [Execution](#execution-lacking) |
| 31 | **Registry lifecycle (hub and spoke): draft, candidate, approved, deployed, deprecated, retired, with View, Sort and Filter.** The Catalogue has its own states: draft, submitted, quarantined, approved, deprecated, revoked (`marketplace.py:176-177`); AWS Agent Registry is an SDK adapter with no template. Was P4. | Control | Platform Controller, Builder, Executor | 🟠 Medium | demo-needed | Both | CTL-4 | in CTL-4 (1.5–2 h) | v5 Registry section (universal and spoke); v8 stages with View, Sort and Filter; C3 step 4 registers the approved release. | [Control](#control-lacking) |
| 32 | **Control catalog by ARN: models (with Region), tools, agents and MCP servers at hub and spoke level, validated before Enforce.** `ControlProfileManifest` has only `*_profile_ref` fields and no model, Region, endpoint or tool ARN (`control_profiles.py:21-41`); only the Gateway and Policy Engine ARNs have `AllowedPattern`. Was P5 (part). | Control | Platform Controller, Builder, Executor | 🔴 High | demo-needed | Both | CTL-3, BLD-1, BLD-2, EXE-1, EXE-3 | in CTL-3 (3.25–3.75 h), BLD-1 (2.5–4 h), BLD-2 (1.75–2.25 h), EXE-1 (4.5–6.5 h), EXE-3 (1.75–2.75 h) | v7 ARN entry with format, allowed-Region and exists checks; binding rule 2 (Build uses nothing else) needs this catalog; Builder step 2 reads it. v21: models come only through this catalog in demo and prod. v25: MCP servers at two levels. Control (CTL-3) approves shared servers into the hub catalog and spoke servers into the spoke catalog (additions only), by ARN or endpoint, with per-tool Cedar or Dogwood policies, the Registry lifecycle and the allowed spokes or use cases. Build (BLD-1, BLD-2) packages each server (on AgentCore Runtime, or an existing endpoint registered), signs it and proves it through the gates. Execution attaches shared servers once per hub in E1 (EXE-3) and spoke servers per spoke in Execute spoke (EXE-1). The retrieval tool is a catalog tool with its data classification (RAG is a tool only). | [Control](#control-lacking) |
| 33 | **Memory definitions in Control, at hub and use-case level.** Memory is modelled in the SDK only (`blueprints/execution/memory`); the profile has one `context_profile_ref`. v25: retrieval is a tool, approved in the catalog (gap 32), so there is no separate knowledge layer; the Knowledge Base template is only the retrieval tool's index config. Was P5. | Control | Platform Controller, Builder | 🟠 Medium | prod-needed | Prod | CTL-8 | in CTL-8 (1–1.5 h) | v7: hub namespaces, IAM conditions, expiry 7–365 days, Control-owned KMS; use-case short- and long-term strategies, which the Builder may only add to. | [Control](#control-lacking) |
| 34 | **Response actions from evidence: roll back, disable a route, revoke, tighten, record an exception.** Only `/v1/execute/resilience/overrides` exists (`main.py:1541`), and it is not enforced (gap 1). Was P6. | Control → Execution | Platform Controller, Executor | 🟠 Medium | prod-needed | Prod | CTL-10 | in CTL-10 (1–2 h) | C3 step 5; E3 applies Control's interventions. | [Control](#control-lacking) |
| 35 | **Admin Console sections: Users, Personas and spokes, Identity providers, Settings.** Users are created from a terminal (`account.py`); no user-management route and no settings screen; the profile is set at deploy time from `production/hardening.toml`. Was P7. | Console/Admin | Admin | 🟠 Medium | demo-needed | Both | CON-3 | in CON-3 (1–1.5 h) | v5 Admin menu: Cognito only, other IdPs shown as "AIGP: ToBeImplemented"; v10.6: the Admin only assigns users to personas and spokes. Users stay in the existing AIGP pool (deletion protection on since 4 Nov, v18; imported into a retained stack by X-11). | [Console](#console-lacking) |
| 36 | **Five personas: rename the role groups and merge viewer and observer.** Was P8. Done on main (#822, #823, #832): `roles.json` has five groups, `console-admin` (Control), `console-builder` (Build), `console-operator` (Execute, with the old Observer reads), `console-identity-admin` (Owner (platform)) and `console-superuser` (Super user); `console-viewer` and `console-observer` are removed. | Console/Admin | All five | 🟠 Medium | demo-needed | Both | CON-1 | in CON-1 (1.5–2 h) | Admin, Platform Controller, Builder, Executor, Observer (v2 table). The `console-*` groups are in the X-11 snapshot and on the teardown do-not-delete list. | [Console](#console-lacking) |
| 37 | **Assistant per persona replaces Welcome, reading AIGP config read-only.** One assistant route `/v1/assistant/proposals` (`main.py:905`); the Welcome guide is still rendered (`EnterpriseShell.tsx:121`). Was P9 (part). | Console (all planes) | All five | 🟠 Medium | demo-needed | Demo | CON-2, X-6 | in CON-2 (2–3.5 h), X-6 (1.5–2 h) | v5: one agent per persona; v9: it reads the state table, manifest bucket, observations table, signed bundles and registry, read only; it proposes and the persona applies. v14: it reads the AIGP tables directly with the user's spoke scope in its prompt (accepted risk 30); a per-spoke read-only role and applying changes with approval are on the roadmap. | [Console](#console-lacking) |
| 38 | **Specialist AIGP agents: Policy Drafting, Contradiction Check, Evidence Review, Deployment Planning, Observability Triage.** None exists; only the single assistant (gap 37). Was P9. | All planes | Platform Controller, Executor, Observer | 🟠 Medium | demo-needed | Demo | X-6, BLD-4, X-12 | in X-6 (1.5–2 h), BLD-4 (1.5–2 h), X-12 (1–2 h) | v8 agent list: each proposes and never acts; Contradiction Check is advisory (v15): the deterministic check is the gate before spoke Confirm. Demo: the runner and the Assistant (X-6), Build Review and IAM Review (BLD-4, v21); the other five agents are X-12, in the demo since v28 (D2). | [AIGP agents](#aigp-agents) |
| 39 | **Execution bound by the bundles: the deployment gate checks every plan against the hub and spoke bundles and pins the version.** Approval binds the exact `plan_digest` only (`work.py:219-242`); no bundle exists (gap 2). Was P10. | Execution (bound by Control) | Executor, Platform Controller | 🔴 High | prod-needed | Both | EXE-1 | in EXE-1 (4.5–6.5 h) | Binding rule 3; v5 propagation: the gate pins the new version, update plans are drafted, the approver is not the preparer. | [Execution](#execution-lacking) |
| 40 | **Spokes end to end: the Controller creates the Cognito group, Console scope, owner and controls; a signed spoke bundle; the spoke resolved on the request.** Scopes map groups to applications and environments (`/v1/scopes`, `main.py:260`); no spoke; 422 on parents (gap 13); the request carries the use case, not the spoke (REQUEST-LATENCY G3). Was P11. | Control | Platform Controller, Admin, Executor, Builder | 🔴 High | demo-needed | Both | CTL-2, EXE-2 | 10–14 h (est.) | v3, v5, v8 (inherited locked items, Add only), v10.6. Spoke groups are Add-only changes on the existing pool (v15); the X-11 snapshot can restore groups. | [Control](#control-lacking) |
| 41 | **Build Review agent with an AWS Security Agent hook.** No Build Review agent; one Console assistant. Was P12. | Build | Builder | 🟠 Medium | demo-needed | Demo | BLD-4, X-12 | 12–16 h (est.) | Builder step 4: review code against the hub and spoke controls and security standards; AWS Security Agent is in preview, us-east-1 only. Demo: the deterministic Build Review agent (BLD-4); the AWS Security Agent hook is X-12 (D2, v28). | [Build](#build-lacking) |
| 42 | **Platform-wide observability plane: Platform view with LoB and use-case filters, Cost, Logs and traces inline with click-through, CloudWatch Omni.** Four alarms in `console.yaml` and per-scope dashboards over the observations table; no aggregate, no LoB filter, no Omni space. Was P13. | Observability | Observer, Executor | 🔴 High | demo-needed | Both | OBS-1 | 12–16 h (est.) | v3 one Observer; v6 menu; E4 wiring. | [Observer journey](#observer-journey-through-the-sinks-control-approved) |
| 43 | **Security standards and AIGP best practices as Control areas (hub-wide or per spoke).** No field in `ControlProfileManifest`; contract and config checks are fixed in the CI code (`reference.py:230`). | Control → Build | Platform Controller, Builder | 🟠 Medium | prod-needed | Both | CTL-3, BLD-4 | in CTL-3 (3.25–3.75 h), BLD-4 (1.5–2 h) | C1 step 10 (no secrets, least privilege, OWASP, CVEs); v5: best practices chosen by Control and checked by the Build Review agent. | [Control](#control-lacking) |
| 44 | **Custom interceptors by Lambda ARN, chained by AIGP (hub then spoke, fail closed).** Both Gateway slots are used by AIGP (`shared-services.yaml:172-177`); the request and response handlers call no registered Lambda (`shared_gateway.py:587-642`); no invoke grant. Was G1. | Execution + Control | Platform Controller, Executor | 🟠 Medium | prod-needed | Prod | EXE-5 | in EXE-5 (1.5–2.5 h) | v8, v9: a parallel read-only group, a sequential transforming chain, the 6 MB limit, idempotent Lambdas. | [Execution](#execution-lacking) |
| 45 | **Hub and spoke policy authoring: Cedar and Dogwood policies, `LOG_ONLY` then `ACTIVE`, from Control.** The Policy Engine ships with no policy in any template (`shared-services.yaml`); the SDK can render and create Cedar and Dogwood policies, but no Console path calls it. Was G4. | Control → Execution | Platform Controller, Executor | 🔴 High | demo-needed | Both | CTL-5 | in CTL-5 (0.5–1 h) | C1.7, C2.3, v8 enforcement types, shadow mode (AGENTCORE-FACTS). v21: the demo Gateway engine stays `LOG_ONLY` (decisions are logged, not applied); prod runs `ENFORCE`. | [Control](#control-lacking) |
| 46 | **Budgets at five levels (account, LoB, use case, agent, session), with warn, throttle or refuse on breach.** Per-binding `BudgetLedger` table only; refusal is the only action (403 `BUDGET_EXCEEDED`); no `AWS::Budgets::*` anywhere. Was G2. | Control → Execution | Platform Controller, Executor, Builder | 🟠 Medium | demo-needed | Both | CTL-7, EXE-7 | in CTL-7 (2.25–3.25 h), EXE-7 (1–2.5 h) | v22: five levels, the same in demo and prod (only the amounts differ): account → LoB (spoke) → use case → agent → single session, each with its own limit and breach action (warn, throttle, refuse). The session limit: AIGP's budget hold at the Gateway plus a Dogwood `sum` over the session's call cost (AgentCore Policy, session-aware). The agent limit: the agent's workload identity on each call. The holds for every level in one `TransactWriteItems`; AWS Budgets actions stay a lagging backstop at account and LoB level. | [Control](#control-lacking) |
| 47 | **Guardrails and model-route checks on the governed request.** No `AWS::Bedrock::Guardrail` in any template; guardrails are SDK packages (`blueprints/governance/guardrails`). Was G8. | Execution | Executor, Platform Controller | 🟠 Medium | prod-needed | Prod | CTL-9, EXE-2, EXE-5 | in CTL-9 (1–1.5 h), EXE-2 (4.5–5.5 h), EXE-5 (1.5–2.5 h) | E3: identity, tool signature, policy, model route, budget, guardrails (Guardrails as a Dogwood information provider is one route). v21: guardrails are off by default in the demo and on by default in prod; Control can turn them on per hub or spoke. | [Execution](#execution-lacking) |
| 48 | **Policy forbid runs after the budget holds; a held reservation is charged in full if no response interceptor runs.** AWS order: JWT, then the REQUEST interceptor, then policy; the reconciler charges expired holds in full (`shared-interceptors.yaml` ReconcileFunction, every 5 min). Was G6. | Execution | Executor, Observer | 🟠 Medium | prod-needed | Prod | EXE-7 | in EXE-7 (1–2.5 h) | Mirror cheap route rules in admission, or release on a proven pre-dispatch outcome. Depends on gap 52. | [Execution](#execution-lacking) |
| 49 | **Request-path round trips: 5+N sequential DynamoDB calls before policy, 10+4N on the response.** `SharedGatewayHost.request` and `.response` are sequential (`shared_gateway.py:587-642`). | Execution | Executor | ⚪ Low | prod-needed | Prod | EXE-7 | in EXE-7 (1–2.5 h); needs the SDK ledger guard as a condition expression | One `TransactWriteItems` for holds, correlation and routing; parallel route and correlation reads; per-reservation commits in parallel; read the outbox once. | [Execution](#execution-lacking) |
| 50 | **Asynchronous observation projection with a dead-letter alarm.** `_project` runs before the answer (`shared_gateway.py:626,644`); a failure returns 503 `SETTLEMENT_UNAVAILABLE`. | Execution / Observability | Executor, Observer | 🟠 Medium | prod-needed | Prod | EXE-2, EXE-7 | in EXE-2 (4.5–5.5 h), EXE-7 (1–2.5 h) | v10.8: cost, metric and trace rows after the answer through DynamoDB Streams or SQS, with a DLQ alarm to the Observer; settlement stays before the answer. v19: EXE-2 (D1) removes the catch-all that rewrites response-side errors to 503 `SETTLEMENT_UNAVAILABLE`; the code stays only for AIGP's own settlement refusals. | [Execution](#execution-lacking) |
| 51 | **Interceptor throughput ceiling: reserved concurrency 8.** `ReservedConcurrentExecutions: 8` on the request and response functions (`shared-interceptors.yaml:162,188`). Was G12. | Execution | Executor | 🟠 Medium | prod-needed | Prod | EXE-7 | 1–2 h (est.) for the parameter; sizing needs a live load test; plan: in EXE-7 (1–2.5 h) | A profile or template parameter sized to traffic; custom Lambdas need 8 × group size (G12). | [Execution](#execution-lacking) |
| 52 | **Gateway behaviour unconfirmed: error codes for JWT failure, policy forbid, target timeout; does RESPONSE run after a deny.** Not in the AWS docs; no live evidence in the repository. Was G11. | Execution | Executor | ⚪ Low | prod-needed | Prod | EXE-6 | in EXE-6 (1.5–2 h); the live calls run in its np slot | v17, v19: AWS refusals pass through unchanged and AIGP never maps them. EXE-2 records each code from one np live call in D1 (JWT failure, Cedar forbid, target timeout, RESPONSE after a deny) in one error table (code, layer, likely cause, fix); EXE-6 keeps the retry and settlement cases. | [Execution](#execution-lacking) |
| 53 | **Build signs a hook-up kit: template, per-stage parameters, IAM and KMS policies, lint, guard and Access Analyzer results, digests.** The manifest carries only `wiring_template` and its digest (`onboarding/compiler.py:177-178`); no kit generator; no binding guard file. | Build | Builder, Platform Controller | 🔴 High | prod-needed | Both | BLD-1 | in BLD-1 (2.5–4 h) | v10.1 Option A: the kit digest is in the conformance report and the approved plan digest. | [Build](#build-lacking) |
| 54 | **Per-stage Step Functions hook-up flow: read-only preflight, apply, read back, test call.** No `AWS::StepFunctions::*` in any template; apply goes outbox → EventBridge → SQS with custom recovery code (`onboarding/service.py:688-738`). | Execution | Executor | 🔴 High | prod-needed | Both | EXE-1 | in EXE-1 (4.5–6.5 h) | v6 deterministic hook-up, v10.1; v26: each stage runs the resolved CD steps (hub baseline plus spoke additions, never fewer); the Deployment Planning agent explains a failed preflight and never gates. | [Execution](#execution-lacking) |
| 55 | **Stages: a hub-set stage list (dev, test, prod as environments in one account), spokes may add, human test → prod promotion.** One live environment; scopes are `environment:reference` (`shared_identity.py:85`); no stage list in the profile. | Control + Execution | Platform Controller, Executor | 🟠 Medium | demo-needed | Both | EXE-4 | in EXE-4 (1.5–2.5 h) | v10.2–10.4; the promotion approver is not the preparer (gap 8). The same in demo and prod (v23): EXE-4 is in D2. | [Control](#control-lacking) |
| 56 | **E1 shared-platform setup is manual and staged by hand (bootstrap → pinned → final), with no non-production run first.** Gateway stage conditions (`shared-services.yaml:59-68`); a 7-step manual sequence with hand-copied outputs (`shared-gateway-bootstrap.md`). | Execution | Executor | 🟠 Medium | prod-needed | Both | EXE-3 | in EXE-3 (1.75–2.75 h) | The same deterministic flow as gap 54, run once in a non-production account first (ONBOARDING-STEP10). | [Execution](#execution-lacking) |
| 57 | **KMS ownership split and encryption enforcement at the gate.** Each stack creates its own keys: 3 in `console.yaml`, one `SourceSigningKey` per binding, one in `temporal-production.yaml`; no Control baseline; no gate refuses an unencrypted or wrongly keyed resource. | Control + Build + Execution | Platform Controller, Builder, Executor | 🟠 Medium | prod-needed | Prod | CTL-3, EXE-1, CTL-6 | in CTL-3 (3.25–3.75 h), EXE-1 (4.5–6.5 h), CTL-6 (1.5–2.5 h) | v7, v9.3, v10.7: Control owns the KMS setup, key-policy baseline, where encryption is required and the platform signing key; Build creates and rotates use-case keys in all environments (v14; prod keys moving to Execution is on the roadmap); Execution refuses wrong keys. v24: the demo uses one customer-managed key per use case for data, memory and logs with key and Secrets Manager rotation off; prod uses the same one key per use case with rotation on (v32); encryption and the gate's key check stay in both. | [Control](#control-lacking) |
| 58 | **Controller Console sections: Overview, Universal controls (one tab per control, Edit then Enforce), Spoke controls (inherited locked, Add), Registry, Candidate reviews.** The Control workspace drafts, simulates, activates and rolls back whole profiles (`ControlConfigurationWorkspace.tsx`); no per-control tab. | Console/Control | Platform Controller | 🟠 Medium | demo-needed | Demo | CON-4 | in CON-4 (1–1.5 h) | v5 and v8 Controller menu. | [Console](#console-lacking) |
| 59 | **Executor Console sections: Overview (enforced now, pinned bundle versions, waiting plans), Execute universal, Execute spoke, Deploy lifecycle.** Execute (`/execute`) lists nominations, reviews and promotions; no overview of pinned versions. | Console/Execution | Executor | 🟠 Medium | demo-needed | Demo | CON-5 | in CON-5 (1–1.5 h) | v6 Executor menu. | [Console](#console-lacking) |
| 60 | **Builder Onboard a build flow; Application onboarding removed as a section.** Onboarding is its own section (`OnboardingWorkspace.tsx`); Build is separate. | Console/Build | Builder, Executor | ⚪ Low | demo-needed | Demo | BLD-3 | in BLD-3 (2.25–3.25 h) | v5: compose and validate move into Builder › Onboard a build; apply and bind move into Executor › Deploy lifecycle. | [Console](#console-lacking) |
| 61 | **Use-case rollback and drain in the deploy lifecycle.** Execute routes cover nominations, reviews, approval, execute, promotions and retire (`main.py:575-1541`). Today rollback has a route with a server-assigned attempt (#856) and the drain route writes the DRAIN override for AIGP hook-up flows (#847); cancel and drain refuse outside the production profile. | Execution | Executor | 🟠 Medium | prod-needed | Prod | EXE-9 | in EXE-9 (1.5–2 h) | E2.4: deploy, promote, roll back, pause or drain, retire, tear down. | [Execution](#execution-lacking) |
| 62 | **Durable workflows: production Temporal not provisioned; Executor retry, cancel, drain.** `temporal-production.yaml` is implemented, not provisioned (owner-deferred); `temporal:read` is not in any standard role (`console.yaml:753`). | Execution | Executor, Observer | 🟠 Medium | later | Prod | EXE-9 | in EXE-9 (1.5–2 h) | v6 Durable workflows section; waiting runs feed Human review. Partial in this plan: EXE-9 adds the Executor actions on the durable port; Temporal itself is on the roadmap as two options, Temporal Cloud or self-run Temporal, with the Temporal validation stack as the test aid (v27). | [Execution](#execution-lacking) |
| 63 | **Observer Raise finding hand-off to the Controller or Executor.** No findings route or screen; people escalate by hand. | Observability → Control/Execution | Observer, Platform Controller, Executor | 🟠 Medium | demo-needed | Demo | OBS-1 | in OBS-1 (2–2.5 h) | v6 Findings section; v10.5: Raise finding is one of two Observer actions; Observability Triage drafts it (gap 38). | [Observer journey](#observer-journey-through-the-sinks-control-approved) |
| 64 | **Bring the code: repository link (AWS CodeConnections).** Onboarding admits a signed source manifest; no CodeConnections resource or route. | Build | Builder | ⚪ Low | demo-needed | Demo | BLD-3 | in BLD-3 (2.25–3.25 h) | Builder step 3. | [Build](#build-lacking) |
| 65 | **Online evaluations in production (quality and drift).** Evaluations run at build time only (SDK `governance/evaluation`); no online evaluation config. | Observability | Observer, Platform Controller | 🟠 Medium | prod-needed | Prod | OBS-2 | in OBS-2 (1.5–2 h) | Observer Quality; AgentCore Evaluations online. OBS-1 only links to it. v24: on by default in prod, off by default in the demo. | [Observer journey](#observer-journey-through-the-sinks-control-approved) |
| 66 | **Storage policies as a Control setting: retention, PITR, versioning, Object Lock, Backup.** Retention, PITR, versioning and deletion protection come from `production/hardening.toml` through `switch.sh` and `host.py`, not from Control. | Control | Platform Controller, Executor | ⚪ Low | later | Prod | CTL-3, CTL-6 | in CTL-3 (3.25–3.75 h), CTL-6 (1.5–2.5 h) | C1.5 storage: KMS, S3 Object Lock and lifecycle, DynamoDB PITR, AWS Backup. | [Control](#control-lacking) |
| 67 | **IAM analysis step (Access Analyzer validation, custom policy checks, unused and external access) and IAM Review agent.** 🟡 The SDK IAM lifecycle validates each role's identity and trust policy with IAM Access Analyzer `ValidatePolicy` and blocks apply on findings (`iam/lifecycle/service.py:95-129`, `iam/providers/aws.py:625-651`), when the profile turns it on. No Console Build or Execution path runs it; no custom policy checks (`CheckNoNewAccess`, `CheckAccessNotGranted`); no analyzer for unused or external access; no IAM Review agent. v13. | Build + Execution | Builder, Executor | 🔴 High | demo-needed | Both | BLD-1, EXE-1, EXE-3, BLD-4, CTL-10 | in BLD-1 (2.5–4 h), EXE-1 (4.5–6.5 h), EXE-3 (1.75–2.75 h), BLD-4 (1.5–2 h), CTL-10 (1–2 h) | Every Build candidate and every Execution plan (shared and per stage) gets an IAM analysis: policy validation and custom policy checks against the hub's denied actions (demo-needed), external and unused access findings (prod-needed). Results go into the conformance evidence; the IAM Review agent explains findings and drafts least-privilege fixes and never approves. Demo: the IAM analysis on candidates (BLD-1) and plans (EXE-1, EXE-3) in report-only mode, explained by the IAM Review agent (BLD-4, v21); prod blocks (proven in the P0 production-profile batch); findings over time are CTL-10. v21: in the demo the checks are report-only (findings show and the IAM Review agent explains them; the build is not blocked); in prod validation, the custom checks and unused or external access block. | [Build](#build-lacking) |

Work order, work hours and milestones for these gaps: [ROADMAP.md](ROADMAP.md). The Effort column keeps the review estimate per gap; the plan supersedes it.

## Plane-model targets P1–P13 (now gaps 28–42)

<a id="plane-model-targets"></a>
The owner-approved plane model (2 November 2026) added six 🎯 targets (P1–P6); the personas, journeys and agents (3 November 2026, [Personas and journeys](#personas-and-journeys-target)) added P7–P13. Since v11 (3 November 2026) each one is a numbered gap with severity, launch tag and work package (P5 and P9 are split in two). The P-ids stay as aliases. Policy published from Control is gap 2 itself.

| ID | Target | Plane | Today | Now gap |
|---|---|---|---|---|
| P1 | **Release qualification in Control.** Control checks that the exact candidate passed the required gates and evaluations, then registers it as allowed. | Control | ❌ No separate step. Build nominates straight to the Executor in Execution. | 28 |
| P2 | **Control in its own account.** A dedicated control (shared-services) account. | Control | ❌ Control runs in the platform account with the Console and the shared Gateway. | 29 |
| P3 | **Agent Island VPC per workload.** The agent runtime runs in a per-workload account and VPC with no direct exits; every call goes through the Gateway. | Execution | ❌ The runtime is adopter-provisioned. Direct Bedrock calls bypass the Gateway. | 30 |
| P4 | **Registry lifecycle in Control.** Agent, tool, MCP and skill records → version → environment; publish, curate, approve, deprecate. | Control | 🟡 SDK registry adapter; Catalogue and Releases screens; no lifecycle workflow, no Agent Registry template. | 31 |
| P5 | **Model-context definitions in Control.** The catalog by ARN (models, tools, agents), memory and knowledge definitions, fallback routes. | Control | ❌ SDK only. | 32, 33 |
| P6 | **Response actions.** Roll back, disable a route, revoke, tighten, record an exception, from evidence. | Control → Execution | ❌ Dashboards only. Overrides are stored, not enforced (gap 1). | 34 |
| P7 | **Admin persona and the Admin sections.** Admin hosts the Console, connects sign-in, adds users and assigns them to personas and spokes. | Outside the planes (Console) | ❌ Users and groups are managed in Cognito with `account.py` and `shared_identity.py`, outside the Console. | 35 |
| P8 | **Persona rename.** Platform Controller (today `console-admin`), Executor (today `console-operator`), one Observer (today `console-observer` and `console-viewer`). | All | ✅ Done on main (#822, #823, #832): five groups, Control (`console-admin`), Build (`console-builder`), Execute (`console-operator`, Observer merged in), Owner (platform) (`console-identity-admin`) and Super user (`console-superuser`). | 36 |
| P9 | **AIGP assistive agents.** One Assistant per persona, plus Policy Drafting, Contradiction Check, Evidence Review, Deployment Planning and Observability Triage; each action is a proposal the persona must Apply. | All | 🟡 One Console assistant with proposals at `/v1/assistant/proposals` (`main.py:905`); no per-persona agents. | 37, 38 |
| P10 | **Execution bound by the bundle.** The deployment gate checks the plan against the signed control bundles and refuses anything added, changed or omitted. | Execution (bound by Control) | ❌ Exact-plan approval checks the change set, not a bundle; no bundle is published (gap 2). | 39 |
| P11 | **Spoke (LoB) control setup and spoke bundles.** The Platform Controller sets up each line of business as a spoke (a Cognito group with a Console-enforced scope; no AWS Organizations or SCPs) and publishes a signed spoke bundle that references the hub version. | Control | ❌ Any parent profile returns 422 (gap 13); no spoke bundle. To be built: CTL-2. | 40 |
| P12 | **Build Review agent with an AWS Security Agent hook.** Reviews uploaded code against the hub and spoke controls; AWS Security Agent does design and code security review. | Build | ❌ No Build Review agent; one Console assistant (P9). To be built: BLD-4. | 41 |
| P13 | **Observability plane.** One platform-wide Observer view (aggregated health, cost, tracing and quality across all use cases) with LoB and use-case filters, CloudWatch Omni spaces and click-through to the AWS consoles. | Observability | 🟡 Operations dashboard and Console Observability for one scope; no platform-wide view, no LoB filter, no Omni spaces. To be built: OBS-1. | 42 |

## Work packages for gaps 28–66

The WP-20 to WP-36 list that was here is superseded by the [ROADMAP.md](ROADMAP.md). Every old package maps to a new one in
[section 19 of the plan](ROADMAP.md), and every gap 1–67 to a package in
[section 20](ROADMAP.md).

## Contents

- [Implementation plan: demo first, then production](ROADMAP.md)
- [Plane-model targets P1–P13](#plane-model-targets)
- [Personas and journeys (target)](#personas-and-journeys-target)
- [AIGP at a glance](#aigp-at-a-glance)
- [AIGP platform journeys and infrastructure](#aigp-platform-journeys-and-infrastructure)
- [Build plane](#build-plane)
- [Control plane](#control-plane)
- [Execution plane](#execution-plane)
- [Use-case onboarding](#use-case-onboarding)
- [Console UI journeys](#console-ui-journeys)
- [Glossary](#glossary)
- [Appendix: evidence conventions](#appendix-evidence-conventions)

## AIGP at a glance

**In plain terms:** see the [summary under the title](#aigp-platform-planes-build-control-and-execution).

**Technically.** AIGP implements Layer 3 of a six-layer reference architecture (the primer slide numbers are unconfirmed: the slides are not in this repository). It also supplies the governed route part of Layer 4 through the shared AgentCore Gateway.

Two meanings of "plane" exist in the code. This document uses the **Console** meaning: Build, Control and Execution workspaces. The SDK also has a capability domain named `control_plane`, which holds the Gateway, Registry and Routing (`core/capabilities.py:16-20`). It is not the Console Control workspace.

- The runtime SDK (`sdk/runtime`) holds 23 of the 27 capabilities. **Shared:** contracts, config, AWS foundation, identity, observability, context and prompts. **Governance:** policies (Cedar), guardrails, HITL, evaluation, health and FinOps. **Execution:** runtime, inference, orchestration, durable (Temporal), memory, cache and RAG. **Control plane:** Gateway, Registry and Routing. It also holds the composition core, including versioned control profiles (`core/control_profiles.py`).
- The delivery SDK (`sdk/delivery`) holds deployment (including teardown), IAM, CI and CD (`cd/orchestration/coordinator.py` promotions, KMS release signing). It also holds the `development` project generator, the package CLIs and the onboarding client.
- The testing SDK (`sdk/testing`) holds certification, evidence, lifecycle, publication, replay and live probes. It has no evaluation capability; evaluation is in `sdk/runtime/.../governance/evaluation`.
- `apps/console` is the hosted Console: API, web UI, worker, shared Gateway interceptor code (`apps/console/api/.../providers/aws/shared_gateway.py`) and the CloudFormation templates in `apps/console/infra/templates`.
- `blueprints` holds per-capability docs, demos and certification manifests that fingerprint SDK source. They are not deployed compositions.

```mermaid
flowchart TD
  L1["1 · Consumption channels"]
  L2["2 · Agentic solutions and use cases"]
  subgraph PA["AIGP platform account (today: one account for all planes)"]
    ID["Control · identity and delegation: Cognito<br/>Console pool or shared AIGP pool · groups · resource servers<br/>roles admin, builder, operator, observer, viewer (+ sandbox-operator)"]
    C["Console (apps/console): UI and state shared by all three planes<br/>CloudFront + private S3 · HTTP API JWT · API Lambda · worker Lambda<br/>DynamoDB state · S3 manifests · EventBridge + SQS/DLQ<br/>routes: control, build, execute, onboarding, marketplace (Catalogue), operations, releases, assistant"]
    subgraph L3["3 · Agent platform (AIGP)"]
      K["Control plane: define, qualify, constrain, respond<br/>core/control_profiles.py · /v1/control/*<br/>versioned profiles, simulate, activate, rollback<br/>today: platform account → target: control (shared-services) account (P2)"]
      B["Build plane: use case → versioned candidate<br/>sdk/delivery ci, development · sdk/testing<br/>/v1/build/* · onboarding · candidate KMS key · candidates in S3"]
      E["Execution plane: the Executor deploys Control-approved releases<br/>sdk/runtime execution · sdk/delivery deployment, cd, iam<br/>/v1/execute/* · worker change sets · approval KMS key"]
      G["Governance (SDK)<br/>policies · guardrails · HITL · evaluation · health · FinOps"]
      CP["SDK control_plane<br/>Gateway client · Registry · Routing"]
      T["Durable workflows: Temporal<br/>optional; production template not provisioned (owner-deferred)"]
    end
    subgraph L4["4 · Governed connectivity: Execution enforcement points (shared Gateway, conditional and staged)"]
      GW["AgentCore Gateway<br/>EnableGateway default false; disabled → bootstrap → final<br/>Cognito CUSTOM_JWT"]
      PE["Policy Engine: Cedar ENFORCE<br/>engine from shared-services.yaml; policy author unconfirmed (gap 2)"]
      IC["REQUEST / RESPONSE interceptors (final stage only)<br/>+ reconciler every 5 min"]
      RT["Routing / replay table"]
    end
    UB["Per use case: application-service-binding.yaml (spans planes)<br/>machine client (Control) · source signing key (Build)<br/>budget ledger · correlation · observations (Execution)"]
    RW["Reference workload stack: SSM marker + SQS<br/>(the only hosted deploy target today)"]
  end
  subgraph AA["Adopter account (today) → per-workload account (target)"]
    RUN["Agent runtime (adopter-provisioned)<br/>target: Agent Island VPC, no direct exits (P3)"]
    TG["Gateway targets: tool, API, runtime, inference<br/>(adopter data)"]
  end
  L5["5 · AI-ready data<br/>index behind the retrieval tool (Bedrock KB template) · memory and cache are SDK-only"]
  L6["6 · Governed enterprise data foundation<br/>(outside AIGP)"]
  REL["Platform release<br/>local CI gate → signed candidate (KMS) → CodeArtifact staging → release · attestations"]
  BP["blueprints: per-capability docs, demos, certification manifests"]
  ID -- "browser sign-in (JWT)" --> C
  ID -- "machine-client tokens (CUSTOM_JWT)" --> GW
  C --> K & B & E
  L1 --> L2 --> L3
  K -- "profile binding gate (digest); eval requirements lacking (gap 5)" --> B
  B -- "today: nominate signed candidate" --> E
  B -. "target: submit for qualification (P1)" .-> K
  K -. "target: qualified release (P1)" .-> E
  K -. "policy, limits, mode (gap 2: not published)" .-> GW
  E -- "worker: CloudFormation change set" --> RW
  E -. "adopter worker adapter (not shipped)" .-> RUN
  RUN -- "agent calls" --> GW
  GW --- PE
  GW --> IC
  IC -- "replay claim" --> RT
  IC -- "reserve, settle, write observations" --> UB
  GW --> TG
  RUN -- "today: SDK providers, not via Gateway" --> L5
  TG -. "target: the retrieval tool reads its index (v25)" .-> L5
  L5 --> L6
  UB -- "observations (dashboards only)" --> C
  UB -. "target: evidence → response actions (P6)" .-> K
  REL -.-> L3
  BP -.-> L3
```

Arrows show calls, not a strict layer chain. Today the runtime reaches models, memory and retrieval directly through SDK providers. Target (v24, v25): RAG is a tool only, so retrieval is a Gateway tool like any other, and every model, tool and A2A call goes through the Gateway; there is no separate RAG or KB layer in the planes.

Solid arrows exist today; dashed arrows are targets or lacking.

**The planes and where they run.** The base is today's single AIGP platform account. The target placement is noted as "today → target".

| Plane | What it should do | Services today (SDK-only or adopter in italics) | Runs today → target |
|---|---|---|---|
| Control | Define the baseline, qualify and register releases, constrain live work, act on evidence. Owns the registry, evaluation requirements and the definition of policy, budgets and guardrails. | Cognito pools, groups, resource servers and per-use-case machine clients (identity); control profiles in `ConsoleStateTable`; Console dashboards over the observations tables (evidence); *AWS Agent Registry, Bedrock Guardrails, AgentCore Identity* | Platform account → a dedicated control (shared-services) account (P2) |
| Build | Turn a use case into a versioned candidate: patterns, tests and evaluations against Control's requirements, one immutable package, then hand it to Control. | Console worker (`ci.requested` through EventBridge and SQS); candidate KMS key; candidates and onboarding artifacts in `ConsoleManifestBucket`; per-use-case source signing key; *AgentCore Evaluations* | Platform account and the team's CI → same |
| Execution | The Executor deploys only Control-approved releases in the signed control bundle and cannot deviate. Execution runs the live data plane; the Gateway, interceptors and Cedar enforce Control's rules and return evidence. | Approval KMS key; worker CloudFormation change sets; AgentCore Gateway and its execution role; Policy Engine (Cedar evaluation); request and response interceptors; routing table; per-use-case budget ledger, correlation and observations tables; reconciler; *AgentCore Runtime and Memory, Bedrock models* | Platform account (shared Gateway) and the adopter's account (runtime) → per-workload accounts, runtime in an Agent Island VPC (P3) |

Outside the planes: the Console (API Lambda, worker, state table and manifest bucket shared by all three planes; CloudFront, private S3 and HTTP API hosting in the platform account), the shared foundation (edge, sign-in, eventing, CloudWatch logs and alarms) and the platform release (CodeArtifact, signed SDK release).

### Release path (3C)

**In plain terms.** The Builder makes it, the Platform Controller says it may run, the Executor deploys it, and Execution runs it under Control's rules without deviating.

| Step | Who (plane) | Today |
|---|---|---|
| 1 Submit the candidate | Builder (Build) | 🟡 Build nominates straight to Execution |
| 2 Qualify and register | Platform Controller (Control; today `console-admin`); no release-manager role | ❌ No separate step (P1) |
| 3 Approve deploying to an environment | Executor (Execution; today `console-operator`); must not be the preparer; the deployment gate checks the plan against the bundle (🎯 P10) | ✅ Exact-plan approval; ❌ separation of duties (gap 8) |
| 4 Run under the control bundle | Executor (Execution), enforcing at run time | ❌ No bundle reaches the runtime (gap 2) |

## Personas and journeys (target)

<a id="personas"></a>
**In plain terms.** Five kinds of people use AIGP. The Admin runs the Console and assigns people to personas and spokes. The Platform Controller decides what is allowed, first for the whole enterprise (the hub), then for each line of business (a spoke), and creates each spoke. The Builder creates the use case, brings its code and the onboarding code (the hook-up kit, IaC, bindings, tests), and proves it follows those rules; AIGP writes no use-case code. The Executor deploys and runs it, and cannot change the rules. The Observer watches health, cost, traces and quality for all use cases on the platform, can filter down to one line of business or one use case, and can raise a finding. Each persona's Console menu starts with an Assistant, a chatbot agent for that persona. Assistive agents help each of them, but people and deterministic gates decide.

**Technically.** This is the owner-approved target, v2 with the v3, v5, v7, v8, v9, v10, v12 and v13 decisions (3 November 2026) and the v14 to v16 decisions (4 November 2026): one platform-wide Observer with filters that may also raise findings; the Controller creates each spoke end to end and the Admin only assigns users; per-stage deploys (dev, test, prod as environments in one account, a hub stage list that a spoke may only add to, a human test → prod promotion); onboarding step 10 as a per-stage Step Functions flow on a hook-up kit Build signs; observation writes after the answer; spokes as Cognito groups with Console-enforced scopes (no AWS Organizations, no SCPs); user, persona and scope management in the Console UI with a Controller line per scope; one catalog tab per control with Edit, then Enforce; propagation of every change to Build and Execution; signed and immutable packages; models, tools and custom interceptors entered by ARN and validated before Enforce; custom interceptor Lambdas chained by AIGP's own request and response interceptors; memory on two levels (hub rules, use-case strategies); a KMS split (Control sets up KMS and the key policy baseline, Build creates and rotates the use-case keys, Execution enforces encryption); Cedar and Dogwood policies, shadow-tested LOG_ONLY, then ACTIVE; budgets per account, LoB and use case; Amazon Bedrock Guardrails defined at the hub (spokes only add) and enforced on every model route; AIGP writes no use-case code and creates no use cases, the Builder does both and supplies the onboarding code; evidence approval before candidate approval; an IAM analysis with IAM Access Analyzer in Build and in every Execution preflight, explained by the IAM Review agent; Console users in the existing AIGP Cognito user pool; and a left menu per persona. The rule for all controls: Control defines, Execution enforces, Build sees and inherits. Each journey below is the 🎯 target design, not today. Today's state per plane is in the plane sections; today's Console roles are in [Role and plane journey matrix](#role-and-plane-journey-matrix). The persona targets are P7–P13 in [Plane-model targets](#plane-model-targets).

| Persona | Plane | Replaces today's role |
|---|---|---|
| **Admin** | Outside the planes: runs the Console UI (users, assigning users to personas and spokes, identity providers, settings) | new (today users are managed in Cognito, outside the Console; P7) |
| **Platform Controller** | Control | `console-admin` (P8) |
| **Builder** | Build | `console-builder` |
| **Executor** | Execution | `console-operator` (P8) |
| **Observer** | Observability (health, cost, traces, quality) | none: `console-observer` and `console-viewer` are removed (#822); these reads run in Execute (`console-operator`), and Super user (`console-superuser`) reads everything |

**Hub and spokes.** The hub is the enterprise: the Platform Controller defines the universal controls and the approved catalog there. A spoke is a line of business (LoB) or department, for example Retail Banking or HR, and has many use cases. A spoke inherits the hub and may expand it, but never contradict it. A deterministic contradiction check is the gate, run together with the Contradiction Check agent, which explains a conflict. A use case belongs to one spoke and inherits hub + spoke. Both levels have a signed (KMS), versioned bundle: the **hub bundle**, and one **spoke bundle** per LoB that references the hub version it extends. Build and Execution both read and verify them: Build is gated on them, and Execution deploys and enforces them (P11).

### Binding rules

<a id="binding-rules"></a>
1. **Control defines everything that is allowed:** approved IdPs and the identity granularity required for observability; LLMs, Regions and endpoints (entered by ARN), with their cost, routing, fallback and quota policies; tools, MCP servers (shared in the hub catalog, spoke-only in a spoke catalog, v25), skills and agents (entered by ARN or endpoint), with signatures; retrieval tools with their data classification (RAG is a tool only, v25) and memory (hub rules and use-case strategies); the CI and CD baseline at the hub (v24, v26: CI's required gates, packaging and signing; CD's stages, hook-up flow steps, promotion approval, rollback and retirement rules); storage policies; KMS as an approved service, the key policy baseline and where encryption is required (Build creates, rotates and uses the use-case keys in all environments, with prod keys moving to Execution on the roadmap; Execution enforces encryption; the platform signing key stays with Control); observability systems and sinks; Cedar and Dogwood policies, Amazon Bedrock Guardrails and custom interceptors; budgets, quotas and resilience rules; evaluation requirements. These are set at the hub, then narrowed per spoke.
2. **Build cannot use anything else.** It reads hub + spoke and is gated on both. Build runs the resolved CI: the hub baseline plus the spoke's added or tightened steps (v26). The build fails if it uses anything else or misses a required binding.
3. **Execution is bound by the bundles and cannot deviate.** The deployment gate checks every plan against the hub and spoke bundles and refuses any addition, change or omission (P10). Execution runs the resolved CD: the hub's stages, flow steps, promotion, rollback and retirement rules plus the spoke's added or tightened steps (v26). The Executor never changes policies, catalogs or limits. It deploys and enforces them, and applies Control's interventions.
4. **AIGP writes no use-case code and creates no use cases.** It shares services, defines controls (Control) and enforces them (Execution). The Builder owns the build effort: creates the use case, proves compliance before onboarding, and supplies as much of the onboarding code as possible (the hook-up kit, IaC, bindings, tests).
5. **Lifecycle belongs to Execution:** deploy, promote, roll back, pause or drain, retire, tear down. Approval and evidence acceptance belong to Control. Views of health, cost and traces belong to the Observer.
6. **Shared vs dedicated.** The Executor sets up the shared platform once per hub or Region (Gateway, interceptors, Policy Engine, registry, model endpoints and routes, shared MCP servers and shared retrieval tools as Gateway targets), attaches each spoke's own MCP servers per spoke, hooks each use case up to it, and deploys the use case's dedicated services (runtime, memory, secrets, state, its isolated network). All use-case traffic, every model, tool and A2A call (v24), goes through the shared Gateway.
7. **Per-persona views.** Each persona's left menu shows only its own sections: no foreign sections, and nothing greyed out in the menu. In-screen "view only" marks stay: the Builder sees the hub and spoke rules as view only, the Executor sees the bundles as view only, and the Observer sees everything as view only, except its two actions: Human review and Raise finding.
8. **Propagation.** Enforce or approve publishes a new signed bundle version plus an event, pushed to Build and to Execution. Build: the Build Review agent re-checks open use cases, and a rejection goes back to the Builder with reasons. Execution: the deployment gate pins the new version, the Deployment Planning agent drafts update plans, and the Executor approves them (the approver is not the preparer). Urgent tightening applies at once through E3.
9. **Packages are signed and immutable.** Every package, including its hook-up kit, is signed with the Control KMS signing key and stored as immutable objects (ECR tag immutability, S3 Object Lock). The signing key stays with Control; Build calls Sign with it. The deployment gate refuses anything else.
10. **Stages.** Stages are environments in one account (`environment:<id>`): dev, test, prod. The hub sets the stage list as part of the CD baseline; a spoke may add stages or steps and tighten a hub step, but never override, weaken or remove the hub's; the deterministic contradiction check enforces this (v26). Every stage deploys the same signed kit digest. Test → prod promotion needs a human: an Executor approves, and the approver is not the preparer.

### Console menus per persona

<a id="console-menus"></a>
| Persona | Left menu |
|---|---|
| Everyone | **Assistant** (replaces Welcome): a chatbot with one agent per persona. It answers questions about each plane (config, use case, setup, dashboards), scoped to the user's persona and scopes. It reads AIGP config and data, read only: the Console state table (DynamoDB), the manifest bucket (S3), the Observations table, the signed hub and spoke bundles (AWS AppConfig) and the AWS Agent Registry. It proposes changes and the persona applies them; it never acts. |
| Admin | Users · Personas and spokes (assign users to personas and to the spokes the Controller created) · Identity providers (Cognito; others "AIGP: ToBeImplemented") · Settings |
| Platform Controller | Overview · Universal controls · Spoke controls · Registry (hub and spoke) · Candidate reviews (with evidence approval) |
| Builder | My use cases · Onboard a build · Releases |
| Executor | Overview · Execute universal · Execute spoke · Deploy lifecycle · Durable workflows |
| Observer | Platform view · Logs and traces · Cost · Quality · Human review · Findings (Raise finding) |

There is no "Application onboarding" section. Its compose and validate steps are in Builder › Onboard a build; its apply and bind steps are in Executor › Deploy lifecycle.

### Hand-off loop

<a id="hand-off-loop"></a>
```mermaid
flowchart LR
  A["Admin<br/>sets up the Console, assigns users to personas and spokes"] --> PC1["Platform Controller<br/>creates the spokes, publishes the hub bundle, then the spoke bundles"]
  PC1 --> EX1["Executor<br/>sets up the shared platform"]
  EX1 --> B["Builder<br/>creates a use case, uploads the code, proves compliance"]
  B --> PC2["Platform Controller<br/>approves"]
  PC2 --> EX2["Executor<br/>hooks it up per stage (dev, test, prod), promotes, enforces, populates observability"]
  EX2 --> O["Observer<br/>watches the platform-wide view, filters by LoB or use case, raises findings"]
  O --> PC3["Platform Controller<br/>accepts the evidence or tightens the bundles"]
  PC3 -. "tighten and publish again" .-> PC1
```

### Admin journey

| Step | What they do | Sets up / produces | AWS services |
|---|---|---|---|
| 1 Host the Console | Deploy the Console web app and API | Console endpoint | CloudFront, S3, API Gateway, Lambda, AWS WAF, CloudFormation |
| 2 Connect sign-in | On the Identity providers screen, connect Cognito. Cognito is the only IdP; every other IdP shows as "AIGP: ToBeImplemented" | Sign-in | Amazon Cognito |
| 3 Manage users | Add, change and remove users on the Users screen in the Console UI, not from a terminal. Users live in the AIGP Cognito user pool (existing); there is no new pool | Users | Amazon Cognito: AIGP Cognito user pool (existing), through the Console API |
| 4 Assign personas | Put each user in a persona group on the Personas and spokes screen | Persona membership | Cognito groups |
| 5 Assign spokes | Assign each user to the spokes the Platform Controller created. The Admin does not create spokes or set their controls. The Console enforces them (role → actions, group → scopes) | Spoke membership | Cognito groups and the Console's group-scope grants; Amazon Verified Permissions optional |
| 6 Console settings | Set the profile, retention defaults and branding | Console configuration | AppConfig, Systems Manager Parameter Store |

### Platform Controller journey

Three journeys: C1 sets up the hub, C2 sets up each spoke, C3 approves use cases and keeps accepting their evidence. The Console sections are:

- **Overview:** the current setup: every current control (hub and spokes), history and waiting approvals.
- **Universal controls:** the control catalog, one tab per control, each with **Edit**, then **Enforce**. Edit changes the underlying control.
- **Spoke controls:** create a spoke, then the same, per spoke. Each control shows what is already there (inherited hub items, locked) with an **Add** button. A spoke Controller inherits the hub and may expand it, but never contradict it. Confirm unlocks when the deterministic check passes; the **Contradiction Check agent** is advisory and explains any conflict, but never gates Confirm.
- **Registry:** at hub and at spoke level. Each entry shows its lifecycle stage (draft, candidate, approved, deployed, deprecated, retired), with View, Sort and Filter.
- **Candidate reviews:** evidence approval always comes first; candidate approval appears only after the evidence is approved.

Approvals, updates and rejections are pushed to Build and to Execution (binding rule 8, Propagation).

**AIGP best practices are a control area.** Contracts, config and other AIGP practices are controls. The Platform Controller sets which practices are enforced hub-wide and which per spoke, and the Build Review agent checks the code against them.

#### C1. Set up the hub (universal controls)

| Step | What they define | AWS services |
|---|---|---|
| 1 Identity | Approved IdPs, workload identity, on-behalf-of rules, observability granularity | IAM Identity Center, Cognito, AgentCore Identity, IAM |
| 2 Models | Enter each model by ARN (Bedrock foundation-model or inference-profile ARN, with Region). The catalog checks the format, the allowed Region and that the resource exists before Enforce. Then set cost, routing, fallback and quota policies | Bedrock model access, inference profiles, IAM policies and Gateway route policies, Gateway inference targets |
| 3 Tools and agents | Enter each entry by ARN or endpoint (Gateway target, Lambda, MCP server or Agent Registry record); the catalog validates it before Enforce. Each entry has a signature. Shared (hub) MCP servers go here, with per-tool Cedar or Dogwood policies, the Registry lifecycle and which spokes or use cases may use them (v25). The retrieval tool is one more tool entry, approved with its data classification (RAG is a tool only, v25) | AWS Agent Registry, Gateway target definitions, KMS |
| 4 Memory | Memory has two levels (retrieval is a tool in row 3, not a knowledge layer, v25). Hub: multi-tenancy (a namespace pattern per tenant and actor, for example `/tenant/{tenantId}/actor/{actorId}/`), access controls (IAM conditions on namespace and actor), retention (event expiry, by default 30 days, within 7 to 365 days) and the use-case memory key (Build-created, Control baseline). Use case: the Controller sets the short-term memory (session events) and the long-term strategies (SEMANTIC, USER_PREFERENCE, SUMMARIZATION, EPISODIC, custom overrides or self-managed), each with its record expiry (`recordExpiryDurationDays`). The Builder may add strategies, never remove or weaken them | Bedrock Knowledge Bases, AgentCore Memory, Lake Formation, IAM, KMS |
| 5 Storage and keys | Encryption, retention, residency and deletion. Control defines KMS as an approved service, the key policy baseline (only approved roles) and where encryption is required (which resources need a customer-managed key); the platform signing key `alias/control-signing` stays with Control. Build creates, rotates and uses the use-case keys in all environments (roadmap: prod keys move to Execution); Execution enforces encryption at the deployment gate and at runtime | KMS, S3 (Object Lock, lifecycle), DynamoDB PITR, AWS Backup |
| 6 Observability | Systems and sinks | CloudWatch (and CloudWatch Omni), AgentCore Observability, X-Ray, CloudTrail, S3 audit archive |
| 7 Policies and safety | The enforcement types: Cedar policies; Dogwood policies (AgentCore Policy's open-source language that extends Cedar with session-aware temporal conditions: `formerly within`, `since within`, `count`, `sum`, and information providers such as Guardrails scores); Bedrock Guardrails; and custom interceptors, registered by Lambda ARN with a REQUEST and/or RESPONSE point and an order (no coding). A Gateway takes at most one REQUEST and one RESPONSE interceptor, and AIGP uses both (`shared-services.yaml:172-177`), so AIGP's request and response interceptors chain the registered Lambdas (hub, then spoke, in list order). AIGP enforces order and fail-closed: a Lambda error, timeout or invalid output denies the call. The Lambdas must be idempotent and stay under Lambda's 6 MB payload limit. Each policy is shadow-tested LOG_ONLY, then set ACTIVE (Enforce); forbid wins. The Policy Drafting agent drafts policies with AgentCore natural-language policy generation | AgentCore Policy (Cedar, Dogwood), Bedrock Guardrails, Lambda, AgentCore Gateway |
| 8 Guardrails | Amazon Bedrock Guardrails at the hub: content filters, denied topics, sensitive information (PII), prompt attack and contextual grounding. Each Enforce publishes a new guardrail version. Spokes only add to them. Execution enforces the pinned version on every model route, and Dogwood policies can read the Guardrails score (an information provider). Build inherits them, view only | Amazon Bedrock Guardrails, AgentCore Policy (Dogwood) |
| 9 Cost, resilience and stages | Budgets and quotas per account, per LoB (spoke) and per use case, with the action on breach (warn, throttle, refuse); resilience rules; the stage list (dev, test, prod), which a spoke may only add to (binding rule 10). Execution enforces them; Build sees and inherits them | AWS Budgets, Service Quotas, AppConfig |
| 10 Quality bars | Evaluation requirements and the CI and CD baseline (v24, v26). CI: the required gates (tests, contract and config checks, security, IAM analysis, evals in prod), packaging and signing. CD: the stages, the per-stage hook-up flow steps, promotion approval, rollback and retirement rules. Spokes may add or tighten steps, never remove or weaken one. Build runs the resulting CI, Execution the resulting CD. Evaluations are off by default in the demo and on by default in prod (v24); Control can turn them on per hub or spoke | AgentCore Evaluations |
| 11 Security standards | Security requirements, for example: no secrets in code; every call authenticated; least privilege (no IAM `*`); encryption at rest and in transit; no PII in logs or prompts; prompt-injection defenses, and tools only through the Gateway; no public endpoints or unapproved egress; no critical or high CVEs, and approved package sources only; OWASP Top 10 and OWASP Top 10 for LLM applications. AWS Security Agent checks code against them (Build); the Evidence Review agent judges them (C3). | AWS Security Agent (requirements) |
| 12 Publish the signed hub bundle | Sign and version everything above, including the AIGP best practices. Each Enforce publishes a new version plus an event to Build and Execution | KMS, S3 (versioned), AppConfig, EventBridge |

#### C2. Set up a spoke (LoB or department)

| Step | What they do | AWS services |
|---|---|---|
| 1 Create the spoke | Create the spoke end to end: its Cognito group, its Console scope, its owner and its controls. The Admin then only assigns users to it. No AWS Organizations or SCPs (P11, CTL-2) | Cognito groups, AppConfig |
| 2 Pick from the hub catalog | Choose what this LoB may use; add the spoke's own MCP servers to the spoke catalog (additions only, never contradicting the hub, v25) | AWS Agent Registry, AppConfig |
| 3 Add spoke-only rules | Each control shows the inherited hub items (locked) with an Add button. Rules, interceptors and budgets that expand the hub without contradicting it: more interceptors after the hub ones (never removed or reordered), stricter budgets. Confirm unlocks when the deterministic check passes; the Contradiction Check agent is advisory and explains any conflict | AgentCore Policy, Lambda |
| 4 Spoke budgets, quotas, stages and CI and CD steps | Set the LoB's limits; add stages to the hub's stage list if needed (never remove or override the hub's); add CI and CD steps or tighten a hub step (for example raise a threshold or add a check), never remove or weaken one; the deterministic contradiction check refuses a removed or weakened hub step (v26) | AWS Budgets, AppConfig |
| 5 Spoke guardrails | Add guardrail filters or denied topics on top of the hub's (for example a denied topic: investment advice); never remove or weaken a hub filter | Amazon Bedrock Guardrails |
| 6 Publish the signed spoke bundle | It references the hub version. Model access per spoke is limited through IAM policies and Gateway route policies | KMS, S3, AppConfig |

#### C3. Approve new use cases (and their evidence)

| Step | What they do | AWS services |
|---|---|---|
| 1 Receive the candidate | Immutable, signed artifacts plus a conformance report from Build | CodePipeline, S3 |
| 2 Evidence review | Evidence approval comes first. The Evidence Review agent drafts, per hub and spoke rule: met / how / missing; the Platform Controller approves each evidence item. The evidence includes the IAM analysis results from Build and from every Execution preflight | AgentCore Evaluations results, AWS Security Agent findings, IAM Access Analyzer results |
| 3 Approve or reject | Candidate approval appears only after the evidence is approved, and covers the hook-up kit digest once for every stage. The decision is the Platform Controller's; it is pushed to Build and Execution | CodePipeline approval, EventBridge |
| 4 Register the release | Record the approved release; the Registry shows its lifecycle stage | AWS Agent Registry |
| 5 Keep accepting evidence | Policy decisions, eval scores, audit; or record findings and tighten the bundles | CloudTrail, Policy decision logs |

### Builder journey

Create, prove, hand over. AIGP writes no use-case code and creates no use cases: the Builder creates the use case, brings the code and supplies as much of the onboarding code as possible (the hook-up kit, IaC, bindings, tests). The journey is **Onboard a build**: create the use case, point at the repository, show the hub and spoke rules, agent review, ask for specific proofs, package, submit. The Platform Controller does not see Onboard a build.

| Step | What they do | Sets up / produces | AWS services |
|---|---|---|---|
| 1 Create a use case | Create it in a spoke. A spoke's Builders may also build the spoke's own MCP servers, and a platform or shared-services team builds the shared ones, through the same steps (v25) | Use-case record | AWS Agent Registry |
| 2 Read the controls | Read the hub and the spoke bundle (catalog, policies, guardrails, interceptors, budgets, bindings), view only; Build inherits them. The Builder may add memory strategies within the hub rules, never remove or weaken the Controller's | Allowed choices | AppConfig, AWS Agent Registry |
| 3 Bring the code | Link the repository | Connected source | AWS CodeConnections |
| 4 Agent review | The Build Review agent reads the code against the hub and spoke controls, suggests fixes and lists the required bindings (logging, tracing, evals, budget), which the Builder supplies. It also checks the contracts, config and other AIGP best practices that Control enforces. The Builder applies the fixes in the repo. AWS Security Agent reviews design and code security. | Reviewed code | Build Review agent, AWS Security Agent (preview, us-east-1) |
| 5 Prove compliance | CI is in Build (v24): the specific proofs the controls ask for (the resolved CI baseline: the hub's required gates plus the spoke's added or tightened steps, v26, contract tests, evals when on, and security checks) pass, or the build fails. Before submit, the IAM analysis with IAM Access Analyzer (policy validation with `ValidatePolicy`; custom policy checks `CheckNoNewAccess` and `CheckAccessNotGranted` against the hub's denied actions; external and unused access findings) runs on the candidate's policies; the results go into the conformance evidence. The IAM Review agent explains the findings and drafts least-privilege fixes | Proven build | CodeBuild, CodePipeline, AgentCore Evaluations, AWS Security Agent, IAM Access Analyzer |
| 6 Package and keys | Containers and infrastructure as immutable versions signed with the Control KMS signing key (`alias/control-signing`), plus SBOM and provenance in prod (the demo KMS-signs the kit and bundles only, v24). Create, rotate and use the use-case keys (one customer-managed key per use case in both; rotation on in prod, off in demo, v24, v32) in all environments, within the Control key policy baseline, wherever Control requires encryption (roadmap: prod keys move to Execution); the platform signing key stays with Control. Generate and sign the **hook-up kit**: the change-set template, a resolved parameter file per stage, the IAM and KMS policies, the cfn-lint, cfn-guard, IAM Access Analyzer and KMS condition results, and the kit digest. The gate enforces all of it | Signed, immutable artifacts, the hook-up kit and the use-case keys | Amazon ECR (tag immutability), CodeArtifact, S3 (Object Lock), AWS KMS, CloudFormation Guard, IAM Access Analyzer |
| 7 Submit to Control | Send the candidate and the kit digest with the conformance report; Build hands over from here | Candidate for review | CodePipeline |

### Executor journey (bound by the control bundle; cannot deviate)

Four journeys, all bound by the hub and spoke bundles. The Executor sees the bundles as view only. The Console sections are:

- **Overview:** what is enforced now: the hub and spoke shared services and controls (per spoke), the bundle versions pinned, and the plans waiting. E4 observability wiring shows here and in Deploy lifecycle.
- **Execute universal (E1 hub):** deploy and run the shared platform, the shared MCP servers (once per hub, v25) and the hub policies, with the E3 enforcement and interventions for the hub.
- **Execute spoke:** load and enforce each spoke's policies and shared services, and attach the spoke's own MCP servers as Gateway targets (v25), with the E3 enforcement and interventions for the spoke.
- **Deploy lifecycle (E2):** exact plan, hook-up per stage, dedicated services, test → prod promotion, roll back, pause or drain, retire.
- **Durable workflows:** long-running use-case runs on the durable workflow engine (see below).

#### E1. Set up the shared platform (once per hub or Region)

| What they do | AWS services |
|---|---|
| Deploy the shared Gateway and interceptors, Policy Engine, registry, model endpoints and routes; attach the shared MCP servers and shared tools (the retrieval tool included) once per hub as Gateway targets, with inbound auth, outbound credentials and policy-filtered tool lists (v25); load the hub policies and each spoke's policies | AgentCore Gateway, Lambda, AgentCore Runtime (hosted MCP servers), AgentCore Policy, AWS Agent Registry, Bedrock inference profiles, CloudFormation |

#### E2. Use-case lifecycle

| Step | What they do | AWS services |
|---|---|---|
| 1 Prepare and approve the plan | The plan is the approved release plus Build's signed hook-up kit. The deployment gate pins the bundle version, checks the plan against it and refuses any unencrypted or wrongly keyed resource. A new bundle version brings update plans from the Deployment Planning agent; the approver is not the preparer. One onboarding window per stage, set in one place: default 4 hours, configurable 1 to 8 hours per hub, and a spoke may only shorten it. It covers approval → apply → read back; retries and fixes reuse the same signed approval and digest, a failed step does not consume the window, and on expiry one click re-requests approval bound to the same digest. The flow runs on its own machine credentials, so the human token life stays short and is not tied to the window | CloudFormation change sets, IAM Access Analyzer, CodePipeline |
| 2 Hook up per stage | CD is in Execution (v24); it runs the resolved CD baseline: the hub's flow steps plus the spoke's added or tightened ones (v26). One Step Functions flow per stage, in the stage list's order (binding rule 10): a read-only preflight on live facts (account and Region, real ARNs, the key policy grants, the IAM analysis with IAM Access Analyzer (policy validation with `ValidatePolicy`; custom policy checks `CheckNoNewAccess` and `CheckAccessNotGranted` against the hub's denied actions; external and unused access findings), a change set whose resources equal the kit's; the shared platform plan gets the same IAM analysis), then apply with one execution grant, then read back, then a test call. The same signed kit digest at every stage. It connects the use case to the shared services: Gateway targets, model routes, KB access. The IAM analysis results go into the conformance evidence; the IAM Review agent explains its findings and drafts least-privilege fixes. The Deployment Planning agent explains a failed preflight or read-back and drafts the fix; neither agent is the gate | Step Functions, CloudFormation change sets, IAM Access Analyzer, AgentCore Gateway, AgentCore Identity |
| 3 Deploy dedicated services | Inside each stage's apply state, before the Gateway targets point at them: runtime, memory, secrets, state, isolated network, encrypted with the use-case keys Build created. The read back covers them | AgentCore Runtime and Memory, Secrets Manager, DynamoDB, KMS, VPC, PrivateLink, Network Firewall |
| 4 Promote test → prod | Dev and test run automatically after Control approves. Prod needs a human: an Executor approves the promotion with the earlier stages' evidence, and the approver is not the preparer | Step Functions, Console API (approval key) |
| 5 Run the lifecycle | Deploy, roll back, pause or drain, retire, tear down | CloudFormation, CodePipeline, Step Functions |

#### E3. Enforce controls

| What they do | AWS services |
|---|---|
| Every call goes through the shared Gateway: identity, tool signature, policy, model route, budget, guardrails ([Request flow](#execution-plane)). Bedrock Guardrails (the hub guardrail plus the spoke additions, at the pinned version) run on every model route, in and out, and Dogwood policies can read their scores. AIGP's request and response interceptors chain the registered custom Lambdas (hub, then spoke, in order), enforcing order and fail-closed; the Lambdas must be idempotent and stay under 6 MB. Settlement of budget holds stays before the answer (fail closed); the cost, metric and trace writes happen after it, through DynamoDB Streams on the usage outbox with retries and a dead-letter alarm to the Observer, and a projection conflict raises an alarm instead of withholding the answer. Grant AIGP's interceptor role `lambda:InvokeFunction` on each registered ARN. Enforce encryption at runtime: use only approved keys. Enforce the budgets per account, LoB and use case with their breach action (Gateway admission, AWS Budgets actions). Apply Control's interventions: disable a route, revoke a credential, tighten a limit. | AgentCore Gateway, AgentCore Policy, Bedrock Guardrails, Lambda, AWS Budgets actions, AgentCore Identity |

#### E4. Populate the observability plane

| What they do | AWS services |
|---|---|
| Wire each use case's telemetry into the approved sinks, and create the platform-wide view with LoB and use-case filters (P13) | CloudWatch (centralization rules, cross-account observability), CloudWatch Omni spaces, AgentCore Observability, X-Ray, cost allocation tags, CUR 2.0 |

#### Durable workflows

| What they do | AWS services |
|---|---|
| Long-running use-case runs execute on the durable workflow engine: Temporal in AIGP code, an ECS service with Multi-AZ RDS in production. The section shows running, waiting-for-a-human, failed and retried runs. The Executor can retry, cancel or drain them. Runs waiting for a human feed the Observer's Human review. | Amazon ECS, Amazon RDS (Multi-AZ), Elastic Load Balancing, VPC |

### Observer journey (through the sinks Control approved)

High-level views that click through to the AWS service. **One Observer for the whole platform:** the default view is platform-wide (aggregated across all use cases), and filters narrow it to **a line of business** or **one use case**. There is no separate scope switch. One observability section: Platform view plus Logs and traces (the old Dashboards and Observability views merge into them). The Observer has two actions, **Human review** and **Raise finding**; everything else is view only. Rule: no full detail in AIGP; show the summary, then let the user click through to the AWS console (P13).

| Step | What they see | AWS services (click-through) |
|---|---|---|
| 1 Platform view | The top-line summary: health, cost, quality and alarms, with LoB and use-case filters | CloudWatch alarms and dashboards, CloudWatch Omni, AWS Health |
| 2 Cost | Spend for the platform, per LoB, use case, agent and principal | Cost Explorer, CUR 2.0, AWS Budgets |
| 3 Logs and traces | The latest few log lines and a few trace rows (span tree summary) inline, then "Open in CloudWatch Logs Insights / X-Ray / CloudWatch Omni" for more | CloudWatch Omni, X-Ray / Transaction Search, CloudWatch Logs Insights |
| 4 Quality in production | Online eval scores and drift | AgentCore Evaluations (online) |
| 5 Human review | Approve, reject or escalate a run that is waiting for a human (from Durable workflows). One of the Observer's two actions | Console, durable workflow engine |
| 6 Investigate and raise a finding | The Observability Triage agent drafts a root-cause summary and a finding; the Observer raises it to the Platform Controller or the Executor. Its second action. A dead-letter alarm on the observation writes also lands here | AWS DevOps Agent, EventBridge, SNS |

### AIGP agents

<a id="aigp-agents"></a>
**Rule.** Agents propose and explain. Deterministic gates and people decide. Every agent action is a reviewable **proposal** the persona must Apply, and the agent runs under the same bundles. The agents are target P9; the Build Review agent with its AWS Security Agent hook is P12. Status is in Gaps › Today vs target.

**Assistant agents.** Every persona's menu starts with an Assistant: the Admin, Controller, Builder, Executor and Observer assistants. Each answers questions about the planes (config, use case, setup, dashboards), scoped to the user's persona and scopes. It reads AIGP config and data, read only: the Console state table (DynamoDB), the manifest bucket (S3), the Observations table, the signed hub and spoke bundles (AWS AppConfig) and the AWS Agent Registry. It proposes changes and the persona applies them; it never acts. Roadmap: Assistant may apply changes with persona approval (CON-2 and BLD-4).

| Agent | Helps | What it does | Connects to | Never |
|---|---|---|---|---|
| **Assistant** (one per persona) | Every persona | Answers questions about the planes (config, use case, setup, dashboards), scoped to the user's persona and scopes | AIGP config and data, read only: the Console state table (DynamoDB), the manifest bucket (S3), the Observations table, the signed hub and spoke bundles (AWS AppConfig) and the AWS Agent Registry | act |
| **Policy Drafting agent** | Platform Controller (hub and spoke) | Drafts Cedar and Dogwood policies from intent with AgentCore natural-language policy generation, for LOG_ONLY testing first | AgentCore Policy (policy generation) | publish |
| **Contradiction Check agent** | Platform Controller (C2) | Advisory only: runs next to the deterministic check (which alone unlocks Confirm), can use the AgentCore Policy automated-reasoning findings, and explains any conflict with the hub | AgentCore Policy, the hub and spoke bundles | pass a spoke the deterministic check refuses, or confirm |
| **Evidence Review agent** | Platform Controller (C3) | Drafts the conformance review, per rule: met / how / missing | AgentCore Evaluations, AWS Security Agent findings | approve or reject |
| **Build Review agent** | Builder | Reviews uploaded code against hub and spoke controls and the AIGP best practices, re-checks open use cases when a bundle changes, suggests fixes, wires bindings, explains gate failures | AWS Security Agent (design and code review) | write code into the repo, or use anything outside the catalog |
| **Deployment Planning agent** | Executor | Drafts update plans when a bundle version changes, explains a failed preflight or read-back in the per-stage hook-up flow and drafts the fix for the Builder or the Controller, and checks plans against the bundles | CloudFormation change sets; AWS Step Functions | be the gate, change the kit, approve or retry |
| **IAM Review agent** | Builder (Build) and Executor (Execution plans) | Explains the IAM Access Analyzer findings (policy validation, custom policy checks, external and unused access) in Build before submit and in every preflight, shared and per stage, and drafts least-privilege fixes. The deterministic checks are the gate | IAM Access Analyzer | approve |
| **Observability Triage agent** | Observer | Correlates health, cost and trace anomalies and drafts a root cause and a finding | AWS DevOps Agent / CloudWatch Omni investigations | change anything |

**AWS agents and services AIGP uses (not AIGP agents):** **AWS DevOps Agent** (investigation; the engine behind CloudWatch Omni investigations), **AWS Security Agent** (security review and pen testing; preview, us-east-1) and **CloudWatch Omni** (unified observability with a platform-wide space with LoB and use-case filters; AI investigation powered by DevOps Agent).

## AIGP platform journeys and infrastructure

### Demo vs production at a glance

**In plain terms.** The demo profile keeps every plane feature. It only lowers hardened-production work: archived data, signed records and release ceremony.

**Technically.** All differences live as data in `production/hardening.toml`. Code reads the values, not the mode name ([How invasive is the switch?](production-hardening.md#how-invasive-is-the-switch)). The item IDs below match [production-hardening.md](production-hardening.md#what-demo-mode-lowers); other sections refer to them as "item 4" or "item D".

| ID | Item | Demo profile | Production profile | Plane affected | Evidence |
|---|---|---|---|---|---|
| 1 | Production-only tests | 13 test paths skipped | None skipped | Build (delivery) | `hardening.toml:27-41`, root `conftest.py` |
| 2 | Heavy gate steps | `release-receipts`, `sdk-build`, `detached-signature-verifier`, `browser-desktop-and-narrow` skipped | All run | Build (delivery) | `hardening.toml:42`, `tools/local_ci.py` |
| 3 | Contributor ceremony | Short PR text, tests for the changed area | Full evidence rules | Build (process) | `CONTRIBUTING.md#demo-mode` |
| 4 | Onboarding source provenance | HMAC-SHA256 demo key verifier (opt-in plug-in). The key exists only in the gitignored `production/generated/console.env`, for local use. 🎯 Hosted demos take it from Secrets Manager. | KMS/DSSE/SLSA trust chain (hook empty) | Build → Control | `hardening.toml:13,45`, `onboarding/demo.py:84-91`, `production/switch.sh` |
| A | Data retention | `DataDeletionPolicy=Delete` | `Retain` | Execution (infra) | `hardening.toml:19,49`; resources below |
| B | PITR and versioning | `PointInTimeRecovery=false`, `BucketVersioning=Suspended`, `TableDeletionProtection=false` | `true`, `Enabled`, `true`. 🎯 Could also set DynamoDB PITR `RecoveryPeriodInDays` (unverified). | Execution (infra) | `hardening.toml:20-23,50-53` |
| C | Log retention | `LogRetentionDays=7` | `30` | Execution (infra) | `hardening.toml:22,52` |
| D | Deployment approvals | Unsigned digest proof (`issuer:aigp-demo-unsigned`); the approve step is still required | KMS-signed approval proof (`KmsApprovalIssuer`) | Execution | `hardening.toml:14,46`, `demo_mode.py:33-42`, `reference.py:188-189` |
| E | Historical signed-plan bytes | Rule waived | Preserved | Control / Execution | [production-hardening.md](production-hardening.md#what-demo-mode-lowers) item E |

Where each parameter lands:

| Parameter | Resources it changes | Evidence |
|---|---|---|
| `DataDeletionPolicy` | `console.yaml`: `ConsoleStateTable`, `ConsoleManifestBucket`, `ConsoleWebBucket`, `ConsoleApiLogGroup`, `ConsoleAccessLogGroup`, `ConsoleWorkerLogGroup`, `ConsoleClaimsLogGroup`. `application-service-binding.yaml`: `BudgetLedger`, `GatewayCorrelation`, `ObservationProjection`. `coordination-read-verifier.yaml`: `VerifierLog`. | `console.yaml:343-346,373-376,399-402,478-481,670-673,1014-1017,1259-1262`; `coordination-read-verifier.yaml:77` |
| `PointInTimeRecovery` | `ConsoleStateTable`, the three binding tables, the shared `RequestRouting` table | `application-service-binding.yaml:147,176,200`; `shared-services.yaml:123` |
| `BucketVersioning` | `ConsoleWebBucket` only. `ConsoleManifestBucket` versioning is always `Enabled`, because `host.py` pins every deploy artifact by S3 VersionId. | `console.yaml:411-414`; `host.py:653-707` |
| `LogRetentionDays` | Console API, access, worker and claims log groups; `VerifierLog`; the interceptor `RequestLog`, `ResponseLog` and `ReconcileLog`; the Temporal production logs | `console.yaml:1020`; `shared-interceptors.yaml:45-77` |
| `TableDeletionProtection` | The three binding tables. It must be `false` with `Delete`, or stack deletion stops. | `application-service-binding.yaml:40-44,148,177,201` |
| `HardeningMode` | The `aigp:hardening-mode` tag and `AIGP_HARDENING_MODE`. The two demo plug-ins refuse to load in production. | `console.yaml:370,757,1276` |

**Always on in both profiles:** secret scan (Gitleaks), lint and lock checks, credential-free gate, authorization/Cedar/policy checks, account/Region and teardown guards, the `oidc` pin for the hosted Console, FinOps budget reservation, and Gateway interceptors ([production-hardening.md](production-hardening.md#always-on-in-both-modes)). The `oidc` pin has a CloudFormation Guard rule file, but no gate step runs Guard files today (gap 20). Separation of duties (approver ≠ preparer) should also hold in both profiles; today it holds in neither (gap 8).

**Stay `Retain` in both profiles:** KMS keys (`ConsoleKey`, `ConsoleCandidateKey`, `ConsoleApprovalKey`, `SourceSigningKey`), the Console Cognito user pool, the Gateway resource server and per-use-case machine clients (the Console browser client and resource server, and everything in `shared-identity.yaml`, have no `DeletionPolicy` and go with their stack), Secrets Manager secrets, `AWS::Lambda::Version` resources, the interceptor log groups, and every shared-services resource (`GatewayResourceServer`, `RequestRouting`, `GatewayPolicyEngine`, `Gateway`).

**Demo profile caveats.**
- Retained KMS keys, the Cognito pool and secrets keep costing after a demo stack is deleted (about $1 per month per KMS key).
- Empty the demo buckets before deleting a stack; CloudFormation cannot delete a non-empty bucket. `ConsoleManifestBucket` is always versioned, so delete every object version too.

```
+------------------------------ How to switch ------------------------------+
| 1. production/switch.sh production          (or: demo)                    |
|    -> sets `mode` in production/hardening.toml                            |
|    -> writes production/generated/console.env           (local Console)   |
|    -> writes production/generated/parameters/<template>.txt               |
| 2. Commit production/hardening.toml                                       |
| 3. Re-run: uv run --no-sync pytest -q ; python3 tools/local_ci.py ...     |
| 4. Console stack (host.py passes the profile values):                     |
|    uv run python apps/console/infra/tools/host.py plan   --account ID     |
|    uv run python apps/console/infra/tools/host.py deploy --account ID     |
|    host.py refuses to lower Retain, PITR or deletion protection on an     |
|    existing stack: deploy the demo profile to a new stack                 |
| 5. Other templates: deploy with                                           |
|    --parameter-overrides $(cat production/generated/parameters/<t>.txt)  |
| 6. Restart any local Console with the generated env                       |
+---------------------------------------------------------------------------+
```

Limits of `host.py`, stated once:
- It applies profile values only to `console.yaml` (`host.py:912,972`). The shared-services, interceptor, read-verifier and service-binding templates take production defaults unless deployed with `--parameter-overrides $(cat production/generated/parameters/<template>.txt)`.
- Its downgrade guard (`refuse_protection_downgrade`, `host.py:127-139,973`) covers only the Console stack. A hand deploy with the override file has no such guard.
- It maps only `AIGP_CONSOLE_APPROVAL_ISSUER` to a stack parameter (`host.py:54`). The demo onboarding factory reaches a local Console through `console.env`; a hosted stack needs its `OnboardingFactory` parameter set (`console.yaml:180`).

### Platform setup journey (today)

<a id="platform-operator-journey"></a>

**In plain terms.** Today one platform team runs AIGP itself (in the target, the Admin and the Executor). This is a different team from a use-case team. The journey sets up shared services once, then hosts the Console, then gives people roles.

```mermaid
flowchart LR
  P["1 · Set profile<br/>switch.sh"] --> S["2 · Bootstrap shared services<br/>execution role · Gateway + resource server · policy engine · interceptors"]
  S --> I["2b · Identity<br/>Console pool or shared pool"]
  I --> D["3 · Deploy Console<br/>host.py bootstrap/plan/deploy/configure"]
  D --> R["4 · Create roles<br/>shared_identity.py · account.py"]
  R --> U["5 · First use case<br/>onboarding agent (demo) or onboarding API"]
  U --> T["6 · Teardown<br/>owned, tag-checked deletes"]
```

| Step | Demo profile | Production profile | Evidence |
|---|---|---|---|
| 1 Set profile | ✅ `switch.sh demo`; HMAC key generated into `console.env` | ✅ `switch.sh production`; the hook points to the KMS approval issuer | `production/switch.sh`, `hardening.toml:4` |
| 2 Bootstrap shared services | ✅ Reviewed sequence: execution role (bootstrap → pinned → final), `shared-services.yaml` Gateway with the policy engine in `ENFORCE`, `shared-interceptors.yaml`, each with the generated override file. `shared_gateway_bootstrap.py` validates the receipt offline and makes no AWS calls. | ✅ Same; a fresh closed receipt for each transition; retained resources need an owned teardown plan | `shared-gateway-bootstrap.md`, `shared_gateway_bootstrap.py:1-5,128` |
| 2b Identity | ✅ Built-in Console Cognito pool (`CreateCognito=true`) or the shared pool | ✅ Shared AIGP pool through `shared_identity.py plan/deploy`; the pool itself is never edited | `shared_identity.py:1-4,118`, `console.yaml:98` |
| 3 Deploy Console | ✅ `host.py bootstrap` (artifact bucket, always Retain), `plan`, `deploy`, `configure`; host.py passes the demo values. `configure` installs only a signed, published SDK release (`verified_release` and `codeartifact-outputs.json`) in both profiles. A local run does not need it. | ✅ Same | `host.py:465-490,888-903,1070-1074`, `build_bundle.py:45` |
| 4 Create roles | ✅ `account.py --group admin\|builder\|operator\|observer\|viewer\|sandbox-operator` with explicit scopes | ✅ Same; groups mapped to server-owned action and scope pairs | `account.py:65`, `shared-identity.yaml:41-58` |
| 5 First use case | 🟡 Reference worker (SSM marker and encrypted SQS path), or demo onboarding, which stops at compile ([onboarding](#use-case-onboarding)) | ✅ Approved native adapters through `platform_onboarding:configure` | `apps/console/README.md` Boundaries, `platform-registration.md:144` |
| 6 Teardown | 🟡 SDK guarded teardown exists (`sdk/delivery/.../deployment/teardown.py`); no single platform-teardown command; `DataDeletionPolicy=Delete` lets stack deletion remove data. The SDK checks lowercase `project`/`workload`/`application` tags, while templates use `aigp:*` keys. | 🟡 Retained data stays; `delete-stack` needs the exact account, ARN, name and ownership tags | `teardown.py:279-290`, `native-acceptance.md:43-47` |

In the target persona model, steps 2b–4 belong to the **Admin** (Console, sign-in, users, personas) and step 2 to the **Executor** (deploy the shared version); see [Personas and journeys](#personas-and-journeys-target). Today's role groups, with the target persona: `aigp-console-admin` (Platform Controller), `aigp-console-builder` (Builder), `aigp-console-operator` (Executor), `aigp-console-observer` and `aigp-console-viewer` (both Observer), and `aigp-console-sandbox-operator` (`shared-identity.yaml:41-58`). The owner's term "Monitor" maps to Observer. The built-in pool uses `console-*` names without `sandbox-operator` (`console.yaml:1391-1409`). The two role tables disagree (gap 18).

### Platform infrastructure by tier

**In plain terms.** Some infrastructure is built once and shared (permanent), some lives only for one check (temporary), and some exists once per onboarded use case (use-case-specific).

**Technically.** The tiers are implicit today. Only some templates (`shared-services`, `shared-interceptors`, the Gateway execution role, `temporal-production`) carry `aigp:asset-group`; `console.yaml` and the binding templates do not. No template has an `aigp:lifecycle-tier` tag, and there is no Guard rule per tier (gap 19). The tier column is an assignment made for this review.

| Tier | Resource | Demo profile | Production profile | Evidence |
|---|---|---|---|---|
| permanent | Console artifact bucket | Retain, versioned | Retain, versioned | inline in `host.py:888-903` |
| permanent | Console edge, API, state, events | Tables, buckets and log groups `Delete`; 7-day logs; PITR off; web bucket versioning Suspended; manifest bucket versioning Enabled | `Retain`; 30-day logs; PITR on; versioning Enabled | `console.yaml` (see [parameters](#demo-vs-production-at-a-glance)) |
| permanent | Console KMS keys, Cognito pool, secrets | `Retain` | `Retain` | `console.yaml:286-303,949-968,1315-1319` |
| permanent | Shared identity client and groups | Same in both | Same in both | `shared-identity.yaml` |
| permanent | Gateway, policy engine, routing table | `Retain` (fixed); routing table PITR follows the parameter (with the generated override file) | `Retain`; PITR on | `shared-services.yaml:104-171` |
| permanent | Gateway execution role (staged) | bootstrap → pinned → final | Same | `shared-gateway-execution-role.yaml` |
| permanent | Gateway interceptors: 2 interceptors + 1 scheduled reconciler (every 5 minutes) | Functions have no `DeletionPolicy` and are deleted with the stack; log groups and versions `Retain`; 7-day logs (with the generated override file) | Same; 30-day logs | `shared-interceptors.yaml:50-80,149-250,263-266` |
| permanent | Coordination read verifier (deleted in SIM-2, v27) | `VerifierLog` `Delete`, 7-day logs (with the generated override file) | `Retain`, 30-day logs | `coordination-read-verifier.yaml:57,77` |
| permanent | SDK package repository (CodeArtifact) | Required for a hosted Console; not needed for local runs | Required for a hosted Console | `infra/cloudformation/delivery/codeartifact.yaml:259-403`, `host.py:482` |
| permanent, optional | Durable workflows (Temporal on ECS + RDS) | Off by default | Opt-in; roadmap option 2 beside Temporal Cloud (v27) | `temporal-production.yaml` |
| temporary | Temporal validation host (kept as the test aid for both Temporal options, v27) | Per validation | Per validation | `temporal-validation.yaml` (`aigp:validation-id` tag) |
| temporary | Hosted validation accounts | Per run | Per run | `validate_hosted.py` |
| use-case-specific | Application service binding (client, tables, secrets) | Tables `Delete`, PITR off, protection off (with the generated override file); client, KMS key and secrets `Retain` | `Retain`, protection on | `application-service-binding.yaml:31-49,125-201` |
| use-case-specific | Application adapter layer | `Retain` | `Retain` | `application-layer.yaml` |
| use-case-specific | Managed knowledge base | `Retain` (not profile-driven) | `Retain` | `infra/cloudformation/rag/managed-knowledge-base.yaml:54-102` (`aigp:application-id` tag) |

Guard files exist in `apps/console/infra/guard/`, but no gate step runs them. One rule has drifted: `shared-services.guard:14` requires TTL on, while `shared-services.yaml:125` keeps TTL off on purpose (gap 20).

## Build plane

### What it should do

**In plain terms.** The Build plane is where a use-case team turns a use case into a tested, versioned candidate. It runs the evaluations that Control requires, then submits the candidate to Control for qualification. It never runs production traffic.

**Technically.** Primer slides 57, 62 and 104:

| Function | In plain terms | Technically |
|---|---|---|
| High-code / low-code paths | Teams build with SDKs and templates; low-code comes later. | High-code (Strands Agents, Kiro, other approved coding agents) and later low-code (Amazon Quick), on Amazon Bedrock and AgentCore. |
| Patterns and assets | Start from approved patterns, not a blank page. | Approved agents, tools, skills, prompts and MCP servers, pinned to versions. The records themselves live in the Control registry. |
| Test and evaluate | Prove quality, safety and cost before release. | Contract tests and evaluations (AgentCore Evaluations), run by Build against the evaluators, datasets and thresholds that Control requires. |
| Package and release | Produce one exact, unchangeable version. | An immutable bundle: agent graph, prompts, code, config, control bindings, SBOM and provenance, for example an ECR image behind an immutable AgentCore Runtime version. |
| Onboarding | Register a use case and its source. | Register, source manifest, compile, plan ([Use-case onboarding](#use-case-onboarding)). |
| Hand-off (3C) | Give the candidate to Control; Control qualifies it, the Executor decides to deploy it. | Submit to Control for qualification ([Release path](#release-path-3c)). Today Build nominates directly to the Executor (P1). |

Runs today in the platform account and the team's CI.

### What it does today

| Capability | Status | What it does | Evidence |
|---|---|---|---|
| Console Build workspace: compose and bind | ✅ | A Builder saves an agentic system manifest and binds it to a Control profile version and digest. | `main.py:1295` (`POST /v1/build/systems`), `main.py:1098` (`bind-control`), `ControlBuild.tsx` |
| Console Build workspace: validate | ✅ | Validation fails when no Control profile is active, when the binding is stale, when the graph has cycles, or when the profile weakens an enterprise control. | `services.py:356-403` (`CONTROL_NOT_ACTIVE`, `CONTROL_BINDING_STALE`, `UNIVERSAL_CONTROL_REQUIRED`) |
| Console Build workspace: test | 🟡 | "Test" runs composition validation only. The job message says workload tests run in the team's CI. | `services.py:405-443` |
| Console Build workspace: CI submit | ✅ | The CI request is idempotent and fenced to the governance digest. With a dispatcher it is queued to the team's CI worker. Configured gates without a worker return `503`. | `services.py:456-618`, `services.py:478` |
| Console Build workspace: certify | 🟡 | The hosted worker certifies only the reference adoption. Any other composition is refused. | `providers/aws/reference.py:225-251` |
| Console Build workspace: nominate | ✅ | Nomination re-checks the system digest, Control binding, owner configuration, build setup and governance digest, and refuses unsigned candidates. | `enterprise.py:135-197`, `main.py:553` |
| Hand-off to Control (3C) | ❌ | No qualification step. The nominated candidate goes straight to the Executor in Execution (P1). | `enterprise.py:135-197` |
| SDK release gate | ✅ | `produce_release_candidate` refuses a candidate without a passing evaluation, every required check, bound certification-suite evidence and at least one content-addressed artifact. | `ci/release/candidates.py:50-125` |
| SDK release standard | 🟡 | `ReleaseStandard` requires an SBOM, a vulnerability scan, a deployment template, release signing and an approved evaluation provider. No app or blueprint calls it. | `ci/release/standards.py:11-60` |
| Evaluation framework | ✅ | Build runs the evaluations; the required set should come from Control (gap 5). Datasets, deterministic evaluators (exact, structured, outcome, latency, token budget), a runner with regression budgets, suite results, and AgentCore and Bedrock evaluation adapters. | `governance/evaluation/execution/suite.py:89`, `evaluators/deterministic.py:82-234`, `providers/agentcore/jobs.py:70` |
| Development kit and templates | 🟡 | A CLI generates an editable project from a typed request and locked assets, with adapters for a plain callable, Strands tools and LangGraph. The SDK ships two templates, and each contains only a `GUIDE.md`. | `development/__main__.py:42-57`, `generator.py:174-210`, `templates.py:16-46` |
| Image build, scan and sign | 🟡 | SDK helpers build images, push them to ECR, collect an Inspector SBOM and check ECR managed signing. The Console candidate path does not use them. | `ci/integrations/aws/oci.py:646` (`build_release_images`), `deployment/ecr.py:23,84` |
| Packaging and promotion contract | 🟡 | `ReleaseCandidate.artifact_ref` and `artifact_digest` are optional. On the hosted path they point to a KMS-signed JSON manifest in S3 (system, CloudFormation template, source revision), not to an image or a runtime version. | `contracts.py:297-298`, `reference.py:288-315` |
| Local vs hosted certification | 🟡 | Without a CI worker, the Console makes a local candidate in state `certified`, signed `signature:local-development:unsigned`, with a synthetic `console-local-validation` evaluation (1/1 passed, score 1.0). Nomination refuses it. The hosted path signs with KMS and writes to S3 with `IfNoneMatch`. | `services.py:652-700`, `enterprise.py:196-197`, `reference.py:305-311` |

### Lacking

<a id="build-lacking"></a>
Evidence can overstate (gaps 4, 5, 6), and adoption is hand-written (gaps 9, 10). The hand-off to Control has no qualification step (P1, [plane-model target](#plane-model-targets)). See the [consolidated gap table](#consolidated-gap-table).

### Demo vs production

Shared items 1–3 (tests, gate steps, contributor rules) affect Build delivery; see [at a glance](#demo-vs-production-at-a-glance). Build-specific rows:

| Item | Demo profile | Production profile | Why |
|---|---|---|---|
| Local certification | Allowed. It carries the synthetic pass (gap 4) and cannot be nominated. | Use the hosted CI worker. | This follows whether a dispatcher is configured (`services.py:505`), not the profile. |
| Candidate store | `ConsoleManifestBucket` versioning `Enabled`, `Delete` policy | Versioning `Enabled`, `Retain` policy | Versioning stays on in both because `host.py` pins artifacts by VersionId. |
| Release receipts and package builds | Gate steps skipped for development (item 2) | Required | Proves what was released and who signed it. |
| 🎯 Evaluations (v24) | Off by default; Control can turn them on per hub or spoke | On by default | An approved demo relaxation (plan 5.8). |
| 🎯 Release and keys (v24) | KMS-signed kit and bundles, verified by the gate; one customer-managed key per use case, rotation off | Full release chain (SBOM, SLSA provenance, Object Lock, attestation); the same one key per use case, rotation on (v32) | Approved demo relaxations; encryption and the gate's key check stay in both. |
| Signed SDK release for hosting | Required for a hosted Console | Required for a hosted Console | `host.py configure` checks it in both profiles; local runs do not need it. |

### Journey

Who: a Builder. Where: the team's repository, the Console Build workspace and the team's CI.

```mermaid
flowchart TD
  A["1 Pick template<br/>(SDK: 2 guides)"] --> B["2 Generate project<br/>development CLI (SDK)"]
  B --> C["3 Write agent, tools, adapters<br/>(team hand-written)"]
  C --> D["4 Write eval dataset + suite<br/>(SDK framework, team cases)"]
  D --> E["5 Compose system + bind<br/>Control profile (Console Build)"]
  E --> F["6 Validate (Console)"]
  F -->|fails| E
  F --> G["7 Submit CI (Console)"]
  G --> H{"CI worker configured?"}
  H -->|no| L["Local candidate<br/>unsigned, not nominable"]
  H -->|yes| I["8 Team CI worker: tests, evals,<br/>image, produce_release_candidate<br/>(team-written; SDK gate)"]
  I --> J["9 KMS-sign (candidate key)<br/>+ store in S3"]
  J --> K["10 Nominate to target (Console)"]
  K --> X["Handover to Execute (today)<br/>target: Control qualifies first (P1)"]
```

| Step | Demo profile | Production profile | Evidence |
|---|---|---|---|
| 1–2 Template and generate | 🟡 The SDK CLI writes an editable project from locked assets. | 🟡 Same, with assets approved through the publisher review. | `development/__main__.py:42`, `templates.py:1-5` ("deliberately unapproved") |
| 3 Agent code | ❌ Hand-written by the team. | ❌ Hand-written by the team. | `generator.py:147-170` (an application-owned `compose` stub) |
| 4 Evaluations | ✅ SDK runner and evaluators, with cases written by the team. | ✅ Same, plus managed AgentCore or Bedrock evaluation. | `execution/suite.py:89`, `providers/agentcore/jobs.py:70` |
| 5–6 Compose, bind, validate | ✅ Console Build. | ✅ Console Build. | `services.py:356` |
| 7 Submit CI | 🟡 Can produce the local candidate. | ✅ Dispatched to the team's worker. | `services.py:505-521` |
| 8 CI worker | 🟡 Reference worker only (reference adoption). | ❌ Hand-written by the team (gap 9). | `reference.py:225-251` |
| 9 Sign and store | ✅ KMS key and S3 (hosted); manifest bucket versioning Enabled, `Delete` policy. | ✅ Same, `Retain` policy. | `console.yaml:390-391,949`, `reference.py:305-311` |
| 10 Nominate | ✅ Requires a signed candidate. | ✅ Requires a signed candidate. | `enterprise.py:184-197` |

### Infrastructure

Shared rows (Console stack, SDK package repository) are in [Platform infrastructure by tier](#platform-infrastructure-by-tier).

| Tier | Resource | Demo profile | Production profile | Evidence |
|---|---|---|---|---|
| permanent | Candidate signing key (KMS, ECC P-256, SIGN_VERIFY) | Created and used | Used. Retained. | `console.yaml:949-964` |
| permanent | Candidate store (`ConsoleManifestBucket`, `candidates/*`) | Versioning Enabled, `Delete` policy | Versioning Enabled, `Retain` policy | `console.yaml:373-376,411-413` |
| permanent | CI dispatch (EventBridge → SQS → worker Lambda; the same worker runs Execution deploys) | Same in both | Same in both | `console.yaml:422-457`, `:1138` |
| use-case-specific | Source admission signing key (one per binding) | HMAC demo key used instead (item 4) | KMS key | `application-service-binding.yaml:46-53` |
| use-case-specific | ECR repository for runtime images | Created at run time by the SDK, not by a template | Same, plus managed signing and Inspector scan | `deployment/ecr.py:23`, `oci.py:244-260`; no template found |
| use-case-specific | CI runner (CodeBuild or other) | ❌ No template | ❌ No template | `deployment/codebuild.py` only reads build phases; unverified whether AgentCore deploy tooling creates one |
| temporary | Evaluation runs (in-process suite, AgentCore batch jobs) | In-process only | AgentCore or Bedrock jobs, owned by the team | `reference.py:166-172`, `providers/agentcore/jobs.py:70`; no template |

## Control plane

### What it should do

**In plain terms.** The Control plane is where the enterprise writes down its rules once and decides what may run. It defines the baseline, qualifies and registers releases, constrains live work, and acts on the evidence that comes back. Control defines the rules; the Gateway, interceptors and Cedar in Execution enforce them. AIGP does the defining and the Build gate well today. Qualification, publication to the runtime and response actions are mostly lacking.

**Technically.** Primer slides 63 and 67–79:

| Function | What it holds | Today |
|---|---|---|
| Registry and lifecycle | Agent, tool, MCP and skill records → version → environment; publish, curate, approve, deprecate | 🟡 SDK registry adapter; Catalogue and Releases screens, no lifecycle workflow (P4) |
| Release qualification (3C) | Checks that the exact candidate passed the required gates and evaluations, then registers it as allowed | ❌ No separate step; Build nominates straight to Execution (P1) |
| Evaluation requirements | Required evaluators, datasets and thresholds per risk tier | ❌ Builder-set (gap 5) |
| Identity and delegation | Workload identities, caller and tenant authority, scoped tokens, inbound JWT/SigV4 rules | 🟡 Cognito pools and machine clients; AgentCore Identity through the SDK only |
| Route policy | Cedar tool and action rules, Guardrails versions, model access, data use, human-approval tiers | 🟡 The Gateway stack ships only the policy engine; no template or Console path creates Cedar policies, and the author is unconfirmed (gap 2) |
| Model context | Memory and knowledge definitions, prompt and model versions, fallback routes | ❌ SDK only (P5) |
| Cost, capacity and resilience | Budgets, quotas, circuit-breaker and timeout rules, pause/drain overrides | 🟡 Budgets from per-use-case config; overrides not enforced (gap 1) |
| Evidence and response | Collect traces, cost and policy decisions; roll back, disable a route, revoke, tighten, record an exception | 🟡 Dashboards only; Execution decision records lack audit retention (gap 7, Execution); no response actions (P6) |
| Control profiles and bundle | Versioned profiles (draft → simulate → activate → roll back) published as one signed control bundle | ✅ Profiles; ❌ bundle (gap 2) |

Also in the target: hub and spoke, where the hub publishes a baseline and a spoke can only make it stricter (slides 69, 93; gap 13), and proof that controls work through drift checks, policy tests and kill-switch drills (slide 79; gap 14).

Runs today in the platform account. Target: a dedicated control (shared-services) account (P2).

### What it does today

| Capability | Status | What it does | Evidence |
|---|---|---|---|
| Control profiles | ✅ | `profile@version` with a sha256 digest. It references other profiles and does not copy their rules. Lifecycle: draft (CAS revision) → simulate → impact → activate → rollback. Activation is fenced, checks the digest, refuses a version that already exists with different content, and writes a `ControlEvent`. | `core/control_profiles.py:22-68`; `apps/console/api/src/aigp_console_api/services.py:64-320` |
| Activation authority | ✅ | Only principals with `control:activate` on the scope can activate or roll back; impact needs `control:simulate`. The authorization decision ref is stored on the activation. `console-admin` (Platform Controller) holds `control:read`, `control:draft`, `control:simulate` and `control:activate` (no wildcard). | `main.py:1238-1281`; `console.yaml:753`; `shared_identity.py:18-20` |
| Enterprise baseline | ✅ | Per-application `EnterpriseControls`. A profile cannot weaken it: scalar fields must match, and list fields must be supersets. Otherwise the request fails with 422 `universal_controls_required`. Controls cannot change while CI or a deployment is in flight (409). | `enterprise_contracts.py:13-40`; `enterprise.py:59-132` |
| Control gates Build | ✅ | Validation fails on `CONTROL_NOT_ACTIVE` / `CONTROL_BINDING_STALE`. Nomination is refused if the binding, the owner configuration, the build setup or the governance digest changed, or if the candidate is unsigned. | `services.py:365-395`; `enterprise.py:135-212` |
| Owner configuration capture | 🟡 | Owner-schema configuration for 29 capabilities, validated against the SDK owner models and folded into a configuration digest that certification checks. There is no apply path: "Persisting them does not mutate an IdP, Gateway or external policy engine". | `control_configuration.py:1-5,31-61,135-170` |
| Registry governance | 🟡 | The registry belongs to Control. SDK `RegistryGovernance` approve / reject / deprecate through the AWS Agent Registry port. The provider can turn on `ORGANIZATION` auto-detection. The Console curates assets (`marketplace.py`). No template deploys an Agent Registry, and there is no lifecycle workflow (P4). | `control_plane/registry/governance/service.py:9-37`; `registry/providers/aws/control.py:139-143` |
| Cedar / AgentCore Policy | 🟡 | Control should define the policy; the Gateway in Execution enforces it. Today no template or Console path creates Cedar policies; the author is unconfirmed (gap 2). The shared stack deploys one policy engine (`aigp_shared_routes`) attached to the Gateway with `Mode: ENFORCE`; the Console interceptor enforces tool and argument rules. SDK functions that create Cedar policies and Gateway rate limits (with a LOG_ONLY rollout barrier) have no Console or template caller. | `shared-services.yaml:131-171`; `shared_gateway.py:419-545`; `governance/policies/backends/agentcore/control_plane.py:104-498` |
| FinOps budgets | 🟡 | The profile carries `finops_profile_ref`, which Build proposes as the budget choice. The Gateway interceptor enforces it: a real SDK reservation must match each monetary component before dispatch. Budget values are not distributed from the profile. | `operations.py:323`; `providers/aws/shared_gateway.py:299-321` |
| Guardrails, HITL | 🟡 | The profile carries `guardrail_profile_refs` and `hitl_profile_ref`. SDK libraries exist (`governance/guardrails`, `governance/hitl`). No template deploys a Bedrock guardrail, and Control does not configure one. | `control_profiles.py:33,37`; templates (no `AWS::Bedrock::Guardrail`) |
| Identity | ✅ | Shared Cognito groups `aigp-console-admin`, `-builder`, `-operator`, `-observer`, `-viewer` and `-sandbox-operator`. Gateway `CUSTOM_JWT` checks scope `aigp-gateway/invoke`. Simulation requires `identity_profile_ref`. | `shared-identity.yaml:41-58`; `shared-services.yaml:145-160`; `services.py:128-131` |
| Evaluation requirements | 🟡 | Control should own them; Build runs them. Mandatory evaluations come from the system manifest that the Builder owns. The Builder can set them to `()` (gap 5). | `operations.py:323-329` |
| Release qualification (3C) | ❌ | No step between nomination and the Executor's deploy approval (P1). | `enterprise.py:135-212` |
| Model context | ❌ | Memory, knowledge, prompt and model definitions exist only in the SDK; no Control record (P5). | `sdk/runtime` execution capabilities |
| Evidence and response | 🟡 | Observations reach the dashboards. Execution decision records have no audit retention (gap 7, Execution). No roll back, disable route or revoke action is wired to evidence (P6). | `main.py:642`; `shared_gateway.py:644-700` |
| Hub-and-spoke inheritance | ❌ | `parent_profile_refs` exists, and cycles are checked. Any parent causes 422: "Inherited Control profiles require an adopter resolver". | `services.py:115-125,322-337` |
| ORGANISATION scope | ❌ | `ScopeType.ORGANISATION` is defined, but no Console code path uses it. Only the validation tool creates `organisation:aigp-validation`. | `contracts.py:42-47`; `infra/tools/native_acceptance.py:36` |
| Control mode | 🟡 | `ControlMode` is log_only / canary / enforce and defaults to `enforce`. Nothing compiles it into runtime settings. SDK settings use at least six other vocabularies that default to `LOG_ONLY` or `observe`. The Gateway mode is fixed in the template. | `control_profiles.py:14-19,43`; `shared/config/features.py:113,321,401,462-466`; `identity/config.py:172`; `shared-services.yaml:171` |

**Control decides, Execution applies.** Solid edges exist today. Dashed edges are lacking or partial.

```mermaid
flowchart LR
  subgraph C["Control plane (Console Control workspace; platform account today)"]
    P["Control profile<br/>profile@version + digest"]
    B["Enterprise baseline<br/>(narrow only)"]
    O["Owner configuration<br/>(29 capabilities)"]
    Q["Qualify + register release<br/>(target, P1)"]
  end
  subgraph BU["Build plane"]
    V["Validate / certify"]
    N["Nominate"]
  end
  subgraph EX["Execution plane"]
    AP["Executor approves deploy<br/>(exact plan)"]
    GW["Shared Gateway: enforcement point<br/>JWT + Cedar ENFORCE + interceptors"]
    RT["Workload<br/>(today: reference stack)"]
  end
  B --> P
  P -->|"gate: binding digest"| V
  O -->|"gate: configuration digest"| V
  V --> N
  N -->|"today: nominate"| AP
  N -. "target: submit (P1)" .-> Q
  Q -. "target: qualified release" .-> AP
  AP -->|"worker: change set"| RT
  P -. "policies / limits / mode<br/>(lacking: no bundle)" .-> GW
  O -. "apply to IdP / Gateway<br/>(lacking)" .-> GW
  GW -->|"observations (dashboards only)"| C
  C -. "overrides (stored, not enforced, gap 1)<br/>response actions (P6)" .-> GW
```

Today Execution enforces what the shared stack was deployed with: the JWT authorizer, a fixed-`ENFORCE` policy engine, and the FinOps reservation in the interceptor. It does not read the active profile (gap 2). Executor overrides are written by `services.py:890-988`, and no request path reads them (gap 1).

### Lacking

<a id="control-lacking"></a>
Control does not reach the runtime (gaps 2, 3), does not own evaluations (gap 5), has no hub-and-spoke inheritance (gap 13) and has no health assurance (gap 14). Plane-model targets without a gap number: release qualification (P1), its own account (P2), registry lifecycle (P4), model-context definitions (P5) and response actions (P6); see [Plane-model targets](#plane-model-targets). See the [consolidated gap table](#consolidated-gap-table).

🎯 Target design (AWS):
- **Control bundle publication (gap 2).** Publish through AWS AppConfig hosted configuration with a JSON-schema validator and alarm-based rollback, or through S3 with a KMS-signed digest. The bundle never changes the Gateway mode at runtime: keep `ENFORCE`, deny `UpdateGateway` by IAM policy, and alarm on a mode change.
- **Hub and spoke (gap 13).** Hub baseline policies reach spokes through service-managed StackSets; the Agent Registry is shared with AWS RAM (primer slides 69, 93).

### Demo vs production

All control logic is the same in both profiles: profiles, baseline narrowing, gating, Cedar authorization of `control:*` actions, the Gateway `ENFORCE` mode and the FinOps reservation. Deployment approvals follow item D. Control-specific row:

| Item | Demo profile | Production profile | Why |
|---|---|---|---|
| `ConsoleStateTable` (drafts, profiles, activations, `control_events`, governance, fences) | `DeletionPolicy: Delete`, PITR off. Deleting the stack deletes the control history. | `Retain`, PITR on | Demo stacks are torn down often. |

Evidence: `console.yaml:343-370` (one table, `DataDeletionPolicy`, `PointInTimeRecovery`); `providers/aws/state.py:256-281` (control kinds in that table).

### Journey

```mermaid
sequenceDiagram
  actor PC as Platform Controller
  actor Builder
  participant CS as Console Control
  participant EB as Enterprise baseline
  participant BL as Console Build
  PC->>CS: create draft (profile@version)
  CS->>EB: assert_profile_governance (narrow only)
  PC->>CS: simulate
  CS-->>PC: findings (BOUND / REQUIRED_PROFILE_MISSING / UNIVERSAL_CONTROL_REQUIRED)
  PC->>CS: impact
  CS-->>PC: affected systems, candidates to recertify
  PC->>CS: activate (expected digest)
  CS->>CS: fence, write activation + ControlEvent
  Builder->>BL: bind system to profile ref + digest
  BL->>CS: validate (CONTROL_BINDING_STALE?)
  Builder->>BL: certify, then nominate
  BL->>EB: assert_candidate_governance
```

| Step | Demo profile | Production profile | Evidence |
|---|---|---|---|
| Platform Controller drafts, simulates, checks impact | ✅ Same in both | ✅ Same in both | `services.py:64-185` |
| Platform Controller activates or rolls back | ✅ History lost when the stack is deleted | ✅ History retained with PITR | `services.py:187-320`; `console.yaml:345` |
| Enterprise baseline narrows | ✅ Same in both | ✅ Same in both | `enterprise.py:107-132` |
| Builder binds and certifies | ✅ Onboarding provenance uses the HMAC demo key (item 4) | ✅ KMS + DSSE/SLSA provenance | `services.py:365-395` |
| Nomination | ✅ Requires a signed certified candidate | ✅ Same | `enterprise.py:184-212` |
| Execution applies the profile | ❌ Lacking (gap 2) | ❌ Lacking (gap 2) | `services.py` `activate()` publishes nothing |

### Infrastructure

The Gateway and routing table are Execution enforcement points; the policy engine holds Control's route policy and the Gateway calls it; log groups are shared foundation. See [Platform infrastructure by tier](#platform-infrastructure-by-tier).

| Tier | Resource | Demo profile | Production profile | Evidence |
|---|---|---|---|---|
| permanent | `ConsoleStateTable` (all control state; shared with Build and Execution records) | `Delete`, PITR off, KMS | `Retain`, PITR on, KMS | `console.yaml:343-370` |
| permanent | Identity: Cognito pool, groups, resource servers | `Retain` | `Retain` | `console.yaml:1315-1409`, `shared-identity.yaml:11-58`, `shared-services.yaml:102-111` |
| use-case-specific | Machine client and its secret in the service binding (workload identity) | `Retain` | `Retain` | `application-service-binding.yaml:89-124` |
| temporary | Validation identities, groups and the owned validation stack from native acceptance | Deleted by the cleanup commands | Same | `infra/tools/native_acceptance.py:490-525` |

The Control plane keeps every control record in the permanent Console state table.

## Execution plane

### What it should do

**In plain terms.** The Execution plane is where approved use cases run. The Executor deploys a release that Control has approved, bound by the signed control bundle. Execution deploys it, runs the live data plane, enforces the rules that Control defined on every call, and sends evidence back to Control. In AIGP today, deploys are well guarded. The live request path is one shared AgentCore Gateway with AIGP interceptors. Executor overrides are stored but not yet applied.

**Technically.** Primer slides 64, 71–79 and 86–91:

| Function | What it holds | Today |
|---|---|---|
| Deployment approval (3C) | The Executor approves deploying a Control-qualified release to an environment; the approver is not the preparer | ✅ Exact-plan approval; ❌ separation of duties (gap 8) |
| Deploy and promote | Change sets, signed approval proof, promotion, verify | ✅ Console Execute and the worker |
| Agent runtime | AgentCore Runtime sessions and isolation | ❌ Adopter-provisioned |
| Orchestration | Flows, hand-offs, human tasks, durable workflows | 🟡 SDK; Temporal not provisioned |
| Governed routes | AgentCore Gateway as the single exit; **enforces** Control's Cedar, Guardrails, quotas, budget admission and settlement | ✅ Gateway, interceptors, ledger |
| Memory, state and context | AgentCore Memory, checkpoints, entitled knowledge | ❌ SDK only; optional Knowledge Base template |
| Runtime operations | Retries, reconciliation, correlated telemetry, actual cost → evidence back to Control | 🟡 Reconciler; no end-to-end correlation (gap 15) |

The Gateway and its interceptors are Execution enforcement points; the Cedar Policy Engine holds Control's route policy and the Gateway applies its decision. The definition of policy, budgets, guardrails and evaluations belongs to Control; today those definitions ship with stacks or manifests (gaps 2, 5). Scoped interventions (stop harm at the smallest boundary, slides 74–79, 91) are decided in Control and applied here (gap 1, P6).

Runs today in the platform account (shared Gateway) or the adopter's account (runtime). Target: per-workload accounts, with the agent runtime in an Agent Island VPC that has no direct exits; every call goes through the Gateway (P3).

### What it does today

| Capability | Status | What it does | Evidence |
|---|---|---|---|
| Console Execute workspace: prepare, approve, execute, verify | ✅ | The Executor prepares a review for a candidate and target. Approval is bound to the exact `plan_digest` and expires within 10 minutes. Execute refuses a stale approval or one bound to another plan. The worker checks the digest again after the queue. The result must reach `verified` without changing the plan, receipt or governance digest. | `main.py:1134-1160`; `work.py:219-243`, `245-281`, `364-378`, `512-543` |
| CloudFormation change-set review | ✅ | Reviews a change set for one stack in one Region. It checks that the service role belongs to the target account, rejects dynamic, custom or nested changes, and records replacements. Execution needs a mutation checkpoint. | `sdk/delivery/.../provisioning/cloudformation_review.py:83-100`, `370-390`, `445-472` |
| Shared AgentCore Gateway | ✅ | One MCP Gateway. It uses a Cognito `CUSTOM_JWT` authorizer (approved clients, scope `aigp-gateway/invoke`, `token_use=access`) and a Cedar policy engine in `ENFORCE` mode with "no implicit tool permits". One REQUEST and one RESPONSE Lambda interceptor are attached in the `final` stage. | `apps/console/infra/templates/shared-services.yaml:131-186` |
| Console interceptor (request) | ✅ | Closed by default: any error means deny. It checks the machine token and the exact scope set, allows only known MCP methods, checks that the tool belongs to the client's application, and validates arguments against the schema. Gateway retries of the same request are idempotent; a different request reusing an RPC id is refused. | `shared_gateway.py:150-181`, `412-470`, `587-607`; handlers in `shared-interceptors.yaml:149-200` |
| FinOps reservation before dispatch | ✅ | A per-client ledger reserves budget before the call. The response interceptor settles it (idempotent per request ID) and returns `503` when settlement cannot be proven. A reconciler runs every 5 minutes and settles expired holds conservatively: it charges them in full and never releases them. | `shared_gateway.py:287-295`, `609-642`, `758-764`; `shared-interceptors.yaml:263-266` |
| SDK identity and routing interceptors | 🟡 | About 620 lines of library code: identity (244), routing (230) and the interceptor composer (146). No template deploys them; the deployed Gateway runs the Console interceptor instead (gap 26). | `shared/identity/integrations/gateway/interceptor.py`, `control_plane/routing/integrations/gateway/interceptor.py`, `control_plane/gateway/integrations/interceptors.py` |
| Circuit breaker | 🟡 | Breakers per key with a failure threshold and a half-open trial. They live in process memory only, so each process has its own copy. | `routing/resilience/circuit_breaker.py:87-105` |
| Executor overrides (scoped kill switch) | ❌ | `POST /v1/execute/resilience/overrides` stores a versioned, expiring override. The `active()` reader is a Protocol with no implementation and no caller, so no request is ever denied. No role holds `execute:resilience`, and there is no UI button (gap 1). | `main.py:1541-1564`; `services.py:890-988`; `routing/resilience/fleet.py:38-86`; `console.yaml:753` |
| Observability and correlation | 🟡 | Request, cost and error observations are written per client. The trace ID is a hash of the request ID, not carried in from the caller (gap 15). The Operations dashboard reads these projections. | `shared_gateway.py:644-700` (trace at `692-693`); `main.py:642` |
| Health | 🟡 | `/v1/execute/health` lists the health projections. Only the reference adapter writes one. | `main.py:1510-1517`; `providers/aws/reference.py:494` |
| Teardown | 🟡 | SDK guarded sweep: each resource needs a guard token in its name and lowercase `project`/`workload`/`application` tags, and the plan binds the ARN, account, Region and tags. No single platform-teardown command (gap 21). | `sdk/delivery/.../deployment/teardown.py:74-111`, `273-290`, `356-378` |
| Agent runtime | ❌ | No template provisions an AgentCore Runtime; the adopter's own stacks do. The target Agent Island VPC does not exist (P3). | Not in Console templates |
| Memory, state and context | ❌ | AgentCore Memory and checkpoints are SDK-only; the managed knowledge base template is optional. | `infra/cloudformation/rag/managed-knowledge-base.yaml` |
| Durable execution (Temporal) | 🟡 Optional | The `durable` capability is not required (default `required=False`). The Console starts native Temporal reads only when `AIGP_CONSOLE_TEMPORAL_FACTORY` is set. | `core/capabilities.py:53`, `221`; `temporal_connections.py:155-160` |

**One governed request.** The path as deployed today. The Gateway validates the JWT, runs the REQUEST interceptor, then evaluates Cedar ([AWS: Secure AI agents with Policy and Lambda interceptors in Amazon Bedrock AgentCore gateway](https://aws.amazon.com/blogs/machine-learning/secure-ai-agents-with-policy-and-lambda-interceptors-in-amazon-bedrock-agentcore-gateway/)). Still unconfirmed: the Gateway error codes for a JWT failure, a Cedar forbid or a target timeout, and whether the RESPONSE interceptor runs after a deny.

```mermaid
sequenceDiagram
    autonumber
    participant C as Caller (use case client)
    participant G as AgentCore Gateway
    participant RQ as Request interceptor
    participant L as Budget ledger + routing table
    participant P as Cedar policy engine (ENFORCE)
    participant T as Target (tool / API)
    participant RS as Response interceptor
    participant O as Observation projection
    C->>G: MCP call + Cognito access token
    G->>G: JWT check (client, scope, token_use)
    G->>RQ: request + headers
    RQ->>RQ: exact scopes, tool binding, argument schema, RPC id check
    RQ->>L: claim request ID (or 409 REQUEST_REPLAY), reserve budget
    RQ-->>G: admit (or 403 BUDGET_EXCEEDED, or ADMISSION_DENIED if a check or the ledger or correlation write fails)
    G->>P: authorize target operation (after the interceptor)
    P-->>G: permit / forbid
    G->>T: invoke
    T-->>G: result
    G->>RS: response
    RS->>L: settle reservation (idempotent per request ID)
    alt settlement cannot be proven
      RS-->>G: 503 SETTLEMENT_UNAVAILABLE
    else settled
      RS->>O: cost, metric, synthetic trace
      RS-->>G: filtered response
    end
    G-->>C: response
    Note over L: Reconciler every 5 min settles expired holds conservatively (charged in full, never released), for example after a Cedar deny
```

Not on this path: the SDK identity and routing interceptors, `CircuitBreaker`, and the override store's `active()`. 🎯 Target: the response interceptor passes through when the request carried no reservation. Today it requires the original correlation record for every admitted request (`shared_gateway.py:609-621`).

### Lacking

<a id="execution-lacking"></a>
Executor overrides are not enforced (gap 1). Decision records have no audit retention (gap 7), approvals lack separation of duties (gap 8), correlation is synthetic (gap 15), and the SDK interceptors need a decision (gap 26). Decision records are produced here; their retention and the response actions on them belong to Control's evidence and response (gap 7, P6). The per-workload Agent Island VPC is a plane-model target (P3, [Plane-model targets](#plane-model-targets)). See the [consolidated gap table](#consolidated-gap-table).

🎯 Target design for scoped kill switches (gap 1), using native mechanisms per scope:
- **Agent:** a Cedar `forbid` in the policy engine.
- **Use case:** an AWS AppConfig flag read through the AppConfig Lambda extension cache, with a documented propagation time.
- **Platform:** shared route closure plus an IAM policy and a Gateway route policy.

Reading an override store fail-closed on every request risks a platform outage and adds latency. If the interceptor reads overrides, use a cached read with bounded staleness. Gateway controls cover only Gateway traffic: direct Bedrock calls bypass them unless they are routed through Gateway inference targets.

### Demo vs production

Shared parameters and the retained resources are in [at a glance](#demo-vs-production-at-a-glance). Execution-specific rows:

| Item | Demo profile | Production profile | Why |
|---|---|---|---|
| Deployment approval | Item D: unsigned digest proof; approve step still required | KMS-signed (`KmsApprovalIssuer`) | A demo has no approval key. The demo issuer refuses to load in production. |
| Binding tables (`BudgetLedger`, `GatewayCorrelation`, `ObservationProjection`) | `Delete`, PITR off, deletion protection off (with the generated override file) | `Retain`, PITR on, protected | Demo stacks are torn down often. |
| Interceptor logs | 7 days (with the generated override file); log groups `Retain` | 30 days; `Retain` | Lower storage cost. Decision records need audit retention in production (gap 7). |
| 🎯 Gateway path and MCP servers (v24, v25) | Every model, tool and A2A call through the Gateway; shared MCP servers once per hub (E1), spoke servers per spoke | The same | Never relaxed in the demo (v23). CD is Execution's: the per-stage hook-up flow and promotion. |
| Gateway, interceptors, Cedar `ENFORCE`, FinOps reservation, teardown guards | ✅ On | ✅ On | Always on in both profiles. |

### Journey

```mermaid
flowchart LR
    Q["Nominated candidate<br/>(target: Control-qualified, P1)"] --> A["Executor prepares plan<br/>(change-set review)"]
    A --> B["Approves exact plan_digest<br/>(10-min approval)"]
    B --> C["Executes<br/>(queued worker, digest re-checked)"]
    C --> D["Verifies evidence<br/>(state = verified)"]
    D --> E["Observes dashboards<br/>(Dashboards, health)"]
    E --> F{"Intervene?"}
    F -- "stored only today" --> G["Executor override<br/>(not enforced)"]
    F -- "works today" --> H["Retire nomination /<br/>prepare rollback plan"]
```

| Step | Demo profile | Production profile | Evidence |
|---|---|---|---|
| Prepare plan | ✅ The reference adapter runs a CloudFormation change set | ❌ Adopter worker adapter (not shipped) | `work.py:159`; `cloudformation_review.py:83` |
| Approve exact digest | ✅ Item D proof | ✅ KMS-signed approval | `work.py:219-243` |
| Execute | ✅ Stale or mismatched approval refused | ✅ Same | `work.py:245-281`, `364-378` |
| Verify evidence | ✅ Result must be `verified`, with plan and receipt unchanged | 🟡 Same; signature checks for each provider are the adopter's job (code comment) | `work.py:363-366`, `512-543` |
| Observe | 🟡 Operations dashboard; health from the reference adapter only | 🟡 Same; 30-day logs, PITR | `main.py:642`, `1510`; `reference.py:494` |
| Intervene | 🟡 Retiring a nomination works. An override is saved but changes no traffic. | 🟡 Same gap | `main.py:892`, `1541`; `fleet.py:78` |

### Infrastructure

Gateway, interceptors, Temporal and the knowledge base are in [Platform infrastructure by tier](#platform-infrastructure-by-tier).

| Tier | Resource | Demo profile | Production profile | Evidence |
|---|---|---|---|---|
| use-case-specific | Runtime and targets for the use case | Owned by the use case's own stacks; unverified for any single use case | Same | Not in Console templates |
| permanent | Approval signing key (KMS, ECC P-256, SIGN_VERIFY) | Created. Unused (item D). | Used. Retained. | `console.yaml:965-980` |
| use-case-specific | Reference workload stack (SSM marker + SQS queue), deployed by the worker through change sets | Same in both | Same in both | `console.yaml:993-1012`, `reference.py:147-160` |
| use-case-specific | Service binding: `BudgetLedger`, `GatewayCorrelation`, attribution secret, `ObservationProjection` (written by the response interceptor, read by Control dashboards) | Tables `Delete`, PITR off, protection off (with the generated override file); secret `Retain` | All `Retain`, PITR on, protected | `application-service-binding.yaml:69-88,125-210`; `shared_gateway.py:644-701` |
| temporary | `temporal-validation.yaml` stacks: one EC2 instance per validation, tagged `aigp:validation-id` | `DeletionPolicy: Delete`; removed after the check | Same, used only to validate Temporal | `temporal-validation.yaml:47-91`; `temporal_validation/manage.py:20` |

## Use-case onboarding

### What it should do

**In plain terms.** Onboarding is how a new team gets its use case onto AIGP. The platform gives the team a named place (a scope) and a set of rules. The team proves where its code came from and what settings it needs. AIGP checks that against the rules, builds the final configuration, and shows a plan. A person approves the plan. AIGP applies it and then checks that the live result is what was approved. The team should not need to know how the shared Gateway, identity pool or policy engine are built.

**Technically.** Onboarding allocates a server-owned `application:<id>` / `environment:<id>` scope from an approved allocation policy. It imports a source-bound `ApplicationSchemaManifest` with a DSSE-wrapped in-toto/SLSA attestation. It validates interface contracts against installed SDK definitions and compiles owner-governed configuration (locked parent values, bounded fields). It then runs the common plan → approve → apply → reconcile lifecycle with an execution grant, and records native acceptance or non-acceptance through an independent owner. Primer slide 104 calls this one governed path from idea to production.

### What it does today

| Capability | Status | What it does | Evidence |
|---|---|---|---|
| Onboarding SDK client | 🟡 | Typed HTTP client over the onboarding API: allocate, drafts, plans, approval, apply, reconcile, contract and configuration drafts, compile, source-inventory import. The caller supplies an authenticated transport. Built and unit-tested; no known consumer uses it. | `sdk/delivery/src/agentic_harness_delivery/onboarding/client.py:93-133,156`; only importer is `tests/unit/agentic_onboarding/test_client.py` |
| Development generator | 🟡 | Renders an editable project from approved locked assets; never deploys. Only two prose-only templates (`request-service`, `review-workflow`), each a single `GUIDE.md`. | `development/generator.py:1-5`, `development/templates.py:30-35` |
| Console onboarding service | ✅ | Scoped lifecycle: allocation, drafts, plans, approval, apply, operations, activation and retirement plans. About 8.4k lines in `onboarding/*.py`; about 14k including onboarding contracts, the repository and the AWS onboarding and coordination providers. | `apps/console/api/src/aigp_console_api/onboarding/routes.py:69-195`, `service.py` |
| Adopter manifest | ✅ | Use-case-neutral schema, validator and owner-consumer manifest from application CI. | `onboarding/adopter_manifest.py:1,31` |
| Signed source attestation | ✅ | Verifies DSSE pre-authentication bytes before parsing; the signer comes from a verifier port, not the payload. Production needs a real KMS/SLSA verifier adapter. | `onboarding/attestations.py:1-5,20,57,73` |
| Demo onboarding plug-in | ✅ | HMAC-SHA256 demo key verifier for source-inventory import only (item 4). Refuses to load outside the demo profile. | `onboarding/demo.py:84-91` |
| `503` when host adapters are missing | ✅ | A missing verifier, compiler resolver, planner or execution authority returns `503`, never a fake success. | `contract_config_routes.py:137,303`, `service.py:479-482,659-662` |
| Platform registration | ✅ | Registers use-case entries in the shared service catalog; does not deploy or admit traffic. Through the factory `providers.aws.platform_onboarding:configure`. | `providers/aws/platform_onboarding.py:327-341`, `apps/console/docs/platform-registration.md` |
| Coordination and maintenance owners | 🟡 | Owner-side acceptance, non-acceptance and maintenance holds with 20-minute freshness windows. Built only when `application_adapters` are declared; all-or-nothing after that. | `platform_onboarding.py:341`, `application_onboarding.py:476-477`, `workflow_windows.py:7` |

The pieces fail closed but are hard to adopt. No known consumer calls the onboarding client; teams hand-write adoption code. About 8.4k lines of onboarding code and more coordination code have no wired consumer. A new team cannot onboard in a day: it needs a CI exporter, a signing adapter, a compiler resolver and a platform configuration, and AIGP ships a template for none of them.

### Lacking

<a id="onboarding-lacking"></a>
Demo onboarding stops at compile (gap 11), there is no hello-world path (gap 12), and Build adoption gaps 9 and 10 block the CI exporter and starting templates. See the [consolidated gap table](#consolidated-gap-table).

### Demo vs production

| Item | Demo profile | Production profile | Why |
|---|---|---|---|
| Source provenance | Item 4: HMAC demo key | KMS/DSSE/SLSA trust chain | A demo has no KMS signing key or SLSA builder. |
| Host adapters (compiler resolver, planner, execution authority) | ❌ None installed: compile, plan and approve return `503` | Installed by `platform_onboarding:configure` | The onboarding factory is one slot (`AIGP_CONSOLE_ONBOARDING_FACTORY`, `service.py:850-856`). The demo plug-in fills it and replaces `platform_onboarding:configure`. |
| Hosted stacks | `OnboardingFactory` parameter set by hand (`host.py` does not map it) | Same | `host.py:54`, `console.yaml:180` |

So the demo profile proves steps 1–3 only.

### Journey

```mermaid
flowchart LR
  A["1 · Allocate scope<br/>POST /v1/onboarding/applications"] --> M["2 · Submit manifest + attestation<br/>POST .../source-model-inventories"]
  M --> V["3 · Validate contracts<br/>.../contract-drafts/{ref}/validate"]
  V --> C["4 · Compile configuration<br/>.../configuration-drafts/{ref}/compile"]
  C --> P["5 · Plan<br/>POST .../plans"]
  P --> R["6 · Approve<br/>.../plans/{ref}/approval"]
  R --> Y["7 · Apply<br/>.../plans/{ref}/apply"]
  Y --> K["8 · Accept<br/>owner read-back, native acceptance"]
```

All scoped paths start with `/v1/onboarding/applications/{application_ref}/environments/{environment}`. Every mutation uses the `aigp.onboarding.v1` envelope and an `Idempotency-Key` (`blueprints/docs/APPLICATION_ONBOARDING.md`).

| Step | Demo profile | Production profile | Evidence |
|---|---|---|---|
| 1 Allocate scope | ✅ Allocation policies must be configured; the server picks refs | ✅ Approved private platform configuration supplies policies | `platform_onboarding.py:327-339`, `onboarding-adopter-integration.md` step 1 |
| 2 Manifest + attestation | ✅ HMAC-SHA256 over DSSE PAE with `AIGP_CONSOLE_DEMO_SIGNING_KEY` (32+ characters); builder and repository taken from the signed statement. All other manifest checks run. | ✅ KMS/DSSE/SLSA trust chain; signer/builder pair, repository, revision and build inputs pinned by platform policy | `demo.py:1-13,54-82`; `attestations.py:73` |
| 3 Validate contracts | ✅ Runs on installed SDK definitions; `publication_ready` stays false | ✅ Same | `APPLICATION_ONBOARDING.md` step 5; unverified whether a schema resolver is also needed |
| 4 Compile configuration | ❌ `503`: the demo plug-in installs no compilation resolver | ✅ Needs an approved application compilation resolver | `contract_config_routes.py:303`, `demo.py:84-91` |
| 5 Plan | ❌ `503 planner_unavailable` | ✅ `platform_onboarding:configure` adds the `bootstrap` planner | `service.py:479-482`, `platform.py:605-606` |
| 6 Approve | ❌ `503 execution_authority_unavailable` | ✅ Execution authority approves the exact plan digest | `service.py:659-662` |
| 7 Apply | n/a (not reached) | ✅ Execution grant issued per effect; durable journal | `service.py:688-699` |
| 8 Accept | n/a (not reached) | ✅ Owner read-back and native acceptance; `Retain` | `native-acceptance.md`, `console.yaml:85-88,345` |

### Infrastructure

| Tier | Resource | Demo profile | Production profile | Evidence |
|---|---|---|---|---|
| permanent | Onboarding records: `AIGP_CONSOLE_ONBOARDING_TABLE`, or the Console state table; in memory when neither is set | `Delete` with the Console stack | `Retain` | `onboarding_repository.py:375-381` |
| permanent | Approved platform configuration (`approved-platform/onboarding/<sha256>.json`, exact S3 version) | Only with native adapters; not used by the demo plug-in | Read before every deploy | `platform_onboarding.py:207`, `host.py:950` |
| use-case-specific | Service binding per onboarded use case | See [Platform infrastructure by tier](#platform-infrastructure-by-tier) | Same | `application-service-binding.yaml` |
| temporary | Native acceptance identities and stack | Deleted by the cleanup commands | Same | `infra/tools/native_acceptance.py:490-525` |

### Optional capabilities for a use case

A use case selects SDK capabilities. `build_profile(...)` always adds six required ones (`contracts`, `config`, `identity`, `observability`, `context`, `prompts`). With no selection it uses the `shared` group, which also adds `aws`. It then adds every `package_requires` and `profile_requires` dependency. Console integrations start only when their factory parameter is set ([production-hardening.md](production-hardening.md#optional-capabilities-and-blueprints)).

| Capability | Status | What it pulls in or needs | Suggested demo default |
|---|---|---|---|
| Reliable execution (`durable`, Temporal) | ✅ Optional; default backend `inprocess`; `temporalio` only in the `temporal`/`full` extras | Nothing else pulls it in; Console Temporal reads need `TemporalFactory` | Off or `inprocess` |
| Invocation stack (`inference`, `routing`) | ✅ Optional | `inference` pulls 8: `routing`, `gateway`, `registry`, `cache`, `finops`, `health`, `guardrails`, `policies` | On |
| Health fleet, CloudTrail detection | ✅ Optional; specs default to `None` | Pulled in by `inference` | Off unless inference is on |
| Release evaluation (`evaluation`, `ci`, `cd`) | ✅ Optional | `ci` needs `evaluation`; `cd` needs `ci`, `evaluation`, `health`, `deployment`, `policies`, `registry` | Off without a pipeline |
| Human review (`hitl`) | ✅ Optional; integrates with `durable`, does not require it | `policies` | On if the demo shows approvals |
| Retrieval and memory (`rag`, `memory`) | ✅ Optional | `memory` comes with `agentcore_runtime` and `stateful` | On only if used |
| FinOps ledger in the Console | ✅ Optional (`FinOpsFactory` empty) | Gateway budget reservation stays on | Off |
| Native onboarding coordination | 🟡 Optional as a whole; all-or-nothing once adapters are declared | `OnboardingFactory` plus `application_adapters` | Off or the demo plug-in |
| Signed SDK release for hosting, CodeArtifact, receipts | 🟡 Enforced for hosting in both profiles (`build_bundle.py` `verified_release`) | KMS signature, `codeartifact-outputs.json` | ❌ Needs a profile value to accept pinned local wheels (gap 27) |

Source: [production-hardening.md](production-hardening.md#optional-capabilities-and-blueprints), rows 1–12 (`sdk/runtime/src/agentic_harness/core/capabilities.py`).

## Console UI journeys

**In plain terms.** The Console is the web screen where people work with AIGP. Each person signs in with one or more roles. The role decides which workspaces appear in the left menu. This section shows what each role can do today, by its target persona, and where the journeys stop.

**Technically.** Paths are relative to `apps/console/web/src/` unless they start with `apps/`, `hosted-e2e/` or `e2e/` (the last two are under `apps/console/web/`). `console.yaml` means `apps/console/infra/templates/console.yaml`; `main.py` means `apps/console/api/src/aigp_console_api/main.py`.

### Role and plane journey matrix

Today's roles come from `apps/console/infra/config/roles.json`. Each row is named by its target persona, with today's role: `console-admin` (Control), `console-builder` (Build), `console-operator` (Execute) and `console-identity-admin` (Owner (platform)); `console-superuser` (Super user) reads every persona's menu and does Owner administration. `console-observer` and `console-viewer` are removed (#822): the Observer row below now runs as Execute. The target journeys are in [Personas and journeys](#personas-and-journeys-target).

| Role | Control plane | Build plane | Execution plane (Execute, Operate group) |
|---|---|---|---|
| Platform Controller (today `console-admin`) | 🟡 Save universal controls; application profile Create draft → Resolve effective → Run simulation → Activate. ❌ No version history, impact or rollback screen, although the APIs exist. | ✅ No Build access: `roles.json` (CON-1) gives `console-admin` no `build:read`, and the hosted e2e sees Build reads denied (separation of duties, by design). | ✅ No Execute access: no `execute:read`; Execute reads, Prepare and Approve are denied in the hosted e2e. Workspace maintenance (retention) in Dashboards. |
| Builder | ✅ Sees the locked "Universal controls (locked)" panel in Build. | 🟡 Full compose → validate → CI → nominate path. ❌ No way to try the agent; `api.testSystem` is defined but never called. Blueprint catalog hidden by grants. | ✅ Hands off with "Nominate for execution"; cannot approve. |
| Executor (today `console-operator`) | 🟡 Human review: Approve / Reject / Escalate a waiting decision. Needs a configured adopter resolver. | n/a | 🟡 Prepare → Approve exact plan → Execute approved plan → verification evidence; Retire a nomination. ❌ No pause or stop: the Executor override API has no UI. `console-operator` holds `execute:resilience`. Retire only withdraws a nomination. Durable workflows hidden by grants. |
| Observer (no group since #822; Execute `console-operator` holds these reads) | ❌ Execute has no `control:read`; Super user (`console-superuser`) does. | ❌ No Build view for Execute; Releases only. | ✅ Dashboards, Observability, Human review and Releases. |

| Claim | Evidence |
|---|---|
| Platform Controller (`console-admin`) profile lifecycle buttons | `ControlBuild.tsx:250-251`; `hosted-e2e/journey.spec.ts:87-96` |
| Rollback, impact, events APIs exist; no client calls them | `main.py:1238`, `main.py:1263`, `main.py:1283`; absent from `api.ts` |
| Platform Controller (`console-admin`) cannot nominate or deploy | `hosted-e2e/journey.spec.ts:48-75` |
| Builder journey end to end | `hosted-e2e/journey.spec.ts:110-151`; stages `ControlBuild.tsx:554-555` |
| `testSystem` unused | `api.ts:201` (local composition check only, `main.py:107-108`); no caller in `src/` |
| Builder cannot approve or activate | `hosted-e2e/ui.spec.ts:266` |
| Executor journey; the same Executor prepares and approves | `hosted-e2e/journey.spec.ts:157-172`; buttons `Execution.tsx:406-410` |
| Overrides API (drain, disable, probe, restore) | `main.py:1541-1564`; `sdk/runtime/src/agentic_harness/control_plane/routing/resilience/fleet.py:20-24` |
| Retire only withdraws | `Execution.tsx:355` |
| Observer read-only | `EnterpriseShell.tsx:41`; `hosted-e2e/operations.spec.ts:57`; `hosted-e2e/journey.spec.ts:264` |
| Onboarding, catalog and durable screens need `onboarding:read`, `marketplace:read`, `temporal:read`; no standard role has them | `EnterpriseShell.tsx:43-45`; `console.yaml:753` |

Cross-cutting findings:

- **Navigation is persona-grouped (B0 shell, PR #824).** The left menu has a "Start" group (the assistant), then one group per persona the reader holds: "Owner (platform)", "Control", "Build" and "Execute" (`navigation/registry.ts` `personaGroups`). A section sits under the first of its personas that the reader holds, and the super user sees every group. The group names are the persona names, owned once by `navigation/personas.ts` `personaLabels`. The panel is viewport-tall and scrolls on its own, so a long menu (the super user has 25 items) continues below the fold.
- **Jargon on screen.** Users see the internal code name after capability labels (`ControlBuild.tsx:47`), on a Releases tab and the portfolio label (`Execution.tsx:538`, `Execution.tsx:607`), in the link to the owning capabilities (`EnterpriseShell.tsx:133`) and on the details cabinet (`EnterpriseShell.tsx:269`). Other heavy terms: "Resolve effective", "exact plan", "governance digest".
- **Owner's design language.** The Console already uses hidden slide-in cabinets: assistant, Architecture, Guides, Lineage and the capability-details drawer (`EnterpriseShell.tsx:249-270`). The inspectable path is there too: the Lineage cabinet and the Certified → Verified stage strip (`Execution.tsx:27`). Logical vs technical views are partial: several editors pair a visual form with raw JSON ("Return to visual retirement", `Execution.tsx:358`), and Control configuration has "SDK schema" / "Binding and lineage" tabs (`ControlConfigurationWorkspace.tsx:161-162`). The center of the screen is forms. The assistant is a side drawer with an empty state ("Work through the next decision") and plain replies, with no reasoning event boxes (`AssistantCabinet.tsx:70-85`). 🎯 Target: show assistant steps as event boxes, and add a Logical / Technical toggle on Execute and Control.

### Journey flows today

Dashed boxes are ❌ Lacking.

**Control plane (Platform Controller, today `console-admin`)**

```mermaid
flowchart LR
  W["Welcome"] --> C["Control profiles"]
  C --> CS["Current setup tab"]
  C --> CC["Configure controls tab"]
  CC --> PB["Profile bindings and activation"]
  PB --> EB["Enterprise baseline: Save universal controls"]
  PB --> AP["Application profile"]
  AP --> D["Create draft"] --> R["Resolve effective"] --> S["Run simulation"] --> A["Activate"]
  A --> RB["Build must rebind and recertify"]
  A -.-> H["Version history / Roll back"]:::gap
  classDef gap stroke-dasharray:5 5,fill:#fff
```

**Build plane (Builder)**

```mermaid
flowchart LR
  B["Build a system"] --> I["Inherited controls"]
  I --> U["Use case and delivery: Apply delivery setup"]
  U --> CO["Compose: Bind active controls"]
  CO --> CI["CI and evaluations: Validate system, Submit to CI"]
  CI --> RV["Review bundle: Save manifest / Download configuration bundle"]
  RV --> N["Nominate: Nominate for execution"]
  N --> X["Execute (Executor)"]
  CO -.-> T["Try the agent"]:::gap
  classDef gap stroke-dasharray:5 5,fill:#fff
```

**Execution plane (Executor, Observer)**

```mermaid
flowchart LR
  E["Execute: Nominated tab"] --> P["Prepare deployment"]
  P --> RC["Readiness checks / Provider effects"]
  RC --> AP["Approve exact plan"] --> EX["Execute approved plan"]
  EX --> BE["Being executed: Execution timeline and evidence"]
  BE --> D["Dashboards: Fleet architecture, Health & attention"]
  D --> O["Observability"]
  D --> HR["Human review: Approve / Reject / Escalate"]
  E --> RT["Retiring: Apply nomination retirement"]
  D -.-> PT["Pause traffic"]:::gap
  classDef gap stroke-dasharray:5 5,fill:#fff
```

### Demo vs production

The Console looks the same in the demo profile and the production profile. The web code never reads the active profile; no file under `src/` mentions it.

| Area | Demo profile | Production profile | What the user sees | Evidence |
|---|---|---|---|---|
| Deployment approval | Item D proof | KMS-signed proof | ❌ Same screen. The proof type is not shown. | `demo_mode.py` `DemoApprovalIssuer`; `work.py:235-236`; `Execution.tsx:406-408` |
| Profile banner | n/a | n/a | 🎯 Target. No banner exists (gap 24). | no hardening reference in `src/` |
| Log retention | 7 days | 30 days | ❌ Not shown. "Workspace maintenance" archives unused board entries; it is not log retention and is the same in both. | item C; `WorkspaceActivity.tsx:67-110` |
| Data on teardown | Deleted | Retained | ❌ Not shown. | item A |
| Onboarding provenance | HMAC demo key | KMS + DSSE/SLSA | ❌ Same screen, and hidden from standard roles anyway. | item 4 |
| Durable workflows | Same in both | Same in both | n/a: the menu item needs a `temporal:read` grant, and native data needs `AIGP_CONSOLE_TEMPORAL_FACTORY`. Neither depends on the profile. | `EnterpriseShell.tsx:44`; `temporal_connections.py:155-157` |
| Top-bar label | "Local development" or "Console {version}" | Same | n/a: this follows the sign-in mode (`development` vs `oidc`), not the profile. | `EnterpriseShell.tsx:244` |

### Mock-ups

The visual versions of these mock-ups, in the Console's real colors, are in [platform-planes.html](platform-planes.html).

**(a) Current: shell with navigation** (all sections shown, as for a wildcard grant)

```
+--------------------------------------------------------------------+
| AIGP                                   Console {version} [ana v]   |
+=========================== orange rule ============================+
| AIGP              | Selected use case      | Doc assistant         |
| Enterprise agent  | [Doc assistant      v] | Environment: dev      |
| platform          |                        | Workspace role        |
|-------------------|                        | [Administrator]       |
| Start and inspect |------------------------------------------------|
|  o Welcome        | AIGP > Build                                   |
|  o Dashboards     | * Build a system                               |
| Govern and build  |   Compose under locked controls. Certify in    |
|  o Control        |   CI. Nominate for an executor.                |
|  o Application    | [Inherited controls] [Use case and delivery]   |
|    onboarding     | [Compose] [CI and evaluations]                 |
|  o Blueprint      | [Review bundle] [Nominate]                     |
|    catalogue      |                                                |
|  o Build        * |                                                |
| Operate           |                                                |
|  o Execute        |                                                |
|  o Durable        |                                                |
|    workflows      |                                                |
|  o Observability  |                                                |
|  o Human review   |                       Cabinets (right edge):   |
| Platform library  |                       assistant, architecture, |
|  o Releases       |                       guides, lineage, details |
+--------------------------------------------------------------------+
```

**(b) 🎯 Target: plane-aligned navigation** (CON-2 menus)

```
+------------------------------+
| AIGP                         |
| Enterprise agent platform    |
|------------------------------|
| START                        |
|  o Welcome                   |
|  o Dashboards                |
| CONTROL            (violet)  |
|  o Control profiles          |
| BUILD              (teal)    |
|  o Application onboarding    |
|  o Blueprint catalog         |
|  o Build a system            |
| RUN AND OBSERVE    (orange)  |
|  o Execute                   |
|  o Durable workflows         |
|  o Observability             |
|  o Human review              |
| PLATFORM LIBRARY             |
|  o Releases                  |
|------------------------------|
| Views follow your roles.     |
+------------------------------+
Code-name tab -> "Capabilities"
```

**(c) 🎯 Target: Control profile version history**

```
AIGP > Control > Application profile > History
* Profile versions - Doc assistant
+----+------------------+-----------+------------+----------------+
| v  | Activated        | By        | Digest     | Action         |
+----+------------------+-----------+------------+----------------+
| 4  | 2026-10-29 14:02 | ctrl:ana  | sha256:9f1 | Active         |
| 3  | 2026-10-20 09:15 | ctrl:raj  | sha256:4c2 | [Roll back to  |
|    |                  |           |            |  this version] |
| 2  | 2026-10-02 11:40 | ctrl:ana  | sha256:07d | [Roll back to  |
|    |                  |           |            |  this version] |
+----+------------------+-----------+------------+----------------+
Roll back to v3?
  Impact: 2 systems must rebind, 1 candidate must recertify.
  Blockers: none
  [Cancel]                          [Roll back to this version]
Events: activate v4 by ctrl:ana . rollback to v3 by ctrl:raj
```

**(d) 🎯 Target: Executor "Pause traffic" dialog.** Target — do not demo until Executor overrides are enforced. There is no Drain or Disable choice: the Gateway treats drain as disable (owner Q2). A line-of-business level is deferred (owner Q14).

```
+--------------------------------------------------------------+
| Pause traffic                                            [x] |
|--------------------------------------------------------------|
| Level       [Use case v]   (Use case / Agent)                |
| Target      [onboarding-agent v]                             |
| Reason      [incident-1234: wrong answers on policy Qs   ]   |
| Duration    (o) 15 min   ( ) 1 h   ( ) 4 h      (required)   |
|                                                              |
| ! Paused at the Gateway. New requests are refused until      |
|   restore or expiry.                                         |
|                                                              |
|                         [Cancel]        [Pause traffic]      |
+--------------------------------------------------------------+
Later: [Restore traffic] on the same target.
```

**(e) 🎯 Target: demo profile banner**

```
+--------------------------------------------------------------------+
| ! DEMO PROFILE - approvals are unsigned, logs kept 7 days, data   |
|   is deleted with the stack. Not for real customer data.  [Why?]  |
+--------------------------------------------------------------------+
| AIGP                                   Console {version} [ana v]   |
```

### Lacking

<a id="console-lacking"></a>
No "Pause traffic" screen (gap 16), no version history (gap 17), two role tables (gap 18), navigation and jargon (gaps 22, 23), no profile banner (gap 24) and an unused `api.testSystem` (gap 25). See the [consolidated gap table](#consolidated-gap-table).

## Glossary

| Term | Meaning |
|---|---|
| Digest | A sha256 fingerprint of exact content. If one byte changes, the digest changes. AIGP binds approvals and releases to digests. |
| `503` / host adapter | A host adapter is code the hosting team plugs in (verifier, compiler resolver, planner, execution authority). Without it, AIGP returns HTTP `503` (service unavailable) instead of a fake success. |
| HMAC vs KMS signing | HMAC uses one shared secret: anyone with the key can sign. KMS signing uses a private key that never leaves AWS KMS, so a signature proves who signed. |
| PITR | DynamoDB point-in-time recovery: restore a table to any second in the recovery window. |
| Hardening profile | The demo profile or the production profile in `production/hardening.toml`. |
| Executor override | A stored, expiring instruction to drain or disable traffic for a target. The button label is "Pause traffic". Not enforced today (gap 1). |
| Cedar | The AWS policy language used by the AgentCore Gateway policy engine. "Forbid" overrides "permit". |
| Release qualification | The Control step that checks a candidate passed the required gates and evaluations and registers it as allowed to deploy. The Executor then approves the deploy. Target only (P1). |
| Assistant | The per-persona chatbot agent on each persona's first Console screen. It answers questions scoped to the user's persona and scopes, explains and proposes, and never acts. |
| Controller line | The part of a scope that names who controls it: the hub (universal) Controller, or a named spoke Controller who inherits the hub and may only add rules that do not contradict it. |
| Enforce | The Controller action after Edit that publishes a new signed bundle version for a control. |
| Propagation | What follows Enforce or an approval: a new signed bundle version plus an event. Build re-checks open use cases; Execution pins the version and drafts update plans for the Executor to approve. |
| AIGP best practices | A control area (contracts, config and similar practices). Control sets which are enforced hub-wide and which per spoke; the Build Review agent checks code against them. |
| Durable workflows | Long-running use-case runs on the durable workflow engine (Temporal). The Executor can retry, cancel or drain them; runs waiting for a human go to Human review. |
| Hook-up flow | The deterministic flow that connects an approved use case to shared services: bundle plus manifest generate a CloudFormation change set, run by Step Functions. |
| Enforcement point | Where a rule is applied on live traffic: AgentCore Gateway and its interceptors (Execution). The Cedar Policy Engine holds Control's route policy; the Gateway calls it and applies the decision. |
| Interceptor | A Lambda function the Gateway calls on each REQUEST or RESPONSE. AIGP uses it to check tokens, tools, arguments and budgets. |
| Persona | One of five target roles: Admin, Platform Controller, Builder, Executor, Observer ([Personas and journeys](#personas-and-journeys-target)). |
| Control bundle | The signed, versioned set of everything Control allows. Execution deploys only what it defines and cannot deviate. Not built (gap 2, P10). |
| Hub and spoke | The hub is the enterprise: the Platform Controller defines the universal controls and catalog there. A spoke is a line of business (LoB) with many use cases; it inherits the hub and may add only controls that do not contradict it. Each has a signed bundle (the hub bundle, one spoke bundle per LoB) that Build and Execution both verify. A spoke is a Cognito group or profile with a Console-enforced scope; AIGP does not use AWS Organizations or SCPs (P11, CTL-2). |
| Shared vs dedicated | Shared: deployed once by the Executor (Gateway, interceptors, Policy Engine, registry, model routes, shared KBs, sinks). Dedicated: per use case (runtime, memory, secrets, state, isolated network). |
| Deployment gate | Checks the release plan against the signed hub and spoke bundles and refuses anything added, changed or omitted. Target only (P10). |
| AIGP agent | An assistive agent that proposes and explains; people and deterministic gates decide ([AIGP agents](#aigp-agents)). 🎯 Target only (P9). |

## Appendix: evidence conventions

- Claims about AIGP cite code as `path:line` or a symbol. Paths are shortened where the file name is unique.
- Estimates made for this document are marked "(est.)". Other efforts come from the architecture review.
- Items that could not be checked in code are marked "unverified".
- Primer slide numbers are the numbers printed on the slides (the extract's SECTION-ELEMENT number minus 3).
