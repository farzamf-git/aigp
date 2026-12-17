"""Glossary tab: searchable terms, each linking to where it is used.

Run: python3 tools/platform_planes/tabs/glossary.py  (writes glossary.html).
The first 8 terms are the platform-planes.md glossary; the rest name things the Gaps, Roadmap and Decision tabs use,
with meanings taken from the gap table, the implementation plan and the governed request lane.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import PLANE_LANES, esc, md_inline, plain, save, wrap


def T(tab, label):
    return f'<a href="#{tab}">{label}</a>'
def A(lane, step, label):
    return (f'<button type="button" class="pp-ax" data-ax-lane="{lane}"'
                               + ("" if lane in PLANE_LANES or step is None else f' data-ax-step="{step}"') + f'>{label} ↗</button>')
def PS(pid, label):
    return f'<a href="#personas/{pid}">{label}</a>'
def GP(n):
    return f'<a href="#gap-{n}">Gap {n}</a>'
def WP(w):
    return f'<a href="#roadmap" data-pp-wp="{w}">{w}</a>'

TERMS = [
    ("Digest", "A sha256 fingerprint of exact content. If one byte changes, the digest changes. AIGP binds approvals and releases to digests.",
     [A("control", None, "Control lane"), A("exec", None, "Execution lane: signed approval"), GP(2)], "fingerprint sha256 hash"),
    ("`503` / host adapter", "A host adapter is code the hosting team plugs in (verifier, compiler resolver, planner, execution authority). Without it, AIGP returns HTTP `503` (service unavailable) instead of a fake success.",
     [T("onboard", "Use-case onboarding"), A("onboard", 5, "Onboarding lane"), GP(11)], "service unavailable adapter compile plan approve"),
    ("HMAC vs KMS signing", "HMAC uses one shared secret: anyone with the key can sign. KMS signing uses a private key that never leaves AWS KMS, so a signature proves who signed.",
     [T("capabilities", "Capabilities: demo vs production"), A("exec", None, "Execution lane: approve the plan")], "signature key provenance dsse slsa"),
    ("PITR", "DynamoDB point-in-time recovery: restore a table to any second in the recovery window.",
     [T("capabilities", "Capabilities: demo vs production")], "point-in-time recovery dynamodb backup"),
    ("Hardening profile", "The demo profile or the production profile in `production/hardening.toml`. The repository sets it with `mode`.",
     [T("capabilities", "Capabilities: demo vs production"), T("optional", "Optional capabilities"), GP(27)], "demo production mode toml"),
    ("Executor override", "A stored, expiring instruction to drain or disable traffic for a target. The button label is \"Pause traffic\". It reaches the Gateway through AWS AppConfig, with the kill switches and the bundle head, keyed by stage (dev, test, prod). The request interceptor reads it and refuses matching calls; if its AppConfig poll is more than 60 s stale, it refuses every call.",
     [GP(1), GP(16), WP("EXE-2"), A("governed", 3, "Request interceptor")], "pause traffic drain disable"),
    ("Cedar", "The AWS policy language of the AgentCore Policy Engine (Control route policy). The Gateway calls it in `ENFORCE` mode and applies the decision. \"Forbid\" overrides \"permit\". Control defines the policies and publishes them in the control bundle.",
     [A("governed", 4, "Cedar policy step"), T("request", "Governed request")], "policy enforce gateway"),
    ("Interceptor", "A Lambda function the Gateway calls on each REQUEST or RESPONSE. An Execution enforcement point: AIGP uses it to check scopes, tools, arguments and replay, reserve and settle budgets, and write observations.",
     [A("governed", 3, "Request interceptor"), A("governed", 6, "Response interceptor"), GP(26)], "lambda gateway request response"),
    ("Control plane", "Defines the baseline, qualifies and registers releases, constrains live work and acts on evidence. Console workspace `/v1/control`. In the SDK, `control_plane` names Gateway, Registry and Routing.",
     [A("control", None, "Control lane")], "plane registry policy evaluation requirements"),
    ("Build plane", "Turns a use case into a tested, versioned candidate and submits it to Control for qualification. Console workspace `/v1/build`.",
     [A("build", None, "Build lane")], "plane candidate package onboarding templates"),
    ("Execution plane", "Deploys only Control-approved releases in the signed control bundle, and runs live traffic through the enforcement points. Console workspace `/v1/execute`.",
     [A("exec", None, "Execution lane")], "plane deploy runtime gateway executor operator"),
    ("Release qualification", "Control checks that the exact candidate passed the required gates and evals, evidence first: it approves the evidence, then the candidate (the approver is not the submitter), then registers it through native AWS Agent Registry approval (CTL-4, demo and prod). The Executor then prepares and approves deploying it.",
     [A("control", None, "Control lane"), GP(8)], "qualify register release manager p1 3c"),
    ("Control account", "A dedicated account for Control. Deferred (gap 29): today's target is one platform account, with each use case's dev, test and prod as environments in it.",
     [A("control", None, "Control lane")], "shared services account p2"),
    ("Agent Island", "A per-use-case VPC for the agent runtime with no direct exits; every call goes through the Gateway.",
     [A("exec", None, "Execution lane")], "vpc workload network p3"),
    ("Enforcement point vs definition", "Control defines policy, budgets, guardrails and evals. Execution enforces them at AgentCore Gateway (JWT, then the Cedar decision) and the request and response interceptors. Budgets, policies and evals all come from the control bundle.",
     [GP(2), GP(5), A("governed", 3, "Request interceptor")], "define enforce gateway cedar interceptor"),
    ("Governed route", "A call through AgentCore Gateway, the single exit. It enforces Cedar, guardrails, quotas, budget admission and settlement.",
     [A("governed", 1, "Governed request lane"), T("request", "Governed request")], "gateway exit route policy budget"),
    ("Separation of duties", "The person who prepares a deployment cannot approve it. The approval step refuses an approver who prepared the plan.",
     [GP(8), WP("CON-1"), A("exec", None, "Execution lane: approve")], "sod approval approver preparer"),
    ("Reconciler", "A scheduled job (every 5 min) that settles expired budget holds: it charges them in full and never releases them.",
     [A("governed", 7, "Reconciler step"), T("request", "Governed request")], "budget hold finops settle"),
    ("Work package (WP)", "One unit of the implementation plan, named by plane and number (X-0, CTL-1, BLD-1, EXE-1, CON-1, OBS-1, SIM-0), with an estimate in work hours. Section 19 of the plan maps the old WP-01 to WP-36 to the new IDs.",
     [T("roadmap", "Roadmap"), '<a href="ROADMAP.md">ROADMAP.md</a>'], "wp plan package"),
    ("Implementer", "Whoever builds AIGP in the plan: an AI coding assistant run by the team, or an engineer. Never one of AIGP's runtime agents. Estimates are in work hours: one implementer's working time on a package, tests included.",
     [T("roadmap", "Roadmap")], "implementer agent coding assistant engineer work hours staffing lane"),
    ("Wave", "A group of work packages that ends with one gate and one live check, shown on the Roadmap: demo waves D0 to D3, then production waves P0 to P3.",
     [T("roadmap", "Roadmap"), WP("X-0")], "merge order lane step wave d0 d1 d2 d3 p0 p1 p2 p3"),
    ("Milestone", "What the Decision asks to fund: the demo milestone (waves D0 to D3) first, then the production milestone (P0 to P3), each in work hours.",
     [T("hero", "Decision")], "decision funding package milestone demo production"),
    # JOURNEYS-MODEL.md v2 (3 Nov 2026): personas, hub and spokes, agents, the AWS agents and Execute scopes.
    ("Admin (persona)", "Runs the Console itself, outside the planes: hosting, sign-in, users, persona and scope assignment, Console settings. Manages users and access in the Console.",
     [PS("admin", "Personas: Admin")], "persona users access cognito groups verified permissions p7"),
    ("Platform Controller (persona)", "Owns the Control plane, in three journeys: C1 sets up the hub (identity, models, tools such as MCP servers and retrieval tools, storage, observability, policies, cost, quality bars, security standards) and publishes the hub bundle; C2 sets up each spoke and publishes its spoke bundle; C3 approves use cases and keeps accepting their evidence.",
     [PS("controller", "Personas: Platform Controller"), A("control", None, "Control lane")], "persona control approve evidence console-admin c1 c2 c3 p8"),
    ("Builder (persona)", "Owns the Build plane and does not write code in AIGP: creates a use case in a spoke, reads the hub and spoke controls (view only), links the repository, applies the Build Review agent's fixes, proves compliance, packages signed artifacts and submits them to Control.",
     [PS("builder", "Personas: Builder"), A("build", None, "Build lane")], "persona build upload prove package submit console-builder"),
    ("Executor (persona)", "Owns the Execution plane and is bound by the hub and spoke bundles, in four journeys: E1 sets up the shared platform, E2 runs each use case's lifecycle, E3 enforces controls, E4 populates the observability plane. Cannot change policies, catalogs or limits.",
     [PS("executor", "Personas: Executor"), A("exec", None, "Execution lane")], "persona execution deploy lifecycle enforce observability operator console-operator e1 e2 e3 e4 p8"),
    ("Observer (before #822)", "The old Observer persona; since #822 its views sit under Execute (Observe): watches aggregated health, cost, tracing and quality across all use cases, filters down to a line of business or one use case, and raises findings to the Platform Controller or the Executor. High-level only, with click-through to the AWS consoles. Read-only.",
     [PS("executor", "Personas: Execute"), WP("OBS-1")], "persona read-only role viewer observer monitor platform-wide filter p8 p13"),
    ("Hub", "The enterprise level. The Platform Controller defines the universal controls and the approved catalog there and publishes them as the hub bundle.",
     [PS("controller", "Platform Controller: C1"), GP(13)], "hub enterprise universal controls catalog c1"),
    ("Spoke (LoB)", "A line of business or department, for example Retail Banking or HR, with many use cases. A spoke inherits the hub and may add only controls that do not contradict it. A use case belongs to one spoke. A spoke is a Cognito group or profile with a Console-enforced scope (role → actions, group → scopes); AIGP does not use AWS Organizations or SCPs, and limits model access through IAM policies and Gateway route policies.",
     [PS("controller", "Platform Controller: C2"), GP(13), WP("CTL-2")], "spoke lob line of business department inherit cognito group no organizations scp p11"),
    ("Hub bundle", "The signed (KMS), versioned bundle of the universal controls and catalog. Build is gated on it; Execution deploys and enforces it.",
     [PS("controller", "Platform Controller: C1"), GP(2)], "hub bundle signed kms versioned"),
    ("Spoke bundle", "One signed, versioned bundle per LoB. It references the hub version it extends. Build and Execution both read and verify it.",
     [PS("controller", "Platform Controller: C2"), GP(2), WP("CTL-2")], "spoke bundle lob signed p11"),
    ("Control bundle", "The general name for the signed bundles Control publishes: the hub bundle and the spoke bundles. Execution enforces them and cannot deviate: the Executor deploys only what they define and cannot change policies, catalogs or limits; the runtime refuses a digest mismatch.",
     [GP(2), WP("CTL-1"), A("control", None, "Control lane")], "publish activation runtime signed profile cannot deviate p10 hub spoke"),
    ("AIGP agents", "Five assistive agents: Policy Drafting, Contradiction Check and Evidence Review (Platform Controller), Deployment Planning and Observability Triage (Execute). They review, suggest and draft; they never act. People and deterministic gates decide; each proposal is something the persona must Apply.",
     [PS("loop", "Hand-off loop"), T("request", "Governed request"), T("how/agents", "AIGP agents")], "agent assistant proposal evidence review policy drafting contradiction check deployment planning observability triage p9"),
    ("AIGP agent build (demo vs prod)", "Where the AIGP agents run. Demo: inside the Console backend (the Console API Lambda) with the Strands Agents SDK; they call tools directly (an owner-approved exception), the user's persona and spoke scope go into the prompt, and a read-only, least-privilege IAM role limits them. Prod: on AgentCore Runtime, every model and tool call through the Gateway. Both: catalog models, versioned prompts, and they never act.",
     [T("how/editions", "Demo vs prod"), T("how/agents", "AIGP agents"), WP("X-12")], "aigp agent build demo prod strands lambda runtime gateway read-only role exception v28"),
    ("Build Review agent", "Helps the Builder: reviews the uploaded code against the hub and spoke controls, suggests fixes, wires the required bindings (logging, tracing, evals, budget) and explains gate failures. Connects to AWS Security Agent for design and code review. Never writes code into the repo or uses anything outside the catalog.",
     [PS("builder", "Personas: Builder"), WP("BLD-4")], "build review agent code fixes bindings security p12"),
    ("AWS DevOps Agent", "An AWS agent AIGP uses, not an AIGP agent: the investigation engine behind CloudWatch Omni investigations. The Observability Triage agent connects to it to draft a root cause and a finding.",
     [PS("executor", "Personas: Execute")], "devops agent investigation root cause omni triage"),
    ("AWS Security Agent", "An AWS agent AIGP uses, not an AIGP agent: security review and pen testing (preview, us-east-1). Control sets the security standards it checks; the Build Review and Evidence Review agents use its findings.",
     [PS("builder", "Personas: Builder"), PS("controller", "Platform Controller: C3")], "security agent review pen test preview us-east-1 p12"),
    ("CloudWatch Omni", "On the roadmap (v28). Unified observability with one platform-wide space filtered by LoB or use case, and AI investigation powered by AWS DevOps Agent. Until then, demo and prod click through to CloudWatch, X-Ray and AgentCore Observability.",
     [PS("executor", "Personas: Execute"), PS("executor", "Executor: E4")], "cloudwatch omni spaces observability investigation p13"),
    ("Platform-wide view and filters", "Execute's one view: all use cases on the platform, aggregated. Filters narrow it to a line of business or one use case; there is no separate scope switch. It shows health, cost, tracing, quality and findings as a summary, then clicks through to the AWS service.",
     [PS("executor", "Personas: Execute"), WP("OBS-1")], "scope view use case lob filter platform-wide aggregated observer p13"),
    ("Shared vs dedicated", "The Executor sets up the shared platform once per hub or Region (Gateway, interceptors, Policy Engine, registry, model endpoints and routes, shared MCP servers) and hooks each use case up to it. Each use case gets dedicated services: runtime, memory, secrets, state and its isolated network. All use-case traffic goes through the shared Gateway.",
     [PS("executor", "Executor: E1 and E2"), A("governed", 1, "Governed request lane")], "shared dedicated gateway runtime memory network tenancy"),
    ("Deployment gate", "Checks a release plan against the signed hub and spoke bundles before approval, and refuses any plan that adds, changes or omits something they define. The approver is not the preparer.",
     [GP(2), GP(8), A("exec", None, "Execution lane: approve")], "gate plan bundle deviate change set approve p10"),
    # JOURNEYS-MODEL.md v5 (3 Nov 2026, 15:32): Console menus, controls, propagation, packages.
    ("Assistant", "The first item in every persona's left menu; it replaces Welcome. A chatbot with one agent per persona (Owner, Control, Build, Execute and Super user assistants). Its answers are scoped to the user's persona and scopes. It proposes and explains, and never acts.",
     [PS("admin", "Personas: Console menus"), A("console", None, "Console request lane")], "chatbot welcome agent per persona proposal p9"),
    ("Controller line", "Part of every scope the Admin assigns: which Controller governs it, the hub (universal) Controller or a named spoke Controller. The hub Controller controls everything; a spoke Controller inherits the hub and may expand it, never contradict it.",
     [PS("admin", "Personas: Admin"), PS("controller", "Personas: Platform Controller"), GP(13), WP("CTL-2")], "scope hub spoke controller inherit contradict p11"),
    ("Enforce", "The second action on each control tab in the catalog: Edit changes the underlying control, Enforce publishes it. A spoke control passes only if the deterministic contradiction check finds no conflict with the hub; the Contradiction Check agent explains a conflict.",
     [PS("controller", "Personas: Platform Controller"), A("control", None, "Control lane"), WP("CTL-2")], "edit enforce control catalog tab contradiction check"),
    ("Propagation", "Enforce or approve publishes a new signed bundle version plus an event. Build: the Build Review agent re-checks open use cases, and a rejection goes back to the Builder with reasons. Execution: the deployment gate pins the new version, the Deployment Planning agent drafts update plans, and the Executor approves them. Urgent tightening applies at once through E3.",
     [A("control", None, "Control lane"), GP(2), WP("CTL-2")], "bundle version event push build execution re-check pin update plan"),
    ("AIGP best practices", "A control area: contracts, config and other AIGP practices. Control sets which practices are enforced hub-wide and which per spoke; the Build Review agent checks the code against them.",
     [PS("controller", "Personas: Platform Controller"), PS("builder", "Personas: Builder"), WP("BLD-4")], "contracts config practices control area build review p12"),
    # JOURNEYS-MODEL.md v6 (3 Nov 2026, 15:43): Executor and Observe.
    ("Durable workflows", "The Executor's section for long-running use-case runs on the durable workflow engine, AWS Step Functions, the backend of the durable port in demo and prod (Temporal Cloud or self-run Temporal on the roadmap). It shows running, waiting-for-a-human, failed and retried runs; the Executor can retry, cancel or drain them. Runs waiting for a human feed Execute's Human review.",
     [PS("executor", "Personas: Executor"), A("exec", None, "Execution lane")], "temporal cloud long-running retry cancel drain human review"),
    ("Hook-up flow", "The deterministic first step of Deploy lifecycle: the bundle plus the use-case manifest generate the CloudFormation change set, and Step Functions runs it. The Deployment Planning agent drafts and explains only where the flow cannot decide, and never deviates or approves.",
     [PS("executor", "Personas: Executor"), A("exec", None, "Execution lane"), GP(2)], "hook up deterministic change set step functions manifest bundle deploy"),
    # JOURNEYS-MODEL.md v7 (3 Nov 2026, 16:11): Control inputs.
    ("Memory strategy", "How AgentCore Memory turns short-term session events into long-term records: SEMANTIC, USER_PREFERENCE, SUMMARIZATION, EPISODIC, custom overrides or self-managed; each long-term record has its own expiry (recordExpiryDurationDays). The hub sets the memory rules (tenant and actor namespaces, access controls, event retention, by default 30 days, KMS key); per use case the Platform Controller sets the short-term memory and the long-term strategies, and the Builder may add strategies but never remove or weaken them.",
     [PS("controller", "Personas: Platform Controller"), PS("builder", "Personas: Builder"), T("capabilities", "Capabilities")], "memory agentcore semantic summary user preference custom namespace tenant actor retention event expiry hub use case"),
    ("Customer-managed key", "An AWS KMS key that the customer creates and controls: key policy, rotation and who may use it. In AIGP, Control defines KMS as an approved service, creates the KMS setup and key policy baseline, and sets where encryption is required; Build creates the use-case keys (demo: one key per use case, rotation off; prod: the same one key, rotation on); Execution enforces encryption at the deployment gate and at runtime.",
     [PS("controller", "Personas: Platform Controller"), PS("executor", "Personas: Executor"), T("capabilities", "Capabilities")], "kms cmk customer managed key policy rotation signing encryption control owner gate"),
    # JOURNEYS-MODEL.md v8 (3 Nov 2026, 16:17).
    ("Custom interceptor", "A Lambda function the Platform Controller registers by ARN, with no coding: REQUEST and/or RESPONSE point and order. A Gateway takes only one interceptor per point, and AIGP uses both, so AIGP's request and response interceptors chain the registered Lambdas (hub, then spoke, in order), enforcing order and fail-closed. The Lambdas must be idempotent and stay under 6 MB. A spoke adds more after the hub ones and can never remove or reorder them; Execution grants AIGP's interceptor role lambda:InvokeFunction; Build inherits them.",
     [PS("controller", "Personas: Platform Controller"), PS("executor", "Personas: Executor"), A("governed", 3, "Request interceptor")], "lambda arn interceptor request response stage order fail closed spoke"),
    ("Dogwood policy", "AgentCore Policy's open-source policy language that extends Cedar with session-aware temporal conditions: `formerly within`, `since within`, `count` and `sum`, plus information providers such as Bedrock Guardrails scores. Like Cedar policies, each is shadow-tested LOG_ONLY, then set ACTIVE, and forbid wins.",
     [PS("controller", "Personas: Platform Controller")], "dogwood policy temporal formerly since count sum cedar guardrails log only active forbid"),
    ("Contradiction Check agent", "The advisory AIGP agent that runs after the deterministic check. Confirm unlocks when the check passes; the agent explains any conflict with the hub, can use the AgentCore Policy automated-reasoning findings, and never passes a spoke the check refuses.",
     [PS("controller", "Platform Controller: C2"), GP(13)], "contradiction check agent spoke confirm hub conflict deterministic p9 p11"),
    # v21, v22 (4 Nov 2026): budget levels, demo vs prod settings.
    ("Session budget", "The spending limit for one user session, the lowest of the five budget levels (account, LoB, use case, agent, session). The Gateway enforces it on each request: AIGP's budget hold, plus a Dogwood `sum` over the session's call cost as an AgentCore Policy. The same level exists in demo and prod; only the amounts differ.",
     [GP(46), WP("CTL-7"), WP("EXE-7"), A("governed", 3, "Request interceptor")], "session budget limit dogwood sum hold gateway cost v22"),
    ("Agent budget", "The spending limit for one agent, between the use-case and session levels. Each call carries the agent's identity (AgentCore workload identity), and the Gateway charges the call to that agent. The same level exists in demo and prod; only the amounts differ.",
     [GP(46), WP("CTL-7"), WP("EXE-7")], "agent budget limit workload identity gateway cost v22"),
    ("Onboarding window", "The time each stage has to approve, apply and check a change; fixing an error does not restart the clock. One value, 1 to 8 h per hub, and a spoke can only shorten it. The default is 8 h in the demo and 4 h in prod.",
     [T("optional", "Optional capabilities"), WP("EXE-1")], "onboarding window freshness hours stage approve apply demo prod v21"),
    ("LOG_ONLY", "A shadow mode of AgentCore Policy: the decision is logged but not applied. Per policy, a new policy runs `LOG_ONLY`, then is set `ACTIVE`. For the whole Gateway engine, the demo runs `LOG_ONLY` and prod runs `ENFORCE`, so demo policies show what they would block without blocking it.",
     [GP(3), GP(45), PS("controller", "Personas: Platform Controller")], "log only shadow mode policy engine enforce active demo prod cedar dogwood v21"),
    # JOURNEYS-MODEL.md v24, v25 (4 Nov 2026).
    ("A2A", "Agent-to-agent: one agent asks another agent to do part of a task. In AIGP every A2A call goes through the shared Gateway, in demo and prod, never straight from agent to agent. The called agent runs on AgentCore Runtime and is a Gateway target, so the call gets the same identity, policy, budget and tracing checks as a tool call.",
     [A("governed", 5, "Governed request: the target runs"), T("how/editions", "Demo vs prod")], "a2a agent to agent call gateway target runtime message send v24"),
    ("MCP server (shared, spoke)", "A server that offers tools to agents over the Model Context Protocol (MCP). It comes at two levels. Shared: a hub server any spoke the catalog allows can use, built by a platform or shared-services team and attached once per hub (E1). Spoke: one LoB's own server, built by that spoke's Builders and attached per spoke. For both, Build packages, signs and proves the server (hosted on AgentCore Runtime, or an existing endpoint registered); Control approves it into the hub or spoke catalog by ARN or endpoint and sets per-tool Cedar or Dogwood policies; Execution attaches it as a Gateway target.",
     [A("governed", 5, "Governed request: the target runs"), T("how/editions", "Demo vs prod"), T("how/blueprints", "Blueprints")], "mcp server shared hub spoke tool gateway target catalog registry runtime v25"),
    # v26 (4 Nov 2026).
    ("CI/CD baseline", "The list of steps every release must pass, set once by Control at the hub. CI (run by Build): the required gates (tests, contract and config checks, security, IAM analysis, evaluations in prod), then package and sign. CD (run by Execution): the stages, the per-stage hook-up flow steps, promotion approval, rollback and retirement rules. A spoke may add steps or tighten a hub step, never remove or weaken one; the deterministic contradiction check refuses that. Build and Execution run the resolved baseline: hub plus spoke.",
     [PS("controller", "Personas: Platform Controller"), T("how/editions", "Demo vs prod"), T("how/blueprints", "Blueprints")], "ci cd baseline gates stages promotion rollback retirement hub spoke tighten contradiction v26"),
    ("Retrieval tool", "How an agent looks up documents (RAG, retrieval-augmented generation): it calls a retrieval tool through the Gateway, like any other tool. There is no separate RAG or Knowledge Base layer. Build packages the tool and its index config (for example a Bedrock Knowledge Base), Control approves the tool and its data classification, and Execution attaches it as a Gateway target.",
     [A("governed", 5, "Governed request: the target runs"), T("how/editions", "Demo vs prod")], "rag retrieval tool knowledge base kb index search gateway target data classification v25"),
    ("AIGP demo Gateway", "The AgentCore Gateway the demo runs on in the np environment, named `aigp-np-gw`. It is separate from the permanent `aigp-shared-gateway`, which is never touched. One Gateway serves all three stages (dev, test, prod): each stage has its own target and Gateway client, and the stage is part of the override key, the budget scope, the correlation row and the Cedar resource, so pausing dev leaves prod answering.",
     [A("governed", 2, "Governed request: the Gateway"), T("how/editions", "Demo vs prod")], "aigp-np-gw np gateway stage isolation dev test prod"),
    ("Permissions boundary", "An IAM policy that caps what a role can ever do, whatever its own policies say. Every hook-up kit and stage role carries the Control permissions boundary; a role without it, or a hub-denied action, blocks the build or the plan in demo and prod alike.",
     [T("how/editions", "Demo vs prod"), T("how/blueprints", "Blueprints")], "permissions boundary iam deny kit deploy role checkaccessnotgranted v23"),
    ("np live-check role", "The restricted role every live check in the np environment runs as, never Admin (rule G16). The owner creates it once from a reviewed change set; every role it creates must carry the `aigp-np-boundary` permissions boundary, and it cannot touch the shared AIGP pool beyond the Add-only changes.",
     [T("how/editions", "Demo vs prod")], "live check role np admin g16 boundary bootstrap"),
]


def build():
    items = []
    for t, m, links, kw in TERMS:
        tid = "glo-" + "".join(ch for ch in plain(md_inline(t)).lower() if ch.isalnum())[:24]
        text = (plain(md_inline(t)) + " " + plain(md_inline(m)) + " " + kw).lower()
        first, *rest = re.split(r'(?<=[.)])\s+(?=[A-Z"`])', m, maxsplit=1)
        assert (first + (" " + rest[0] if rest else "")) == m, t  # nothing dropped
        items.append(
            f'<details class="glo-i" id="{tid}" data-text="{esc(text)}"><summary><b class="glo-t">{md_inline(t)}</b>'
            f'<span class="glo-m">{md_inline(first)}</span></summary><div class="glo-b">'
            + (f'<p class="glo-rest">{md_inline(rest[0])}</p>' if rest else '')
            + f'<p class="glo-used"><span>Used in</span> {" ".join(links)}</p></div></details>')
    ids = [i.split('id="')[1].split('"')[0] for i in items]
    assert len(ids) == len(set(ids)), "duplicate term id"
    split = [t for t, *_ in TERMS].index("Admin (persona)")
    body = (
        '<div class="view glo" data-view="terms"><h2 class="vh">Terms</h2>'
        f'<p class="lede pp-lead">{len(TERMS)} terms used on this page. Open one for the full meaning and where it is used.</p>'
        '<div class="glo-bar"><label for="glo-q" class="vh">Search terms</label>'
        '<input type="search" id="glo-q" placeholder="Search, for example spoke, Cedar, Omni">'
        '<span class="glo-n" id="glo-n" aria-live="polite"></span></div>'
        f'<h3 class="glo-h">Personas, hub and spokes, agents</h3><div class="glo-list">{"".join(items[split:])}</div>'
        f'<h3 class="glo-h">Platform and review terms</h3><div class="glo-list">{"".join(items[:split])}</div>'
        '<p class="glo-empty" id="glo-empty" hidden>No term matches. Clear the search to see all terms.</p>'
        '<p class="more"><a href="platform-planes.md#glossary">Glossary in platform-planes.md →</a></p></div>')
    return wrap("glossary", body, CSS, JS)


CSS = """
.glo .glo-bar{display:flex;gap:12px;align-items:center;margin:0 0 12px}
.glo input{font:inherit;font-size:14px;padding:6px 10px;border:1px solid #879596;border-radius:6px;width:100%;max-width:320px}
.glo input:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
.glo .glo-n{font-size:13px;color:#414d5c;white-space:nowrap}
.glo .glo-h{font-size:14px;margin:16px 0 4px}
.glo .glo-list{border-top:1px solid #d5dbdb;max-width:760px}
.glo .glo-i{border-bottom:1px solid #eaeded}
.glo .glo-i>summary{cursor:pointer;list-style:none;display:grid;gap:2px;padding:8px 8px 8px 26px;position:relative;font-size:13px}
.glo .glo-i>summary::-webkit-details-marker{display:none}
.glo .glo-i>summary::before{content:"\\25B8";position:absolute;left:8px;top:8px;font-size:13px;line-height:1.5;color:#687078;transition:transform .15s}
.glo .glo-i[open]>summary::before{transform:rotate(90deg)}
.glo .glo-i>summary:hover{background:#f7f8f8}
.glo .glo-i>summary:focus-visible{outline:3px solid #0972d3;outline-offset:-3px}
.glo .glo-t{font-size:14px}.glo .glo-m{color:#414d5c}
.glo .glo-i.glo-hit>summary{background:#f2f8fd}
.glo .glo-b{padding:0 8px 12px 26px;font-size:13px}.glo .glo-rest{margin:0 0 8px;max-width:70ch}
.glo .glo-used{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0}
.glo .glo-used>span{font-size:12px;font-weight:700;color:#414d5c}
.glo .glo-h[hidden],.glo .glo-list[hidden]{display:none}
.glo .glo-empty{background:#f2f3f3;border-radius:8px;padding:10px}
@media (prefers-reduced-motion:reduce){.glo .glo-i>summary::before{transition:none}}
@media print{.glo .glo-bar{display:none}.glo .glo-i[hidden]{display:block!important}}
"""

JS = r"""
var root=document.querySelector('.glo[data-view=terms]'); if(!root) return;
var q=root.querySelector('#glo-q'), items=[].slice.call(root.querySelectorAll('.glo-i'));
function apply(){
  var w=q.value.toLowerCase().split(/\s+/).filter(Boolean), n=0;
  items.forEach(function(i){var ok=w.every(function(x){return i.dataset.text.indexOf(x)>=0;}); i.hidden=!ok; if(ok)n++;});
  root.querySelectorAll('.glo-list').forEach(function(l){var any=!!l.querySelector('.glo-i:not([hidden])'); l.hidden=!any; l.previousElementSibling.hidden=!any;});
  root.querySelector('#glo-n').textContent=n===items.length?items.length+' terms':n+' of '+items.length+' terms';
  root.querySelector('#glo-empty').hidden=n>0;
}
q.addEventListener('input',apply);
q.addEventListener('keydown',function(e){if(e.key==='Escape'&&q.value){e.stopPropagation(); q.value=''; apply();}});
// #glo-<term>: open that term (the shell opens the Terms drawer).
function fromHash(){var m=/^#(glo-[a-z0-9]+)$/.exec(location.hash), d=m&&document.getElementById(m[1]); if(!d||!d.classList.contains('glo-i')) return;
  if(q.value){q.value=''; apply();} items.forEach(function(i){i.classList.remove('glo-hit');}); d.open=true; d.classList.add('glo-hit');
  setTimeout(function(){d.scrollIntoView({block:'nearest'}); d.querySelector('summary').focus({preventScroll:true});},40);}
window.addEventListener('hashchange',fromHash); setTimeout(fromHash,0);
apply();
"""



if __name__ == "__main__":
    save("glossary", build())
