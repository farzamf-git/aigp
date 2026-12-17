"""Roadmap tab: the plan's milestones (demo D0-D3, then production P0-P3) with exit criteria, a By capability view (plane -> WP),
and a lane timeline (one row per lane, implementers in parallel per wave, clock hours), plus Blueprints in scope and plan links.

Run: python3 tools/platform_planes/tabs/roadmap.py  (writes roadmap.html). Data: _pp.WPS, _pp.WAVES, _pp.LANES (parsed from
docs/ROADMAP.md). Other tabs: <a href="#roadmap" data-pp-wp="CTL-1"> selects a package.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import (
    LANE_OF,
    LANES,
    MS,
    N_IMPL,
    PERSONA_WORD,
    PF_KEYS,
    PLAN_MD,
    PLANE_COL,
    PLANE_ORDER,
    SHORT,
    TOTAL_HI,
    TOTAL_LO,
    WAVE,
    WAVE_H,
    WAVES,
    WPS,
    G,
    dbtn,
    drawer,
    esc,
    gap_link,
    ladder,
    md_block,
    md_inline,
    parse_wp_fields,
    parse_wp_plain,
    rng,
    save,
    sec,
    sec_href,
    split_blueprints,
    split_items,
    view,
    wp_link,
    wrap,
)

# Visible text never names the internal code name (gap 23): the two section 11 fields that quote it are reworded here.
SCRUB = [("`agentic_harness_testing.publication api --check`", "the SDK public-API check"), ('"harness" text guard', "code-name text guard")]
FIELDS = parse_wp_fields()
for _f in FIELDS.values():
    for _k, _v in _f.items():
        for _a, _b in SCRUB:
            _v = _v.replace(_a, _b)
        _f[_k] = _v
PF = parse_wp_plain(FIELDS)
PF_MISSING = {w: [k for k in PF_KEYS if k not in PF[w]] for w in WPS if len(PF[w]) < len(PF_KEYS)}  # shown as a marker, never guessed
NS = '<span class="pp-ns">Not specified in the plan</span>'

# Plain first, per wave: what it achieves, why it is needed, and what "done" looks like (full exit criteria from section 7 follow).
WAVE_PLAIN = {
    "D0": ("Make parallel work safe", "Up to nine lanes start coding at once. Shared contracts, gate guards, the shared sign-in under IaC "
           "and a non-prod environment that comes up by one command stop them breaking each other or the demos.", "np up and down by one command"),
    "D1": ("Build each plane's core", "Every journey needs the signed bundles, the catalog, the personas, the hook-up kit and a governed "
           "request path first. This wave builds them and proves each on np.", "Signed bundles, probe kit on np"),
    "D2": ("Every persona's journey", "The core only matters once each persona can do their job on screen. This wave connects the "
           "pieces into the five journeys.", "Each journey works on np"),
    "D3": ("Build the demo agent last", "The demo agent shows the whole loop end to end. It is built last so it uses the finished "
           "platform rather than shaping it.", "Persona loop runs on np with it"),
    "P0": ("Harden keys, infra, releases", "Production needs owned keys, hardened infrastructure and a trusted release chain before "
           "anything is promoted.", "Key and guard checks refuse on np"),
    "P1": ("Promotion and budgets", "Real use cases move from dev to test to prod with a second approver and spend limits, so no single "
           "person or runaway agent can push or overspend.", "dev → test → prod, second approver"),
    "P2": ("Speed, rollback, evidence", "Production must stay fast, undo a bad release safely and keep the evidence a reviewer asks for.",
           "One budget transaction; safe rollback"),
    "P3": ("Prove production profile", "Before calling it production-ready, the full persona loop must run through all three stages "
           "with the production settings on.", "Loop runs through three stages"),
}
assert sorted(WAVE_PLAIN) == sorted(WAVE)
MS_PLAIN = {
    "demo": ("A working demo of the whole platform on one non-production account: every persona's journey and one minimal demo agent, "
             "end to end.", "It proves the planes work together before production hardening is paid for, and gives the owner something "
             "real to review."),
    "prod": ("The same code path switched to the production profile: owned keys, hardened infrastructure, promotion through dev, test "
             "and prod, budgets, rollback and evidence.", "A regulated use case needs these controls before real traffic. A real "
             "production deploy is outside this plan."),
}


def pf_top(what, why, lw="What it is", ly="Why it's needed"):
    """Plain first: what and why in larger text, then a divider before the technical part."""
    return (f'<div class="pp-pf"><p class="pp-pfl">{lw}</p><p class="pp-pft">{what or NS}</p>'
            f'<p class="pp-pfl">{ly}</p><p class="pp-pft">{why or NS}</p></div><hr class="pp-pfhr"><h4 class="pp-pfh">Technical</h4>')


def pf_chips(s):
    return " ".join(f'<span class="pp-pfc">{md_inline(x, PLAN_MD)}</span>' for x in split_items(s)) or NS


def pf_blueprints(s):
    kind, items, note = split_blueprints(s)
    if not s:
        return NS
    chips = " ".join(f'<span class="pp-pfc">{md_inline(x, PLAN_MD)}</span>' for x in items)
    return (f'<span class="muted">({esc(kind)})</span> ' if kind else "") + chips + (f' <span class="muted">{md_inline(note, PLAN_MD)}</span>' if note else "")


def pf_tech(dev, bps, aws):
    """The technical half of every plan pop-up, always in this order and never empty (NS marks what the plan does not state)."""
    return (f'<dl class="pp-pfdl"><div><dt>What it develops</dt><dd>{dev or NS}</dd></div>'
            f'<div><dt>Blueprints touched</dt><dd>{bps or NS}</dd></div><div><dt>AWS services</dt><dd>{aws or NS}</dd></div></dl>')


def _uniq(items):
    """Items without their '(detail)' tails, deduplicated in order; 'None ...' and doc-change notes are dropped."""
    out = [re.sub(r" \([^)]*\)", "", x).strip() for x in items]
    return list(dict.fromkeys(x for x in out if x and not re.match(r"(None|Doc change|All services|read through)\b", x)))


def agg_tech(wps, dev):
    """A wave or milestone: what it develops, plus the union of its packages' blueprints and AWS services."""
    bps = _uniq([x for w in wps for x in split_blueprints(PF[w].get("Blueprints", ""))[1]])
    aws = _uniq([x for w in wps for x in split_items(PF[w].get("AWS services", ""))])
    def chips(xs):
        return " ".join(f'<span class="pp-pfc">{md_inline(x, PLAN_MD)}</span>' for x in xs)
    return pf_tech(dev, chips(bps), chips(aws))


