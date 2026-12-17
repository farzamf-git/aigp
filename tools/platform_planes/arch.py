"""Write the Architecture tab fragment from the code inventory in source/architecture-inventory.md.

Usage: python3 arch.py OUT.html
Solid boxes: provisioned by an AIGP template. Dashed: adopter-provisioned or optional.
"""
import html
import sys

W = 1200
INK, MU, BD = "#232f3e", "#414d5c", "#d5dbdb"
COL = {"ctl": "#6741ae", "bld": "#006b70", "exe": "#9f4c08", "id": "#d91515", "edge": "#8c4fff",
       "data": "#3b48cc", "gov": "#7d8998", "gw": "#e7157b", "rel": "#037f0c", "opt": "#687078"}
out = []


def esc(s):
    return html.escape(s, quote=True)


def box(x, y, w, h, title, lines=(), color=INK, dashed=False, fill="#fff", num=None, tsize=12):
    dash = ' stroke-dasharray="5 4"' if dashed else ""
    out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" stroke="{color}" stroke-width="1.5"{dash}/>')
    out.append(f'<rect x="{x}" y="{y}" width="4" height="{h}" rx="2" fill="{color}"/>')
    out.append(f'<text x="{x + 12}" y="{y + 17}" font-size="{tsize}" font-weight="700">{esc(title)}</text>')
    for i, l in enumerate(lines):  # noqa: E741
        out.append(f'<text x="{x + 12}" y="{y + 33 + i * 14}" font-size="10.5" fill="{MU}">{esc(l)}</text>')
    if num:
        out.append(f'<circle cx="{x + w - 12}" cy="{y + 12}" r="9" fill="{INK}"/><text x="{x + w - 12}" y="{y + 16}" font-size="10" font-weight="700" fill="#fff" text-anchor="middle">{num}</text>')


def band(y, h, label, sub=""):
    out.append(f'<rect x="8" y="{y}" width="{W - 16}" height="{h}" rx="10" fill="#f7f8f8" stroke="{BD}"/>')
    out.append(f'<text x="22" y="{y + 18}" font-size="12" font-weight="700" fill="{MU}">{esc(label.upper())}</text>')
    if sub:
        out.append(f'<text x="{W - 22}" y="{y + 18}" font-size="10.5" fill="{MU}" text-anchor="end">{esc(sub)}</text>')


def arrow(x1, y1, x2, y2, label="", color="#687078", dashed=False, marker="ah", lx=None, ly=None):
    dash = ' stroke-dasharray="5 4"' if dashed else ""
    out.append(f'<path d="M{x1},{y1} L{x2},{y2}" stroke="{color}" stroke-width="1.5" fill="none" marker-end="url(#{marker})"{dash}/>')
    if label:
        lx = (x1 + x2) / 2 + 4 if lx is None else lx
        ly = (y1 + y2) / 2 - 3 if ly is None else ly
        out.append(f'<text x="{lx}" y="{ly}" font-size="10" fill="{color}" class="lab">{esc(label)}</text>')


# 1. People and clients
band(10, 70, "People and clients")
box(24, 34, 560, 38, "People in the Console: 5 personas", color=INK)
box(616, 34, 560, 38, "Use-case agents and clients (adopter code, outside AIGP)", color=COL["opt"], dashed=True)

# 2. Edge and identity
band(92, 96, "Edge and identity", "console.yaml · shared-identity.yaml")
box(24, 116, 250, 64, "CloudFront", ["CloudFront Function rewrites SPA routes", "optional WAF (HasWebAcl)"], COL["edge"], num="1")
box(290, 116, 170, 40, "S3 web bucket", ["static SPA, private via OAC"], COL["data"])
box(476, 116, 250, 64, "API Gateway HTTP API", ["JWT authorizer: issuer, audience,", "required OAuth scope on v1/*"], COL["edge"], num="3")
box(742, 116, 434, 64, "Amazon Cognito", ["Built-in Console pool (CreateCognito) or the shared AIGP pool.", "Groups console-* / aigp-console-* · per-use-case machine clients"], COL["id"], num="2")
arrow(150, 72, 150, 116)
arrow(274, 140, 290, 140)
arrow(274, 170, 476, 170, "v1/*", lx=360, ly=167)
arrow(840, 72, 840, 116, "client_credentials token", lx=846, ly=96)
out.append('<path d="M584,58 H600 V104 H770 V116" stroke="#687078" stroke-width="1.5" fill="none" marker-end="url(#ah)"/>')
out.append('<text x="606" y="100" font-size="10" fill="#687078" class="lab">sign in (OIDC + PKCE)</text>')

