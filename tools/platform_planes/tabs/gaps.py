"""Gaps tab: the 67-gap list (v11: today vs target folded in), filters, severity x effort chart and the plane targets P1-P13.

Run: python3 tools/platform_planes/tabs/gaps.py  (writes gaps.html and gaps-targets.html). Data: _pp.GAPS (parsed from docs/platform-planes.md);
each gap's today-vs-target rows: status_data.json, arch2.py FN/PLANES and TS_V5 below, mapped to gaps by source/gaps-rederive-mapping.json.
API for other tabs: window.ppGaps.show({area,sev,pers,blk,launch,wp,pkg,q,label}) and window.ppGaps.focus(n).
Links anywhere: href="#gap-N" (opens and highlights), [data-pp-area], [data-pp-pkg], [data-pp-gwp] (filter).
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import (
    AREA_COL,
    AREA_WORD,
    AREAS,
    DEFERRED,
    DRAWER_JS,
    GAP_MODEL,
    GAP_PKG,
    GAP_PT,
    GAP_WP,
    GAPS,
    GREW,
    IN_WP,
    LAUNCH,
    N_GAPS,
    PCOL,
    PERSONA_WORD,
    PERSONAS5,
    PKG_T,
    PLAN_MD,
    PT,
    PT_RANGE,
    SHORT,
    WPS,
    G,
    ax_link,
    dbtn,
    drawer,
    esc,
    gap_lane,
    gap_link,
    md_inline,
    plain,
    rng,
    save,
    view,
    wp_link,
    wrap,
)

XMAX = 16  # hours on the matrix x axis (largest gaps are 12-16 h)
SEVS = [("h", "🔴 High"), ("m", "🟠 Medium"), ("l", "⚪ Low")]
SEV_ORDER = {"h": 0, "m": 1, "l": 2}
ORDER = sorted(GAPS, key=lambda g: (SEV_ORDER[g["sev"]], g["n"]))  # 1-27 keep their impact rank inside each severity
LIMIT = 10  # the unfiltered list shows the top 10 (High first); "Show all" or any filter reveals the rest
BLK_T = {"demo": "Blocks demo", "prod": "Blocks prod"}
MAP_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "source", "gaps-rederive-mapping.json")


def matrix():
    rows, ne = [], []
    for sk, sw in SEVS:
        placed = []  # (x, level)
        dots = []
        for g in [g for g in GAPS if g["sev"] == sk]:
            if not g["hrs"]:
                ne.append(g)
                continue
            lo, hi = g["hrs"]
            x = (lo + hi) / 2
            lvl = 0
            while any(abs(px - x) < 0.75 and pl == lvl for px, pl in placed):
                lvl += 1
            placed.append((x, lvl))
            dots.append((g, x, lvl, lo, hi))
        levels = max([l for _, _, l, _, _ in dots] + [0]) + 1  # noqa: E741
        hgt = 18 + levels * 30
        inner = []
        for g, x, lvl, lo, hi in dots:
            top = 10 + lvl * 30
            if hi != lo:
                inner.append(f'<span class="gp-rng" style="left:{lo / XMAX * 100:.2f}%;width:{(hi - lo) / XMAX * 100:.2f}%;top:{top + 11}px;--c:{AREA_COL[g["area"]]}" aria-hidden="true"></span>')
            inner.append(
                f'<a class="gp-dot" href="#gap-{g["n"]}" data-n="{g["n"]}" style="left:{x / XMAX * 100:.2f}%;top:{top}px;--c:{AREA_COL[g["area"]]}" '
                f'aria-label="Gap {g["n"]}: {esc(g["title_p"])}. {g["sevw"]}, {esc(plain(g["eff"]))}, {AREA_WORD[g["area"]]}">{g["n"]}</a>')
        rows.append(f'<div class="gp-mrow" style="height:{hgt}px"><span class="gp-ylab">{sw}</span>'
                    f'<div class="gp-plot">{"".join(inner)}</div></div>')
    ticks = "".join(f'<span style="left:{h / XMAX * 100:.2f}%">{h} h</span>' for h in range(0, XMAX + 1, 2))
    ne_html = "".join(
        f'<a class="gp-dot gp-ne" href="#gap-{g["n"]}" data-n="{g["n"]}" style="--c:{AREA_COL[g["area"]]}" '
        f'aria-label="Gap {g["n"]}: {esc(g["title_p"])}. {g["sevw"]}, {esc(plain(g["eff"]))}">{g["n"]}</a>' for g in ne)
    "".join(f'<span><i style="background:{c}"></i>{w}</span>' for _, w, c in AREAS)
    return (
        '<div class="drawer-src pp-ds gpx" id="gp-mxd" data-title="Severity × effort chart" hidden><figure class="gp-mx" aria-labelledby="gp-mx-cap"><figcaption id="gp-mx-cap"><b>Severity × effort.</b> '
        'Dot = gap rank, color = plane, line = hour range.</figcaption>'
        f'<div class="gp-mbody"><div class="gp-mrows">{"".join(rows)}<div class="gp-xax">{ticks}</div></div>'
        f'<div class="gp-necol"><p>No review estimate</p>{ne_html}<p class="gp-nenote">Hours are in the work package that closes the gap; 18 is counted in gap 8; 29 is deferred</p></div></div>'
        '<p class="gp-small">Plane colors match the plane dots in the list.</p></figure></div>')


def model_txt(n):
    d, e = GAP_MODEL[n]
    return d if d == e else f"{d} → {e}"


def model_tag(g):
    """Model mapping as a tag, only where it differs from the md's recorded plane column."""
    n = g["n"]
    if n not in GAP_MODEL or model_txt(n) == plain(g["plane"]):
        return ""
    return f'<span class="gp-mt" title="Agreed plane model: defined in {GAP_MODEL[n][0]}, enforced or run in {GAP_MODEL[n][1]}">model: {model_txt(n)}</span>'


def plane_view():
    """Each cross-plane gap: defining plane → enforcing plane (agreed model)."""
    routes = {}
    for n in sorted(GAP_MODEL):
        routes.setdefault(GAP_MODEL[n], []).append(n)
    rows = []
    for (d, e), ns in routes.items():
        gl = " ".join(f'<a class="pp-gl sev-{G[n]["sev"]}" href="#gap-{n}" title="Gap {n}: {esc(G[n]["title_p"])}">{n}</a>' for n in ns)
        to = (f'<span class="gp-pa" aria-label="enforced in">→</span><span class="gp-pp" style="--c:{PCOL[e]}">{e}</span>' if d != e
              else '<span class="gp-pa muted">onboarding is a Build function</span>')
        rows.append(f'<li><span class="gp-pp" style="--c:{PCOL[d]}">{d}</span>{to}<span class="gp-pg">{gl}</span></li>')
    return ('<div class="drawer-src pp-ds gpx" id="gp-pv" data-title="Plane view: where a gap is defined vs enforced" hidden><div>'
            '<p>The agreed plane model: Control defines, Execution enforces at the Gateway, interceptors and Cedar. '
            'The table keeps the plane recorded in platform-planes.md; a gap\'s details show the model where it differs.</p>'
            f'<ul class="gp-pvl">{"".join(rows)}</ul></div></div>')


ST = {"❌": "Lacking", "🟡": "Partial", "✅": "Done"}


# ---------------------------------------------------------------- Today vs target (v4 rule: all status lives in Gaps)
# Journey steps: tabs/status_data.json (journeys agent) if present, else capabilities.STEPS. Functions: arch2.py FN.
TS_P = [("admin", "Owner (platform)"), ("controller", "Control"), ("builder", "Build"), ("executor", "Execute"),
        ("shared", "Outside the planes")]
TS_PW = dict(TS_P)
TS_ST = {"ok": ("✅", "Works"), "part": ("🟡", "Partial"), "lack": ("❌", "Missing"), "tgt": ("❌", "Not built")}
_PL = {"adm": "admin", "ctl": "controller", "bld": "builder", "exe": "executor", "obs": "executor", "obv": "executor"}