def wp_pop(w, ref, extra="", link=None):
    """One WP pop-up (plan and roadmap): what and why, then what it develops, blueprints, AWS services, then the compact facts."""
    d, f, p = WPS[w], FIELDS[w], PF[w]
    dev = "".join(f"<li>{md_inline(x, PLAN_MD)}</li>" for x in split_items(p.get("What it develops", "")))
    full = set(d["gfull"])
    gaps = " ".join(gap_link(n, label=(f"<b>{n}</b>" if n in full else None)) for n in d["covers"]) or '<span class="muted">none directly</span>'
    lad = "".join(f'<li><b>{k}</b> {md_inline(t, PLAN_MD)}</li>' for k, t in ladder(f.get("Test ladder", "")))
    chk = " ".join(md_inline(f[k], PLAN_MD) for k in ("Run-failure checks", "Race fixes") if k in f) or '<span class="muted">none named</span>'
    after = " ".join(map(ref, d["after"])) or f'<span class="muted">{esc(d["afterraw"])}</span>'
    def fact(t, v):
        return f"<div><dt>{t}</dt><dd>{v}</dd></div>"
    return (pf_top(md_inline(p["What it is"], PLAN_MD) if "What it is" in p else "", md_inline(p["Why it's needed"], PLAN_MD) if "Why it's needed" in p else "")
            + pf_tech(f"<ul>{dev}</ul>" if dev else "", pf_blueprints(p.get("Blueprints", "")), pf_chips(p.get("AWS services", "")))
            + f'<dl class="pp-pff">{fact("Plane", esc(d["planeraw"]))}{fact("Wave", esc(d["wave"]))}{fact("Hours", esc(d["eff"]))}'
            f'{fact("Implementers", d["agents"])}{fact("Depends on", after)}{fact("Gaps closed (bold = fully)", gaps)}</dl>'
            f'<dl class="pp-pfdl">{fact("Test ladder: local → isolated → live", f"<ol class=pp-pflad>{lad}</ol>" if lad else NS)}{fact("Checks", chk)}</dl>'
            + extra + f'<p><a href="{d["href"]}">{link or f"Full spec: {w} in the implementation plan →"}</a></p>')


PF_CSS = """
.pp-pf{margin:0 0 4px}.pp-pfl{margin:0;font-size:12px;font-weight:700;color:#414d5c;text-transform:uppercase;letter-spacing:.03em}
.pp-pft{margin:2px 0 10px;font-size:16px;line-height:1.45;color:#161d26}
.pp-pfhr{border:0;border-top:1px solid #d5dbdb;margin:6px 0 10px}
.pp-pfh{font-size:12px!important;font-weight:700;color:#414d5c;text-transform:uppercase;letter-spacing:.03em;margin:0 0 6px!important}
.pp-pfdl{margin:0 0 10px;font-size:13px}.pp-pfdl>div{margin:0 0 8px}.pp-pfdl dt{font-weight:700;font-size:12.5px;margin:0 0 2px}.pp-pfdl dd{margin:0}
.pp-pfdl ul{margin:0;padding-left:18px;display:grid;gap:2px}
.pp-pfc{display:inline-block;margin:1px 2px 1px 0;padding:0 7px;border:1px solid #c6ccd3;border-radius:10px;background:#f7f8f8;font-size:12px;line-height:19px}
.pp-pff{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px 12px;margin:0 0 10px;padding:8px 10px;background:#f7f8f8;border-radius:6px;font-size:12.5px}
.pp-pff>div{min-width:0}.pp-pff dt{font-size:11px;color:#414d5c;font-weight:700}.pp-pff dd{margin:0;overflow-wrap:anywhere}
.pp-pflad{margin:2px 0 0;padding-left:18px;display:grid;gap:4px}
.pp-ns{color:#8d4a00;font-style:italic;font-size:.92em}
.pp-ltb{all:unset;cursor:pointer;color:#034b8c}.pp-ltb:hover{text-decoration:underline}.pp-ltb:focus-visible{outline:3px solid #0972d3;outline-offset:2px}
"""

PX, L, WGAP, H0, RH, BH = 22, 210, 40, 72, 34, 20
LANE_NAME = {l["k"]: l["name"] for l in LANES}  # noqa: E741
ROWS = sorted(set(LANE_OF.values()), key=lambda k: (int(re.sub(r"\D", "", k)), k))
BAR_COL = {w: PLANE_COL[d["plane"]] for w, d in WPS.items()}


def lane_label(k):
    return f"{k} {LANE_NAME[k]}" if k in LANE_NAME else f"{k} (second implementer)"


def layout():
    """Per wave: a bar starts after its same-wave dependencies and after the previous bar in its lane row."""
    pos, x0, spans = {}, L, []
    for x in WAVES:
        end, lane_end = {}, {}
        for w in x["wps"]:
            deps = [a for a in WPS[w]["after"] if a in end]
            row = LANE_OF[(x["k"], w)]
            s = max([end[a] for a in deps] + [lane_end.get(row, 0)])
            end[w] = s + WAVE_H[(x["k"], w)][1]
            lane_end[row] = end[w]
            pos[(x["k"], w)] = x0 + s * PX
        # The wave is as wide as its bars or its header, footer and slots line, whichever is wider, so no text runs past it.
        cum = f'{MS[x["ms"]]["name"]} so far: 000–000 h'
        span = max(max(end.values()), (len(f'{x["k"]} {x["name"]} {x["hrs"]}') * 7.6 + 24) / PX,
                   len(f'{x["cal"].split(" (")[0]} · {x["busy"]} at once') * 5.9 / PX, len(cum) * 6.7 / PX)
        spans.append((x, x0, span))
        x0 += span * PX + WGAP
    return pos, spans, x0 - WGAP + 16