# 3. Console
band(200, 250, "AIGP Console", "console.yaml (SAM) · React 19 + Cloudscape web · FastAPI API on Lambda")
box(24, 224, 300, 92, "Console web (4 nav groups)", ["Start and inspect: Overview, Dashboards", "Govern and build: Control, Onboarding,", "  Catalogue, Build", "Operate: Execute, Durable workflows,", "  Observability, Human review · Library: Releases"], COL["edge"])
box(340, 224, 300, 92, "Console API Lambda (132 paths)", ["/v1/control · /v1/build · /v1/execute", "/v1/onboarding (57 ops, largest group)", "/v1/marketplace · /v1/operations · /v1/releases", "role → actions, group → scopes,", "optional Verified Permissions (HasAvpPolicyStore)"], COL["edge"], num="4")
arrow(601, 180, 560, 224)
box(656, 224, 254, 92, "Commands", ["EventBridge bus (ci, promotion, review,", "  execution, onboarding .requested)", "→ SQS work queue + DLQ (KMS)", "→ worker Lambda (900 s, 1 at a time)"], COL["exe"], num="5")
arrow(640, 270, 656, 270)
box(926, 224, 250, 92, "Worker effects", ["CloudFormation change sets", "KMS sign/verify candidates and approvals", "Default: reference adoption only", "(SSM marker + SQS data path)"], COL["exe"])
arrow(910, 270, 926, 270)
# workspaces
out.append(f'<text x="24" y="338" font-size="11" font-weight="700" fill="{MU}">Console workspaces (the "planes" in this document)</text>')
box(24, 346, 280, 92, "Control", ["Versioned control profiles: draft, narrow", "check, simulate, impact, activate, roll back", "core/control_profiles.py · /v1/control/*", "Publishes the signed hub and spoke", "bundles to Build and Execution"], COL["ctl"])
box(320, 346, 280, 92, "Build", ["Systems, bind controls, test, validate,", "CI runs, candidate signed with the", "candidate KMS key, submit to Control", "sdk/delivery ci + development · sdk/testing", "Onboarding and catalogue sit beside it"], COL["bld"])
box(616, 346, 280, 92, "Execution", ["Deployment review → approve exact plan", "(approval KMS key) → execute → promote", "sdk/delivery deployment, cd, iam", "Consumes the exact candidate,", "never rebuilds it"], COL["exe"])
box(912, 346, 264, 92, "Console state", ["DynamoDB state table (KMS, PITR = profile)", "S3 manifest bucket (versioning always on)", "KMS: data, candidate, approval keys", "Secrets Manager onboarding cursor", "CloudWatch logs + 4 alarms"], COL["data"])
arrow(304, 392, 320, 392, color=COL["ctl"])
arrow(600, 392, 616, 392, "approved release", color=COL["bld"], lx=576, ly=384)
arrow(164, 438, 164, 470, "signed bundle: policies · limits", color=COL["ctl"], lx=170, ly=458)

