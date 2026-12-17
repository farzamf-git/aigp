"""Generate tabs/agents.html: How it works › AIGP agents. Target only (no status marks).

Facts from source/JOURNEYS-MODEL.md › "AIGP agents" table, v5-v9 and v28 owner decisions (how each is built in demo and prod).
Optional AWS frontier agents (AWS DevOps Agent, AWS Security Agent) are listed apart: AWS agents, not AIGP agents.
Run: python3 agents.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import drawer, esc, save, wrap  # noqa: E402

PLANES = [("everyone", "Everyone", "#232f3e"), ("control", "Control", "#6741ae"), ("build", "Build", "#006b70"),
          ("execution", "Execution", "#9f4c08"), ("observability", "Observability", "#0972d3")]

# (id, plane, name, persona, job, trigger, inputs, proposes, connects, never, decides)
AGENTS = [
    ("assistant", "everyone", "Assistant", "Owner (platform), Control, Build, Execute, Super user (one each)",
     "Answers questions about each plane, scoped to the user's persona and scopes.",
     "The user asks a question in Console › Assistant.",
     "The user's persona and scopes; config, use cases, setup and dashboards the user may see.",
     "Explanations and suggested changes; the persona applies them.", "Amazon Bedrock AgentCore; AIGP config and data, read only: the Console state table (DynamoDB), the manifest bucket (S3), the Observations table, the signed hub and spoke bundles (AWS AppConfig) and the AWS Agent Registry",
     "Act on anything.", "The user, through the normal Console screens."),
    ("policy", "control", "Policy Drafting", "Platform Controller (hub and spoke)",
     "Drafts rules from intent.",
     "The Controller describes a rule in Universal or Spoke controls.",
     "The plain-English intent, the Gateway's tool context, the control catalog and the current hub and spoke rules.",
     "Candidate Cedar or Dogwood policies (Dogwood extends Cedar with session-aware temporal rules), guardrails and control values.",
     "AgentCore Policy natural-language generation (StartPolicyGeneration)",
     "Publish.", "The Controller tests the policy in log-only mode, then clicks Enforce. The demo Gateway engine stays log-only; prod enforces."),
    ("contra", "control", "Contradiction Check", "Platform Controller (spoke)",
     "Advisory: explains conflicts the deterministic check finds and suggests a fix.",
     "A spoke Controller adds to a control and clicks Confirm.",
     "The inherited hub items (locked) and the spoke additions.",
     "An explanation of each conflict and a suggested fix.",
     "AIGP's deterministic check; AgentCore Policy automated-reasoning findings (overly permissive, overly restrictive, unsatisfiable)",
     "Override the deterministic check, or Confirm.", "The deterministic contradiction check alone; Confirm unlocks when it passes."),
    ("evidence", "control", "Evidence Review", "Platform Controller (C3)",
     "Drafts the conformance review, per rule: met, how, missing.",
     "A candidate arrives in Candidate reviews.",
     "The candidate, its conformance report and the hub and spoke rules.",
     "A per-rule review draft.", "AgentCore Evaluations; AWS Security Agent findings",
     "Approve or reject.", "The Controller approves the evidence first, then the candidate."),
    ("buildrev", "build", "Build Review", "Builder",
     "Checks code against contracts, config and AIGP best practices, with AWS Security Agent.",
     "The Builder uploads code in Onboard a build, or Control publishes a new bundle.",
     "The code, the hub and spoke controls and the enforced best practices.",
     "Fixes, binding wiring and explanations of gate failures.", "AWS Security Agent (design and code review)",
     "Write code into the repo, or use anything outside the catalog.", "The release gate; the Controller in Candidate reviews."),
    ("deploy", "execution", "Deployment Planning", "Executor",
     "Drafts plans only where the deterministic hook-up flow can't decide.",
     "An approved release or a new bundle version arrives at Deploy lifecycle.",
     "The signed bundles and the use-case manifest.",
     "A draft exact plan and hook-up, checked against the bundles.", "CloudFormation change sets; AWS Step Functions",
     "Deviate from the bundles, or approve.", "The Executor approves (approver is not the preparer); the deployment gate."),
    # v13: one agent for two planes; its card shows in Build and in Execution.
    ("iam", "build execution", "IAM Review", "Builder, Executor",
     "Explains Access Analyzer findings; drafts least-privilege fixes.",
     "The IAM analysis runs: in Build as part of proving compliance before submit, and in Execution as a preflight item on every plan, shared and per stage.",
     "The Access Analyzer results: policy validation (ValidatePolicy), custom policy checks (CheckNoNewAccess, CheckAccessNotGranted against the hub's denied actions), and external and unused access findings; the policies under review and the hub and spoke bundles.",
     "An explanation of each finding and a least-privilege fix: a pull request for the Builder, a draft plan fix for the Executor.",
     "IAM Access Analyzer (ValidatePolicy, CheckNoNewAccess, CheckAccessNotGranted, external and unused access analyzers)",
     "Approve, or override a failed check.", "The deterministic Access Analyzer checks are the gate in prod; in the demo they only report (the build is not blocked). The results go into the conformance evidence the Controller reviews in C3."),
    ("triage", "observability", "Observability Triage", "Execute",
     "Correlates health, cost and trace anomalies and drafts a root cause.",
     "An alarm or anomaly in Platform view.",
     "Health, cost, logs, traces and quality across the platform.",
     "A root cause and a finding.", "AWS DevOps Agent; CloudWatch, X-Ray and AgentCore Observability (CloudWatch Omni on the roadmap)",
     "Change anything.", "Execute files the finding; owners act in their own plane."),
]
assert len(AGENTS) == 8 and {x for a in AGENTS for x in a[1].split()} == {p[0] for p in PLANES}

# Optional AWS frontier agents AIGP may connect to (AWS agents, not AIGP agents; v3 1, v8).
# (id, name, job, used by, what AIGP sends, what comes back, availability)
FRONTIER = [
    ("devops", "AWS DevOps Agent", "Investigation: root-cause analysis across health, logs, traces and changes.",
     "Observability Triage agent (Execute)", "The alarm or anomaly and its scope (platform, LoB or use case).",
     "A root-cause summary; the Observability Triage agent drafts the finding.", "AWS service; the investigation engine behind CloudWatch Omni."),
    ("secagent", "AWS Security Agent", "Security review and pen testing: design review, code review and penetration tests.",
     "Build Review agent (Builder); its findings also feed the Evidence Review agent (Controller)",
     "The design and code of the use case, and Control's security standards (C1).",
     "Security findings; the Build Review agent turns them into fixes for the Builder.", "Preview, us-east-1."),
]
FR_TAG = "Optional · on the roadmap"
FR_COL = "#687078"

LOOP = [("Admin", None), ("Controller", "policy contra evidence"), ("Builder", "buildrev iam"),
        ("Executor", "deploy iam triage")]
NAME = {a[0]: a[2] for a in AGENTS}

# v28: how every AIGP agent is built, per edition, and the rule they all share.
BUILT = ("Demo: the Strands Agents SDK inside the Console API (Lambda backend); tools called directly (the owner-approved exception for the AIGP agents in the demo); "
         "a read-only, least-privilege IAM role. Prod: hosted on AgentCore Runtime, every model and tool call through the shared Gateway. "
         "Both: models from the Control catalog through model profiles (Haiku 5.5, Opus 5.5 fallback); versioned TOML prompts; evaluations off in demo, on in prod.")
SCOPE = "Only within the user's persona and spoke scope (injected into the prompt), read only: "
NEVER = "Never acts: it reviews, suggests and drafts. It never changes settings, controls or deployments; a persona applies anything it proposes."


def card(a, col):
    aid, _, name, persona, job = a[:5]
    return (f'<button type="button" class="ag-c" style="--c:{col}" data-drawer="ag-d-{aid}">'
            f'<span class="ag-n">{esc(name)}</span><span class="ag-p">{esc(persona)}</span>'
            f'<span class="ag-j">{esc(job)}</span></button>')


def detail(a):
    vals = (BUILT, SCOPE + a[6][0].lower() + a[6][1:], NEVER, a[5], a[7], a[8], a[9], a[10])
    rows = zip(("How it's built", "What it may read", "Never acts", "Trigger", "Proposes", "Connects to", "May never", "Who decides"), vals)
    body = f'<p>{esc(a[4])}</p><dl>' + "".join(f"<dt>{k}</dt><dd>{esc(v)}</dd>" for k, v in rows) + "</dl>"
    return drawer(f"ag-d-{a[0]}", f"{a[2]} agent", body)


def fr_card(f):
    return (f'<button type="button" class="ag-c ag-fc" style="--c:{FR_COL}" data-drawer="ag-d-{f[0]}">'
            f'<span class="ag-n">{esc(f[1])}</span><span class="ag-t">{esc(FR_TAG)}</span>'
            f'<span class="ag-p">Used by {esc(f[3].split(" (")[0])}</span><span class="ag-j">{esc(f[2])}</span></button>')


def fr_detail(f):
    rows = zip(("Used by", "AIGP sends", "Comes back", "Availability", "Roadmap"), (*f[3:7], FR_TAG))
    body = (f'<p><b>An AWS agent, not an AIGP agent.</b> {esc(f[2])}</p><dl>'
            + "".join(f"<dt>{k}</dt><dd>{esc(v)}</dd>" for k, v in rows) + "</dl>")
    return drawer(f"ag-d-{f[0]}", f"{f[1]} (optional AWS frontier agent)", body)


def build():
    groups = []
    for pid, pl, col in PLANES:
        cards = "".join(card(a, col) for a in AGENTS if pid in a[1].split())
        groups.append(f'<div class="ag-g"><h3><span class="pp-dot" style="--c:{col}"></span>{pl}</h3>'
                      f'<div class="ag-cs">{cards}</div></div>')
    strip = "".join(
        f'<li><b>{p}</b>{"".join(f"<span>{esc(NAME[k])}</span>" for k in (ks or "").split())}</li>' for p, ks in LOOP)
    body = ('<h2>AIGP agents</h2><p class="lede pp-lead"><b>Agents propose; humans and deterministic gates decide.</b> '
            'Every persona also has its own Assistant. They never act: they review, suggest and draft. Select an agent for how it is built and what it may read.</p>'
            f'<ol class="ag-loop" aria-label="Where each agent sits in the hand-off loop">{strip}</ol>'
            f'<div class="ag-grid">{"".join(groups)}'
            f'<div class="ag-g ag-fr"><h3><span class="pp-dot" style="--c:{FR_COL}"></span>Optional AWS frontier agents</h3>'
            '<p class="ag-fn">AWS agents, not AIGP agents.</p>'
            f'<div class="ag-cs">{"".join(fr_card(f) for f in FRONTIER)}</div></div></div>'
            + "".join(detail(a) for a in AGENTS) + "".join(fr_detail(f) for f in FRONTIER))
    return wrap("agents", body, CSS, "")


CSS = """
#tab-agents .ag-grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(200px,1fr));gap:14px;align-items:start}
#tab-agents .ag-g h3{display:flex;align-items:center;gap:8px;margin:0 0 8px;font-size:14px;color:#414d5c}
#tab-agents .ag-cs{display:grid;gap:8px}
#tab-agents .ag-c{all:unset;box-sizing:border-box;cursor:pointer;display:grid;gap:2px;width:100%;padding:10px 12px;background:#fff;
  border:1px solid #d5dbdb;border-left:4px solid var(--c);border-radius:8px}