def gantt():
    pos, spans, width = layout()
    ridx = {k: i for i, k in enumerate(ROWS)}
    height = H0 + len(ROWS) * RH + 50
    out = [f'<svg class="rm-svg" viewBox="0 0 {width} {height}" style="width:{width:.0f}px;height:{height}px" role="group" aria-labelledby="rm-cap">'
           '<defs><marker id="rm-ah" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
           '<path d="M0 0L8 4L0 8z" fill="#879596"/></marker></defs>']
    cum = {"demo": [0, 0], "prod": [0, 0]}
    for x, x0, span in spans:
        w_ = span * PX
        out.append(f'<rect x="{x0 - 8}" y="0" width="{w_ + 16}" height="{height - 26}" rx="6" class="rm-wbg"/>')
        out.append(f'<path d="M{x0 - 8} 4h{w_ + 2}l12 16l-12 16h-{w_ + 2}z" class="rm-wh{" rm-whp" if x["ms"] == "prod" else ""}" data-drawer="rm-ex-{x["k"]}"/>')
        out.append(f'<text x="{x0 + 2}" y="25" class="rm-wt" data-drawer="rm-ex-{x["k"]}">{x["k"]} {esc(x["name"])} <tspan class="rm-wt2">{esc(x["hrs"])}</tspan></text>')
        out.append(f'<text x="{x0}" y="52" class="rm-par">{esc(x["cal"].split(" (")[0])} · {x["busy"]} at once</text>')
        c = cum[x["ms"]]
        c[0] += x["lo"]
        c[1] += x["hi"]
        out.append(f'<text x="{x0}" y="{height - 36}" class="rm-cum">{MS[x["ms"]]["name"]} so far: <tspan font-weight="700">{rng(*c)} h</tspan></text>')
    for i, k in enumerate(ROWS):
        y = H0 + i * RH
        out.append(f'<line x1="0" x2="{width}" y1="{y + RH}" y2="{y + RH}" class="rm-rl"/>')
        out.append(f'<text x="8" y="{y + 22}" class="rm-ll{" rm-ll2" if k.endswith("b") else ""}">{esc(lane_label(k))}</text>')
    def y_of(k, w):
        return H0 + ridx[LANE_OF[(k, w)]] * RH + 6
    for x, _, _ in spans:
        for w in x["wps"]:
            for a in WPS[w]["after"]:
                if (x["k"], a) in pos:
                    x1 = pos[(x["k"], a)] + max(WAVE_H[(x["k"], a)][1] * PX, 46)
                    y1 = y_of(x["k"], a) + BH / 2
                    x2 = max(pos[(x["k"], w)] - 2, x1 + 6)
                    y2 = y_of(x["k"], w) + BH / 2
                    dx = max(16, (x2 - x1) / 2)
                    out.append(f'<path class="rm-e rm-hard" data-a="{a}" data-b="{w}" d="M{x1:.0f} {y1:.0f}C{x1 + dx:.0f} {y1:.0f} {x2 - dx:.0f} {y2:.0f} {x2:.0f} {y2:.0f}" marker-end="url(#rm-ah)"/>')
    for x, _, _ in spans:
        for w in x["wps"]:
            d = WPS[w]
            lo, hi = WAVE_H[(x["k"], w)]
            px, y, c = pos[(x["k"], w)], y_of(x["k"], w), BAR_COL[w]
            wl, wh = lo * PX, max(hi * PX, 46)
            part = " (part)" if len(d["waves"]) > 1 else ""
            tail = f'<rect x="{px + wl}" y="{y}" width="{wh - wl}" height="{BH}" class="rm-tail" fill="{c}"/>' if hi != lo else ""
            lbl = f'{w}: {d["title_p"]}. {rng(lo, hi)} h{part}. Wave {x["k"]}, lane {LANE_OF[(x["k"], w)]}.'
            out.append(
                f'<g class="rm-bar" data-wp="{w}" tabindex="0" role="button" aria-pressed="false" aria-label="{esc(lbl)}">'
                f'<rect x="{px - 3}" y="{y - 3}" width="{wh + 6}" height="{BH + 6}" rx="6" class="rm-ring"/>'
                f'<rect x="{px}" y="{y}" width="{wl if hi != lo else wh}" height="{BH}" rx="4" fill="{c}" class="rm-body"/>{tail}'
                f'<text x="{px + 5}" y="{y + 14}" class="rm-bt">{w}</text></g>')
    out.append("</svg>")
    return "".join(out)


def chip(w, label=None):
    return (f'<button type="button" class="rm-chip" data-drawer="rm-wp-{w}" title="{esc(w)}: {esc(SHORT[w])}">{label or w}</button>')


def closes(d):
    full = set(d["gfull"])
    gs = " ".join(gap_link(n, label=(f"<b>{n}</b>" if n in full else None)) for n in d["covers"])
    return gs or '<span class="muted">none directly (enabler, docs or simplification)</span>'


def wp_drawers():
    def own(d):
        return f' · owner <a href="#personas/{d["owner"]}">{PERSONA_WORD[d["owner"]]}</a>' if d["owner"] else ""
    return "".join(drawer(f"rm-wp-{w}", f'{w} · {d["title_p"]}', wp_pop(w, wp_link, extra=(
        f'<p class="muted">Lane {esc(", ".join(d["lanes"]))}{own(d)} · unlocks {" ".join(map(wp_link, d["unlocks"])) or "nothing"}</p>')), "rmx")
        for w, d in WPS.items())


def wave_pop(k, tech):
    what, why, done = WAVE_PLAIN[k]
    return pf_top(f"{esc(what)}. Done when: {esc(done)}.", esc(why)) + agg_tech(WAVE[k]["wps"], WAVE[k]["purpose"]) + tech


def short(cal):
    """Visible clock time: the first clause only; the exit drawer keeps the full text."""
    return re.split(r" \(|[,;.] ", cal)[0]


def short_h(hrs):
    """Visible wave hours without the coding and batch split (kept in the exit drawer)."""
    return re.sub(r" \(.*\)", "", hrs)