# 4. Shared governed Gateway
band(462, 228, "Shared governed Gateway", "shared-services.yaml · shared-interceptors.yaml · shared-gateway-execution-role.yaml")
out.append(f'<text x="24" y="500" font-size="10.5" fill="{MU}">Use-case clients call with a Cognito machine token (2). The signed Control bundle sets the policies and limits on this path.</text>')
box(24, 508, 180, 86, "AgentCore Gateway", ["MCP · CUSTOM_JWT authorizer:", "allowed clients, aigp-gateway/", "invoke, token_use=access", "Off by default (EnableGateway)"], COL["gw"], num="6")
box(220, 508, 230, 86, "Request interceptor", ["re-verify machine token, scopes", "closed MCP envelope, approved tool +", "argument schema, replay claim,", "FinOps reservation, else ADMISSION_DENIED"], COL["gw"], num="7")
box(466, 508, 200, 86, "AgentCore Policy Engine", ["Cedar, mode ENFORCE", "no implicit tool permits", "runs after the request", "interceptor (AWS docs)"], COL["ctl"], num="8")
box(682, 508, 210, 86, "Gateway targets", ["types: api, mcp, runtime, inference", "which targets exist is adopter data", "(not in AIGP templates)"], COL["opt"], dashed=True, num="9")
box(908, 508, 268, 86, "Response interceptor", ["settle in the ledger, else 503", "  SETTLEMENT_UNAVAILABLE", "write cost, metric, trace to observations", "filter tools/list to approved tools"], COL["gw"], num="10")
arrow(204, 550, 220, 550)
arrow(450, 550, 466, 550)
arrow(666, 550, 682, 550)
arrow(892, 550, 908, 550)
box(24, 606, 260, 76, "Routing table (shared)", ["aigp-shared-gateway-request-routing", "replay claim + route record", "deletion protection on, always Retain"], COL["data"])
box(300, 606, 300, 76, "Reconciler (EventBridge, every 5 min)", ["conservative settle of expired holds:", "charges the reservation in full,", "never releases it"], COL["gw"])
box(616, 606, 560, 76, "Per-use-case binding (application-service-binding.yaml, one stack per use case)", ["Cognito machine client · KMS source signing key · Secrets (attribution, machine client)", "DynamoDB: budget ledger · gateway correlation · observations (read by Console dashboards)", "Demo/production parameters: deletion policy, PITR, table deletion protection"], COL["data"])
arrow(335, 594, 300, 606)
arrow(1040, 594, 1040, 606)
arrow(616, 640, 600, 640)

# 5. SDKs
band(702, 100, "AIGP SDKs (27 capabilities in 5 domains + testing)", "sdk/runtime · sdk/delivery · sdk/testing · catalogue in core/capabilities.py")
doms = [
    ("Shared", "contracts, config, AWS, identity,|observability, context, prompts", COL["id"]),
    ("Governance", "policies (Cedar), guardrails, HITL,|evaluation, health, FinOps", COL["gov"]),
    ("Execution", "runtime, inference, orchestration,|durable, memory, cache, RAG", COL["exe"]),
    ("Control plane (SDK name)", "Gateway, Registry, Routing|(not the Console Control)", COL["gw"]),
    ("Delivery", "deployment, IAM, CI, CD,|development generator, CLIs", COL["bld"]),
    ("Testing", "certification, evidence, lifecycle,|publication, replay, live probes", COL["rel"]),
]
bw = (W - 48 - 5 * 12) / 6
for i, (n, d, c) in enumerate(doms):
    box(24 + i * (bw + 12), 726, bw, 64, n, d.split("|"), c)
# 6. Around the platform
band(814, 150, "Around the platform")
box(24, 838, 380, 118, "Release supply chain (codeartifact.yaml)", ["tools/local_ci.py gate on one clean commit", "→ packaging: 3 wheels + sdists, SHA256SUMS, SBOM", "→ candidate signed by KMS release key", "→ CodeArtifact staging → release repo → verify", "→ receipts + attestations in blueprints/release (0.4.4)"], COL["rel"])
box(420, 838, 380, 118, "Adopter-provisioned through SDK adapters", ["AgentCore Runtime, Memory, Identity", "  (workload identities, credential providers)", "Gateway targets · Agent Registry records", "Bedrock models and Guardrails", "Caches: DynamoDB, Valkey, OpenSearch", "No AIGP template creates these"], COL["opt"], dashed=True)
box(816, 838, 360, 118, "Optional", ["Temporal production: ECS + Multi-AZ RDS + VPC", "Temporal validation: one-off EC2 per check", "RAG: Bedrock Knowledge Base template"], COL["opt"], dashed=True)