def _arch_data():
    """arch2.py FN, JN and PLANES by AST: importing arch2 runs it and writes files. PLANES values are dict(...) calls."""
    import ast
    src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "arch2.py"), encoding="utf-8").read()
    def lit(v):
        return ({k.arg: ast.literal_eval(k.value) for k in v.keywords} if isinstance(v, ast.Call) else ast.literal_eval(v))
    got = {}
    for n in ast.parse(src).body:
        if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id in ("FN", "JN", "PLANES"):
            v = n.value
            got[n.targets[0].id] = ({ast.literal_eval(k): lit(x) for k, x in zip(v.keys, v.values)} if n.targets[0].id == "PLANES" else ast.literal_eval(v))
    assert set(got) == {"FN", "JN", "PLANES"}, "arch2.py: FN, JN or PLANES not found"
    return got["FN"], got["JN"], got["PLANES"]


def _arch_fn():
    fn, jn, _ = _arch_data()
    return fn, jn


def _st_code(text):
    """First status glyph in a status text -> ok / part / lack / tgt."""
    found = sorted((text.find(c), c) for c in "✅🟡❌🎯" if c in text)
    assert found, f"no status glyph in {text!r}"
    return {"✅": "ok", "🟡": "part", "❌": "lack", "🎯": "tgt"}[found[0][1]]


def _maps(txt):
    t = plain(txt)
    gaps = sorted({int(n) for m in re.finditer(r"\bgaps? ((?:\d+(?:, | and )?)+)", t) for n in re.findall(r"\d+", m.group(1))} & set(G))
    pts = sorted({int(n) for n in re.findall(r"\bP(\d{1,2})\b", t)} & set(range(1, len(PT) + 1)))
    return gaps, [f"P{n}" for n in pts]


TS_PN = {w: k for k, w in TS_P}  # anything else (use-case traffic, shared data, release) sits outside the planes
TS_K = [("journeys", "Journey steps"), ("onboarding", "Onboarding"), ("capabilities", "Capabilities"), ("f", "Architecture functions"), ("v5", "v5 to v8 target items")]
# v5 owner decisions (JOURNEYS-MODEL.md, 3 Nov 2026 15:32): (persona, step, target, status, today, gaps, P targets). Today read from apps/console.
TS_V5 = [
    ("admin", "Manage users in the Console UI", "Add users, assign personas and assign scopes on Console screens, not only from a terminal.", "lack",
     "No user-management route in the Console API; users and groups are managed in Cognito with <code>account.py</code>. The API only reads the directory (<code>identity_directory.py</code>).", [18], ["P7"]),
    ("admin", "Scopes carry a Controller line", "Each scope names its Controller: the hub or a named spoke.", "lack",
     "Scopes map groups to applications and environments (<code>/v1/scopes</code>); no Controller line, no spokes (gap 13).", [13], ["P11"]),
    ("admin", "Identity providers: Cognito, others ToBeImplemented", "Cognito is the only IdP; every other IdP shows “AIGP: ToBeImplemented”.", "part",
     "Cognito only (built-in or shared AIGP pool), as the target says; no Identity providers screen shows the others as ToBeImplemented.", [], ["P7"]),
    ("controller", "Control catalog: Edit, then Enforce", "One tab per control, hub and per spoke, each with Edit and then Enforce.", "part",
     "Whole profiles are drafted, simulated, activated and rolled back; no per-control tab; no spoke controls (gap 13).", [13, 17], ["P4", "P11"]),
    ("controller", "Contradiction check for spoke controls", "A deterministic check is the gate; the Contradiction Check agent explains the conflict (v8).", "part",
     "The existing narrowing rule refuses a profile that widens the baseline; any parent profile returns 422 (gap 13); no Contradiction Check agent.", [13], ["P9", "P11"]),
    ("controller", "Propagation to Build and Execution", "Enforce or approve publishes a new signed bundle version plus an event; Build re-checks, the deployment gate pins the version.", "lack",
     "Activation records a control event in the state table; nothing publishes a bundle (gap 2); no re-check of open use cases; no gate pins a version.", [2], ["P10"]),
    ("controller", "AIGP best practices as controls", "Contracts, config and other practices are a control area, hub-wide or per spoke.", "lack",
     "Contract and config checks are fixed in the CI code, not chosen by Control; only the reference adoption is certified (gap 9).", [9], ["P12"]),
    ("builder", "Signed and immutable packages", "Packages are signed (KMS) and immutable (ECR tag immutability, S3 Object Lock), and the gate enforces it.", "part",
     "The worker signs the candidate with the candidate KMS key in a versioned bucket; no ECR repository or S3 Object Lock in any template; weak artifact contract (gap 6).", [6], ["P10"]),
    ("shared", "Assistant: one agent per persona", "Assistant replaces Welcome in every menu: one agent per persona, scoped to the user, proposes and never acts.", "part",
     "One Console assistant makes proposals at <code>/v1/assistant/proposals</code>; Welcome is still a page; no per-persona agents.", [], ["P9"]),
    ("shared", "Left menu per persona", "Each persona sees only its own sections; Application onboarding is merged into Builder and Executor.", "lack",
     "Navigation is not plane-aligned (gap 22); Application onboarding is its own section; standard roles see foreign sections.", [18, 22], ["P8"]),
    # v6 (3 Nov 2026, 15:43): Executor and Observe.
    ("executor", "Durable workflows on Step Functions", "Long-running runs on the AWS Step Functions backend of the durable port (Temporal Cloud and self-run Temporal are roadmap options); the Executor sees running, waiting, failed and retried runs and can retry, cancel or drain.", "part",
     "<code>temporal-production.yaml</code> is implemented, not provisioned (owner-deferred); only a one-off EC2 validation stack runs. The Durable workflows screen (<code>/temporal</code>) exists, but no standard role holds <code>temporal:read</code> (gap 18).", [18], []),
    ("executor", "Deterministic hook-up flow", "The bundle plus the use-case manifest generate the CloudFormation change set, run by Step Functions; the agent drafts only where the flow cannot decide.", "lack",
     "The binding stack is deployed by hand; no template has a Step Functions state machine; no bundle exists to generate from (gap 2).", [2], ["P10"]),
    ("executor", "Human review in the Observability plane", "Human review is Execute's one action: approve, reject or escalate a waiting run.", "part",
     "A Human review screen exists, but <code>hitl:decide</code> is granted to <code>console-operator</code> (Execution), not to Execute; the role tables disagree (gap 18).", [18], ["P8"]),
    ("executor", "Logs and traces inline, then click-through", "A few log lines and trace rows inline, then open CloudWatch Logs Insights, X-Ray or CloudWatch Omni.", "lack",
     "Console dashboards read the observations table; no inline log or trace rows; no X-Ray; the trace ID is a hash of the request ID (gap 15).", [15], ["P13"]),
    # v7 (3 Nov 2026, 16:11): Control inputs. Today read from apps/console and blueprints/ (read-only).
    ("controller", "Models and tools entered by ARN", "The Controller enters model ARNs (foundation model or inference profile, with Region) and tool or agent ARNs; the catalog checks format, allowed Region and that the resource exists before Enforce.", "lack",
     "No catalog screen or API takes a model or tool ARN; the control profile has no model field. Only the shared Gateway and Policy Engine ARNs are format-checked (<code>shared-services.yaml</code>, <code>shared-interceptors.yaml</code> <code>AllowedPattern</code>, <code>shared_gateway_bootstrap.py</code>). No gap listed.", [], ["P4", "P5"]),
    ("controller", "Two-level memory: hub rules, use-case strategies", "Hub: tenant and actor namespaces, IAM access conditions, event expiry (default 30 days, within 7 to 365), use-case memory key (Build-created, Control baseline). Use case: the Controller sets short-term and long-term strategies; the Builder may only add.", "part",
     "The memory package (<code>blueprints/execution/memory</code>) models namespace templates, semantic, summary, user-preference, episodic and custom strategies, event expiry and KMS, as an SDK library. Control sets none of it, and there is no hub or use-case level (gap 13).", [13], ["P5", "P11"]),
    ("controller", "KMS split: Control setup, Build keys, Execution enforces", "Control defines KMS as an approved service, creates the KMS setup and key policy baseline, and sets where encryption is required; Build creates and rotates the use-case keys; Execution enforces encryption at the gate and at runtime.", "part",
     "Keys exist with rotation, but each stack creates its own: <code>console.yaml</code> (Console, candidate, approval keys), <code>application-service-binding.yaml</code> (one <code>SourceSigningKey</code> per binding), <code>temporal-production.yaml</code>. Control defines no KMS baseline or encryption rules, Build does not own key creation or rotation, and no gate refuses an unencrypted or wrongly keyed resource. No gap listed.", [], ["P10"]),
    # v8 (3 Nov 2026, 16:17): enforcement, spokes, registry, approvals, agents.
    ("controller", "Custom interceptors by Lambda ARN", "The Controller registers interceptor Lambda ARNs (REQUEST and/or RESPONSE point, order); a spoke adds more after the hub ones and never removes or reorders them. AIGP's request and response interceptors chain them (hub, then spoke, in order), enforcing order and fail-closed; the Lambdas are idempotent and under 6 MB; Execution grants AIGP's interceptor role <code>lambda:InvokeFunction</code>.", "lack",
     "Not built. AWS allows at most one REQUEST and one RESPONSE interceptor per Gateway, and AIGP uses both (<code>shared-services.yaml:172-177</code>), so custom Lambdas cannot attach directly; AIGP's interceptors call no registered Lambda today. No gap listed.", [], ["P10"]),
    ("controller", "Dogwood policies, LOG_ONLY then ACTIVE", "The Controller defines Cedar and Dogwood policies (temporal conditions, Guardrails scores), shadow-tests each as LOG_ONLY, then sets it ACTIVE. The Gateway engine runs LOG_ONLY in the demo and ENFORCE in prod.", "lack",
     "Dogwood checks exist only in the SDK governance packages (<code>blueprints/governance/guardrails</code>, <code>policies</code>); the shared Policy Engine ships with no policies (gap 2) and no Control screen sets a policy mode.", [2], []),
    ("controller", "Budgets at five levels, with a breach action", "Budgets and quotas at five levels, the same in demo and prod: account, LoB (spoke), use case, agent and single session, each with warn, throttle or refuse on breach. The session limit is AIGP's budget hold plus a Dogwood <code>sum</code>; the agent limit uses the workload identity. Execution enforces, Build inherits.", "part",
     "Budget limits come from each use case's configuration and the request interceptor refuses with 403 <code>BUDGET_EXCEEDED</code>; no account, LoB, agent or session level (no spokes, gap 13), no warn or throttle choice; overrides are not read (gap 1).", [1, 13], ["P11"]),
    ("controller", "Registry lifecycle stages with View, Sort, Filter", "Each entry shows draft, candidate, approved, deployed, deprecated or retired.", "part",
     "The Catalogue (<code>marketplace.py</code>) has its own lifecycle: draft, submitted, quarantined, approved, deprecated, revoked; the Agent Registry is an SDK adapter, not provisioned; no deployed or retired stage.", [], ["P4"]),
    ("controller", "Evidence approval first, then candidate approval", "In Candidate reviews, candidate approval appears only after the evidence is approved.", "lack",
     "No Control review step: the Builder nominates straight to an Executor, and any holder of <code>onboarding:approve</code> approves the digest. No gap listed.", [], ["P1"]),
    ("controller", "Contradiction Check agent before spoke Confirm", "Confirm unlocks when the deterministic check passes; the advisory Contradiction Check agent explains any conflict.", "lack",
     "The narrowing rule refuses a profile that widens the baseline, but any parent profile returns 422 (gap 13); no Contradiction Check agent.", [13], ["P9", "P11"]),
]