def steps_view():
    """Milestones D0-D3 then P0-P3: purpose, hours, clock hours, exit criteria, packages."""
    out, ds = [], []
    for ms in ("demo", "prod"):
        m = MS[ms]
        lis = []
        for k in m["waves"]:
            x = WAVE[k]
            lis.append(f'<li class="rm-st{" rm-stp" if ms == "prod" else ""}"><p class="rm-sh" data-drawer="rm-ex-{k}"><span class="rm-sn">{k}</span><b>{esc(x["name"])}</b>'
                       f'<span class="rm-sh2">{esc(short_h(x["hrs"]))} · {esc(short(x["cal"]))}</span></p>'
                       f'<p class="rm-chips">{"".join(chip(w) for w in x["wps"])}</p>'
                       f'<p class="rm-caplk">{dbtn("rm-ex-" + k, "Exit criteria")}</p></li>')
            ds.append(drawer(f"rm-ex-{k}", f'{k} {x["name"]}: done when', wave_pop(k,
                             f'<dl class="pp-pfdl"><div><dt>Exit criteria</dt><dd>{x["exit"]}</dd></div>'
                             f'<div><dt>Packages</dt><dd>{"".join(chip(w) for w in x["wps"])}</dd></div></dl>'
                             f'<p class="muted">{esc(x["hrs"])} · {x["busy"]} lanes busy at once · {esc(x["cal"])} with {N_IMPL} implementers</p>'), "rmx"))
        out.append(f'<section class="rm-ms"><h3>{m["name"]} milestone ({m["range"]}) <span class="rm-msh">{rng(m["lo"], m["hi"])} work hours · '
                   f'{esc(short(m["cal"]))}</span> {dbtn("rm-mx-" + ms, "Milestone exit")}</h3><ol class="rm-steps">{"".join(lis)}</ol></section>')
        ds.append(drawer(f"rm-mx-{ms}", f'{m["name"]} milestone exit (end of {m["waves"][-1]})',
                         pf_top(esc(MS_PLAIN[ms][0]), esc(MS_PLAIN[ms][1]))
                         + agg_tech([w for k in m["waves"] for w in WAVE[k]["wps"]],
                                    "<ul>" + "".join(f'<li><b>{k}</b> {WAVE[k]["purpose"]}</li>' for k in m["waves"]) + "</ul>")
                         + f'<dl class="pp-pfdl"><div><dt>Exit criteria</dt><dd>{m["exit"]}</dd></div>'
                         f'<div><dt>Waves</dt><dd>{"".join(dbtn("rm-ex-" + k, k, "rm-chip") for k in m["waves"])}</dd></div></dl>'
                         f'<p class="muted">{rng(m["lo"], m["hi"])} work hours · clock time: {esc(m["cal"])}.</p>', "rmx"))
    return "".join(out) + "".join(ds)


def later_items():
    """Plan section 6 'Later (roadmap, not in this plan's hours)' list, plus the two roadmap items stated elsewhere in the plan and the model."""
    body = sec(6)[1]
    m = re.search(r"^\*\*Later \(roadmap, not in this plan's hours\):\*\*\n((?:\d+\. .+\n?)+)", body, re.M)
    assert m, "plan section 6: Later list"
    items = [md_inline(x, PLAN_MD) for x in re.findall(r"^\d+\. (.+)$", m.group(1), re.M)]
    assert len(items) >= 4 and "Temporal Cloud" in m.group(1) and "Execution" in m.group(1), items
    assert "Dogwood internals" in sec(2)[1], "plan section 2 no longer defers Dogwood internals"
    return items + [
        "The Assistant applies changes with the persona's approval (v9 roadmap option). Until then it proposes and the persona applies.",
        "Dogwood internals (plan section 2, not in scope: owner details pending). Until then Dogwood is shown only as a policy type."]


# Technical half per Later item, keyed like LATER_PLAIN: (blueprints, AWS services); only what the plan's line names, else NS.
LATER_TECH = {
    "Prod key ownership": ("", "AWS KMS"),
    "Temporal Cloud": ("execution/durable", "Temporal Cloud (partner service)"),
    "Self-run Temporal": ("execution/durable", "Amazon ECS; Amazon RDS (Multi-AZ); AWS KMS"),
    "read-only IAM role": ("", "IAM; AWS Lambda"),
    "Control in its own account": ("", "Amazon CloudWatch cross-account observability"),
    "AWS context for agents": ("control_plane/gateway; control_plane/registry", "Amazon Bedrock AgentCore Gateway; AWS API MCP server (example)"),
    "The Assistant applies changes": ("", ""),
    "Dogwood internals": ("", "Amazon Bedrock AgentCore Policy"),
    "CloudWatch Omni": ("shared/observability", "Amazon CloudWatch Omni (when available); Amazon CloudWatch; AWS X-Ray; Amazon Bedrock AgentCore Observability"),
    "OBO provider certification": ("shared/identity", "Amazon Bedrock AgentCore Identity; AgentCore Token Vault"),
}

# Plain what and why per Later item (the plan states only the technical line), keyed by a phrase the item must contain.
LATER_PLAIN = [
    ("Prod key ownership", "The team that runs production holds the production encryption keys.",
     "Today Build holds keys in every stage, which the plan records as an accepted risk (T5)."),
    ("Temporal Cloud", "Option 1: long-running workflows run on the managed Temporal Cloud service.",
     "No ECS and RDS stack for AIGP to run and patch; the validation stack stays as the test aid."),
    ("Self-run Temporal", "Option 2: AIGP runs Temporal itself on ECS with a Multi-AZ database.",
     "It keeps the workflows inside the account; the same validation stack tests it."),
    ("read-only IAM role", "The Assistant gets its own read-only access per spoke.",
     "Today only its prompt limits what it reads; a role makes that a hard boundary (risk row 30)."),
    ("Control in its own account", "The Control plane moves to its own AWS account, with cross-account observability.",
     "It separates who sets the rules from where the work runs (gap 29, the one deferred gap)."),
    ("AWS context for agents", "Agents can see live facts about the AWS account, such as resources, cost and health.",
     "So agents can answer operational questions safely through the Gateway."),
    ("CloudWatch Omni", "One observability view across all the planes, once CloudWatch Omni is available.",
     "Until then the Console links open CloudWatch, X-Ray and AgentCore Observability (v28)."),
    ("OBO provider certification", "Each downstream service an agent calls on a user's behalf is certified for that.",
     "The native on-behalf-of mechanism is built in EXE-3; certifying each selected provider is still open (ROADMAP R03)."),
    ("The Assistant applies changes", "The Assistant applies a change itself once the persona approves it.",
     "It saves the persona a manual step; until then the Assistant only proposes."),
    ("Dogwood internals", "The plan details how Dogwood works inside.",
     "Owner details are pending, so for now Dogwood is shown only as a policy type."),
]


def later_drawers():
    items = later_items()
    assert len(items) == len(LATER_PLAIN) and all(k in t for t, (k, _, _) in zip(items, LATER_PLAIN)), "plan Later list changed: update LATER_PLAIN"
    assert sorted(LATER_TECH) == sorted(k for k, _, _ in LATER_PLAIN), "LATER_TECH must key every Later item"
    def chips(s):
        return " ".join(f'<span class="pp-pfc">{esc(x)}</span>' for x in s.split("; ") if x)
    return "".join(drawer(f"rm-lt-{i}", f"Later: {esc(k)}", pf_top(esc(what), esc(why))
                          + pf_tech(t, chips(LATER_TECH[k][0]), chips(LATER_TECH[k][1])) + '<p class="muted">Not in this plan\'s hours.</p>'
                          f'<p><a href="{sec_href(6)}">The later list in the plan →</a></p>', "rmx")
                   for i, (t, (k, what, why)) in enumerate(zip(items, LATER_PLAIN)))