svg = (
    f'<figure><svg viewBox="0 0 {W} 972" role="img" class="arch" aria-labelledby="arch-t arch-d">'
    '<title id="arch-t">AIGP architecture from the code</title>'
    '<desc id="arch-d">Six bands: people and clients; edge and identity; the Console with workspaces and state; '
    "the shared governed Gateway with interceptors, policy engine, reconciler and per-use-case binding; "
    "the SDK domains; and the release chain, adopter-provisioned and optional services.</desc>"
    + "".join(out)
    + "</svg></figure>"
)

legend = (
    '<p class="cap">Solid box: provisioned by an AIGP template. Dashed box: adopter-provisioned or optional. '
    'Numbers follow the request paths below. Evidence: code inventory of 2 November 2026 '
    '(templates, <code>core/capabilities.py</code>, Console routes); nothing was checked against a live AWS account.</p>'
)

note = (
    '<div class="callout"><b>Two meanings of “plane”.</b> In this document, Control, Build and Execution are the Console '
    "workspaces. In the SDK, the package <code>control_plane</code> is the Gateway, Registry and Routing. "
    "Evaluations belong to Governance, not Control.</div>"
)


def table(caption, head, rows, cls=""):
    th = "".join(f'<th scope="col">{h}</th>' for h in head)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="tw"><table class="{cls}"><caption>{caption}</caption><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>'


paths = table(
    "Four paths through the platform",
    ["Path", "Steps"],
    [
        ["<b>Console user</b> (steps 25–30)", "Browser → CloudFront (SPA from S3) → Cognito sign-in → HTTP API JWT check → Console API → EventBridge → SQS → worker → CloudFormation change set → projection back to DynamoDB."],
        ["<b>Governed request</b> (steps 31–37)", "Use-case client gets a Cognito machine token → Gateway JWT check → request interceptor (identity, envelope, tool and arguments, replay claim, budget reservation) → Cedar ENFORCE → target → response interceptor (settle, project cost/metric/trace, filter <code>tools/list</code>). Reconciler every 5 min settles expired holds in full."],
        ["<b>Onboarding</b>", "Allocate application and environment → source manifest and artifacts → validate → compile → plan → approve (demo: unsigned digest; production: KMS) → apply via EventBridge → SQS → worker → read-back."],
        ["<b>Release</b>", "<code>tools/local_ci.py</code> → packaging certification → KMS-signed candidate → CodeArtifact staging → release → verify → receipts and attestations. Application CD promotion runs from <code>/v1/execute/promotions</code> through the worker."],
    ],
)

roles = table(
    "Personas and their Console groups",
    ["Built-in pool", "Shared AIGP pool", "Actions", "Persona"],
    [
        ["<code>console-admin</code>", "<code>aigp-console-admin</code>", "governance and retention manage; control read, draft, simulate, activate; fleet, releases, evidence: read", "Control"],
        ["<code>console-builder</code>", "<code>aigp-console-builder</code>", "governance read; build read, edit, test, submit CI, nominate; releases, evidence: read", "Build"],
        ["<code>console-operator</code>", "<code>aigp-console-operator</code>", "execute read, prepare, approve, promote, retire, resilience; HITL decide; findings raise; temporal and onboarding read; fleet, releases, evidence: read", "Execute (the old Execute reads are merged in)"],
        ["<code>console-identity-admin</code>", "<code>console-identity-admin</code> (np keeps the <code>console-</code> names)", "identity read and manage; settings read and manage; retention manage", "Owner (platform)"],
        ["<code>console-superuser</code>", "<code>console-superuser</code> (np keeps the <code>console-</code> names)", "every read action plus the Owner's identity, settings and retention actions", "Super user"],
        ["–", "<code>aigp-console-sandbox-operator</code>", "external mapping only", "–"],
    ],
)

