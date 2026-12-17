"""Optional capabilities tab: 12 cards grouped by what a lighter demo needs, with filters and expandable evidence.

Run: python3 tools/platform_planes/tabs/optional.py  (writes optional.html).
Facts: docs/production-hardening.md "Optional capabilities and blueprints" rows 1-12 and platform-planes.md
"Optional capabilities for a use case". The registry dependency of cd comes through health (capabilities.py, checked).
Roadmap tag per item (demo, prod or later, with its work package): docs/ROADMAP.md sections 5, 11 and 18;
the AWS frontier agents match tabs/agents.py FRONTIER.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import PLAN_MD, WPS, dbtn, drawer, esc, md_inline, plain, save, view, wp_link, wrap


def M(s):
    return md_inline(s, "production-hardening.md")
GROUPS = [
    ("none", "No change needed", "Already optional or harmless for a demo. Leave it off, or turn it on only when the demo shows it.", "ok"),
    ("code", "Needs a code change", "It works, but selecting it drags in more than a demo may want.", "part"),
    ("host", "Blocked for hosting (gap 27)", "Hosting the Console needs a signed, published SDK release in both profiles.", "lack"),
    ("aws", "AWS frontier agents", "AWS agents AIGP may connect to, behind a Protocol with a fake; not AIGP agents.", "part"),
]
# status kind: ok = optional, part = optional with a catch, enf = enforced. demo: on | off | dep (depends on the demo).
CAPS = [
    dict(p="Execution", g="none", t="Reliable execution (`durable`, Temporal)", chip="Already optional (in-process default; Console Temporal only with factory)", kind="ok",
         adds="Lets a long run resume after a crash.",
         needs="Nothing else pulls it in; the `stateful` group selects it. Console Temporal reads need `TemporalFactory`.",
         demo="Off, or `inprocess`.", dk="off", chg="None in AIGP.", eff="No work",
         ev="`durable` has `required=False` (`core/capabilities.py`). Default backend `inprocess` (`execution/durable/config.py:14`). `temporalio` only in the `temporal` and `full` extras (`sdk/runtime/pyproject.toml:38`). Native Temporal reads start only when `AIGP_CONSOLE_TEMPORAL_FACTORY` is set (`temporal_connections.py:155-157`).",
         more="The read-only Temporal routes are still registered (`main.py:178-180`) and the section stays in the Console Operate navigation (`EnterpriseNavigation.tsx:14`). A consumer whose own config selects Temporal must change that config."),
    dict(p="Execution", g="code", t="Invocation stack (`inference`, `routing`)", chip="Pulls in 8 capabilities", kind="part",
         adds="Model calls through the gateway and router.",
         needs="`inference` pulls 8: `routing`, `gateway`, `registry`, `cache`, `finops`, `health`, `guardrails`, `policies`.",
         demo="On.", dk="on", chg="Code, if a demo wants plain inference: move `health`, `cache` and `finops` from `profile_requires` to `integrates_with` for `routing`.",
         eff="Not estimated", ev="`routing` lists `health`, `cache`, `finops` and `guardrails` in `profile_requires` (`core/capabilities.py`, routing entry).", more=""),
    dict(p="Build + Execution", g="none", t="Release evaluation (`evaluation`, `ci`, `cd`)", chip="Pulls in 6 capabilities", kind="ok",
         adds="Quality checks that gate a release.",
         needs="`ci` needs `evaluation`; `cd` needs `ci`, `deployment`, `evaluation`, `health`, `policies` and, through `health`, `registry`.",
         demo="Evaluations off by default (an approved relaxation); CI in Build, CD in Execution.", dk="off", chg="None. Evaluations are on by default in prod.", eff="No work",
         ev="`required=False`; `ci` needs `evaluation` (`package_requires`). In `core/capabilities.py`, `cd` lists `ci`, `deployment`, `evaluation`, `health` and `policies`; `registry` comes through `health`.", more=""),
    dict(p="Platform release", g="host", t="Signed SDK release for hosting", chip="Enforced", kind="enf",
         adds="The hosted Console only installs SDK packages that were signed and published to a package repository.",
         needs="KMS signature, `codeartifact-outputs.json`.",
         demo="Allow locally built wheels with SHA-256 pins.", dk="other", dshort="Local wheels with SHA-256 pins",
         chg="New profile value (for example a release source of `signed` or `local`) that `build_bundle.py` and `host.py` read to accept pinned local wheels (gap 27).",
         eff="Not estimated (gap 27)",
         ev="`apps/console/infra/tools/build_bundle.py` `verified_release` checks the release receipt, the attestation and the KMS signature against a pinned public key. `host.py configure` (`published_release_configuration`) also needs `build/release/codeartifact-outputs.json` for the same account and Region.",
         more="Enforced for hosting in both profiles."),
    dict(p="Platform release", g="host", t="CodeArtifact publication", chip="Enforced", kind="enf",
         adds="A private package repository for SDK releases.", needs="Enforced for hosting through the signed-release row.",
         demo="Off.", dk="off", chg="Comes with the signed-release change.", eff="In gap 27",
         ev="Optional to publish (`blueprints/release/codeartifact-publication.toml`: `publication_enabled = false`); enforced for hosting.", more=""),
    dict(p="Platform release", g="host", t="Release receipts and attestations", chip="Enforced", kind="enf",
         adds="Proof of what was released and who signed it.", needs="Enforced for hosting through the signed-release row.",
         demo="Off.", dk="off", chg="Comes with the signed-release change.", eff="In gap 27",
         ev="Optional for development: the `release-receipts` gate step and the release tests are production-only (items 1 and 2). Enforced for hosting (`sdk/testing/.../publication`).", more=""),
    dict(p="Build", g="code", t="Native onboarding coordination", chip="Already optional (as a whole)", kind="part",
         adds="Owner-side checks that an onboarded application was accepted by the real provider.",
         needs="`OnboardingFactory` plus `application_adapters`. All-or-nothing once `application_adapters` are declared.",
         demo="Off, or the demo onboarding factory (item 4).", dk="off",
         chg="Code, if a demo needs native adapters without coordination: a flag on the composition to skip the coordination owner.",
         eff="Not estimated",
         ev="Built only when the platform onboarding configuration declares `application_adapters` (`providers/aws/platform_onboarding.py:341`) and `OnboardingFactory` is set. `ApprovedApplicationComposition` always builds the coordination owner and service (`providers/aws/application_onboarding.py:476-477`).", more=""),
    dict(p="Build", g="code", t="Coordination freshness windows", chip="Enforced", kind="enf",
         adds="How long an owner observation stays valid.", needs="One window value; matters only with native onboarding.",
         demo="One window, default 8 h in the demo (the top of the range); prod default 4 h.", dk="other", dshort="One window, 8 h demo, 4 h prod",
         chg="v16, v21: one window, 1–8 h per hub, spokes only shorten; default 8 h in the demo and 4 h in prod, set in one place (EXE-1, G10).", eff="In EXE-1",
         ev="Today: 20 minutes (`onboarding/workflow_windows.py:7`), checked in `coordination_contracts.py` and `providers/aws/coordination_owner.py`.", more=""),
    dict(p="Execution + Control", g="none", t="Health fleet, CloudTrail detection", chip="Already optional", kind="ok",
         adds="Alarms when the agent fleet or its control plane changes.", needs="Specs default to `None`; pulled in by `inference`.",
         demo="Off, unless the invocation stack is on.", dk="dep", chg="None.", eff="No work",
         ev="`health` has `required=False`. `CloudTrailHealthDetectionDeploymentSpec` and `CloudTrailAthenaDeploymentSpec` have an `enabled` flag and default to `None` on the observability spec (`deployment/observability.py:332-437`).", more=""),
    dict(p="Execution", g="none", t="Human review (`hitl`)", chip="Already optional", kind="ok",
         adds="A person approves a step.", needs="Needs `policies`; works without `durable` (integrates with it).",
         demo="On if the demo shows approvals.", dk="dep", chg="None.", eff="No work", ev="`required=False`; integrates with `durable` but does not require it.", more=""),
    dict(p="Execution", g="none", t="Retrieval and memory (`rag`, `memory`)", chip="Already optional", kind="ok",
         adds="Search over documents through a retrieval tool (a Gateway tool call, not a separate layer) and remembered context.", needs="`memory` comes with `agentcore_runtime` and the `stateful` group.",
         demo="On only if the demo uses it.", dk="dep", chg="None.", eff="No work", ev="`required=False`.", more=""),
    dict(p="Console", g="none", t="FinOps ledger in the Console", chip="Already optional", kind="ok",
         adds="Shows money spent.", needs="`FinOpsFactory` empty; Gateway budget reservation stays on.",
         demo="Off.", dk="off", chg="None.", eff="No work",
         ev="The ledger read adapter starts only when `FinOpsFactory` is set (empty by default). Budget reservation in the Gateway stays on (always on in both modes).", more=""),
]
CAPS += [
    dict(p="Execution", g="none", t="Self-managed Temporal (`temporal-production.yaml`)", chip="Implemented, not provisioned (owner-deferred)", kind="ok",
         adds="Self-managed Temporal for long-running durable workflows (not the target; v14 picks Temporal Cloud).", needs="Today: `temporal-production.yaml` (ECS, Multi-AZ RDS, VPC); the `DataKey` is retained (X-1).",
         demo="Off.", dk="off", chg="v14: Temporal Cloud is the durable-workflows target; self-managed Temporal is not. Implementation stays on the roadmap, no build now.",
         eff="Outside the plan (owner R10)", ev="`temporal-production` is in the production set with provisioning owner-deferred (plan section 5.4).", more=""),
    dict(p="Build", g="aws", t="AWS Security Agent", chip="Optional · on the roadmap", kind="part",
         adds="Design review, code review and penetration tests for the use case.",
         needs="The use case's design and code, and Control's security standards. Used by the Build Review agent; findings also feed Evidence Review.",
         demo="On in us-east-1; elsewhere the demo records unavailability.", dk="dep", chg="BLD-4 adds the hook behind a Protocol with a fake.",
         eff="In BLD-4", ev="Plan BLD-4 (Build Review and IAM Review agents with the AWS Security Agent hook); risk 3 (preview services).", more=""),
    dict(p="Observability", g="aws", t="AWS DevOps Agent", chip="Optional · on the roadmap", kind="part",
         adds="Root-cause analysis across health, logs, traces and changes.",
         needs="The alarm or anomaly and its scope. Used by the Observability Triage agent, which drafts the finding.",
         demo="Off, unless the demo shows triage.", dk="dep", chg="OBS-1 adds the DevOps Agent adapter behind a Protocol.",
         eff="In OBS-1", ev="Plan OBS-1 (Execute platform view and findings), reuse line: DevOps Agent adapter behind a Protocol.", more=""),
]
# Roadmap: (milestone demo | prod | later, work packages). Demo = the demo agent or demo path uses it; prod = added on the production path.
ROAD = [("prod", ["EXE-9"]), ("demo", ["BLD-5"]), ("demo", ["BLD-2", "CTL-3"]), ("demo", ["X-2"]), ("prod", ["X-4"]), ("prod", ["X-4"]),
        ("prod", ["SIM-2"]), ("demo", ["EXE-1"]), ("prod", ["CTL-10"]), ("demo", ["OBS-1", "EXE-9"]), ("demo", ["BLD-5", "CTL-8"]),
        ("prod", ["CTL-7"]), ("later", []), ("demo", ["BLD-4"]), ("demo", ["OBS-1"])]
MS_T = {"demo": "Demo", "prod": "Production", "later": "Later"}
assert len(CAPS) == len(ROAD) == 15 and all(w in WPS for _, ws in ROAD for w in ws)
for _c, (_m, _ws) in zip(CAPS, ROAD):
    _c["ms"], _c["wps"] = _m, _ws
# Owner persona per item (JOURNEYS-MODEL.md): who decides to turn it on. Platform Controller approves models, routes, KBs,
# memory and approval tiers; the Builder selects runtime pieces for a use case; the Executor runs `cd`; Admin hosts the Console.
OWN = ['Builder', 'Platform Controller', 'Builder, Executor', 'Admin', 'Admin', 'Admin', 'Builder', 'Platform Controller', 'Execute', 'Platform Controller', 'Platform Controller', 'Execute',
       'Executor', 'Builder', 'Execute']
for _c, _o in zip(CAPS, OWN):
    _c["o"] = _o
# Plane tag (agreed plane model): runtime pieces in Execution, release evaluation and onboarding in Build;
# `cd` promotions are Execution (deploy and promote); health alarms are evidence for Control.
# SDK publication is "Platform release" and the ledger screen is Console, both outside the three planes.
PLC = {"Control": "#6741ae", "Build": "#006b70", "Execution": "#9f4c08", "Observability": "#1d6fa5"}
CHIP = {"ok": "ok", "part": "part", "enf": "sev-m"}
DK = {"on": "On", "off": "Off", "dep": "Depends on the demo", "other": "Other"}


def row(i, c):
    dd = esc(c.get("dshort") or DK[c["dk"]])
    tags = "".join(f'<span class="op-pl" style="--c:{PLC.get(p, "#545b64")}">{p}</span>' for p in c["p"].split(" + "))
    return (f'<li class="op-r" data-g="{c["g"]}" data-dk="{c["dk"]}" data-k="{c["kind"]}" data-ms="{c["ms"]}">'
            f'<button type="button" class="op-b" data-drawer="op-d{i}"><span class="op-t">{M(c["t"])}</span>{tags}'
            f'<span class="op-dd" title="Suggested demo default: {dd}"><b>{MS_T[c["ms"]]}</b>{" · " + ", ".join(c["wps"]) if c["wps"] else ""}</span></button></li>')


def body_of(i, c):
    return drawer(f"op-d{i}", plain(M(c["t"])),
        f'<dl class="op-dl"><div><dt>What it adds</dt><dd>{M(c["adds"])}</dd></div>'
        f'<div><dt>Owner persona</dt><dd>{esc(c["o"])}</dd></div><div><dt>Status</dt><dd>{esc(c["chip"])}</dd></div>'
        f'<div><dt>Needs</dt><dd>{M(c["needs"])}</dd></div><div><dt>Change</dt><dd>{M(c["chg"])}</dd></div>'
        f'<div><dt>Roadmap</dt><dd>{MS_T[c["ms"]]}' + (" · " + " ".join(wp_link(w) for w in c["wps"]) if c["wps"] else " · not in the plan") + '</dd></div>'
        f'<div><dt>Effort</dt><dd>{esc(c["eff"])}</dd></div><div><dt>Suggested demo default</dt><dd>{M(c["demo"])}</dd></div>'
        f'<div><dt>Evidence</dt><dd>{M(c["ev"])}' + (f'<p>{M(c["more"])}</p>' if c["more"] else "") + "</dd></div></dl>")


def build():
    secs, dsrc = [], []
    i = 0
    for g, title, sub, chip in GROUPS:
        cs = [c for c in CAPS if c["g"] == g]
        rows = []
        for c in cs:
            rows.append(row(i, c))
            dsrc.append(body_of(i, c))
            i += 1
        secs.append(f'<section class="op-grp" data-g="{g}" aria-labelledby="op-h-{g}"><h3 id="op-h-{g}" title="{esc(sub)}">{esc(title)} '
                    f'<span class="op-n">{len(cs)}</span></h3><ul class="op-ul">{"".join(rows)}</ul></section>')
    n = {g: sum(c["g"] == g for c in CAPS) for g, *_ in GROUPS}
    seg = "".join(f'<button type="button" class="op-seg op-seg-{g}" data-fg="{g}" aria-pressed="false" style="flex-grow:{n[g]}">'
                  f'<b>{n[g]}</b> {esc(t)}</button>' for g, t, _, _ in GROUPS)
    dk = "".join(f'<option value="{k}">{v}</option>' for k, v in DK.items())
    mo = "".join(f'<option value="{k}">{v} ({sum(c["ms"] == k for c in CAPS)})</option>' for k, v in MS_T.items())
    how = drawer("op-how", "How capability selection works",
        '<p>A use case selects SDK capabilities. <code>build_profile(...)</code> always adds six required ones '
        "(<code>contracts</code>, <code>config</code>, <code>identity</code>, <code>observability</code>, <code>context</code>, <code>prompts</code>). "
        "With no selection it uses the <code>shared</code> group, which also adds <code>aws</code>. It then adds every <code>package_requires</code> and "
        "<code>profile_requires</code> dependency; <code>integrates_with</code> is never pulled in. Console integrations start only when their factory is set "
        "(<code>OnboardingFactory</code>, <code>TemporalFactory</code>, <code>FinOpsFactory</code> and <code>TelemetryFactory</code> default to empty in "
        "<code>console.yaml</code>).</p>"
        "<p>The 3 hosting rows stay blocked until a profile value accepts pinned local wheels (<a href=\"#gap-27\">gap 27</a>). "
        "Hosting the Console needs a signed, published SDK release in both profiles.</p>"
        '<p>Teardown sweepers stay on (about 3,800 lines in <code>deployment/teardown.py</code> and <code>cleanup/</code>): they are the ownership guard for demo teardown.</p>'
        f'<p>Roadmap tags come from the <a href="{PLAN_MD}">implementation plan</a>: demo = used on the demo path (D0–D3); production = added in P0–P3; later = outside the plan.</p>'
        '<p><a href="platform-planes.md#optional-capabilities-for-a-use-case">Details →</a> · '
        '<a href="production-hardening.md#optional-capabilities-and-blueprints">production-hardening.md, rows 1–12</a> · <a href="#gap-27">Gap 27</a></p>')
    body = view("options", "Optional capabilities",
        "Each optional capability with its roadmap milestone and work package.",
        f'<div class="op-segbar" role="group" aria-label="Filter by what is needed">{seg}</div>'
        '<div class="op-fr"><label class="op-fl" for="op-fd">Demo default</label><select id="op-fd"><option value="">Any</option>' + dk + "</select>"
        '<label class="op-fl" for="op-fm">Roadmap</label><select id="op-fm"><option value="">Any</option>' + mo + "</select>"
        '<button type="button" class="pp-btn" id="op-reset">Reset</button>'
        '<span class="op-count vh" id="op-count" aria-live="polite"></span>' + dbtn("op-how", "How selection works") + '</div>'
        + '<div class="op-grps">' + "".join(secs) + '</div>' + "".join(dsrc) + how)
    return wrap("optional", body, CSS, JS)


CSS = """
#tab-optional .op-pl{display:inline-block;font-size:12px;font-weight:600;color:var(--c);white-space:nowrap}#tab-optional .op-pl+.op-pl::before{content:"+ ";color:#5f6b7a;font-weight:400}
#tab-optional .op-segbar{display:flex;gap:4px;margin:0 0 12px}
#tab-optional .op-seg{font:inherit;font-size:13px;text-align:left;cursor:pointer;border:0;border-radius:6px;padding:8px 12px;color:#161d26;flex-basis:0}
#tab-optional .op-seg b{font-size:18px;margin-right:4px}
#tab-optional .op-seg-aws{background:#f2f3f3}#tab-optional .op-seg-none{background:#e9f7ea}#tab-optional .op-seg-code{background:#fff7e0}#tab-optional .op-seg-host{background:#fff0f0}
#tab-optional .op-seg[aria-pressed=true]{box-shadow:inset 0 0 0 2px #232f3e}
#tab-optional .op-seg:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
#tab-optional .op-fr{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:center;margin:0 0 16px}
#tab-optional .op-fl{font-size:12px;font-weight:700;color:#414d5c}
#tab-optional select{font:inherit;font-size:13px;padding:4px 8px;border:1px solid #879596;border-radius:6px}
#tab-optional select:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
#tab-optional .op-count{margin-left:auto;font-size:13px;font-weight:700}
#tab-optional .op-grps{columns:3;column-gap:24px}#tab-optional .op-grps>.op-grp{break-inside:avoid;margin:0 0 16px}
#tab-optional .op-grp{margin:0;padding:0;border:0}
#tab-optional .op-grp h3{font-size:14px;margin:0 0 6px;display:flex;gap:8px;align-items:center}
#tab-optional .op-n{font-size:12px;font-weight:700;background:#f2f3f3;border-radius:10px;padding:0 8px}
#tab-optional .op-grp h3::before{content:"";width:10px;height:10px;border-radius:50%;background:#037f0c;flex:none}
#tab-optional .op-grp[data-g=code] h3::before{background:#c98d00}#tab-optional .op-grp[data-g=aws] h3::before{background:#879596}#tab-optional .op-t code{padding:0 1px;margin:0}#tab-optional .op-grp[data-g=host] h3::before{background:#d13212}
#tab-optional .op-ul{list-style:none;margin:0;padding:0;border-top:1px solid #d5dbdb}
#tab-optional .op-r{border-bottom:1px solid #eaeded}
#tab-optional .op-b{all:unset;box-sizing:border-box;cursor:pointer;display:flex;flex-wrap:wrap;gap:2px 8px;align-items:baseline;width:100%;padding:5px 8px;font-size:13px}
#tab-optional .op-b:hover{background:#f7f8f8}#tab-optional .op-b:hover .op-t{text-decoration:underline}
#tab-optional .op-b:focus-visible{outline:3px solid #0972d3;outline-offset:-3px}
#tab-optional .op-t{font-weight:600}
#tab-optional .op-dd{font-size:12px;color:#414d5c;flex-basis:100%}
.op-dl{margin:0;display:grid;gap:10px}
@media (max-width:980px){#tab-optional .op-grps{columns:1}}
@media (max-width:760px){#tab-optional .op-segbar{flex-direction:column}#tab-optional .op-count{margin-left:0}}
@media print{#tab-optional .op-r[hidden],#tab-optional .op-grp[hidden]{display:block!important}#tab-optional .op-fr,#tab-optional .op-segbar{display:none}}
"""

JS = r"""
var root=document.getElementById('tab-optional'); if(!root) return;
var st={g:'',d:'',m:''}, rows=[].slice.call(root.querySelectorAll('.op-r')), sel=root.querySelector('#op-fd'), msel=root.querySelector('#op-fm'), N=rows.length;
function apply(){
  var n=0;
  rows.forEach(function(c){var ok=(!st.g||c.dataset.g===st.g)&&(!st.d||c.dataset.dk===st.d)&&(!st.m||c.dataset.ms===st.m); c.hidden=!ok; if(ok)n++;});
  root.querySelectorAll('.op-grp').forEach(function(s){s.hidden=!s.querySelector('.op-r:not([hidden])');});
  root.querySelectorAll('[data-fg]').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.fg===st.g?'true':'false');});
  sel.value=st.d; msel.value=st.m;
  root.querySelector('#op-count').textContent=n===N?'All '+N+' capabilities':n+' of '+N+' capabilities';
}
root.addEventListener('click',function(e){
  var g=e.target.closest('[data-fg]'); if(g){st.g=st.g===g.dataset.fg?'':g.dataset.fg; apply(); return;}
  if(e.target.closest('#op-reset')){st={g:'',d:'',m:''}; apply(); return;}
});
sel.addEventListener('change',function(){st.d=sel.value; apply();});
msel.addEventListener('change',function(){st.m=msel.value; apply();});
apply();
"""

if __name__ == "__main__":
    save("optional", build())