# The internal code name never shows on the page (gap 23 quotes it as a Console label).
def _scrub(x):
    return re.sub(r"[Hh]arness\w*", "internal code name", re.sub(r"`[^`]*[Hh]arness[^`]*`", "an internal code-name label", x))


def _rows(jn):
    """One dict per step: k (status_data view, or f for an arch2 function), p persona, j code, jt journey title, step, what (target),
    st (ok|part|lack|tgt), stw (status words), today (html), gaps, pts (P targets)."""
    out = []
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "status_data.json")
    if os.path.exists(path):  # journeys agent's export: view, persona, journey, step, status, today, gaps, targets
        import json
        for r in json.load(open(path, encoding="utf-8")):
            code = r["journey"].split(" · ")[0] if " · " in r["journey"] else ""
            pts = sorted({x for x in r["targets"] if re.fullmatch(r"P\d{1,2}", x)}, key=lambda x: int(x[1:]))
            prose = [x for x in r["targets"] if x not in pts]
            r = {x: _scrub(v) if isinstance(v, str) else v for x, v in r.items()}
            out.append(dict(k=r["view"], p=TS_PN.get(r["persona"], "shared"), j=code, jt=r["journey"], step=r["step"],
                            what=" ".join(md_inline(x) for x in prose), st=_st_code(r["status"]), stw=r["status"].replace("🎯 Target", "❌ Not built"),
                            today=md_inline(r["today"]), gaps=sorted(set(r["gaps"]) & set(G)), pts=pts))
    else:  # fallback: Capabilities items (read-only import; its main is guarded)
        import capabilities as cap
        for c, pl, step, what, _aws, st, today, _ag in cap.STEPS:
            extra = " ".join(x.replace("gap:", "gap ").replace("tgt:", "") for x in sum(cap.PROD.get(c, ([], [], [])), []))
            g, pts = _maps(today + " " + extra)
            code = cap.SUBJ.get(c, "").split(" ")[0]
            out.append(dict(k="capabilities", p="admin" if c == "fadm" else _PL.get(pl, "shared"), j=code, jt=jn.get(code, ""), step=step, what=what,
                            st=st, stw=" ".join(TS_ST[st]), today=today, gaps=g, pts=pts))
    fn, _, planes = _arch_data()
    for pl, items in fn.items():
        d = planes[pl]  # the whole plane first: status, gaps and AWS services from arch2 PLANES
        g, pts = _maps(d["status"])
        st = {"Works": "ok", "Partial": "part", "Lacking": "lack"}[d["status"].split(":")[0]]
        out.append(dict(k="f", p=_PL[pl], j="", jt="", step="Whole plane: " + d["name"], what=d["role"], st=st, stw=" ".join(TS_ST[st]),
                        today=d["status"], gaps=sorted(set(g) | set(d["gaps"])), pts=pts, aws=d["aws"]))
        for j, step, st, what, aws, today in items:
            g, pts = _maps(today)
            out.append(dict(k="f", p=_PL[pl], j=j, jt=jn.get(j, ""), step=step, what=what, st=st, stw=" ".join(TS_ST[st]), today=today, gaps=g, pts=pts, aws=aws))
    for p, step, what, st, today, g, pts in TS_V5:
        out.append(dict(k="v5", p=p, j="v5", jt="v5 to v8 owner decisions", step=step, what=what, st=st, stw=" ".join(TS_ST[st]), today=today, gaps=sorted(set(g) & set(G)), pts=pts))
    for r in out:
        assert r["p"] in TS_PW and r["st"] in TS_ST, r
    return out