tpl = table(
    "Templates and what they create",
    ["Template", "Creates", "Demo vs production"],
    [
        ["<code>console.yaml</code>", "CloudFront, S3 (web, manifests), HTTP API, API and worker Lambdas, DynamoDB state, EventBridge, SQS + DLQ, 3 KMS keys, Secrets, logs, alarms; Cognito pool when <code>CreateCognito</code>", "deletion policy, PITR, bucket versioning, log retention, hardening mode"],
        ["<code>shared-identity.yaml</code>", "Browser client, resource server, 6 groups in an existing pool", "–"],
        ["<code>shared-services.yaml</code>", "Gateway resource server, routing table, Policy Engine, Gateway (conditional, staged: disabled → bootstrap → final)", "PITR only; always Retain"],
        ["<code>shared-interceptors.yaml</code>", "Request, response and reconcile Lambdas with pinned versions; 5-minute schedule", "log retention"],
        ["<code>shared-gateway-execution-role.yaml</code>", "Gateway role: policy engine, KMS, invoke only the pinned interceptors in final stage", "–"],
        ["<code>application-service-binding.yaml</code>", "Per use case: machine client, signing key, secrets, ledger, correlation and observations tables", "deletion policy, PITR, table deletion protection"],
        ["<code>application-layer.yaml</code>", "Adopter adapter Lambda layer, pinned by version and sha256", "–"],
        ["<code>coordination-read-verifier.yaml</code>", "Private fixed-version Cognito metadata verifier", "deletion policy, log retention"],
        ["<code>temporal-production.yaml</code>", "VPC, ECS, Multi-AZ RDS, internal load balancer", "production | staging"],
        ["<code>temporal-validation.yaml</code>", "One-off EC2 for validation", "temporary"],
        ["<code>delivery/codeartifact.yaml</code>", "CodeArtifact domain and repos, KMS signing, publisher/promoter/reader roles, CloudTrail audit", "–"],
        ["<code>rag/managed-knowledge-base.yaml</code>", "Bedrock Knowledge Base, data source, S3, KMS", "optional"],
    ],
)

corr = table(
    "Corrections to the 30 October figure",
    ["Was", "Now"],
    [
        ["Console has an “Operations” workspace", "No such workspace: 11 screens in 4 navigation groups"],
        ["Control = profiles · gates · evaluations", "Evaluations are Governance; Control is versioned control profiles"],
        ["Governance not shown", "Policies, guardrails, HITL, evaluation, health and FinOps shown as one SDK domain"],
        ["Registry and Routing missing", "Shown under the SDK control plane with the Gateway"],
        ["No identity, Console infra, binding stacks, release chain or Temporal", "All shown, with conditions"],
        ["Gateway shown as always on", "Conditional (<code>EnableGateway</code>), staged; interceptors only in the final stage"],
        ["Cedar policy engine not shown", "AgentCore Policy Engine, mode ENFORCE"],
        ["Execution → Gateway → data → models as one chain", "Agents call the Gateway; the runtime reaches models, memory and RAG through SDK providers"],
        ["<code>sdk/testing</code> holds evaluation", "It holds certification, evidence, publication, replay and probes"],
        ["Delivery = CI, deployment, teardown", "Also CD and IAM"],
        ["Reconciler releases uncertain holds", "It charges them in full (conservative settle)"],
    ],
)

frag = (
    '<div class="archwrap"><h2>Architecture</h2>'
    '<p class="lede2">Everything AIGP deploys or depends on, from the browser to the release chain, checked against the code.</p>'
    + note + svg + legend + paths
    + roles
    + tpl + '<details class="old"><summary>What changed from the 30 October figure</summary>' + corr + "</details></div>"
)
open(sys.argv[1], "w", encoding="utf-8").write(frag)
print("wrote", sys.argv[1], len(frag))