def later_list():
    return "".join(f'<li>{dbtn(f"rm-lt-{i}", esc(w), "pp-ltb")}</li>' for i, (_, w, _) in enumerate(LATER_PLAIN))


def later():
    lis = later_list()
    x12 = WPS["X-12"]
    n = len(later_items())
    return (drawer("rm-later", f"Later (roadmap): {n} items, not in this plan's hours", '<div>'
            f'<p class="rm-pur">Deferred from the demo but in the plan: {chip("X-12")} {x12["t"]} ({x12["wave"]}, {x12["eff"]}): the six other AIGP agents (IAM Review among them), '
            f'each shown as unavailable in the demo, and the AWS Security Agent and DevOps Agent preview hooks.</p><ol>{lis}</ol>'
            f'<p class="rm-pur"><a href="{sec_href(6)}">Design decisions and the later list in the plan →</a></p></div>', "rmx") + later_drawers())


def calendar():
    body = sec(8)[1]
    body = body[body.index("### 8.3 ") + len("### 8.3 Clock hours with N parallel implementers"): body.index("### 8.4 ")]
    return drawer("rm-cal", f"Clock hours with {N_IMPL} parallel implementers (and with 1, 3 or 10)", md_block(body)
                  + f'<p><a href="{sec_href(8)}">Lanes and schedule in the plan →</a></p>', "rmx")


def cap_view():
    """Plane -> work packages (title, wave)."""
    cols = []
    for p in PLANE_ORDER:
        ws = [w for w, d in WPS.items() if d["plane"] == p]
        lo, hi = sum(WPS[w]["lo"] for w in ws), sum(WPS[w]["hi"] for w in ws)
        items = "".join(f'<li>{chip(w, esc(SHORT[w]))}<span class="rm-cw">{w} · {esc(WPS[w]["wave"])} · {WPS[w]["eff"]}</span></li>' for w in ws)
        cols.append(f'<div class="rm-pc" style="--c:{PLANE_COL[p]}"><h3>{p} <span class="rm-cw">{len(ws)} · {rng(lo, hi)} h</span></h3><ul>{items}</ul></div>')
    return f'<div class="rm-pcs">{"".join(cols)}</div>'


def blueprints():
    t, body = sec(5)
    return drawer("rm-bp", "Blueprints in scope", md_block(body) + f'<p><a href="{sec_href(5)}">Section 5 of the plan →</a></p>', "rmx")


PLAN_LINKS = (1, 5, 7, 8, 9, 10, 11, 13, 17, 18, 19, 20)


def plan_links():
    lis = "".join(f'<li><a href="{sec_href(n)}">{n}. {esc(sec(n)[0])}</a></li>' for n in PLAN_LINKS)
    return drawer("rm-plan", "The implementation plan, by section", f'<ul class="rm-scl">{lis}</ul>'
                  f'<p><a href="{PLAN_MD}">{PLAN_MD} →</a></p>', "rmx")


def wp_table():
    trs = "".join(
        f'<tr><th scope="row"><a href="{d["href"]}">{w}</a></th><td>{d["t"]}</td><td>{esc(d["planeraw"])}</td><td>{esc(d["wave"])}</td>'
        f'<td>{esc(", ".join(d["lanes"]))}</td><td>{d["eff"]}</td><td>{" ".join(d["after"]) or esc(d["afterraw"])}</td><td>{closes(d)}</td></tr>'
        for w, d in WPS.items())
    return (f'<table class="rm-tab"><caption>All {len(WPS)} work packages (plan section 10)</caption><thead><tr>'
            '<th scope="col">ID</th><th scope="col">Title</th><th scope="col">Plane</th><th scope="col">Wave</th><th scope="col">Lane</th>'
            '<th scope="col">Est.</th><th scope="col">Depends on</th><th scope="col">Gaps</th></tr></thead><tbody>' + trs + "</tbody></table>")