# Moved from the How it works › Reference table "Live, library-only and roadmap" and the "Optional and roadmap" box
# (arch.py at HEAD before the v4 rule). Target-only chips became Gaps status: 🎯 Target -> ❌ Not built.
TS_LIVE = [
    ("Console stack", "Template complete; hosted e2e exists"),
    ("Shared Gateway, Policy Engine, interceptors", "Template complete; Gateway off by default, staged rollout"),
    ("SDK 0.4.4 on CodeArtifact", "Published; publication switches closed now"),
    ("Control bundle to runtime", "❌ Not implemented"),
    ("Executor overrides", "🟡 Stored, not enforced"),
    ("SDK identity and routing interceptors", "Library only, not on the deployed path"),
    ("Production Temporal", "Implemented, not provisioned (owner-deferred)"),
    ("AgentCore Runtime, Memory, Identity, Registry, Guardrails", "SDK adapters; adopters provision them"),
    ("Admin persona, Users and access screen (P7)", "❌ Not built"),
    ("Persona rename: Platform Controller, Executor, Execute (P8)", "❌ Not built"),
    ("AIGP assistive agents (P9)", "🟡 Partial: target not built; today the Console assistant makes proposals"),
    ("Execution bound by the hub and spoke bundles: the deployment gate checks the plan (P10)", "❌ Not built"),
    ("Spokes as Cognito groups with Console-enforced scopes, and signed spoke bundles (P11)", "❌ Not built. To be built: CTL-2"),
    ("Build Review agent with an AWS Security Agent hook (P12)", "❌ Not built. To be built: BLD-4"),
    ("Platform-wide observability plane: Execute for all use cases, LoB and use-case filters, CloudWatch Omni with click-through (P13)", "❌ Not built. To be built: OBS-1"),
    ("Temporal production: ECS + Multi-AZ RDS + VPC", "Implemented, not provisioned (owner-deferred)"),
    ("Temporal validation", "One-off EC2 per check"),
    ("RAG: Bedrock Knowledge Base template", "Optional"),
    ("X-Ray, Step Functions", "❌ Not in any template"),
]


def _live():
    trs = "".join(f'<tr><th scope="row">{esc(a)}</th><td>{esc(b)}</td></tr>' for a, b in TS_LIVE)
    return drawer("ts-live", "Live, library-only and not built",
                  f'<div class="con-tw"><table><thead><tr><th scope="col">Item</th><th scope="col">Status</th></tr></thead><tbody>{trs}</tbody></table></div>'
                  '<p class="muted">The last four rows were the architecture figure\'s "Optional and roadmap" box.</p>', "tsx-c")


def _console():
    """Console status drawers (moved out of the Console view by the v4 rule). console.py is read-only here."""
    import console as con  # main is guarded
    def walk(h):
        return re.sub(r'<br><button type="button" class="con-link" data-con-walk="\w+">Walk this journey</button>', "", h)
    role = {k: t for _n, k, t, *_ in con.ROLE_TABLE}
    ds = (drawer("ts-roles", "Access by persona: today's Console roles", walk(con.role_table()) + con.ROLES_NOTE + con.NAV_BA + con.MK_NOTE, "tsx-c")
          + drawer("ts-dvp", "Demo vs production: what the Console shows", con.DVP_NOTE + con.dvp_table(), "tsx-c"))
    return role, ds


CSS = """
.gpx .gp-mt{font-size:13px}
.gpx .gp-pvl{list-style:none;margin:8px 0 0;padding:0;display:grid;gap:8px}
.gpx .gp-pvl li{display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.gpx .gp-pp{font-size:12px;font-weight:700;color:var(--c);border:1px solid var(--c);border-radius:4px;padding:1px 8px}
.gpx .gp-pa{font-size:13px;color:#414d5c}
.gpx .gp-pt{max-width:900px}
.gpx .gp-pt ul{margin:0;padding-left:18px;font-size:13px;columns:2;column-gap:32px}.gpx .gp-pt li{margin:2px 0}
@media (max-width:760px){.gpx .gp-pt ul{columns:1}}
.gpx .gp-sum{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 14px}
.gpx .gp-sum span{background:#f2f3f3;border-radius:14px;padding:3px 12px;font-size:13px}
.gpx .gp-sum b{font-size:15px}
.gpx .gp-two{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.15fr);gap:20px;align-items:start}
.gpx .gp-h3{font-size:15px;margin:0 0 8px}
.gpx .gp-top ol{list-style:none;margin:0;padding:0}
.gpx .gp-top li{display:grid;grid-template-columns:24px minmax(0,1fr) auto 112px 48px;gap:8px;align-items:center;padding:5px 4px;border-bottom:1px solid #eaeded;font-size:13px}
.gpx .gp-top li.gp-dim{opacity:.3}
.gpx .gp-rk{font-weight:700;color:#414d5c}
.gpx .gp-tef{font-size:12px;color:#414d5c;line-height:1.25}
.gpx .gp-tbar{height:10px;background:#f2f3f3;border-radius:3px;overflow:hidden}.gpx .gp-tbar span{display:block;height:100%;background:#ff9900}
.gpx .gp-small{font-size:12px;color:#414d5c;margin:6px 0 0}
.gpx .gp-mx{margin:12px 0 8px}.gpx .gp-tw{margin:0}
.gpx .gp-mx figcaption{font-size:13px;color:#414d5c;margin:0 0 8px}
.gpx .gp-mbody{display:grid;grid-template-columns:minmax(0,1fr) 92px;gap:10px}
.gpx .gp-mrow{position:relative;display:grid;grid-template-columns:88px minmax(0,1fr);border-bottom:1px dashed #d5dbdb}
.gpx .gp-ylab{font-size:12px;font-weight:700;align-self:center}
.gpx .gp-plot{position:relative;margin:0 14px;background:repeating-linear-gradient(90deg,transparent 0,transparent calc(16.666% - 1px),#eaeded calc(16.666% - 1px),#eaeded 16.666%)}
.gpx .gp-dot{position:absolute;transform:translateX(-50%);width:26px;height:26px;border-radius:50%;background:var(--c);color:#fff;font-size:11px;font-weight:700;line-height:26px;text-align:center;text-decoration:none;box-shadow:0 0 0 2px #fff;transition:transform .15s,opacity .15s;z-index:1}
.gpx .gp-dot:hover,.gpx .gp-dot:focus-visible{transform:translateX(-50%) scale(1.2);outline:3px solid #0972d3;outline-offset:1px;z-index:2}
.gpx .gp-dot.gp-dim{opacity:.18}
.gpx .gp-dot.gp-on{box-shadow:0 0 0 3px #0972d3}
.gpx .gp-rng{position:absolute;height:4px;border-radius:2px;background:var(--c);opacity:.35}
.gpx .gp-xax{position:relative;height:20px;margin:0 14px 0 102px;font-size:11px;color:#414d5c}
.gpx .gp-xax span{position:absolute;transform:translateX(-50%);top:3px;white-space:nowrap}
.gpx .gp-necol{border-left:1px dashed #d5dbdb;padding-left:10px;display:flex;flex-wrap:wrap;gap:6px;align-content:flex-start}
.gpx .gp-necol p{margin:0;font-size:11px;color:#414d5c;width:100%}
.gpx .gp-ne{position:static;transform:none}
.gpx .gp-ne:hover,.gpx .gp-ne:focus-visible{transform:scale(1.2)}
.gpx .gp-leg{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;margin:8px 0 0}
.gpx .gp-leg i,.gpx .gp-f i{display:inline-block;width:10px;height:10px;border-radius:50%;margin-right:5px;vertical-align:-1px}
.gpx .gp-filters{position:sticky;top:var(--pp-top,0px);z-index:3;background:#fff;border-bottom:1px solid #d5dbdb;padding:8px 0;margin:0 0 8px}
.gpx .gp-frow2 .gp-flab{min-width:0}
.gpx .gp-mf>summary{display:inline-block;cursor:pointer;font-size:12px;font-weight:700;color:#034b8c;padding:4px 8px;border:1px solid #d5dbdb;border-radius:14px;list-style:none}.gpx .gp-mf>summary::-webkit-details-marker{display:none}
.gpx .gp-mf>summary:focus-visible{outline:3px solid #0972d3;outline-offset:1px}.gpx .gp-mf{position:relative}.gpx .gp-mf[open]>div{position:absolute;z-index:4;top:100%;left:0;background:#fff;border:1px solid #d5dbdb;border-radius:8px;padding:10px;box-shadow:0 4px 12px rgba(0,7,22,.15);width:max-content}.gpx .gp-mf>div{display:flex;flex-wrap:wrap;gap:8px;align-items:center;padding-top:8px}.gpx .gp-frow2 select{max-width:220px}
.gpx .gp-frow{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:4px 0}
.gpx .gp-frow>div{display:flex;flex-wrap:wrap;gap:4px}
.gpx .gp-flab{font-size:12px;font-weight:700;color:#414d5c;min-width:64px}
.gpx .gp-f{font-size:12px;padding:3px 9px;border-radius:14px}
.gpx .gp-c{opacity:.75;font-weight:700;margin-left:2px}
.gpx select,.gpx input[type=search]{font:inherit;font-size:13px;padding:4px 8px;border:1px solid #879596;border-radius:6px;max-width:330px}
.gpx input[type=search]{width:220px}
.gpx select:focus-visible,.gpx input:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
.gpx .gp-count{font-size:13px;font-weight:700;margin-left:auto}
.gpx .gp-tw{overflow-x:auto}
.gpx .gp-tab{width:100%;border-collapse:collapse}.gpx .gp-tab th{background:#fff;font-size:12px;text-align:left;color:#414d5c;padding:6px 8px;border-bottom:1px solid #d5dbdb}
.gpx .gp-tab td{font-size:13px;line-height:1.35;vertical-align:middle;padding:2px 8px;border-bottom:1px solid #eaeded}
.gpx .gp-n{font-weight:700;width:28px}
.gpx .gp-tgl{all:unset;cursor:pointer;font-weight:600}.gpx .gp-tgl:hover{text-decoration:underline;color:#034b8c}
.gpx .gp-tgl:focus-visible{outline:3px solid #0972d3;outline-offset:2px}
.gpx .gp-tgl:hover span:last-child{text-decoration:underline}
.gpx .gp-car{display:inline-block;transition:transform .15s;color:#687078}
.gpx .gp-tgl[aria-expanded=true] .gp-car{transform:rotate(90deg)}
.gpx .gp-pl{font-size:12px;white-space:nowrap}.gpx .gp-pl i{display:inline-block;width:10px;height:10px;border-radius:50%}
.gpx .gp-sv{font-size:12px;white-space:nowrap;color:#414d5c}.gpx .gp-sv i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:#aab7b8}.gpx .gp-sv.sev-h i{background:#d13212}.gpx .gp-sv.sev-m i{background:#f89256}.gpx .gp-sv.sev-h{color:#a50e0e;font-weight:700}
.gpx .gp-ef{white-space:nowrap;font-size:12px}
.gpx .gp-nowp{font-size:12px;color:#414d5c;font-style:italic}
.gpx .gp-det td{background:#fafafa}
.gpx .gp-dl{margin:0;display:grid;gap:10px}
.gpx .gp-dl dt{font-weight:700;color:#414d5c}.gpx .gp-dl dd{margin:0}
.gpx .gp-wpl{margin:0 0 8px;padding-left:16px}
.gpx tr.gp-hit>td{background:#f2f8fd!important;box-shadow:inset 0 1px 0 #0972d3,inset 0 -1px 0 #0972d3}
.gpx .gp-empty{padding:12px;background:#f2f3f3;border-radius:8px}
@media (max-width:760px){.gpx .gp-tgl{white-space:normal}.gpx .gp-pl,.gpx .gp-tab th:nth-child(3){display:none}.gpx .gp-filters{position:static}.gpx .gp-mbody{grid-template-columns:1fr;overflow-x:auto}.gpx .gp-mrows{min-width:620px}.gpx .gp-necol{border-left:0;padding-left:0}.gpx .gp-mrow{grid-template-columns:64px minmax(0,1fr)}.gpx .gp-xax{margin-left:78px}}
@media (prefers-reduced-motion:reduce){.gpx .gp-dot,.gpx .gp-car{transition:none}}
@media print{.gpx .gp-filters,.gpx .gp-empty{display:none}.gpx .gp-row[hidden]{display:table-row!important}}
.gpx .gp-mx{overflow-x:auto}.gpx .gp-mrows{min-width:560px}
"""

