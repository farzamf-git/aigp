"""Generate tabs/blueprints.html: How it works › Blueprints. Target design only.

Facts: source/BLUEPRINTS-INVENTORY.md (1.1 the 29 capability blueprints, 1.2 agent kits and samples, 1.3 platform deployables,
2.1 and 4.3 unused items), source/RESPONSIBILITY-SPLIT.md, source/JOURNEYS-MODEL.md (v7-v22) and docs/ROADMAP.md
(sections 5 and 11: the WP that makes each change). Self-check: every inventory item appears exactly once; every WP exists in the plan.
v27: two blocks, Demo and Prod (side by side at desktop, stacked on phones), each grouped by AIGP platform / Shared / Agent-building;
a blueprint in both editions shows in both, with a "differs" marker when the editions differ. A small strip lists what is to delete or merge.
`doc-assistant` is not shown (it merges into the onboarding agent), so the self-check covers 54 of the 55 inventory items (v31: the demo gallery is deleted).
A "Show: all · needs change only" toggle. One tile per item opens a drawer: plain purpose first, then where it is used, its plane, how it needs to change and the WP.
Run: python3 blueprints.py
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import SHORT, WPS, drawer, esc, md_inline, save, wp_link, wrap  # noqa: E402

SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source", "BLUEPRINTS-INVENTORY.md")

GROUPS = [  # (key, heading, plain line)
    ("plat", "AIGP platform", "Used by AIGP itself."),
    ("shared", "Shared", "Used by AIGP and by agents."),
    ("agent", "Agent-building", "Used by Builders for use cases, hosted on AIGP."),
    ("unused", "To delete or merge", "Not part of either edition."),
]
GW = {k: w for k, w, _ in GROUPS}

# (inventory id, card label, group, "DPU" = demo / prod / use cases, plain purpose, where used, plane, change ("" = no change), WPs, technical)
# inventory id: the 1.1 row number, or the 1.2 / 1.3 item name without backticks and brackets.
C = [
    # ---- AIGP platform
    ("1", "core", "plat", "DP", "Holds the settings profiles and the control profiles that say what is allowed.",
     "Console API (control profiles, capability list)", "Control",
     "Minimal: the hub bundle fields join the existing control profiles. No second verifier.", ["X-0", "CTL-1"], "`shared/core` → the SDK `core` package"),
    ("28", "cd", "plat", "DP", "Moves a release from one stage to the next and signs it.",
     "Console (CodeArtifact), release", "Execution",
     "Reuse `PromotionCoordinator` for test → prod with a human approver who is not the preparer. It reads the resolved CD baseline (hub stages, flow steps, promotion, rollback and retirement rules plus the spoke's additions) from the signed bundles (v26).", ["X-10", "EXE-4"], "`delivery/cd`: promotion, CodeArtifact, KMS signing"),
    ("Console API", "Console API", "plat", "DP", "The Console's back end: every persona's screens talk to it.",
     "Hosted Console (Lambda, worker, shared Gateway interceptors)", "All planes",
     "Cut, not grow: the onboarding code (about 14k lines) shrinks; one role table; per-persona menus.", ["CON-1", "SIM-2", "CON-2"], "`apps/console/api/src/aigp_console_api/`"),
    ("Console web", "Console web", "plat", "DP", "The Console screens people use.", "Every persona", "All planes",
     "Per-persona menus and the profile banner.", ["CON-1", "CON-2"], "`apps/console/web/` (React, Cloudscape)"),
    ("console.yaml", "console.yaml", "plat", "DP", "Hosts the Console.", "Admin", "Console",
     "External identity only (`CreateCognito=false`); reads the one role table.", ["X-2", "CON-1"], "`apps/console/infra/templates/console.yaml`"),
    ("shared-identity.yaml", "shared-identity", "plat", "DP", "Sign-in set-up on the existing AIGP pool: app clients, groups, scopes.",
     "Admin and Control (identity)", "Control",
     "Add a guard file; add-only changes (np app client, spoke groups); the pool itself comes under IaC.", ["X-1", "X-11"], "`shared-identity.yaml` on pool `us-west-2_EXAMPLE11`"),
    ("shared-services.yaml", "shared-services", "plat", "DP", "The shared Gateway and its policy engine.", "Every governed call", "Execution (E1)",
     "Policy engine LOG_ONLY in demo, ENFORCE in prod; the AIGP demo Gateway `aigp-np-gw`, one Gateway with one target and one Gateway client per stage (dev, test, prod); `aigp-shared-gateway` is never touched. Shared (hub) MCP servers attach here once per hub as Gateway targets (E1); spoke MCP servers and retrieval tools attach per spoke; A2A calls use agent targets (v24, v25).", ["X-2", "CTL-5", "EXE-3"],
     "`shared-services.yaml`: Gateway, Policy Engine, routing table"),
    ("shared-interceptors.yaml", "shared-interceptors", "plat", "DP", "The checks every Gateway call passes: sign-in, budget hold, records.",
     "Every governed call", "Execution (E1, E3)",
     "One interceptor pipeline; AWS errors pass through unchanged; the custom interceptor chain in demo and prod (v28).", ["EXE-2", "SIM-3", "EXE-5"],
     "`shared-interceptors.yaml`: request, response, reconcile Lambdas"),
    ("shared-gateway-execution-role.yaml", "Gateway role", "plat", "DP", "The role the shared Gateway uses to reach tools.", "Every governed call", "Execution (E1)",
     "", ["X-2"], "`shared-gateway-execution-role.yaml` (brought up unchanged for the AIGP demo Gateway)"),
    ("application-service-binding.yaml", "service binding", "plat", "DPU", "The per-use-case pieces: signing key, tables, secrets and the agent's Gateway client.",
     "Each use case", "Execution (E2)",
     "Add a guard file; the hook-up kit composes it; the per-stage flow creates it, not a person.", ["X-1", "BLD-1", "EXE-1"], "`application-service-binding.yaml`"),
    ("application-layer.yaml", "application layer", "plat", "DPU", "A Lambda layer with adapters adopters can use.", "Lambda-hosted adapters", "Execution (E2)",
     "", [], "`application-layer.yaml`"),
    ("Host and bootstrap tools", "host tools", "plat", "DP", "Scripts that host the Console and start the shared Gateway.", "Admin, Executor", "Admin",
     "`host.py` refuses a bad callback origin and needs `--stack`; teardown never selects shared identity.", ["X-2", "SIM-4"],
     "`apps/console/infra/tools/{host,shared_gateway_bootstrap,shared_identity}.py`"),
    ("Release control", "release", "plat", "DP", "Builds, signs and publishes the AIGP release.", "Maintainers", "Release",
     "One release command; prod adds provenance, SBOM, and the binding template and guard files in the release.", ["X-10", "X-4"],
     "`blueprints/release/`, `codeartifact.yaml`"),
    ("Demo/prod switch", "demo/prod switch", "plat", "DP", "One switch turns the same code into the demo or the prod edition.", "Maintainers", "All planes",
     "Add the v21 values: Guardrails default, policy mode, report-only advisory IAM findings, the 8 h window.", ["X-2"], "`production/hardening.toml`, `switch.sh`"),
    ("Console design docs", "Console docs", "plat", "DP", "How the Console is designed.", "Maintainers", "Console", "", [], "`blueprints/console/`"),
    ("Cross-cutting docs", "adoption docs", "plat", "DPU", "How builders adopt AIGP and onboard a use case.", "Builders, maintainers", "All planes",
     "Update only where the hook-up flow changes them; the freshness test stays.", ["X-3"], "`blueprints/docs/` (ADOPTION, APPLICATION_ONBOARDING, ROADMAP)"),
    ("Planes page and sources", "planes page", "plat", "D", "This page.", "Owner review", "None", "", [], "`tools/platform_planes/`"),
    # ---- Shared
    ("2", "contracts", "shared", "DPU", "The shared data shapes every part uses to talk to every other part.", "Console (40 imports) and agents", "All planes",
     "Freeze the bundle, kit and stage schemas first.", ["X-0"], "`shared/contracts`"),
    ("3", "config", "shared", "DPU", "Loads settings and checks the agent runs the approved, signed bundle.", "Console and agents", "Control → Execution",
     "Its existing bundle loader gets a producer: the signed hub bundle. No new verifier.", ["CTL-1"], "`shared/config`, `load_compiled_configuration`"),
    ("5", "identity", "shared", "DPU", "Checks who is calling: people, agents, and access on a user's behalf.", "Console (5 imports) and agents", "Control, Execution",
     "One Cognito recipe: the Region comes from the token issuer; one role table. Token Vault on-behalf-of credentials for tools that act for a user, in demo and prod (EXE-3). Its unused Gateway interceptor wrappers merge into the one pipeline.",
     ["CON-1", "EXE-3", "SIM-3"], "`shared/identity`: OIDC, OBO, Token Vault"),
    ("12", "evaluation", "shared", "DPU", "Runs the quality tests a use case must pass.", "Onboarding agent, agents", "Build, Control",
     "The mandatory set comes from the Control catalog, not the Builder's system; online scores in prod.", ["CTL-3", "BLD-2", "OBS-2"],
     "`governance/evaluation`: offline, AgentCore, Bedrock"),
    ("14", "finops", "shared", "DPU", "Holds and settles money for every call, so no budget is overspent.", "Console interceptor (deployed), agents (metering)", "Execution",
     "v22: five budget levels, the same in demo and prod: account → LoB → use case → agent → single session. Session limits use the AIGP budget hold "
     "plus a Dogwood `sum` session policy; agent limits are keyed on workload identity. All five holds are one `TransactWriteItems` step from D2 (CTL-7). The three budget layers become one service (no rule change).",
     ["CTL-7", "EXE-7", "SIM-1"], "`governance/finops`: reservations, metering, Budgets, CUR"),
    ("23", "registry", "shared", "DPU", "The catalogue of models, tools and agents, with each entry's lifecycle stage.", "Console marketplace", "Control",
     "Entries by ARN; lifecycle stages with View, Sort and Filter. MCP servers at two levels: shared in the hub catalog, spoke in the spoke catalog (additions only, never contradicting the hub), by ARN or endpoint, with which spokes or use cases may use each; retrieval tools listed like any tool, with their data classification (v25). Releases register through native AWS Agent Registry approval after the evidence is approved, in demo and prod (CTL-4).", ["CTL-3", "CTL-4"], "`control_plane/registry`"),
    ("24", "routing", "shared", "DPU", "Picks the route to a model or tool, with fallbacks.", "Console (overrides), agents", "Execution",
     "Executor overrides are enforced on the request path: a pause denies the call. Kill switches and routing overrides come from AWS AppConfig, keyed by stage; a poll older than 60 s refuses every call.", ["EXE-2"], "`control_plane/routing`: overrides, circuit breakers"),
    ("25", "deployment", "shared", "DPU", "Deploys through reviewed change sets and tears down safely.", "Console, Build CI", "Execution",
     "Add the hook-up kit generator; the untested CDK construct goes.", ["BLD-1", "X-7"], "`delivery/deployment`: change sets, ECR, CodeBuild, teardown"),
    ("26", "iam", "shared", "DPU", "Writes least-privilege access for agents and checks it.", "Build CI, Execution plans", "Build, Execution",
     "IAM Access Analyzer: in demo, validation errors, the permissions boundary and hub-denied actions block and the advisory findings are report-only (the IAM Review agent explains them); in prod everything blocks.",
     ["BLD-1", "EXE-3", "X-12"], "`delivery/iam`; ValidatePolicy, `CheckNoNewAccess`, unused and external access"),
    ("27", "ci", "shared", "DPU", "The build gates a candidate must pass.", "Console, Build CI", "Build",
     "One generic CI worker with honest evidence. It reads the resolved CI baseline (hub gates from Control plus the spoke's additions) from the signed bundles and runs those gates, not the Builder's own list (v26).", ["BLD-2"], "`delivery/ci`: gates, release candidates"),
    ("29", "testing", "shared", "DPU", "Collects and publishes the proof that a build passed.", "Console (publication), Build CI", "Build",
     "Four evidence modules become one.", ["X-4"], "`testing` (certification SDK, evidence, publication)"),
    # ---- Agent-building
    ("6", "observability", "agent", "DPU", "Traces, metrics and logs for the agent.", "Agents, AIGP's own agents", "Observability",
     "Strict W3C `traceparent` parsing moves into the SDK, so the Gateway and agents share one check. Observations are written after the answer through a stream or queue with a dead-letter alarm (EXE-2).", ["EXE-2"],
     "`shared/observability`: OTel, ADOT, X-Ray, AgentCore Observability"),
    ("7", "context", "agent", "DPU", "Assembles what the agent sees before each model call.", "Agents (required)", "Build, Execution", "", [], "`shared/context`"),
    ("8", "prompts", "agent", "DPU", "Keeps prompts fixed and versioned.", "Agents (required)", "Build", "", [], "`shared/prompts`"),
    ("9", "policies", "agent", "DPU", "Rules for who may do what, and session spending caps.", "Agents; the Gateway engine is in shared-services", "Control, Execution",
     "Cedar and Dogwood at hub and spoke; LOG_ONLY in demo, ENFORCE in prod; Dogwood `sum` caps per session (v22). Per-tool policies for every shared and spoke MCP server and every retrieval tool (v25).", ["CTL-5", "CTL-7"],
     "`governance/policies`: Cedar, traffic policy, `contracts/budgets.py`"),
    ("10", "guardrails", "agent", "DPU", "Filters harmful content, personal data and prompt attacks.", "Agents, model routes", "Control, Execution",
     "Off by default in demo, on in prod; hub and spoke Guardrails with numbered versions, enforced on the model route.", ["CTL-9", "EXE-5"],
     "`governance/guardrails`: deterministic and Bedrock Guardrails"),
    ("11", "hitl", "agent", "DPU", "Lets a person review and decide before the agent goes on.", "Agents; Execute's Human review", "Observability",
     "Human review sits with Execute, with `hitl:decide` on that role.", ["OBS-1", "CON-1"], "`governance/hitl` (ports only)"),
    ("13", "health", "agent", "DPU", "Shows whether each use case is healthy.", "Execute", "Observability",
     "Feeds Execute's platform view.", ["OBS-1"], "`governance/health`"),
    ("15", "AgentCore Runtime", "agent", "DPU", "Hosts the agent, or an MCP server, on AgentCore Runtime.", "Each agent; MCP servers Build packages", "Execution (E2)",
     "A guarded CloudFormation runtime fragment in the kit replaces the CDK construct; VPC mode in prod. The same fragment hosts shared and spoke MCP servers and A2A callee agents, each reached only as a Gateway target (v24, v25).", ["BLD-1", "EXE-8", "EXE-3"],
     "`execution/agentcore_runtime` → `execution/runtime/agentcore`"),
    ("16", "inference", "agent", "DPU", "Calls one selected model.", "Agents, AIGP's own agents", "Execution",
     "Models only by ARN from the Control catalog: a primary and a fallback, always called through the shared Gateway's inference target, never Bedrock directly, in demo and prod (v23).", ["CTL-3", "EXE-2"], "`execution/inference`"),
    ("17", "orchestration", "agent", "DPU", "Runs the agent loop.", "Agents, AIGP's own agents", "Execution", "", [], "`execution/orchestration` (Strands)"),
    ("18", "durable", "agent", "DPU", "Long-running runs that survive a restart.", "Stateful agents", "Execution",
     "A Step Functions Standard backend of the durable port, in demo and prod: list runs, Retry (`RedriveExecution`), Cancel (`StopExecution`), Drain (a start-path flag). Temporal Cloud or self-run Temporal is a roadmap adapter on the same port (v27, v28).", ["EXE-9"], "`execution/durable` (Step Functions backend)"),
    ("19", "memory", "agent", "DPU", "Short- and long-term memory for the agent.", "Agents", "Execution",
     "Hub memory rules (namespace, retention, key); the Builder may only add strategies.", ["CTL-8", "BLD-1"], "`execution/memory`: AgentCore Memory"),
    ("20", "cache", "agent", "PU", "Reuses earlier answers to save cost.", "Optional in prod; no journey step", "Execution", "", [], "`execution/cache`: DynamoDB, Valkey, OpenSearch"),
    ("21", "rag", "agent", "DPU", "A retrieval tool: looks up documents for the agent, called like any other tool.", "Knowledge agents, the demo agent", "Execution (Build packages, Control approves)", "Reframe as a retrieval tool, with tool-level steps only: Build packages the tool and its index config, Control approves the tool and its data classification, Execution attaches it as a Gateway target. No separate RAG or KB layer (v25).", ["EXE-2", "BLD-5"], "`execution/rag`: the retrieval tool, on Bedrock Knowledge Bases or another index"),
    ("22", "Gateway client", "agent", "DPU", "How an agent calls models, tools and other agents through the Gateway.", "Every agent", "Execution",
     "One client for shared and spoke MCP tools, retrieval tools and A2A calls, all as Gateway targets (v24, v25). Its interceptor wrapper merges into the one pipeline.", ["SIM-3", "EXE-3"], "`control_plane/gateway`: client, MCP, signing"),
    ("Development kit and templates", "development kit", "agent", "DPU", "Starter guides and adapters for a new agent.", "Builders", "Build",
     "Keep the two guides; the demo agent's repository is the runnable reference.", ["X-7"], "`development/{templates,generator}.py`"),
    ("Onboarding client", "onboarding client", "agent", "DPU", "The agent's CI talks to AIGP onboarding through it.", "Build CI", "Build", "", [], "`onboarding/client.py`"),
    ("Compiled-config startup loader", "bundle loader", "agent", "DPU", "The agent checks, at start, that it runs the approved settings.", "Each agent", "Execution",
     "Gets a producer: the signed hub bundle.", ["CTL-1"], "`load_compiled_configuration`, `CompiledBundleExpectation`"),
    ("RAG KB template", "KB template", "agent", "DPU", "The index behind a retrieval tool.", "Knowledge agents", "Build", "Becomes the retrieval tool's index config, packaged by Build with the tool; not a layer of its own (v25).", ["BLD-5"], "`infra/cloudformation/rag/managed-knowledge-base.yaml`"),
    ("External adopters", "real use cases", "agent", "U", "Real agents in other repos that use AIGP releases and sign-in.", "FinOps, Evaluation Flywheel, COA, Mortgage", "Use case",
     "", [], "Own repos; onboard later on demo or prod (v21)"),
    # ---- Not used
    ("4", "aws", "unused", "", "Builds AWS clients; too thin to stand alone.", "Nothing", "None",
     "Merge: a deprecation note pointing at config.", ["X-7"], "`shared/aws` (3 tests)"),
    ("AgentCore Runtime CDK construct", "CDK construct", "unused", "", "A CDK sample for an agent's runtime; untested and unreleased.", "Nothing", "None",
     "Deleted (X-7 PR 1): the guarded runtime fragment in the kit replaces it.", ["X-7"], "`delivery/deployment/cdk/agentcore-runtime.ts`"),
    ("coordination-read-verifier.yaml", "read verifier", "unused", "", "An older read check the new path does not use.", "Nothing", "None",
     "Delete.", ["SIM-2"], "`coordination-read-verifier.yaml`"),
    ("temporal-production.yaml", "self-run Temporal", "plat", "P", "Temporal on ECS and RDS, run by AIGP; never provisioned.", "Nothing yet", "Execution",
     "On the roadmap, as one of two options next to Temporal Cloud (v27).", ["EXE-9"], "`temporal-production.yaml`"),
    ("temporal-validation.yaml", "Temporal test stack", "plat", "DP", "A temporary Temporal for validation.", "Validation only", "Execution",
     "Keep as the test aid for both Temporal options (v27).", ["EXE-9"], "`temporal-validation.yaml` (EC2)"),
    ("Reference adoption", "onboarding agent", "agent", "DPU", "The onboarding agent use case: the agent AIGP onboards to prove the journeys end to end.",
     "Demo e2e (demo variant), prod onboarding (prod variant); the probe kit's Runtime artifact", "Build, Execution",
     "Becomes the onboarding agent use case, with a demo and a prod variant. the two earlier sample names are the same agent and merge into it as `onboarding-agent`; the demo agent of plan 5.6 is its demo variant (v27).",
     ["BLD-1", "X-3"], "`providers/aws/reference.py` (`system:reference`)"),
]
CARDS = {c[1]: c for c in C}  # by card label, for tabs/editions.py


def inventory_ids():
    """Inventory 1.1 row numbers plus the 1.2 and 1.3 item names (backticks and bracketed notes stripped)."""
    md = open(SRC, encoding="utf-8").read()
    caps = re.findall(r"^\| (\d+) \| `", md[md.index("### 1.1"): md.index("### 1.2")], re.M)
    items = []
    for a, b in (("### 1.2", "### 1.3"), ("### 1.3", "### 1.4")):
        for line in md[md.index(a): md.index(b)].splitlines()[4:]:
            if line.startswith("| "):
                items.append(re.sub(r"\s*\(.*$", "", line.split("|")[1].strip().replace("`", "")))
    assert len(caps) == 29, len(caps)
    return caps + items


ids = [c[0] for c in C]
INV = [x for x in inventory_ids() if x != "doc-assistant"]  # v27: doc-assistant merges into the onboarding agent, not shown
assert len(INV) == len(C) == 54, (len(INV), len(C))
assert sorted(ids) == sorted(INV) and len(set(ids)) == len(ids), (set(ids) ^ set(INV), len(ids))  # every shown inventory item exactly once
assert len(CARDS) == len(C) and all(c[2] in GW and set(c[3]) <= set("DPU") for c in C)
assert all(w in WPS for c in C for w in c[8]), [w for c in C for w in c[8] if w not in WPS]
assert all(not c[7] or c[8] or c[2] == "unused" or "roadmap" in c[7] for c in C), "every change names its WP"
N_CHANGE = sum(bool(c[7]) for c in C)

# What differs between the editions, per card in both blocks (shown as a "differs" marker; the drawer explains).
DIFF = {
    "shared-services": "Policy engine LOG_ONLY in demo, ENFORCE in prod.",
    "service binding": "Demo: one customer-managed key per use case, rotation off. Prod: the same one key per use case, rotation on.",
    "release": "Demo: KMS signing only. Prod adds the full release chain: SBOM, SLSA provenance, Object Lock and release attestation.",
    "cd": "Demo: KMS-signed kit and bundles, no release chain. Prod: the full release chain before promotion.",
    "ci": "Demo: evaluations off by default, advisory IAM findings report-only. Prod: every required gate blocks.",
    "evaluation": "Off by default in demo; on by default in prod, with online scores.",
    "iam": "Advisory findings report-only in demo (denied actions and the boundary block in both); blocking in prod.",
    "policies": "LOG_ONLY in demo, ENFORCE in prod.",
    "guardrails": "Off by default in demo (Control can turn them on); on by default in prod.",
    "demo/prod switch": "It is the switch: it sets the values above from `production/hardening.toml`.",
    "onboarding agent": "Two variants: the demo onboarding agent runs on the demo edition; the prod onboarding agent runs on prod, with the prod gates.",
}
UC = {"onboarding agent", "real use cases"}  # use-case blueprints: under Agent-building, with a "use cases" marker
MARK = {"self-run Temporal": "roadmap", "Temporal test stack": "test aid"}
assert set(DIFF) | set(MARK) | UC <= set(CARDS)
assert all("D" in CARDS[k][3] and "P" in CARDS[k][3] for k in DIFF), "a differs marker needs both editions"
BLOCKS = [("D", "Demo", "What the demo edition runs."), ("P", "Prod", "What the prod edition runs.")]


def in_block(c, e):
    return e in c[3] or (c[3] == "U")  # use-case-only blueprints onboard on either edition


def key(c):
    return re.sub(r"[^a-z0-9]+", "-", c[1].lower()).strip("-")


def marks(c):
    out = (["uc"] if c[1] in UC else []) + (["df"] if c[1] in DIFF else []) + ([MARK[c[1]].replace(" ", "")] if c[1] in MARK else [])
    words = {"uc": "use cases", "df": "differs", "roadmap": "roadmap", "testaid": "test aid"}
    return out, [words[m] for m in out]


def tile(c):
    label, change = c[1], c[7]
    ms, said = marks(c)
    tags = "".join(f'<i class="bp-m bp-m-{m}"></i>' for m in ms)  # marker words come from CSS, so they stay out of the word count
    return (f'<li{" class=chg" if change else ""}><button type="button" class="bp-t{" is-un" if c[2] == "unused" else ""}" data-drawer="bp-x-{key(c)}" '
            f'aria-label="{esc(label)}{": " + ", ".join(said) if said else ""}{"; needs change" if change else ""}. Open details">'
            f'<span class="bp-n">{esc(label)}</span>{tags}'
            f'{"<i class=bp-dot aria-hidden=true></i>" if change else ""}</button></li>')


def tiles(cs):
    return f'<ul class="bp-ts">{"".join(tile(c) for c in cs)}</ul>'


def card_drawer(c):
    _inv, label, g, chips, plain, where, plane, change, wps, tech = c
    yes = lambda x: "yes" if x in chips else "no"  # noqa: E731
    wl = " · ".join(f"{wp_link(w)} {esc(SHORT.get(w, ''))}" for w in wps) or "None needed"
    body = (f'<p class="bp-plain">{esc(plain)}</p><dl class="bp-dl"><dt>Used</dt><dd>{esc(where)}</dd>'
            f'<dt>Group</dt><dd>{esc(GW[g])}</dd><dt>Plane</dt><dd>{esc(plane)}</dd>'
            f'<dt>Editions</dt><dd>Demo {yes("D")} · Prod {yes("P")} · Use cases {yes("U")}</dd>'
            + (f'<dt>Demo vs prod</dt><dd>{md_inline(DIFF[label])}</dd>' if label in DIFF else "")
            + f'<dt>How it needs to change</dt><dd>{md_inline(change) if change else "No change."}</dd>'
            f'<dt>Work package</dt><dd>{wl} (<a href="#decide/plan">Implementation plan</a>)</dd>'
            f'<dt>Technical</dt><dd>{md_inline(tech)}</dd></dl>')
    return drawer(f"bp-x-{key(c)}", f"{label}: blueprint", body)


def block(e, name, line):
    secs = ""
    for gk, gw, _ in GROUPS[:3]:
        cs = [c for c in C if c[2] == gk and in_block(c, e)]
        if gk == "agent":
            cs.sort(key=lambda c: c[1] in UC)  # use cases last
        secs += f'<section class="bp-g"><h4>{esc(gw)} <span class="bp-gc">{len(cs)}</span></h4>{tiles(cs)}</section>'
    return f'<section class="bp-blk bp-blk-{e}" aria-labelledby="bp-h-{e}"><h3 id="bp-h-{e}">{name}</h3><p>{line}</p>{secs}</section>'


def build():
    gone = [c for c in C if c[2] == "unused"]
    assert all(not ({"D", "P"} & set(c[3])) for c in gone) and all(c[2] != "unused" for c in C if c not in gone)
    body = ('<h2>Blueprints</h2><p class="lede pp-lead">Blueprints are reusable building blocks: some AIGP uses itself, '
            f'some Builders use to build agents. {len(C)} in all; {N_CHANGE} need a change, kept small.</p>'
            '<div id="bp-root"><div class="bp-bar"><span class="bp-by" id="bp-by">Show</span>'
            '<div role="group" aria-labelledby="bp-by"><button type="button" class="pp-btn" data-bp-f="all" aria-pressed="true">all</button>'
            '<button type="button" class="pp-btn" data-bp-f="chg" aria-pressed="false">needs change only</button></div>'
            '<p class="bp-key" aria-hidden="true"><i class="bp-dot"></i> needs change <i class="bp-m bp-m-df"></i> '
            '<i class="bp-m bp-m-uc"></i>. Select a tile for details.</p></div>'
            '<div class="bp-blks">' + "".join(block(*b) for b in BLOCKS) + '</div>'
            f'<section class="bp-gone" aria-labelledby="bp-h-x"><h3 id="bp-h-x">To delete or merge</h3>{tiles(gone)}</section>'
            '</div>' + "".join(card_drawer(c) for c in C))
    return wrap("blueprints", body, CSS, JS)


JS = """var R=document.getElementById('bp-root');if(!R)return;
R.addEventListener('click',function(e){var b=e.target.closest('[data-bp-f]');if(!b)return;
R.querySelectorAll('[data-bp-f]').forEach(function(x){x.setAttribute('aria-pressed',x===b?'true':'false');});
R.classList.toggle('bp-only',b.dataset.bpF==='chg');});"""

CSS = """
#tab-blueprints .bp-bar{display:flex;flex-wrap:wrap;align-items:center;gap:6px 8px;margin:0 0 12px}
#tab-blueprints .bp-bar [role=group]{display:flex;flex-wrap:wrap;gap:4px}
#tab-blueprints .bp-by{font-size:13px;font-weight:700;color:#414d5c}
#tab-blueprints .bp-key{font-size:12.5px;color:#414d5c;margin:0 0 0 auto}
#tab-blueprints .bp-key i{margin-left:6px}
#tab-blueprints i.bp-dot{display:inline-block;width:7px;height:7px;border-radius:50%;background:#d97c00;vertical-align:1px}
#tab-blueprints i.bp-m{font-style:normal;font-size:10.5px;font-weight:600;line-height:1;padding:1px 4px;border-radius:2px;white-space:nowrap}
#tab-blueprints i.bp-m-uc{background:#e8f2fb;color:#165da4}#tab-blueprints i.bp-m-uc::after{content:"use cases"}
#tab-blueprints i.bp-m-df{background:#fff4e5;color:#8a4b00}#tab-blueprints i.bp-m-df::after{content:"differs"}
#tab-blueprints i.bp-m-roadmap{background:#f1ebfa;color:#6741ae}#tab-blueprints i.bp-m-roadmap::after{content:"roadmap"}
#tab-blueprints i.bp-m-testaid{background:#eef0f2;color:#414d5c}#tab-blueprints i.bp-m-testaid::after{content:"test aid"}
#tab-blueprints i.bp-m-trim{background:#eef0f2;color:#414d5c}#tab-blueprints i.bp-m-trim::after{content:"trim to target-journey entries"}
#tab-blueprints .bp-ts{list-style:none;margin:0;padding:0;display:flex;flex-wrap:wrap;gap:4px}
#tab-blueprints .bp-t{all:unset;box-sizing:border-box;position:relative;display:inline-flex;align-items:baseline;gap:6px;
padding:3px 7px;border:1px solid #d5dbdb;border-radius:2px;background:#fff;cursor:pointer;font-size:12.5px;line-height:1.3;color:#161d26}
#tab-blueprints .bp-t:hover{background:#f2f8fd;border-color:#9ba7b6}
#tab-blueprints .bp-t:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
#tab-blueprints .bp-t.is-un{border-style:dashed;color:#414d5c;background:#fafafa}
#tab-blueprints .bp-n{font-weight:600}
#tab-blueprints .bp-t .bp-dot{width:6px;height:6px;margin-left:-2px}
#tab-blueprints .bp-blks{display:grid;grid-template-columns:1fr 1fr;gap:12px;align-items:start}
#tab-blueprints .bp-blk{border:1px solid #d5dbdb;border-top:3px solid #006b70;border-radius:2px;background:#fff;padding:10px 12px}
#tab-blueprints .bp-blk-P{border-top-color:#6741ae}
#tab-blueprints .bp-blk h3,#tab-blueprints .bp-gone h3{font-size:16px;margin:0}
#tab-blueprints .bp-blk>p{font-size:12.5px;color:#5f6b7a;margin:1px 0 6px}
#tab-blueprints .bp-g{padding:8px 0 0;border-top:1px solid #e9ebed;margin-top:8px}
#tab-blueprints .bp-g h4{font-size:13px;margin:0 0 6px;color:#16191f}
#tab-blueprints .bp-gc{font-weight:400;color:#5f6b7a;font-size:12.5px;margin-left:2px}
#tab-blueprints .bp-gone{display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;margin:12px 0 0;padding:8px 12px;border:1px dashed #9ba7b6;border-radius:2px;background:#fafafa}
#tab-blueprints .bp-gone h3{font-size:13px;color:#414d5c}
#tab-blueprints .bp-only .bp-ts li:not(.chg){display:none}
#tab-blueprints .bp-plain{font-size:14px;margin:0 0 10px}
#tab-blueprints .bp-dl{display:grid;grid-template-columns:150px minmax(0,1fr);gap:6px 12px;margin:0;font-size:13px}
#tab-blueprints .bp-dl dt{font-weight:700;color:#414d5c}#tab-blueprints .bp-dl dd{margin:0}
@media (max-width:760px){#tab-blueprints .bp-key{margin:0;flex-basis:100%}
#tab-blueprints .bp-blks{grid-template-columns:1fr}
#tab-blueprints .bp-dl{grid-template-columns:1fr;gap:2px}#tab-blueprints .bp-dl dd{margin-bottom:6px}}
"""

if __name__ == "__main__":
    save("blueprints", build())