CSS = """
#tab-roadmap .rm-pt{font-size:13px;margin:-12px 0 16px;color:#414d5c}
#tab-roadmap .rm-pk{display:flex;flex-wrap:wrap;gap:6px;align-items:center;font-size:12px;margin-left:auto}
#tab-roadmap .rm-pk>span{font-weight:700;color:#414d5c}
#tab-roadmap .rm-pkb{font-size:12px;padding:3px 10px;border-radius:14px}
#tab-roadmap .rm-scroll{overflow-x:auto;padding-right:28px;-webkit-mask-image:linear-gradient(90deg,#000 calc(100% - 28px),#0000);mask-image:linear-gradient(90deg,#000 calc(100% - 28px),#0000)}
#tab-roadmap .rm-svg{display:block;max-width:none;font-family:inherit}  /* natural size: text stays 11-13 px; the scroller fades at the clipped edge */
#tab-roadmap .rm-cue{margin:0 0 4px;font-size:12px;color:#5f6b7a;text-align:right}
#tab-roadmap .rm-wbg{fill:#fafafa}
#tab-roadmap .rm-wh{fill:#232f3e;cursor:pointer}#tab-roadmap .rm-wt,#tab-roadmap .rm-sh{cursor:pointer}#tab-roadmap .rm-whp{fill:#545b64}
#tab-roadmap .rm-wt{fill:#fff;font-size:13px;font-weight:700}#tab-roadmap .rm-wt2{font-weight:400;fill:#d5dbdb}
#tab-roadmap .rm-par{font-size:11px;fill:#414d5c}
#tab-roadmap .rm-cum{font-size:12px;fill:#161d26}
#tab-roadmap .rm-rl{stroke:#eaeded}
#tab-roadmap .rm-ll{font-size:12px;font-weight:700;fill:#414d5c}#tab-roadmap .rm-ll2{font-weight:400}
#tab-roadmap .rm-e{fill:none;stroke:#879596;stroke-width:1.4;opacity:.45}
#tab-roadmap .rm-soft{stroke-dasharray:4 3}
#tab-roadmap .rm-e.rm-hot{stroke:#0972d3;stroke-width:2.6;opacity:1}
#tab-roadmap .rm-bar{cursor:pointer;outline:none}
#tab-roadmap .rm-ring{fill:none;stroke:none}
#tab-roadmap .rm-bar:focus-visible .rm-ring{stroke:#0972d3;stroke-width:3}
#tab-roadmap .rm-bar:hover .rm-body{filter:brightness(1.15)}
#tab-roadmap .rm-bt{fill:#fff;font-size:11px;font-weight:700;pointer-events:none}
#tab-roadmap .rm-bl{font-size:10.5px;fill:#414d5c;pointer-events:none}
#tab-roadmap .rm-tail{opacity:.45}
#tab-roadmap .rm-dec .rm-body,#tab-roadmap .rm-dec .rm-tail{fill:#fff;stroke:#687078;stroke-width:1.6;stroke-dasharray:5 3}
#tab-roadmap .rm-dec .rm-bt{fill:#414d5c}
#tab-roadmap .rm-bar.rm-sel .rm-ring{stroke:#0972d3;stroke-width:3}
#tab-roadmap .rm-bar.rm-pkg .rm-ring{stroke:#0972d3;stroke-width:3;stroke-dasharray:none}
#tab-roadmap .rm-bar.rm-dim{opacity:.4}
#tab-roadmap .rm-bar,#tab-roadmap .rm-e{transition:opacity .15s}
#tab-roadmap .rm-key{display:flex;flex-wrap:wrap;gap:8px 24px;align-items:center;font-size:12px;color:#414d5c;margin:8px 0 0}
#tab-roadmap .rm-key svg{width:34px;height:10px;display:inline-block;vertical-align:middle;margin-right:4px}
#tab-roadmap .rm-det{background:#f7f8f8;border-radius:8px;padding:12px 20px;margin:12px 0 0;min-height:48px}
#tab-roadmap .rm-hint{margin:0;color:#414d5c;font-size:14px}
#tab-roadmap .rm-meta{margin:0 0 4px;font-size:12px;color:#414d5c}
#tab-roadmap .rm-l{font-size:12px;font-weight:700;color:#414d5c}
#tab-roadmap .rm-det h3{font-size:17px;margin:0 0 4px}
#tab-roadmap .rm-det .rm-goal{font-size:15px;margin:0 0 10px}
#tab-roadmap .rm-dg{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px 18px}
#tab-roadmap .rm-dg p{margin:0;font-size:13px}
#tab-roadmap .rm-det .rm-note{font-size:13px;background:#fff7e0;border-radius:6px;padding:6px 10px;margin:10px 0 0}
#tab-roadmap .rm-det .rm-par2{font-size:12px;color:#414d5c;margin:10px 0 0}
.rmx .rm-tab{margin-top:6px}
.rmx .rm-tab td,.rmx .rm-tab th{font-size:12px}
#tab-roadmap .rm-vsw{display:flex;gap:6px;margin:0 0 14px}
#tab-roadmap .rm-steps{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px;counter-reset:none}
#tab-roadmap .rm-later>div{max-width:none;padding-left:0}#tab-roadmap .rm-later .rm-steps{grid-template-columns:repeat(2,minmax(0,1fr))}
#tab-roadmap .rm-st{border:1px solid #d5dbdb;border-top:4px solid #232f3e;border-radius:8px;padding:10px 14px;background:#fff}
#tab-roadmap .rm-stp{border-top-color:#545b64}
#tab-roadmap .rm-ms{margin:0 0 20px}#tab-roadmap .rm-ms h3{font-size:16px;margin:0 0 8px}#tab-roadmap .rm-msh{font-size:13px;font-weight:400;color:#414d5c;margin-left:8px}
#tab-roadmap .rm-pur{font-size:13px;margin:0 0 8px}#tab-roadmap .rm-mex{font-size:13px;margin:10px 0 0;max-width:110ch}
.rmx h4{font-size:14px;margin:12px 0 6px}.rmx .rm-tab{border-collapse:collapse}.rmx .rm-tab td,.rmx .rm-tab th{text-align:left;vertical-align:top;padding:3px 6px;border-bottom:1px solid #eaeded}
#tab-roadmap .rm-sh{margin:0 0 6px;font-size:14px;display:flex;flex-wrap:wrap;gap:4px 6px;align-items:baseline}
#tab-roadmap .rm-sn{display:inline-block;min-width:22px;padding:0 5px;box-sizing:border-box;height:22px;line-height:22px;text-align:center;border-radius:11px;background:#232f3e;color:#fff;font-size:12px;font-weight:700}
#tab-roadmap .rm-sh2{margin-left:auto;font-size:12px;color:#414d5c}
#tab-roadmap .rm-done{font-size:13px;margin:0 0 8px;line-height:1.45}
#tab-roadmap .rm-done b{display:block;font-size:12px;color:#414d5c}
#tab-roadmap .rm-chips{margin:0 0 4px;display:flex;flex-wrap:wrap;gap:4px}
#tab-roadmap .rm-caplk{margin:0}
#tab-roadmap .rm-chip,.rmx .rm-chip{font:inherit;font-size:12px;font-weight:700;padding:1px 7px;border:1px solid #d5dbdb;border-radius:4px;background:#fff;color:#034b8c;cursor:pointer;white-space:nowrap}
#tab-roadmap .rm-chip.dashed{border-style:dashed}
#tab-roadmap .rm-chip:focus-visible,.rmx .rm-chip:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
#tab-roadmap .rm-pcs{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:14px}
#tab-roadmap .rm-pc{border-top:4px solid var(--c);padding-top:6px}#tab-roadmap .rm-pc h3{font-size:14px;margin:0 0 6px}
#tab-roadmap .rm-pc ul{list-style:none;margin:0;padding:0;display:grid;gap:6px}
#tab-roadmap .rm-pc li{display:flex;flex-direction:column;align-items:flex-start;gap:1px}
#tab-roadmap .rm-cw{font-size:11px;color:#414d5c}
.pp-ptl{display:inline-block;padding:0 6px;margin:1px;border-radius:10px;font-size:12px;font-weight:700;text-decoration:none;border:1px solid #c7b6e8;color:#4a2c8a;background:#f4f0fb}
.rmx .rm-scl{padding-left:18px}.rmx .rm-scl li{margin:0 0 6px}
.rmx .rm-note{font-size:13px;background:#fff7e0;border-radius:6px;padding:6px 10px}
@media (max-width:1100px){#tab-roadmap .rm-steps{grid-template-columns:1fr 1fr}#tab-roadmap .rm-pcs{grid-template-columns:repeat(3,minmax(0,1fr))}}
@media (max-width:620px){#tab-roadmap .rm-steps{grid-template-columns:1fr 1fr;gap:8px}#tab-roadmap .rm-st{padding:6px 8px}#tab-roadmap .rm-chip{font-size:11px;padding:0 4px}#tab-roadmap .rm-chips{gap:2px}#tab-roadmap .rm-sh{font-size:13px;margin:0 0 4px}#tab-roadmap .rm-sh2{margin-left:0;flex-basis:100%;font-size:11px}#tab-roadmap .rm-ms h3{font-size:15px}#tab-roadmap .rm-pcs{grid-template-columns:1fr}}
@media (max-width:980px){#tab-roadmap .rm-dg{grid-template-columns:1fr 1fr}}
@media (prefers-reduced-motion:reduce){#tab-roadmap .rm-bar,#tab-roadmap .rm-e{transition:none}}
@media print{#tab-roadmap .rm-pk{display:none}#tab-roadmap .rm-scroll{overflow:visible;-webkit-mask-image:none;mask-image:none}#tab-roadmap .rm-svg{width:100%!important;height:auto!important}#tab-roadmap .rm-cue{display:none}}
"""