# ---------------------------------------------------------------- today-vs-target rows per gap (v11: no separate view)
ROW_FIX = {"S146": "ok"}  # versioned, digest-bound profiles exist (control_profiles.py:21-41): GAPS-REDERIVE row S146 note


def _key(kind, *parts):
    return (kind,) + tuple(plain(md_inline(x)).lower()[:60] for x in parts)


def ts_rows():
    """Every today-vs-target row and the gaps it maps to (source/gaps-rederive-mapping.json, spot-checked). Rows join the mapping by content
    (view, journey, step), not by position, so rows added later fail loudly until they are mapped; r["id"] is the research id."""
    _, jn = _arch_fn()
    rows = _rows(jn)
    raw = iter(json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "status_data.json"), encoding="utf-8")))
    m = {}
    for x in json.load(open(MAP_JSON, encoding="utf-8")):
        k = (_key("S", x["view"], x["journey"], x["step"]) if x["src"] == "status_data.json" else
             _key("F", x["journey"], x["step"]) if x["src"].startswith("arch2") else _key("V", x["step"]))
        assert k not in m, k
        m[k] = x
    for r in rows:
        if r["k"] == "f":
            k = _key("F", r["j"], r["step"])
        elif r["k"] == "v5":
            k = _key("V", r["step"])
        else:
            x = next(raw)
            k = _key("S", x["view"], x["journey"], x["step"])
        assert k in m, f"today-vs-target row not in the gap mapping: {k}"
        x = m.pop(k)
        r["id"], r["map"] = x["id"], x["map"]
        assert all(n in G for n in r["map"]), r["id"]
        if r["id"] in ROW_FIX:
            r["st"] = ROW_FIX[r["id"]]
            r["stw"] = " ".join(TS_ST[r["st"]])
    assert not m, f"mapping rows with no today-vs-target row: {sorted(x['id'] for x in m.values())}"
    return rows


TS = ts_rows()
GAP_ROWS = {g["n"]: [r for r in TS if g["n"] in r["map"]] for g in GAPS}
WORKS = [r for r in TS if not r["map"]]
assert len(TS) == 336 and len(WORKS) == 26, (len(TS), len(WORKS))
assert not [g["n"] for g in GAPS if not GAP_ROWS[g["n"]] and g["n"] not in (48, 49, 51, 52)], "only 48, 49, 51, 52 have no row"


def ts_item(r):
    gl, _ = TS_ST[r["st"]]
    where = " · ".join(x for x in (TS_PW[r["p"]], plain(r["jt"]) if r["jt"] else "") if x)
    body = (f'<p><b>Today.</b> {r["today"]}</p>' + (f'<p><b>Target.</b> {r["what"]}</p>' if r["what"] else "")
            + (f'<p class="muted">AWS services: {esc(r["aws"]).replace("🎯", "target:")}</p>' if r.get("aws") else ""))
    return (f'<details class="gp-ts"><summary><span class="gp-tsg" role="img" aria-label="{esc(r["stw"])}" title="{esc(r["stw"])}">{gl}</span>'
            f'<b>{esc(plain(r["step"]))}</b> <span class="muted">{esc(where)} · {r["id"]}</span></summary><div>{body}</div></details>')