#tab-agents .ag-c:hover{background:#f7f8f8}
#tab-agents .ag-c:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
#tab-agents .ag-n{font-weight:700;font-size:14px;color:#161d26}
#tab-agents .ag-p{font-size:12px;color:#414d5c}
#tab-agents .ag-j{font-size:13px;color:#161d26}
#tab-agents .ag-loop{list-style:none;display:flex;flex-wrap:wrap;gap:6px;margin:0 0 18px;padding:0;font-size:12px}
#tab-agents .ag-loop li{display:flex;flex-wrap:wrap;gap:4px;align-items:center;padding:4px 8px;border:1px solid #d5dbdb;border-radius:6px;background:#fafafa}
#tab-agents .ag-loop li+li::before{content:"\\2192";color:#687078;margin-right:2px}
#tab-agents .ag-loop span{padding:0 6px;border-radius:10px;background:#eaf2fc;color:#034b8c}
#tab-agents .ag-fn{font-size:12px;color:#414d5c;margin:-4px 0 8px}
#tab-agents .ag-fc{border-style:dashed;border-left-style:solid}
#tab-agents .ag-t{justify-self:start;font-size:11px;font-weight:700;color:#414d5c;background:#f1f3f5;border:1px dashed #8c96a1;border-radius:10px;padding:1px 8px;margin:2px 0}
@media (max-width:480px){#tab-agents .ag-grid{grid-template-columns:1fr 1fr;gap:10px}}  /* v13: 8 agents must fit the 390px height budget */
#tab-agents .ag-aws{font-size:13px;color:#414d5c;margin:16px 0 0;max-width:80ch}
"""

if __name__ == "__main__":
    save("agents", build())