JS = r"""
var root=document.getElementById('tab-roadmap'); if(!root) return;
var D=JSON.parse(document.getElementById('roadmap-data').textContent), W=D.wps, ORDER=D.order;
var bars=[].slice.call(root.querySelectorAll('.rm-bar')), edges=[].slice.call(root.querySelectorAll('.rm-e')), det=root.querySelector('#rm-det');
var cur=null;
function link(w){return '<a class="pp-wpl" href="#roadmap" data-pp-wp="'+w+'">'+w+'</a>';}
function gl(n){return '<a class="pp-gl sev-'+D.sev[n]+'" href="#gap-'+n+'">'+(W[cur].full.indexOf(n)>=0?'<b>'+n+'</b>':n)+'</a>';}
function list(a,none){return a.length?a.map(link).join(' '):'<span class="muted">'+none+'</span>';}
function render(w){
  var d=W[w];
  det.innerHTML='<p class="rm-meta">'+d.plane+' · wave '+d.wave+' · lane '+d.lanes+' · '+d.agents+' implementer'+(d.agents>1?'s':'')+'</p>'+
   '<h3 id="rm-det-h" tabindex="-1">'+w+' '+d.t+'</h3><p class="rm-goal">'+d.goal+'</p>'+
   '<div class="rm-dg"><p><span class="rm-l">Work hours</span><br><b>'+d.eff+'</b></p>'+
   '<p><span class="rm-l">Needs first</span><br>'+list(d.after,d.afterraw)+'</p>'+
   '<p><span class="rm-l">Unlocks</span><br>'+list(d.unlocks,'nothing')+'</p>'+
   '<p><span class="rm-l">Gaps (bold = closed fully)</span><br>'+(d.g.map(gl).join(' ')||'<span class="muted">none directly</span>')+'</p></div>'+
   '<p class="more"><a href="'+d.href+'">Spec: '+w+' in the implementation plan →</a></p>';
}
function paint(){
  var rel={};
  if(cur){rel[cur]=1; W[cur].after.concat(W[cur].unlocks).forEach(function(x){rel[x]=1;});}
  bars.forEach(function(b){var w=b.dataset.wp, sel=w===cur;
    b.classList.toggle('rm-sel',sel); b.setAttribute('aria-pressed',sel?'true':'false');
    b.classList.toggle('rm-dim',!!cur&&!rel[w]);});
  edges.forEach(function(e){e.classList.toggle('rm-hot',!!cur&&(e.dataset.a===cur||e.dataset.b===cur));});
}
function select(w,focusDet){if(!W[w]) return; cur=w; render(w); paint(); if(focusDet){var h=det.querySelector('#rm-det-h'); if(h) h.focus({preventScroll:true});}}
bars.forEach(function(b){
  b.addEventListener('click',function(){select(b.dataset.wp); if(window.AIGP&&AIGP.drawer) AIGP.drawer.open('rm-wp-'+b.dataset.wp,b);});
  b.addEventListener('keydown',function(e){
    if(e.key==='Enter'||e.key===' '){e.preventDefault(); select(b.dataset.wp); if(window.AIGP&&AIGP.drawer) AIGP.drawer.open('rm-wp-'+b.dataset.wp,b);}
    else if(e.key==='ArrowRight'||e.key==='ArrowLeft'){e.preventDefault(); var all=[].slice.call(root.querySelectorAll('.rm-bar')), j=all.indexOf(b)+(e.key==='ArrowRight'?1:-1);
      j=(j+all.length)%all.length; all[j].focus();}
    else if(e.key==='Escape'&&cur){cur=null; paint(); intro();}
  });
});
var vb=[].slice.call(root.querySelectorAll('[data-rm-v]'));
function showV(v){vb.forEach(function(b){var on=b.dataset.rmV===v; b.setAttribute('aria-pressed',on?'true':'false');
  root.querySelector('#rm-v-'+b.dataset.rmV).hidden=!on;});}
vb.forEach(function(b){b.addEventListener('click',function(){showV(b.dataset.rmV);});});
document.addEventListener('click',function(e){
  var a=e.target.closest('[data-pp-wp]'); if(!a||!W[a.dataset.ppWp]) return;
  e.preventDefault(); showV('time');
  if(root.hidden&&window.AIGP) AIGP.openTab('roadmap');
  if(!a.closest('#tab-roadmap .rm-det')) setTimeout(function(){var f=root.querySelector('.rm-scroll'); f.scrollIntoView({block:'start'}); window.scrollBy(0,-((document.querySelector('header.top')||{}).offsetHeight||0)-8);},20);
  select(a.dataset.ppWp);
});
function intro(){det.innerHTML='<p class="rm-hint">Select a bar to see its goal, work hours, dependencies and the gaps it closes.</p>';}
intro();
"""