def ts_block(rows):
    c = {s: sum(TS_ST[r["st"]][0] == s for r in rows) for s in ("✅", "🟡", "❌")}
    head = " · ".join(f"{s} {n}" for s, n in c.items() if n)
    return f'<p class="muted">{len(rows)} steps: {head}</p>' + "".join(ts_item(r) for r in rows)


def short_eff(g):
    """Row hours: the number only; the full effort wording is in the details."""
    e = plain(g["eff"])
    if not g["hrs"]:
        if e.startswith("in gap") or e.startswith("deferred"):
            return e.split(" (")[0]
        return "in " + g["wps"][0] + (f" +{len(g['wps']) - 1}" if len(g["wps"]) > 1 else "")
    return rng(*g["hrs"]) + " h" + (" est." if "(est.)" in e else "") + ("+" if "buffer" in e or "scope grew" in e else "")


def gap_drawer(g):
    n = g["n"]
    wps = GAP_WP.get(n, [])
    pkg = GAP_PKG.get(n, "")
    wp_det = "".join(f'<li>{wp_link(w)} {WPS[w]["t"]} (wave {WPS[w]["wave"]}): {WPS[w]["goal"]} <span class="muted">({WPS[w]["eff"]})</span></li>' for w in wps)
    if not wps:
        wp_det = (f'<li>Deferred in the <a href="{PLAN_MD}#20-gap-coverage">implementation plan</a>, with the reason there.</li>' if n in DEFERRED
                  else "<li>No work package yet in the implementation plan.</li>")
    rows = GAP_ROWS[n]
    tsv = ts_block(rows) if rows else '<p class="muted">No today-vs-target step: this gap comes from the request-path analysis (REQUEST-LATENCY).</p>'
    alias = f' · was plane target <button type="button" class="pp-dbtn" data-drawer="pt-{GAP_PT[n]}">{GAP_PT[n]}</button>' if n in GAP_PT else ""
    body = (f'<dl class="gp-dl"><div><dt>What is wrong</dt><dd>{g["title"]}.{" " + g["rest"] if g["rest"] else ""}</dd></div>'
            f'<div><dt>Plane · severity · launch</dt><dd>{g["plane"]} · {esc(g["sevraw"])} · {g["launch"]} · blocks {g["blocks"]}{alias}</dd></div>'
            f'<div><dt>Personas</dt><dd>{esc(g["persw"])}</dd></div>'
            + (f'<div><dt>Plane model</dt><dd>Defined in {GAP_MODEL[n][0]}, enforced or run in {GAP_MODEL[n][1]} (the list keeps the recorded plane)</dd></div>' if model_tag(g) else '')
            + f'<div><dt>Fix</dt><dd>{g["fix"]}</dd></div><div><dt>Effort</dt><dd>{g["eff"]}</dd></div>'
            f'<div><dt>Work package</dt><dd><ul class="gp-wpl">{wp_det}</ul></dd></div>'
            + (f'<div><dt>Milestone</dt><dd><a href="#decide/decision">{PKG_T[pkg]}</a></dd></div>' if pkg
               else '<div><dt>Milestone</dt><dd class="muted">None (deferred).</dd></div>')
            + f'<div><dt>Today vs target</dt><dd>{tsv}</dd></div>'
            + f'<div><dt>See it</dt><dd>{ax_link(gap_lane(g))} · details in {g["det"]}</dd></div></dl>')
    return drawer(f"gap-{n}-d", f'Gap {n} · {g["title_p"]}', body, "gpx")


def row_title(g):
    """Long new-gap titles show their head in the row (the part before the colon); the drawer has the full title."""
    t = g["title"]
    return t.split(":")[0] if g["n"] >= 28 and ":" in plain(t) and "<" not in t.split(":")[0] else t


def table():
    trs = []
    for i, g in enumerate(ORDER):
        n = g["n"]
        wps = GAP_WP.get(n, [])
        pkg = GAP_PKG.get(n, "")
        text = " ".join([plain(g["title"]), plain(g["rest"]), plain(g["fix"]), plain(g["plane"]), " ".join(wps), g["sevw"], g["persw"], g["launch"],
                         plain(g["eff"]), model_txt(n) if n in GAP_MODEL else "", GAP_PT.get(n, "")]).lower()
        blk = {"Both": "demo prod", "Demo": "demo", "Prod": "prod"}[g["blocks"]]
        trs.append(
            f'<tr id="gap-{n}" class="gp-row" data-drawer="gap-{n}-d" data-i="{i}" data-area="{g["area"]}" data-sev="{g["sev"]}" data-wp="{" ".join(wps) or "none"}" '
            f'data-pkg="{pkg or "none"}" data-pers="{" ".join(g["pers"])}" data-blk="{blk}" data-launch="{g["launch"]}" data-text="{esc(text)}">'
            f'<td class="gp-n">{n}</td><td><button type="button" class="gp-tgl" data-drawer="gap-{n}-d" title="{esc(g["title_p"])}">{row_title(g)}</button></td>'
            f'<td class="gp-pl"><i style="background:{AREA_COL[g["area"]]}" role="img" aria-label="{AREA_WORD[g["area"]]}" title="{AREA_WORD[g["area"]]}"></i></td>'
            f'<td class="gp-sv sev-{g["sev"]}"><i aria-hidden="true"></i>{g["sevw"]}</td>'
            f'<td class="gp-la" title="{g["launch"]}; blocks {g["blocks"]}">{g["blocks"]}</td><td class="gp-ef">{short_eff(g)}</td></tr>')
    return (f'<div class="gp-tw"><table class="gp-tab"><caption class="vh">All {N_GAPS} gaps. Select a gap for its fix and its today-vs-target steps.</caption><thead><tr>'
            '<th scope="col">#</th><th scope="col">Gap</th><th scope="col">Area</th><th scope="col">Severity</th>'
            '<th scope="col">Blocks</th><th scope="col">Hours</th></tr></thead><tbody>' + "".join(trs) + "</tbody></table></div>"
            f'<p class="gp-more" id="gp-more"><button type="button" class="pp-btn" data-gp-all>Show all {N_GAPS} gaps</button></p>'
            '<p class="gp-empty" id="gp-empty" hidden>No gap matches these filters. <button type="button" class="pp-btn" data-gp-reset>Clear filters</button></p>'
            + "".join(gap_drawer(g) for g in GAPS))


