"""Generate tabs/editions.html: How it works › Demo vs prod ("AIGP editions: Demo and Prod"). Target design only.

Facts: source/JOURNEYS-MODEL.md (v2-v28), source/RESPONSIBILITY-SPLIT.md, source/BLUEPRINTS-INVENTORY.md section 4 (demo and prod sets),
production/hardening.toml (the profile values), the DVP rows in tabs/console.py and source/AGENTCORE-FACTS.md.
One code path: the editions differ only by hardening.toml values and by which blueprints each set ships.
One row per topic opens a drawer (plain meaning first, then the technical detail, then the blueprints involved, from tabs/blueprints.py).
The header switch tints the matching column.
Run: python3 editions.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import SHORT, WPS, drawer, esc, save, wp_link, wrap  # noqa: E402
from overview import PERSONAS  # noqa: E402

from blueprints import CARDS  # noqa: E402

INTRO = "Demo = the full AIGP on one account, cheap and quick to tear down. Prod = the same AIGP, hardened for real data."
# v24: the only approved demo relaxations; everything else is identical to prod (v23).
# v28: plus one exception, the AIGP agents call their tools directly in the demo.
RELAX = ("guardrails off", "evaluations off", "policy engine LOG_ONLY", "advisory IAM findings report-only", "8 h window", "one shared VPC",
         "shorter retention", "one key per use case without rotation", "KMS signing without the release chain",
         "AIGP agents call tools directly")

# One row per difference (or sameness). Visible: what, demo, prod, one technical line. The drawer: plain meaning first,
# then the demo and prod settings in detail, AWS services, personas, the architecture lane and the work packages that build it.
# (key, what, same, plain, demo, prod, tech, demo detail, prod detail, services, personas, lanes, WPs, blueprint card labels)
ROWS = [
    ("data", "Data", False, "The demo works on real data, not made-up data.",
     "Real data: about ten non-confidential documents", "Real data, classified per use case",
     "The minimal onboarding agent (plan 5.6) is separate; more use cases onboard later.",
     "The onboarding agent reads about ten real documents from a Build-owned, retained S3 bucket through its retrieval tool. Demo data is public or internal non-confidential only; any other classification needs the production profile. More real use cases are onboarded later, on demo or prod (v21).",
     "The same real sources; data classified per use case; evidence from real eval sets and AWS Security Agent.",
     "Amazon S3, Amazon Bedrock Knowledge Bases", ["builder", "controller"], ["build"], ["BLD-5", "X-9"],
     ["rag", "KB template", "real use cases"]),
    ("users", "Users", True, "People sign in to the same pool in both; only the groups differ, and access rules are the same.",
     "The AIGP sign-in pool, demo groups", "The same pool, real groups per spoke",
     "Cognito pool us-west-2_EXAMPLE11; persona and spoke scopes, least privilege, in both.",
     "The existing AIGP Cognito pool (no new pool, v13); demo groups; persona and spoke scopes and least privilege as in prod (v21). The pool is unmanaged through the demo, so a snapshot and a drift check run before every live batch, and np changes to it are Add-only (one np app client, spoke-* groups, the aigp-np resource server).",
     "The same pool with real users; one group per spoke (line of business).",
     "Amazon Cognito", ["admin", "controller"], ["console"], ["X-11", "CON-1", "CON-3"], ["shared-identity", "identity"]),
    ("identity", "Identity", True, "People and agents prove who they are the same way in both.",
     "Sign-in, agent identity, on-behalf-of", "The same",
     "Gateway JWT; AgentCore Identity workload identity; OBO through Token Vault.",
     "Sign-in with the pool's JWT; one Cognito recipe that reads the Region from the token issuer. Each agent has its own Gateway client "
     "(client credentials) and an AgentCore workload identity. Tools that act for a user get on-behalf-of credentials from the AgentCore Identity Token Vault, in the demo too (EXE-3).",
     "The same. Downstream on-behalf-of providers still need certification (ROADMAP R03).",
     "Amazon Cognito, Amazon Bedrock AgentCore Identity", ["admin", "builder", "executor"], ["console"], ["CON-1", "BLD-1", "EXE-1", "EXE-3"],
     ["identity", "service binding", "Gateway client"]),
    ("models", "Models", True, "Agents can only use models the Controller approved, in both.",
     "From the Control catalog: Haiku 5.5, Opus 5.5 fallback", "From the Control catalog: more models and Regions",
     "Models by ARN in the catalog; US cross-Region profiles from us-west-2 (v18).",
     "Primary us.anthropic.claude-haiku-5-5, fallback us.anthropic.claude-opus-5-5, both from the catalog by ARN (v21). "
     "Every model call goes to a Gateway inference target; the runtime role has no bedrock:InvokeModel, so a direct call gets AccessDenied. The fallback is a catalog route: one switch to Opus on throttling or a 5xx, never after a Guardrail block. Embeddings amazon.titan-embed-text-v2:0; vector store S3 Vectors.",
     "The Control catalog by ARN: models, Regions, routing, fallback and quotas per hub and spoke.",
     "Amazon Bedrock, Amazon S3 Vectors", ["controller", "executor"], ["control", "governed"], ["CTL-3"], ["inference", "registry", "routing"]),
    ("gateway", "Gateway path", True, "Every model, tool and agent-to-agent call goes through the shared Gateway.",
     "Every model, tool and A2A call via the Gateway", "The same",
     "No direct call; custom interceptors in both (v28).",
     "Agents call models through Gateway inference targets, tools through Gateway tool targets and other agents (A2A) through Gateway agent targets. That path gives identity, the five budget levels, policy, guardrails, tracing and audit (v23, v24). "
     "Custom interceptors (the Controller's REQUEST and RESPONSE Lambdas by ARN, hub then spoke, chained by AIGP's interceptors and fail closed) are built in the demo too, not a relaxation (v28). "
     "In np this is the AIGP demo Gateway (aigp-np-gw): one Gateway for dev, test and prod, with one target and one Gateway client per stage, and the stage in the override key, budget scope, correlation row and Cedar resource. Kill switches, routing overrides and the bundle head reach it through AWS AppConfig; a poll older than 60 s refuses every call. The one exception to the Gateway path: the AIGP agents in the demo call their tools directly (v28).",
     "The same.",
     "Amazon Bedrock AgentCore Gateway, Amazon Bedrock", ["builder", "executor"], ["governed"], ["EXE-2", "EXE-5"], ["shared-services", "Gateway client", "shared-interceptors"]),
    ("agents", "AIGP agents", False, "The five AIGP helper agents review, suggest and draft in both editions; they never act. Only where they run differs.",
     "In the Console backend, direct tools", "On AgentCore Runtime, Gateway",
     "Strands; read-only role (v28).",
     "Policy Drafting, Contradiction Check, Evidence Review, Deployment Planning and Observability Triage run with the Strands Agents SDK inside the Console API (Lambda backend). "
     "They call their tools directly (the one owner-approved exception to the Gateway rule, for the AIGP agents in the demo). The user's persona and spoke scope are injected into the prompt, "
     "and a read-only, least-privilege IAM role limits what they can reach. Models from the Control catalog through model profiles (Haiku 5.5 primary, Opus 5.5 fallback); prompts are versioned TOML; evaluations off by default.",
     "Hosted on AgentCore Runtime; every model and tool call goes through the shared Gateway. The same catalog models, versioned prompts and never-act rule; evaluations on by default.",
     "Strands Agents SDK, AWS Lambda, Amazon Bedrock AgentCore Runtime, AgentCore Gateway, Amazon Bedrock", ["controller", "builder", "executor"], ["console", "governed"],
     ["X-6", "X-12", "BLD-4"], ["orchestration", "prompts", "inference"]),
    ("mcp", "MCP servers", True, "Agents use tools from MCP servers at two levels: shared ones every allowed spoke can use, and a spoke's own ones. Both are built, approved and called through the Gateway.",
     "Shared (hub) and spoke servers, all Gateway targets", "The same",
     "Shared: hub catalog, E1 target. Spoke: spoke catalog, Execute-spoke target. Per-tool Cedar or Dogwood (v25).",
     "Shared (hub) servers serve every spoke the catalog allows; spoke servers belong to one LoB. "
     "Build: packages the server (hosted on AgentCore Runtime, or an existing endpoint registered), signs it, and proves it through gates, security and IAM analysis; "
     "a platform or shared-services team builds a shared server, the spoke's Builders build a spoke server. "
     "Control: approves it into the hub catalog (shared) or the spoke catalog (spoke additions only, never contradicting the hub), by ARN or endpoint; sets per-tool Cedar or Dogwood policies, "
     "the Registry lifecycle and which spokes or use cases may use it. "
     "Execution: attaches each server as a Gateway target, shared ones once per hub (E1) and spoke ones per spoke (Execute spoke); inbound auth, outbound credentials, the policy-filtered tool list, tracing and budgets come through the Gateway. "
     "Demo relaxations that touch it: evaluations off, advisory IAM findings report-only, policies LOG_ONLY.",
     "The same, plus evaluations in Build, blocking IAM analysis and per-tool policies enforced (ENFORCE).",
     "Amazon Bedrock AgentCore Gateway, AgentCore Runtime, AgentCore Policy, AWS Agent Registry", ["builder", "controller", "executor"], ["build", "control", "governed"],
     ["BLD-1", "CTL-3", "EXE-3"], ["Gateway client", "registry", "policies"]),
    ("kb", "RAG (retrieval tool)", True, "Agents look up company documents by calling a retrieval tool, the same way they call any other tool.",
     "A retrieval tool, a Gateway target", "The same",
     "Tool-level only: no separate RAG or KB layer (v25).",
     "Build: packages the retrieval tool and its index config (for example embeddings amazon.titan-embed-text-v2:0 and S3 Vectors), with real data. "
     "Control: approves the tool and its data classification in the catalog. "
     "Execution: attaches it as a Gateway target; each retrieval is a governed tool call (identity, policy, budget, tracing).",
     "The same, with prod data sources and the prod key and retention settings.",
     "Amazon Bedrock AgentCore Gateway, Amazon Bedrock Knowledge Bases or another index, Amazon S3 Vectors", ["builder", "controller", "executor"], ["build", "control", "governed"],
     ["CTL-3", "BLD-1", "EXE-3", "BLD-5"], ["rag", "KB template"]),
    ("guardrails", "Guardrails", False, "Filters for harmful content, personal data and prompt attacks.",
     "Off by default", "On by default",
     "Bedrock Guardrails at hub and spoke; Control can turn them on (v21).",
     "Off by default. The Controller can turn them on per hub or spoke.",
     "On by default on every model route: content filters, denied topics, PII, prompt attack, contextual grounding; numbered versions.",
     "Amazon Bedrock Guardrails", ["controller", "executor", "builder"], ["control"], ["CTL-9", "EXE-5"], ["guardrails"]),
    ("policies", "Gateway policies", False, "Rules on each request: in the demo they only log what they would stop.",
     "Log only", "Enforced: a breaking request is stopped",
     "AgentCore Policy engine LOG_ONLY vs ENFORCE; Cedar and Dogwood.",
     "Hub and spoke Cedar and Dogwood policies in LOG_ONLY mode: every decision is logged, nothing is denied by them.",
     "The same policies in ENFORCE mode. Interceptors still fail closed.",
     "Amazon Bedrock AgentCore Gateway, AgentCore Policy", ["controller", "executor"], ["governed"], ["CTL-5", "EXE-2"],
     ["policies", "shared-services"]),
    ("iam", "Access checks", False, "Checks that no use case gets more access than it needs.",
     "Denied actions block; advisory findings report only", "Blocking",
     "IAM Access Analyzer: validation, custom checks, unused and external access.",
     "The checks run on every Build candidate and Execution plan. Validation errors, a hub-denied action (CheckAccessNotGranted) and a kit or stage role without the Control permissions boundary block, as in prod. The advisory findings (unused, external and new access) are report-only; the IAM Review agent explains them.",
     "The same checks block: policy validation, custom checks (CheckNoNewAccess, CheckAccessNotGranted) and unused or external access.",
     "AWS IAM Access Analyzer", ["builder", "executor"], ["build"], ["X-2", "BLD-1", "EXE-1", "BLD-4", "EXE-3"], ["iam"]),
    ("window", "Onboarding window", False, "Time each stage has to approve, apply and check a change; fixing an error does not restart the clock.",
     "8 hours", "4 hours",
     "One value per stage, 1–8 h per hub; spokes only shorten (v16, v21).",
     "8 hours by default (the top of the range). A failed step does not use up the window; on expiry, one click re-approves the same digest.",
     "4 hours by default. The flow uses machine credentials, so human sign-in tokens stay short.",
     "AWS Step Functions, AWS KMS", ["executor"], ["onboard"], ["EXE-1"], ["service binding", "deployment"]),
    ("cicd", "CI (Build) and CD (Execution)", True, "Control sets one list of release steps for everyone. Spokes can add or tighten steps, never remove them.",
     "Hub baseline from Control; spokes add or tighten", "The same",
     "Control sets the CI/CD baseline at the hub; spokes add or tighten, never remove (v26). The demo only relaxes evals, IAM blocking and signing extras (v24).",
     "Control sets the baseline at the hub: CI gates, package and sign; CD stages, flow steps, promotion, rollback and retirement rules. Spokes add or tighten, never remove; the deterministic contradiction check refuses a removed or weakened hub step. "
     "Build runs the resolved CI and Execution runs the resolved CD. Approved demo relaxations apply: evaluations off, advisory IAM findings report-only, KMS signing without the release chain.",
     "The same baseline and rules, with every required gate blocking and the full release chain.",
     "AWS AppConfig, AWS CodeBuild, AWS Step Functions, AWS IAM Access Analyzer, AWS KMS", ["builder", "executor", "controller"], ["build", "exec"],
     ["BLD-2", "BLD-1", "EXE-1", "CTL-3"], ["ci", "cd", "deployment"]),
    ("stages", "Stages and approval", True, "Every change is tried in test, and a second person approves it.",
     "dev → test → prod, a second Executor approves", "The same",
     "Per-stage flow; deployment gate; approver is not the preparer.",
     "dev → test → prod in one account and on one Gateway (one target and client per stage, so pausing dev leaves prod answering); one run per stage with the same signed digest; the deployment gate checks every plan; a second Executor approves the promotion (v23).",
     "dev → test → prod in one account; one run per stage with the same signed digest; the Executor approves the promotion to prod.",
     "AWS Step Functions, AWS CloudFormation", ["executor", "controller"], ["exec"], ["EXE-1", "EXE-4"], ["cd", "deployment"]),
    ("budgets", "Budgets", True, "Spending is capped at five levels in both; only the amounts differ.",
     "Account, LoB, use case, agent, session", "The same five levels, larger amounts",
     "Session: budget hold plus Dogwood sum; agent: by workload identity (v22).",
     "Account → line of business → use case → agent → single session. Session limits use the AIGP budget hold and a Dogwood sum session policy; "
     "agent limits are keyed on workload identity. All five holds are written in one DynamoDB transaction, so every level holds or none does (CTL-7). Budget Actions in MANUAL approval in the shared np account.",
     "The same five levels with prod amounts; each has its breach action: warn, throttle or refuse.",
     "AWS Budgets, Amazon Bedrock AgentCore Gateway", ["controller", "executor"], ["control"], ["CTL-7", "EXE-7"], ["finops", "policies"]),
    ("cost", "Cost attribution", True, "Every cost is traced to a use case and owner, in both.",
     "Cost tags on every resource", "The same",
     "Tags: application, use case, environment, owner, cost centre; untagged refused.",
     "The kit tags every use-case resource; the gate refuses untagged ones; unmatched spend goes to Unallocated.",
     "The same, reconciled with CUR 2.0 and shown in Execute cost view.",
     "AWS Cost Explorer, AWS Data Exports (CUR 2.0)", ["builder", "executor"], ["observe"], ["BLD-1", "OBS-1"], ["finops", "deployment"]),
    ("tracing", "Tracing", True, "One request can be followed end to end, across every hop.",
     "Full traces, AWS console links", "The same",
     "CloudWatch, X-Ray, AgentCore Observability; Omni later.",
     "The Gateway reads traceparent strictly and uses the real trace ID. Gateway, interceptor and Lambda traces are on in X-Ray, "
     "CloudWatch and AgentCore Observability from the first np deploy (v19), wired into the approved central sinks with LoB and use-case filters (v23). "
     "Observations are written after the answer, through a stream or queue with retries and a dead-letter alarm (EXE-2). The Console's links click through to CloudWatch (Logs Insights, metrics), X-Ray (traces) and AgentCore Observability (v28). CloudWatch Omni is on the roadmap.",
     "The same links and the same asynchronous observation writes, sized for load (EXE-7). CloudWatch Omni is on the roadmap.",
     "AWS X-Ray, Amazon CloudWatch, AgentCore Observability", ["executor", "builder"], ["observe", "governed"], ["EXE-2", "OBS-1", "OBS-2", "EXE-7"],
     ["observability", "Gateway client", "shared-interceptors"]),
    ("evals", "Evaluations", False, "Quality tests a use case must pass before it goes live; the demo skips them by default.",
     "Off by default", "On by default: required tests and live scores",
     "Mandatory set from the Control catalog; online AgentCore Evaluations (v24).",
     "Off by default (an approved relaxation, v24). The Controller can turn them on; then Build runs them in CI as in prod.",
     "On by default. Control sets the mandatory evaluations; Build runs them in CI and the results are evidence. Online AgentCore Evaluations scores and drift show in Execute view.",
     "Amazon Bedrock AgentCore Evaluations", ["controller", "builder", "executor"], ["build"], ["CTL-3", "BLD-2", "OBS-2"], ["evaluation", "ci"]),
    ("memory", "Memory", False, "How long an agent remembers earlier conversations.",
     "Short-term, kept 7 days", "Kept 7 to 365 days, as the hub sets",
     "AgentCore Memory; hub rules: namespace, retention, key.",
     "The same hub memory rules as prod (namespace, IAM conditions, the use case's key); only the retention is shorter: events expire after 7 days (v23).",
     "Hub memory rules (namespace, IAM conditions, 7–365 days, required key); the Builder may only add strategies.",
     "Amazon Bedrock AgentCore Memory, AWS KMS", ["controller", "builder"], ["control"], ["CTL-8", "BLD-1"], ["memory"]),
    ("secrets", "Keys and secrets", False, "Data is encrypted and passwords are never in code, in both; the demo uses fewer keys and does not rotate them.",
     "One key per use case, no rotation", "Same key, rotation on",
     "Customer-managed KMS keys; Secrets Manager; the gate's key check in both (v24).",
     "One customer-managed KMS key per use case for data, memory and logs. KMS key rotation and Secrets Manager rotation are off. "
     "Secrets are still resolved at runtime from Secrets Manager (Gitleaks in CI), everything is encrypted and the deployment gate refuses unencrypted or wrongly keyed resources (v24).",
     "The same key, with KMS key rotation and Secrets Manager rotation on. Encryption and the gate's key check are the same.",
     "AWS Secrets Manager, AWS KMS", ["builder", "controller"], ["build"], ["BLD-1", "CTL-6"], ["config", "service binding"]),
    ("network", "Network", False, "In the demo all use cases share one private network; in prod each is walled off.",
     "One shared network", "Its own isolated network per use case",
     "One shared VPC (v15) vs VPC, PrivateLink, Network Firewall per use case.",
     "One shared VPC in one account (us-west-2) for every use case.",
     "An isolated network per use case: its own VPC, PrivateLink endpoints and AWS Network Firewall rules.",
     "Amazon VPC, AWS PrivateLink, AWS Network Firewall", ["executor"], ["exec"], ["X-5", "EXE-8"], ["AgentCore Runtime"]),
    ("release", "Release and signing", False, "Kits and rules carry a digital seal in both; prod adds the full record of how each release was built.",
     "KMS-signed, checked by the gate", "The full signed release chain",
     "Demo: KMS signature only; prod adds SLSA provenance, SBOM, Object Lock, attestation (v24).",
     "The kit and the bundles are KMS-signed and the deployment gate verifies the signature. There is no SBOM, SLSA provenance, S3 Object Lock or release attestation (an approved relaxation, v24).",
     "One command builds, signs and publishes; bundles and kits are KMS-signed with DSSE/SLSA provenance, an SBOM, a release attestation, ECR tag immutability and S3 Object Lock.",
     "AWS KMS, AWS CodeArtifact, Amazon ECR", ["controller", "builder", "executor"], ["release"], ["X-10", "CTL-1", "X-4"], ["release", "cd", "testing"]),
    ("logs", "Logs and stored data", False, "Prod keeps logs longer, a tamper-proof copy and its data; the demo can be removed with one command.",
     "Logs 7 days; data deleted at teardown", "Logs 30 days and a locked archive; data kept",
     "LogRetentionDays 7 vs 30; Object Lock; PITR, versioning, deletion protection.",
     "Logs kept 7 days (the profile banner says so). One guarded command deletes every demo stack and its data; the shared Gateway and identity are never touched.",
     "Logs kept 30 days, then in the S3 audit archive with Object Lock. Data retained: DynamoDB point-in-time recovery, S3 versioning and table deletion protection on. No teardown command.",
     "Amazon CloudWatch Logs, Amazon S3, Amazon DynamoDB, AWS CloudFormation", ["executor", "admin"], ["observe", "admin"],
     ["CTL-6", "OBS-2", "X-5", "SIM-4"], ["observability", "deployment", "host tools"]),
]
LANE_TXT = {"build": "Build lane", "exec": "Execution lane", "console": "Console lane", "control": "Control lane", "governed": "Governed request lane",
            "release": "Release lane", "onboard": "Onboarding lane", "observe": "Observability lane", "admin": "Admin lane"}

NAME = {p[0]: p[1] for p in PERSONAS}
assert 15 <= len(ROWS) <= 24 and len({r[0] for r in ROWS}) == len(ROWS), "15-24 rows, unique keys"
assert all(b in CARDS for r in ROWS for b in r[13]), [b for r in ROWS for b in r[13] if b not in CARDS]
assert all(w in WPS for r in ROWS for w in r[12]) and all(p in NAME for r in ROWS for p in r[10]) and all(l in LANE_TXT for r in ROWS for l in r[11])  # noqa: E741


def row(r):
    key, what, same, _plain, demo, prod, tech = r[:7]
    tag = '<span class="ed-same">same</span>' if same else ""
    return (f'<li><button type="button" class="ed-r{" is-same" if same else ""}" data-drawer="ed-x-{key}" aria-label="{esc(what)}: demo {esc(demo)}; prod {esc(prod)}. Open details">'
            f'<span class="ed-w">{esc(what)}{tag}</span><span class="ed-d"><span class="ed-lab">Demo</span>{esc(demo)}</span>'
            f'<span class="ed-p"><span class="ed-lab">Prod</span>{esc(prod)}</span>'
            f'<span class="ed-tech"><span class="ed-lab">Technical</span>{esc(tech)}</span></button></li>')


def row_drawer(r):
    key, what, same, plain, _d, _p, _t, dd, pd, svc, pers, lanes, wps, bps = r
    pl = " · ".join(f'<a href="#personas/{p}/journey">{esc(NAME[p])} journey</a>' for p in pers)
    ax = " ".join(f'<button type="button" class="pp-ax" data-ax-lane="{l}">{LANE_TXT[l]} ↗</button>' for l in lanes)  # noqa: E741
    wl = " · ".join(f"{wp_link(w)} {esc(SHORT.get(w, ''))}" for w in wps)
    body = (f'<p class="ed-plain">{esc(plain)}{" Same in both editions." if same else ""}</p><h4 class="ed-th">Technical</h4><dl class="ed-dl">'
            f'<dt>Demo</dt><dd>{esc(dd)}</dd><dt>Prod</dt><dd>{esc(pd)}</dd><dt>AWS services</dt><dd>{esc(svc)}</dd>'
            f'<dt>Blueprints</dt><dd>{esc(", ".join(bps))} (<a href="#how/blueprints">Blueprints view</a>)</dd><dt>Personas</dt><dd>{pl}</dd><dt>Architecture</dt><dd>{ax}</dd><dt>Built by</dt><dd>{wl} '
            f'(<a href="#decide/plan">Implementation plan</a>)</dd></dl>')
    return drawer(f"ed-x-{key}", f"{what}: demo vs prod", body)


def build():
    head = ('<div class="ed-hdr" aria-hidden="true"><span>What</span><span class="ed-d">Demo</span><span class="ed-p">Prod</span><span>Technical</span></div>')
    body = (f'<h2>AIGP editions: Demo and Prod</h2><p class="lede pp-lead">{esc(INTRO)}</p>'
            f'<p class="ed-relax"><b>Approved demo relaxations:</b> {esc("; ".join(RELAX))}. Everything else is the same as prod.</p>'
            f'<p class="ed-hint">Select a row for details.</p>'
            f'<div class="ed-tbl">{head}<ul class="ed-l" aria-label="Demo vs prod, one row per topic">{"".join(row(r) for r in ROWS)}</ul></div>'
            '<p class="ed-more"><a href="#how/blueprints">Which blueprints each edition uses →</a></p>'
            + "".join(row_drawer(r) for r in ROWS))
    return wrap("editions", body, CSS, "")


# The header switch sets html[data-profile] (demo | production); the matching column is highlighted.
CSS = """
#tab-editions .ed-relax{font-size:13px;margin:0 0 8px;padding:6px 10px;border-left:3px solid #8d6605;background:#fffce6}
#tab-editions .ed-hint{font-size:13px;color:#414d5c;margin:0 0 8px}
#tab-editions .ed-tbl{border:1px solid #d5dbdb;border-radius:8px;overflow:hidden}
#tab-editions .ed-hdr,#tab-editions .ed-r{display:grid;grid-template-columns:170px minmax(0,1fr) minmax(0,1fr) minmax(0,1.25fr);gap:0 14px;padding:7px 14px}
#tab-editions .ed-hdr{font-size:12px;font-weight:700;color:#414d5c;background:#fafafa;border-bottom:1px solid #d5dbdb}
#tab-editions .ed-l{list-style:none;margin:0;padding:0}
#tab-editions .ed-l li+li{border-top:1px solid #eaeded}
#tab-editions .ed-r{all:unset;box-sizing:border-box;display:grid;grid-template-columns:170px minmax(0,1fr) minmax(0,1fr) minmax(0,1.25fr);gap:1px 14px;padding:6px 14px;width:100%;cursor:pointer;font-size:13.5px;line-height:1.35;color:#161d26}
#tab-editions .ed-r:hover{background:#f2f8fd}
#tab-editions .ed-r:focus-visible{outline:3px solid #0972d3;outline-offset:-3px}
#tab-editions .ed-w{font-weight:700}
#tab-editions .ed-r.is-same .ed-d,#tab-editions .ed-r.is-same .ed-p{color:#414d5c}
#tab-editions .ed-same{display:inline-block;margin-left:6px;font-size:11px;font-weight:600;padding:0 6px;border-radius:9px;border:1px solid #d5dbdb;background:#f2f3f3;color:#414d5c;vertical-align:1px}
#tab-editions .ed-tech{font-size:12px;color:#5f6b7a}
#tab-editions .ed-lab{display:none}
#tab-editions .ed-more{margin:12px 0 0}
#tab-editions .ed-plain{font-size:14px;margin:0 0 10px}
#tab-editions .ed-th{font-size:13px;margin:8px 0 4px;color:#414d5c}
#tab-editions .ed-dl{display:grid;grid-template-columns:110px minmax(0,1fr);gap:6px 12px;margin:0;font-size:13px}
#tab-editions .ed-dl dt{font-weight:700;color:#414d5c}#tab-editions .ed-dl dd{margin:0}
/* the header Demo/Production switch tints the matching column */
html[data-profile=demo] #tab-editions .ed-tbl .ed-d,html[data-profile=production] #tab-editions .ed-tbl .ed-p{font-weight:600}
html[data-profile=demo] #tab-editions .ed-hdr .ed-d::after,html[data-profile=production] #tab-editions .ed-hdr .ed-p::after{content:" · selected";font-weight:400}
/* narrow screens: each row stacks: what, then Demo, then Prod, then the technical line */
@media (max-width:1000px){#tab-editions .ed-hdr{display:none}#tab-editions .ed-r{grid-template-columns:1fr;gap:3px}
#tab-editions .ed-lab{display:inline-block;min-width:42px;font-weight:700;font-size:12px;color:#5f6b7a;margin-right:6px}}
/* phones: the technical line stays in the drawer, so the stacked table fits */
@media (max-width:760px){#tab-editions .ed-tech{display:none}}
"""

if __name__ == "__main__":
    save("editions", build())