# Prod-roadmap moves and onboarding phases, owner 14 Nov 2026 (plan 24.1 R22 to R24, DR18, DR35, DR36; onboarding proposal sections 8 and 10).
MOVES_14 = [
    ("R22 (was DR37)", "Universal helper agents for the development workflow (IAM checker, deploy-flow checker, failure explainer, test selector, CloudFormation reviewer, docs researcher). Moved to the prod roadmap."),
    ("R23", "Cedar policy texts kept in DynamoDB as the record: each version with its text, digest, generator, publisher, activator and mode history. The policy engine is a copy of that record, so drift is found."),
    ("R24", "Two-person policy activation: a second person, not the publisher, before a policy goes from LOG_ONLY to ACTIVE. Prod only."),
    ("DR18 quarantine", "Quarantine stays an interceptor check for now. Moving it to Cedar needs the Console to publish a per-client forbid on binding events."),
    ("DR35", "Faster deploy flow: a code roll from about 69 to about 30 minutes (scoped preflight, one refresh per step, deferred verify)."),
    ("DR36", "UI changes without a full deploy: one <code>host.py web-publish</code> step for web-only changes."),
]
PHASES = [
    ("0", "Security guardrails. Demo: auth fails closed, and only AIGP-generated Cedar is accepted. Two-person activation is prod only.", True),
    ("1", "<code>aigp doctor</code>, <code>plan</code> and <code>explain</code> (thin wrappers).", True),
    ("2", "Derived pins and stage parameters, plus the <code>init</code> templates (compliant by default; <code>init</code> in progress).", False),
    ("3", "<code>aigp up</code> and <code>promote</code>: never approve, wait for a second person, readers before writers.", True),
    ("4", "A role per use case and stage, and a signed pin source, before a second use case.", False),
    ("5", "A sandbox (explore) stage, a Console “new agent” form, one approval for all stages, and removing the old shim.", False),
]


def moves14():
    li = "".join(f"<li><b>{esc(k)}</b>: {v}</li>" for k, v in MOVES_14)
    ph = "".join(f'<li><b>Phase {n}</b>: {t}{" <i>In progress (14 Nov).</i>" if on else ""}</li>' for n, t, on in PHASES)
    return drawer("rm-14", "Prod roadmap moves and onboarding phases (14 Nov)",
                  f'<p class="rm-pur">Owner decisions on 14 Nov 2026.</p><ul>{li}</ul>'
                  f'<h3>Onboarding phases</h3><p class="rm-pur">From a working agent to a governed use case, step by step.</p><ol start="0">{ph}</ol>'
                  f'<p><a href="{sec_href(24)}">Prod roadmap in the plan →</a></p>', "rmx")


def build():
    data = dict(
        wps={w: dict(t=d["t"], goal=d["goal"], eff=d["eff"], after=d["after"], afterraw=esc(d["afterraw"]), unlocks=d["unlocks"], g=d["covers"],
                     full=d["gfull"], href=d["href"], wave=d["wave"], lanes=", ".join(d["lanes"]), agents=d["agents"], plane=esc(d["planeraw"]))
             for w, d in WPS.items()},
        order=[w for x in WAVES for w in x["wps"]],
        sev={n: g["sev"] for n, g in G.items()},
    )
    dm, pm = MS["demo"], MS["prod"]
    read = drawer("rm-read", "How to read the roadmap",
        "<p><b>By step</b> lists the milestones in order: demo D0 to D3, then production P0 to P3, each with its exit criteria. "
        "<b>By capability</b> groups the work packages by plane. <b>Timeline</b> shows the lanes.</p>"
        "<p>Timeline rows are the plan's lanes; a row ending in b is a second implementer in that lane. Bar length = work hours (light end = upper "
        "end of the range). A bar starts after the packages it needs in the same wave and after the previous bar in its row, so bars "
        "stacked in one column run at the same time. Each wave header shows its clock hours on the path (best to pessimistic) and how many lanes are busy at once. "
        "X-7 has a part in D3 and a part in P3.</p>"
        f"<p>Demo {rng(dm['lo'], dm['hi'])} work hours; production {rng(pm['lo'], pm['hi'])}; total {rng(TOTAL_LO, TOTAL_HI)}. "
        f"{len(WPS)} work packages in {len(LANES)} lanes, {N_IMPL} parallel implementers. "
        "A work hour excludes owner review and waiting for live-check approval.</p>"
        "<p>Keyboard: Tab to a bar, Enter selects, ← → move between bars, Escape clears.</p>")
    tab = drawer("rm-wps", f"All {len(WPS)} work packages", wp_table()
        + f'<p class="more"><a href="{sec_href(10)}">Work package summary →</a> · <a href="{sec_href(9)}">Dependency graph</a> · '
        f'<a href="{sec_href(13)}">Gate per wave</a> · <a href="{sec_href(19)}">Old WP-01 to WP-36 mapping</a></p>', "rmx")
    sw = ('<div class="rm-vsw" role="group" aria-label="Roadmap view">'
          + "".join(f'<button type="button" class="pp-btn" data-rm-v="{k}" aria-pressed="{"true" if k == "step" else "false"}">{t}</button>'
                    for k, t in (("step", "By step"), ("cap", "By capability"), ("time", "Timeline"))) + '</div>')
    key = "".join(f'<span><svg viewBox="0 0 34 10"><rect x="1" y="1" width="30" height="8" rx="2" fill="{PLANE_COL[p]}"/></svg>{p}</span>' for p in PLANE_ORDER)
    timeline = (f'<p class="rm-cue" aria-hidden="true">Scroll sideways → for later waves</p><div class="rm-scroll"><p class="vh" id="rm-cap">Lane timeline of the eight waves. One row is one lane. Arrows show dependencies inside a wave.</p>{gantt()}</div>'
        '<div class="rm-key"><span><svg viewBox="0 0 34 10"><path d="M0 5h30" stroke="#879596" stroke-width="1.6"/></svg>dependency</span>' + key + '</div>'
        '<section class="rm-det" id="rm-det" aria-live="polite" aria-label="Selected work package"></section>')
    body = view("roadmap", "Roadmap",
        f"Demo first: {dm['range']}, {rng(dm['lo'], dm['hi'])} work hours. Then production: {pm['range']}, {rng(pm['lo'], pm['hi'])} work hours.",
        sw + f'<div id="rm-v-step">{steps_view()}</div><div id="rm-v-cap" hidden>{cap_view()}</div><div id="rm-v-time" hidden>{timeline}</div>'
        '<p class="pp-links">' + dbtn("rm-later", "Later (roadmap)") + dbtn("rm-cal", f"Clock hours with {N_IMPL} implementers") + dbtn("rm-bp", "Blueprints in scope") + dbtn("rm-plan", "Plan sections") + dbtn("rm-read", "How to read the roadmap")
        + dbtn("rm-wps", f"All {len(WPS)} work packages") + dbtn("rm-14", "Prod roadmap (14 Nov)") + f'<a class="pp-tl" href="{PLAN_MD}">Implementation plan →</a></p>'
        + read + tab + moves14() + later() + calendar() + blueprints() + plan_links() + wp_drawers())
    return wrap("roadmap", body, CSS + PF_CSS, JS, data)


if __name__ == "__main__":
    save("roadmap", build())