def filters():
    acount = {k: sum(g["area"] == k for g in GAPS) for k, _, _ in AREAS}
    scount = {s: sum(g["sev"] == s for g in GAPS) for s, _ in SEVS}
    pcount = {p: sum(p in g["pers"] for g in GAPS) for p in PERSONAS5}
    bcount = {b: sum(g["blocks"] in (b.capitalize(), "Both") for g in GAPS) for b in BLK_T}
    lcount = {x: sum(g["launch"] == x for g in GAPS) for x in LAUNCH}
    area = "".join(f'<option value="{k}">{w} ({acount[k]})</option>' for k, w, c in AREAS)
    pers = "".join(f'<option value="{p}">{PERSONA_WORD[p]} ({pcount[p]})</option>' for p in PERSONAS5)
    blk = "".join(f'<option value="{b}">{t} ({bcount[b]})</option>' for b, t in BLK_T.items())
    lau = "".join(f'<option value="{x}">{x} ({lcount[x]})</option>' for x in LAUNCH)
    sev = "".join(f'<button type="button" class="pp-btn gp-f" data-f="sev" data-v="{s}" aria-pressed="false">{w} <span class="gp-c">{scount[s]}</span></button>'
                  for s, w in SEVS)
    wpo = "".join(f'<option value="{w}" title="{esc(plain(d["t"]))}">{w} {esc(SHORT[w])}</option>' for w, d in WPS.items() if any(w in GAP_WP.get(g["n"], []) for g in GAPS))
    pko = "".join(f'<option value="{p}">{esc(t)}</option>' for p, t in PKG_T.items())
    return (
        f'<div class="gp-filters" role="search" aria-label="Filter the {N_GAPS} gaps" id="gp-filters"><div class="gp-frow">'
        f'<label class="vh" for="gp-area">Plane</label><select id="gp-area"><option value="">Plane</option>' + area + '</select>'
        '<label class="vh" for="gp-pers">Persona</label><select id="gp-pers"><option value="">Persona</option>' + pers + '</select>'
        '<label class="vh" for="gp-blk">Demo or production</label><select id="gp-blk"><option value="">Demo or prod</option>' + blk + '</select>'
        '<span class="vh" id="gp-fs">Severity</span><div role="group" aria-labelledby="gp-fs">'
        '<button type="button" class="pp-btn gp-f" data-f="sev" data-v="" aria-pressed="true">All</button>' + sev + '</div>'
        '<label class="vh" for="gp-q">Search</label><input type="search" id="gp-q" placeholder="Search, for example Gateway">'
        '<details class="gp-mf" id="gp-mf"><summary>More filters</summary><div>'
        '<label class="gp-flab" for="gp-launch">Launch</label><select id="gp-launch"><option value="">All</option>' + lau + '</select>'
        '<label class="gp-flab" for="gp-wp">Work package</label><select id="gp-wp"><option value="">All</option>'
        + wpo + '<option value="none">Deferred</option></select>'
        '<label class="gp-flab" for="gp-pkg">Milestone</label><select id="gp-pkg"><option value="">All</option>' + pko
        + '<option value="none">Deferred</option></select>'
        '<button type="button" class="pp-btn" data-gp-reset>Clear filters</button></div></details>'
        '<span class="gp-count" id="gp-count" aria-live="polite"></span></div></div>')


def works_drawer():
    return drawer("gp-works", f"Works today: {len(WORKS)} steps with no gap",
                  '<p>These today-vs-target steps work today, or are a demo or production switch item that is not a defect, so they map to no gap. '
                  'They were in the old Today vs target view.</p>' + ts_block(WORKS), "gpx")


def targets():
    """P1-P13: since v11 each is a numbered gap (28-42); the rows link to the gaps."""
    rows, ds = [], []
    for d in PT:
        gl = " ".join(gap_link(n) for n in d["gaps"])
        wl = " ".join(wp_link(w) + f' <span class="muted">{WPS[w]["eff"]}</span>' for w in d["wps"])
        rows.append(f'<li class="pt-r"><b class="pt-k">{d["k"]}</b>{dbtn("pt-" + d["k"], esc(d["t"]), "pt-t")}'
                    f'<span class="pt-p">{d["plane"]}</span><span class="pt-s">{d["st"]} {ST[d["st"]]}</span><span class="pt-g">{gl}</span></li>')
        now = "".join(f'<li>{gap_link(n, label=f"Gap {n}")} {G[n]["title"]} <span class="muted">({G[n]["sevw"]}, {G[n]["launch"]}, {plain(G[n]["eff"])})</span></li>' for n in d["gaps"])
        ds.append(drawer("pt-" + d["k"], f'{d["k"]} · {plain(d["t"])}',
                         f'<dl><div><dt>Target</dt><dd>{d["what"]}</dd></div><div><dt>Plane</dt><dd>{d["plane"]}</dd></div>'
                         f'<div><dt>Today</dt><dd>{d["today"]}</dd></div><div><dt>Now numbered as</dt><dd><ul class="pt-now">{now}</ul></dd></div>'
                         + (f'<div><dt>To be built</dt><dd>{wl}, wave {", ".join(WPS[w]["wave"] for w in d["wps"])}</dd></div>' if wl else "") + '</dl>'))
    body = (f'<ol class="pt-l" id="gp-ptd" aria-label="Plane targets {PT_RANGE}"><li class="pt-r pt-h" aria-hidden="true" id="sc-ptargets"><span>ID</span><span>Target</span><span>Plane</span><span>Today</span><span>Now gap</span></li>'
            + "".join(rows) + '</ol>'
            '<p class="pt-note">Each target is now a numbered gap; P5 and P9 are split in two. Policy from Control is <a href="#gap-2">gap 2</a>. '
            '<a href="platform-planes.md#plane-model-targets">Source →</a></p>' + "".join(ds))
    return view("targets", f"Plane targets {PT_RANGE}",
                f"{len(PT)} targets from the agreed plane model and personas, now gaps 28–42. None exists in full today.", f'<div class="ptx">{body}</div>')


T_CSS = """
.ptx .pt-l{list-style:none;margin:0;padding:0;border-top:1px solid #d5dbdb;max-width:1100px}
.ptx .pt-r{display:grid;grid-template-columns:44px minmax(0,1fr) 170px 96px 170px;gap:12px;align-items:center;padding:7px 8px;border-bottom:1px solid #eaeded;font-size:13px}
.ptx .pt-h{font-size:12px;color:#414d5c;font-weight:600}
.ptx .pt-t{all:unset;cursor:pointer;font-weight:600;color:#161d26}.ptx .pt-t:hover{text-decoration:underline;color:#034b8c}
.ptx .pt-t:focus-visible{outline:3px solid #0972d3;outline-offset:2px}
.ptx .pt-p,.ptx .pt-s{color:#414d5c;font-size:12px}
.ptx .pt-note{font-size:13px;margin:16px 0 0;max-width:900px}
.pt-now{margin:0;padding-left:18px}
@media (max-width:760px){.ptx .pt-r{grid-template-columns:36px minmax(0,1fr) 100px;row-gap:0}.ptx .pt-s{grid-area:1/3}.ptx .pt-p{grid-area:2/2}.ptx .pt-g{grid-area:2/3;white-space:nowrap}.ptx .pt-g::before{content:"Gap ";font-size:12px;color:#414d5c}
.ptx .pt-t{min-height:40px;display:inline-flex;align-items:center}.ptx .pt-h{display:none}}
"""


CSS_ADD = """
.gpx .gp-la{font-size:12px;white-space:nowrap;color:#414d5c}
.gpx .gp-more{margin:8px 0 0}
.gpx .gp-ts{border-bottom:1px solid #eaeded;padding:3px 0}
.gpx .gp-ts>summary{cursor:pointer;font-size:13px;list-style:none;padding:3px 0}
.gpx .gp-ts>summary::-webkit-details-marker{display:none}
.gpx .gp-ts>summary:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
.gpx .gp-ts>div{padding:2px 0 6px 24px;font-size:13px}.gpx .gp-ts>div p{margin:0 0 6px}
.gpx .gp-tsg{display:inline-block;width:22px}
.gpx .muted{color:#687078;font-size:12px}
@media (max-width:760px){.gpx .gp-la,.gpx .gp-tab th:nth-child(5){display:none}}
"""

JS = r"""
var root=document.getElementById('tab-gaps'); if(!root) return;
"""+DRAWER_JS+r"""
var N=""" + str(N_GAPS) + r""", LIMIT=""" + str(LIMIT) + r""";
var rows=[].slice.call(root.querySelectorAll('tr.gp-row')), dots=[].slice.call(document.querySelectorAll('#gp-mxd .gp-dot'));
var st={}, all=false, sel={area:'#gp-area',pers:'#gp-pers',blk:'#gp-blk',launch:'#gp-launch',wp:'#gp-wp',pkg:'#gp-pkg'}, q=root.querySelector('#gp-q');
Object.keys(sel).forEach(function(k){sel[k]=root.querySelector(sel[k]);});
var reduce=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
function has(list,v){return (' '+list+' ').indexOf(' '+v+' ')>=0;}
function match(r){
  if(st.area&&r.dataset.area!==st.area) return false;
  if(st.sev&&r.dataset.sev!==st.sev) return false;
  if(st.pers&&!has(r.dataset.pers,st.pers)) return false;
  if(st.blk&&!has(r.dataset.blk,st.blk)) return false;
  if(st.launch&&r.dataset.launch!==st.launch) return false;
  if(st.wp&&!has(r.dataset.wp,st.wp)) return false;
  if(st.pkg&&(st.pkg==='any'?r.dataset.pkg==='none':r.dataset.pkg!==st.pkg)) return false;
  if(st.q){var words=st.q.toLowerCase().split(/\s+/).filter(Boolean),t=r.dataset.text+' gap '+r.id.slice(4);
    for(var i=0;i<words.length;i++) if(t.indexOf(words[i])<0) return false;}
  return true;
}
function active(){return ['area','sev','pers','blk','launch','wp','pkg','q'].some(function(k){return st[k];});}
function apply(){
  var shown={},n=0,m=0,lim=!all&&!active();
  rows.forEach(function(r){var ok=match(r); if(ok) m++; var vis=ok&&(!lim||+r.dataset.i<LIMIT); r.hidden=!vis; if(vis){n++;} if(ok) shown[r.id.slice(4)]=1;});
  dots.forEach(function(d){d.classList.toggle('gp-dim',!shown[d.dataset.n]);});
  root.querySelectorAll('.gp-f').forEach(function(b){b.setAttribute('aria-pressed',(st[b.dataset.f]||'')===b.dataset.v?'true':'false');});
  Object.keys(sel).forEach(function(k){sel[k].value=st[k]||'';}); if(q.value!==(st.q||'')) q.value=st.q||'';
  root.querySelector('#gp-count').textContent=(m===N?(lim?'Top '+n+' of '+N:'All '+N+' gaps'):m+' of '+N+' gaps')+(st.label?' · '+st.label:'');
  root.querySelector('#gp-more').hidden=!lim;
  root.querySelector('#gp-empty').hidden=m>0;
}
function show(f){st={}; ['area','sev','pers','blk','launch','wp','pkg','q','label'].forEach(function(k){st[k]=(f&&f[k])||'';}); apply();}
root.addEventListener('click',function(e){
  var b=e.target.closest('.gp-f'); if(b){st[b.dataset.f]=b.dataset.v; st.label=''; apply(); return;}
  if(e.target.closest('[data-gp-all]')){all=true; apply(); return;}
  if(e.target.closest('[data-gp-reset]')){show({}); return;}
});
Object.keys(sel).forEach(function(k){sel[k].addEventListener('change',function(){st[k]=sel[k].value; st.label=''; apply();});});
q.addEventListener('input',function(){st.q=q.value.trim(); st.label=''; apply();});
q.addEventListener('keydown',function(e){if(e.key==='Escape'&&q.value){e.stopPropagation(); st.q=''; apply();}});
var lastHit=null;
function focus(n){
  var r=document.getElementById('gap-'+n); if(!r) return;
  if(!match(r)) show({});
  if(r.hidden){all=true; apply();}
  if(lastHit) lastHit.classList.remove('gp-hit');
  dots.forEach(function(d){d.classList.toggle('gp-on',d.dataset.n==String(n));});
  r.classList.add('gp-hit'); lastHit=r;
  r.scrollIntoView({block:'center',behavior:reduce?'auto':'smooth'});
}
function openMe(){if(root.hidden&&window.AIGP) AIGP.openTab('gaps');}
window.ppGaps={show:function(f){openMe(); show(f||{});},focus:function(n){openMe(); focus(n); openD('gap-'+n+'-d');}};
var PK={demo:'Demo milestone (D0–D3)',prod:'Production-readiness milestone (P0–P3)'};
/* #gap-N links and loads: the shell router shows the list, then fires aigp:reveal; it opens the drawer after this returns */
document.addEventListener('aigp:reveal',function(e){var m=/^gap-(\d+)$/.exec(e.detail.id); if(m){focus(+m[1]); e.detail.scrolled=true;}});
document.addEventListener('click',function(e){
  var f=e.target.closest('[data-pp-area],[data-pp-pkg],[data-pp-gwp]'); if(!f) return;
  var o={}; if(f.dataset.ppArea){o.area=f.dataset.ppArea;}
  if(f.dataset.ppPkg){o.pkg=f.dataset.ppPkg; o.label=PK[f.dataset.ppPkg]||'';}
  if(f.dataset.ppGwp){o.wp=f.dataset.ppGwp;}
  setTimeout(function(){window.ppGaps.show(o);},0);
});
show({});
"""


def build():
    hi = sum(g["sev"] == "h" for g in GAPS)
    me = sum(g["sev"] == "m" for g in GAPS)
    lo = sum(g["sev"] == "l" for g in GAPS)
    nwp = [g["n"] for g in GAPS if g["n"] not in GAP_WP]
    role, cds = _console()
    about = drawer("gp-about", "About this list",
        f"<p>One list of {N_GAPS} gaps (v11): 1–27 from the architecture review, 28–67 from the target design (the plane targets P1–P13, the request-path analysis and the v5–v13 journeys). None is closed. "
        "Each gap shows its today-vs-target steps; steps that work today are in Works today.</p>"
        f"<p>{N_GAPS - len(nwp)} gaps map to a work package of the <a href=\"{PLAN_MD}\">implementation plan</a>; {len(nwp)} deferred ({', '.join(map(str, nwp))}). "
        f"The Hours column keeps each gap's review estimate where one exists; {len(IN_WP)} gaps have none and name the work package that closes them, with its plan hours in the details. "
        f"Gaps {', '.join(map(str, GREW))} grew beyond their review hours. The plan's work hours supersede every review estimate.</p>"
        "<p>Launch: demo-needed, prod-needed or later. Blocks: Demo, Prod or Both. For gaps 1–27 the launch tag follows Blocks (inference).</p>"
        "<p>A gap is listed under the first plane it names, where its hours count (gap 2 is Control → Execution, gap 5 is Control → Build).</p>"
        '<p>Effort is in engineer-hours from the architecture review; "(est.)" marks estimates made for this document. '
        'Source: <a href="platform-planes.md#consolidated-gap-table">platform-planes.md</a>.</p>')
    links = ('<p class="pp-links">' + dbtn("gp-works", f"Works today ({len(WORKS)})") + dbtn("ts-roles", "Access by persona") + dbtn("ts-dvp", "Demo vs production")
             + dbtn("ts-live", "Live, library-only and not built") + dbtn("gp-mxd", "Severity × effort chart") + dbtn("gp-pv", "Plane view")
             + dbtn("gp-about", "About this list") + f'<a class="pp-tl" href="#gaps/targets" data-pp-ptargets>Plane targets {PT_RANGE} →</a></p>')
    body = view("list", f"All {N_GAPS} gaps", f"{hi} 🔴 High · {me} 🟠 Medium · {lo} ⚪ Low. A gap opens its fix and today-vs-target steps.",
                '<div class="gpx">' + filters() + table() + links + matrix() + plane_view() + about + works_drawer() + "</div>"
                + f'<div class="tsx">{cds}{_live()}</div>')
    return wrap("gaps", body, CSS + CSS_ADD + TS_CSS, JS)


TS_CSS = """
.tsx .muted{color:#687078;font-size:12px}
.tsx-c{--c-ink:#232f3e;--c-ctl:#6741ae;--c-bld:#006b70;--c-exe:#9f4c08;--c-bd:#d5dbdb;--c-mu:#414d5c;--c-lk:#0972d3;--c-tg:#034b8c}
.tsx-c .con-tw{overflow-x:auto}.tsx-c table{border-collapse:collapse;font-size:13px}
.tsx-c th,.tsx-c td{text-align:left;vertical-align:top;padding:4px 6px;border-bottom:1px solid #eaeded}
.tsx-c .con-mu{color:var(--c-mu)}.tsx-c .con-roles caption{font-weight:400;text-align:left;caption-side:top}
"""


if __name__ == "__main__":
    save("gaps", build())
    save("gaps-targets", wrap("targets", targets(), T_CSS, ""))
