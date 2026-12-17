"""Decide > Implementation plan: the plan as a swimlane (lanes x waves), dependencies on select, a critical-path toggle,
one drawer per work package (plain what and why first, then what it develops, blueprints, AWS services and the compact facts),
wave exit drawers, and cards for who does what, the gate rules and the later list. Phones get a list grouped by wave.

Run: python3 tools/platform_planes/tabs/plan.py  (writes plan.html). Data: _pp (parsed from docs/ROADMAP.md
sections 1, 3.3, 4, 7, 8, 10, 11, 13.2; section 23 "Journey and function coverage" is parsed here, by parse_coverage23). Self-checks: every WP is in the timeline; every dependency names a real WP in the
same or an earlier wave.
"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import (
    CAL,
    LANE_OF,
    LANES,
    MS,
    N_IMPL,
    PERSONA_WORD,
    PLAN,
    PLAN_MD,
    TOTAL_HI,
    TOTAL_LO,
    WAVE,
    WAVES,
    WP_RX,
    WPS,
    dbtn,
    drawer,
    esc,
    md_block,
    md_inline,
    parse_chains,
    parse_rules,
    parse_wave_checks,
    rng,
    save,
    sec,
    sec_href,
    view,
    wrap,
)
from roadmap import FIELDS, WAVE_PLAIN, agg_tech, later_items, later_list, pf_top, wp_pop

CHAINS = parse_chains()
RULES, RULES_MD = parse_rules()
GATE_ITEMS, LIVE = parse_wave_checks()
WAVE_I = {x["k"]: i for i, x in enumerate(WAVES)}
LANE_NAME = {l["k"]: l["name"] for l in LANES}  # noqa: E741

# Plane -> (bar fill, bar border, key). Console/Admin grey; cross-cutting and simplification neutral (owner ask).
TONE = {"Control": ("#f1ebfb", "#6741ae", "Control"), "Build": ("#e9f5f5", "#006b70", "Build"),
        "Execution": ("#fff2e5", "#9f4c08", "Execution"), "Observability": ("#eaf2fc", "#1d6fa5", "Observability"),
        "Console": ("#eef0f0", "#545b64", "Console and Admin"), "Cross-cutting": ("#ffffff", "#8d99a8", "Cross-cutting"),
        "Simplification": ("#ffffff", "#8d99a8", "Cross-cutting")}

# Short bar labels (the full title is in the bar's accessible name and its drawer).
SHORTN = {
    "X-11": "Identity IaC", "X-0": "Contracts", "X-1": "Gate guards", "X-2": "np up/down", "X-3": "Docs freshness",
    "SIM-0": "Safe cuts", "X-10": "Release command", "CTL-1": "Signed bundle", "CTL-2": "Spokes",
    "CTL-3": "Catalog by ARN", "CON-1": "Five personas", "BLD-1": "Hook-up kit", "BLD-2": "CI worker", "EXE-1": "Hook-up flow",
    "EXE-2": "Requests", "X-6": "Agent runner", "CTL-4": "Qualify releases", "CTL-5": "Policies",
    "BLD-3": "Onboard a build", "BLD-4": "Review agent", "EXE-3": "E1 platform", "CON-2": "Persona menus",
    "CON-3": "Admin UI", "CON-4": "Controller UI", "CON-5": "Executor UI", "OBS-1": "Platform view",
    "BLD-5": "Demo agent", "X-8": "Demo acceptance", "X-7": "Clean-up", "CTL-6": "Keys, retention", "X-5": "Infra hardening",
    "X-4": "Release chain", "SIM-2": "Onboard cut", "SIM-3": "Interceptors", "SIM-1": "SDK merges",
    "EXE-4": "Promotion", "EXE-5": "Custom chain", "EXE-6": "Retry safety", "CTL-7": "Budgets",
    "CTL-8": "Memory", "CTL-9": "Guardrails", "EXE-8": "Agent Island", "SIM-5": "AWS swaps",
    "X-12": "Deferred agents", "EXE-7": "Latency", "EXE-9": "Rollback", "CTL-10": "Control health",
    "OBS-2": "Online evals", "SIM-4": "Teardown", "X-9": "Prod acceptance"}
assert sorted(SHORTN) == sorted(WPS), set(SHORTN) ^ set(WPS)

# Gate rules shown on the card (the full G1-G17 table is in the drawer). Each label is checked against the rule text.
RULE_CARD = [("G1", "PRs under 1,500 lines", "1,500"), ("G2", "A live check in every wave", "live check"),
             ("G3", "No value copied by hand", "by hand")]
_RULE = {r["k"]: r for r in RULES}
for _k, _l, _p in RULE_CARD:
    assert _p.lower() in _RULE[_k]["rule"].lower(), (_k, _p)


# ---------------------------------------------------------------- dependencies (section 10 "Depends on", with "all D2" expanded)
def deps(w):
    d = WPS[w]
    raw = re.findall(WP_RX, d["afterraw"])
    assert all(a in WPS for a in raw), (w, raw)  # self-check: every dependency names a real WP
    out = list(dict.fromkeys(raw + [v for k in re.findall(r"\ball ([DP]\d)\b", d["afterraw"]) for v in WAVE[k]["wps"] if v != w]))
    for a in out:  # and none points to a later wave
        assert WAVE_I[WPS[a]["waves"][0]] <= WAVE_I[d["waves"][-1]], (w, a)
    return out


DEPS = {w: deps(w) for w in WPS}
UNLOCKS = {w: [b for b in WPS if w in DEPS[b]] for w in WPS}
CRIT = [w for k in WAVE for w in CHAINS[k][0]]


def _depth(w, pool):
    return 1 + max([_depth(a, pool) for a in DEPS[w] if a in pool] or [0])


# Per wave, prerequisites first (8.3 names "EXE-5 after EXE-6"); "→" only where one package depends on the other.
CRIT_TXT = " · ".join(f"{k}: " + ", ".join(sorted(CHAINS[k][0], key=lambda w: _depth(w, CHAINS[k][0]))) for k in WAVE)

# ---------------------------------------------------------------- timeline layout: row = lane (b sub-lanes join their lane), column = wave
ROWS = [l["k"] for l in LANES]  # noqa: E741
CELL = {}
for _x in WAVES:
    for _w in _x["wps"]:
        _lk = LANE_OF[(_x["k"], _w)]
        CELL.setdefault((_lk.rstrip("b"), _x["k"]), []).append((_w, _lk))
assert {r for r, _ in CELL} <= set(ROWS), {r for r, _ in CELL} - set(ROWS)
_placed = [w for v in CELL.values() for w, _ in v]
assert sorted(set(_placed)) == sorted(WPS), set(WPS) - set(_placed)  # self-check: every WP is in the timeline
assert len(_placed) == sum(len(x["wps"]) for x in WAVES)  # a WP split over two waves (X-7) shows once in each


def days(x):
    return re.split(r" \(|[,;.] ", x["cal"])[0].replace(" to ", "–")  # first clause; the drawer keeps the rest


def bar(w, lk, prev, lane_tag=False):
    d = WPS[w]
    fill, line, _ = TONE[d["plane"]]
    seq = prev is not None and prev == lk  # same lane key in the same wave: one implementer, so it runs after the bar above
    par = prev is not None and prev != lk  # a "b" lane: a second implementer, at the same time
    tags = (f'<span class="pl-tag">{lk}</span>' if par or lane_tag else "") + (f'<span class="pl-tag">×{d["agents"]}</span>' if d["agents"] > 1 else "")
    cls = "pl-wp" + (" pl-seq" if seq else "") + (" pl-par" if par else "")
    return (f'<button type="button" class="{cls}" data-wp="{w}" style="--f:{fill};--l:{line}" aria-pressed="false" '
            f'aria-label="{esc(w)} {esc(d["title_p"])}, {esc(TONE[d["plane"]][2])}, {esc(d["eff"])}{", after the package above" if seq else ""}">'
            f'<b>{w}</b><span class="pl-n">{esc(SHORTN[w])}</span>{tags}</button>')


def cell(items):
    out, prev = [], None
    for w, lk in sorted(items, key=lambda t: t[1].endswith("b")):  # stable: the lane's own sequence, then the second implementer
        out.append(bar(w, lk, prev))
        prev = lk
    return "".join(out)


def timeline():
    ms_row = "".join(f'<th scope="colgroup" colspan="{len(m["waves"])}" class="pl-ms pl-ms-{k}"><button type="button" class="pl-msb" data-drawer="rm-mx-{k}">{m["name"]} '
                     f'<span>{m["range"]} · {CAL[N_IMPL][0 if k == "demo" else 1].replace(" to ", "–")} clock h</span></button></th>' for k, m in MS.items())
    heads = "".join(
        f'<th scope="col" class="pl-wh{" pl-g" if i else ""}{" pl-gm" if x["k"] == "P0" else ""}" data-drawer="pl-wv-{x["k"]}"><span class="pl-wk">{x["k"]}</span> <span class="pl-wd">{days(x)}</span><b class="pl-wn">{esc(x["name"])}</b>'
        f'<span class="pl-goal">{esc(WAVE_PLAIN[x["k"]][0])}</span>'
        f'{dbtn("pl-wv-" + x["k"], esc(WAVE_PLAIN[x["k"]][2]), "pl-exit")}</th>' for i, x in enumerate(WAVES))
    body = []
    for r in ROWS:
        tds = "".join(f'<td class="{"pl-g" if i else ""}{" pl-gm" if x["k"] == "P0" else ""}">{cell(CELL.get((r, x["k"]), []))}</td>' for i, x in enumerate(WAVES))
        body.append(f'<tr><th scope="row" class="pl-lane" title="{esc(LANE_NAME[r])}"><span>{r}</span> {esc(LANE_NAME[r].split(" (")[0])}</th>{tds}</tr>')
    return (f'<div class="pl-scroll"><table class="pl-grid"><caption class="vh">Swimlane: one row per lane, one column per wave. '
            f'Packages in one column run in parallel; later columns follow a wave gate.</caption>'
            f'<thead><tr><td class="pl-corner" rowspan="2"><div class="pl-key">{key()}</div></td>{ms_row}</tr><tr>{heads}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div>')


def phone():
    out = []
    for x in WAVES:
        lis = "".join(f'<li>{bar(w, LANE_OF[(x["k"], w)], None, lane_tag=True)}</li>' for w in x["wps"])
        m = MS[x["ms"]]
        if m["waves"][0] == x["k"]:
            out.append(f'<p class="pl-ms pl-ms-{x["ms"]} pl-pms"><button type="button" class="pl-msb" data-drawer="rm-mx-{x["ms"]}">{m["name"]} <span>{m["range"]} · {CAL[N_IMPL][0 if x["ms"] == "demo" else 1].replace(" to ", "–")} clock h</span></button></p>')
        out.append(f'<div class="pl-pw"><h3 data-drawer="pl-wv-{x["k"]}"><span class="pl-wk">{x["k"]}</span> {esc(x["name"])} <span class="pl-wd">{days(x)}</span></h3>'
                   f'<p class="pl-pg">{esc(WAVE_PLAIN[x["k"]][0])}. Done when: {dbtn("pl-wv-" + x["k"], esc(WAVE_PLAIN[x["k"]][2]), "pl-exit")}</p><ul>{lis}</ul></div>')
    return f'<div class="pl-phone">{"".join(out)}</div>'


# ---------------------------------------------------------------- drawers
def wpb(w):
    return f'<button type="button" class="pl-ref" data-pl-go="{w}" title="{esc(WPS[w]["title_p"])}">{w}</button>'


def wp_drawer(w):
    d, f = WPS[w], FIELDS[w]
    fill, line, key = TONE[d["plane"]]
    def refs(ws):
        return " ".join(map(wpb, ws)) or '<span class="muted">nothing</span>'
    def fld(label, keys, none):
        return (f'<div><dt>{label}</dt><dd>'
                                         f'{" ".join(md_inline(f[k], PLAN_MD) for k in keys if k in f) or f"<span class=muted>{none}</span>"}</dd></div>')
    extra = (f'<p class="pl-dm"><span class="pl-sw" style="--f:{fill};--l:{line}"></span>{esc(key)} · lane {esc(", ".join(d["lanes"]))}'
             f'{" · on the critical path" if w in CRIT else ""}{"" if d["afterraw"] in (", ".join(DEPS[w]), "none") else f" · needs first: {esc(d['afterraw'])}"}</p>'
             f'<dl class="pp-pfdl"><div><dt>Unlocks</dt><dd>{refs(UNLOCKS[w])}</dd></div>'
             + fld("Evidence", ["Evidence"], "Not stated for this package in the plan.")
             + fld("Who supplies what (Build / AIGP)", ["Build supplies / AIGP supplies"], "AIGP builds it; no Build input is named.") + "</dl>")
    deps = f'<p><button type="button" class="pp-btn" data-pl-deps="{w}">Show dependencies on the timeline</button></p>'
    return drawer(f"pl-wp-{w}", f'{w} · {d["title_p"]}', wp_pop(w, wpb, deps + extra), "plx")


def wave_drawer(x):
    k = x["k"]
    ch, chraw, slots = CHAINS[k]
    what, why, done = WAVE_PLAIN[k]
    return drawer(f"pl-wv-{k}", f'{k} {x["name"]}: done when',
                  pf_top(f"{esc(what)}. Done when: {esc(done)}.", esc(why)) + agg_tech(x["wps"], x["purpose"]) + '<dl class="pp-pfdl">'
                  f'<div><dt>Exit criteria</dt><dd>{x["exit"]}</dd></div>'
                  f'<div><dt>Live checks on np</dt><dd>{md_inline(LIVE[k], PLAN_MD)}</dd></div>'
                  f'<div><dt>Longest chain (sets the coding clock time)</dt><dd>{md_inline(chraw, PLAN_MD)}</dd></div>'
                  f'<div><dt>Serial np live slots</dt><dd>{md_inline(slots, PLAN_MD)}</dd></div>'
                  f'<div><dt>Packages</dt><dd>{" ".join(map(wpb, x["wps"]))}</dd></div></dl>'
                  f'<p class="muted">{esc(x["hrs"])} · {esc(x["cal"])} · {x["busy"]} implementers busy at once</p>'
                  f'<p><a href="{sec_href(7)}">Milestones and exit criteria in the plan →</a></p>', "plx")


def split_rule():
    m = re.search(r"Rule \(v12\): (.+?) AIGP supplies the", " ".join(sec(4)[1].split()))
    assert m, "plan section 4: Rule (v12)"
    aigp, build = [re.sub(r" \([^)]*\)", "", x).strip() for x in m.group(1).split(". ", 1)]
    assert aigp.startswith("AIGP ") and build.startswith("Build "), (aigp, build)
    return aigp[5:].rstrip("."), build[6:].rstrip(".")


def cards():
    later = later_items()
    heads = [re.split(r" \(|: |, ", re.sub(r"<[^>]+>", "", t), maxsplit=1)[0].rstrip(".") for t in later]
    rules = "".join(f'<li><span class="pl-rk">{k}</span> {esc(l)}</li>' for k, l, _ in RULE_CARD)  # noqa: E741
    aigp, build = split_rule()
    d_split = drawer("pl-who", "Who does what: AIGP or the use case (Build)", md_block(sec(4)[1])
                     + f'<p><a href="{sec_href(4)}">Section 4 of the plan →</a></p>', "plx")
    gate = "".join(f"<li>{md_inline(i, PLAN_MD)}</li>" for i in GATE_ITEMS)
    d_rules = drawer("pl-rules", f"Gate rules: G1 to G{len(RULES)} and the wave gate",
                     f'<h4>Wave gate: all must hold before the next wave</h4><ol>{gate}</ol><h4>The "do not repeat" checklist</h4>'
                     + md_block(RULES_MD) + f'<p><a href="{sec_href(13)}">Gate per wave in the plan →</a></p>', "plx")
    d_later = drawer("pl-later", f"Later (roadmap): {len(later)} items, not in this plan's hours",
                     f'<ol>{later_list()}</ol><p><a href="{sec_href(6)}">Design decisions and the later list →</a></p>', "plx")
    return (f'<div class="pl-cards">'
            f'<section class="pl-card"><h3>Who does what</h3><ul><li><b>AIGP</b> {esc(aigp)}</li><li><b>Build</b> {esc(build)}</li></ul>{dbtn("pl-who", "Area by area ›")}</section>'
            f'<section class="pl-card"><h3>Gate rules</h3><ul class="pl-rl">{rules}</ul>{dbtn("pl-rules", f"All {len(RULES)} rules ›")}</section>'
            f'<section class="pl-card"><h3>Later (roadmap)</h3><ul class="pl-ll">{"".join(f"<li>{esc(h)}</li>" for h in heads[:2])}</ul>'
            f'{dbtn("pl-later", f"All {len(later)} later items ›")}</section></div>' + d_split + d_rules + d_later)


# ---------------------------------------------------------------- what each milestone delivers (plan section 23, v28)
KIND_H = {"J": "Journey steps", "S": "Console screens", "T": "Catalog and spoke tabs", "A": "Console actions",
          "N": "Architecture nodes", "C": "Capabilities", "E": "Demo vs prod rows"}
PERS = ["admin", "controller", "builder", "executor", "all"]  # #822: the old Execute items sit under Execute
PERS_WORD = PERSONA_WORD | {"all": "Every persona"}
_J = {"Admin": "admin", "Controller": "controller", "Builder": "builder", "Executor": "executor", "Observer": "executor"}  # the plan doc still says Observer (merged into Execute in #822)
_A = {"adm": "admin", "ctl": "controller", "cat": "controller", "sp": "controller", "q": "controller", "ev": "controller",
      "b": "builder", "x": "executor", "o": "executor", "h": "executor", "lack": "all"}
_AG = {"policy": "controller", "evidence": "controller", "spoke": "controller", "review": "builder", "iam-b": "builder",
       "iam-x": "executor", "plan": "executor", "triage": "executor"}
_N = {"Control": "controller", "Build": "builder", "Exec": "executor", "Obs": "executor"}
_C = {"c": "controller", "b": "builder", "e": "executor", "o": "executor"}


def _cov_item(kind, txt):
    """(persona, plain words, technical id) for one section-23 item."""
    if kind == "J":
        who, sub, step = txt.split(" · ", 2)
        sid, name = step.split(" ", 1)
        return _J[who], f"{name} ({sub})", sid
    if kind == "S":
        m = re.fullmatch(r"Screen (\S+)(?: \((.+?)\))? \(([A-Za-z ]+)\)", txt)
        assert m, txt
        return _J.get(m.group(3), "all"), f"Screen: {m.group(2) or m.group(1)}", m.group(1)
    if kind == "T":
        return "controller", f"Tab: {txt[4:]}", txt[4:]
    if kind == "A":
        m = re.fullmatch(r"Action (\S+) \((.+)\)", txt)
        assert m, txt
        aid = m.group(1)
        pre = aid.split("-", 1)[0]
        return (_AG[aid.split("-", 1)[1]] if pre == "ag" else _A[pre]), m.group(2), aid
    if kind == "N":
        plane, rest = txt.split(" node ", 1)
        return _N[plane], rest, f"{plane} node"
    if kind == "C":
        m = re.fullmatch(r"Capability (\S+) \((.+)\)", txt)
        assert m, txt
        cid = m.group(1)
        return ("admin" if cid == "fadm" else _C.get(cid[0], "all")), m.group(2), cid
    return "all", f"Demo vs prod: {txt.removeprefix('Demo vs prod row ')}", txt.rsplit(" ", 1)[-1]


def _done_wave(cell, edition):
    """The wave by which every package in the cell is delivered for this edition (demo counts only D waves)."""
    ws = [w for grp in re.findall(r"\(([DP]\d(?:, [DP]\d)*)\)", cell) for w in grp.split(", ")]
    ws = [w for w in ws if edition == "prod" or w[0] == "D"]
    assert ws, (cell, edition)
    return max(ws, key=lambda w: WAVE_I[w])


def parse_coverage23():
    """Section 23 of the plan: one row per item, with the demo and prod packages; returns {wave: {persona: [items]}}."""
    m = re.search(r"^## 23\. Journey and function coverage\n(.+?)(?=^## |\Z)", PLAN, re.M | re.S)
    assert m, "plan section 23: Journey and function coverage"
    body = m.group(1)
    n_stated = int(re.search(r"\*\*Coverage counts:\*\* (\d+) items", body).group(1))
    by = {x["k"]: {p: [] for p in PERS} for x in WAVES}
    n = 0
    for row in re.findall(r"^\| ([JSTANCE])(\d+) \| (.+?) \| (.+?) \| (.+?) \| .*\|$", body, re.M):
        kind, num, txt, demo, prod = row
        per, plain, tech = _cov_item(kind, txt)
        for ed, cell in (("demo", demo), ("prod", prod)):
            w = _done_wave(cell, ed)
            if ed == "prod" and w[0] == "D":
                w = "P0"  # shortcut: prod starts at P0, so items finished in D waves count as delivered in P0
            by[w][per].append(dict(k=kind, id=f"{kind}{num}", plain=plain, tech=tech, wps=cell))
        n += 1
    assert n == n_stated, (n, n_stated)  # self-check: every stated item was parsed
    return by, n


COV, N_COV = parse_coverage23()


def cov_drawers():
    """The panel (one drawer) and one pop-up per milestone and persona: the steps delivered there, plain words first."""
    rows, pops = [], []
    for ed, label in (("demo", "Demo"), ("prod", "Prod")):
        waves = [x["k"] for x in WAVES if x["ms"] == ed]
        total = 0
        for k in waves:
            total += sum(len(v) for v in COV[k].values())
            tick = '<span class="pl-ck" title="Everything this edition shows is delivered">✓</span>' if total == N_COV else ""
            cells = []
            for p in PERS:
                its = COV[k][p]
                if not its:
                    continue
                did = f"pl-cv-{k}-{p}"
                cells.append(dbtn(did, f"{esc(PERS_WORD[p])} <b>{len(its)}</b>", "pl-cvb"))
                body = "".join(
                    f'<h4>{KIND_H[kd]}</h4><ul class="pl-cvl">'
                    + "".join(f'<li>{esc(i["plain"])} <small class="muted">{esc(i["id"])} · {esc(i["tech"])} · {esc(i["wps"])}</small></li>' for i in its if i["k"] == kd)
                    + "</ul>" for kd in KIND_H if any(i["k"] == kd for i in its))
                pops.append(drawer(did, f"{k} delivers for the {PERS_WORD[p]} ({label})",
                                   f'<p>{len(its)} items become fully usable in the {label.lower()} edition at the end of {k}.</p>{body}'
                                   f'<p>{dbtn("pl-cov", "‹ All milestones")}</p>', "plx"))
            rows.append(f'<tr><th scope="row">{k}{tick}</th><td>{total} of {N_COV}</td><td>{"".join(cells) or "<span class=muted>nothing new</span>"}</td></tr>')
    note = ("Per milestone, the journeys and functions that become fully usable, by persona. ✓ = everything that edition shows is delivered. "
            "Prod counts items finished in a D wave as delivered in P0.")
    panel = drawer("pl-cov", "What each milestone delivers",
                   f'<p>{esc(note)}</p><table class="pl-cvt"><thead><tr><th scope="col">Milestone</th><th scope="col">Usable so far</th>'
                   f'<th scope="col">New by persona</th></tr></thead><tbody>{"".join(rows)}</tbody></table>'
                   f'<p><a href="{sec_href(23)}">Section 23 of the plan →</a></p>', "plx")
    return panel + "".join(pops)


def key():
    seen, out = set(), []
    for p, (f, l, k) in TONE.items():  # noqa: E741
        if k not in seen:
            seen.add(k)
            out.append(f'<span><i class="pl-sw" style="--f:{f};--l:{l}"></i>{esc(k)}</span>')
    return "".join(out) + '<span><i class="pl-gk"></i>Wave gate</span>'


CSS = """
#tab-plan .pl-top{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.35fr);gap:12px 28px;align-items:start;margin:0 0 6px}
#tab-plan .pl-top .pp-lead{margin:0 0 6px;font-size:16px}
#tab-plan .pl-sub{font-size:13px;color:#414d5c;margin:0 0 8px;font-variant-numeric:tabular-nums}
#tab-plan .pl-key{display:grid;gap:3px;font-size:11px;line-height:1.2;color:#414d5c;padding:3px 4px 0 0;white-space:nowrap}
#tab-plan .pl-corner{vertical-align:top}
#tab-plan .pl-key span{display:inline-flex;align-items:center;gap:5px}
.plx .pl-sw,#tab-plan .pl-sw{display:inline-block;width:14px;height:10px;border-radius:2px;background:var(--f);border:1px solid var(--l);vertical-align:-1px}
#tab-plan .pl-gk{display:inline-block;width:0;height:14px;border-left:2px dashed #8d99a8}
#tab-plan .pl-bar{display:flex;align-items:stretch;gap:10px;margin:0 0 4px}
#tab-plan .pl-sel{flex:1;min-height:32px;box-sizing:border-box;display:flex;flex-wrap:wrap;align-items:center;gap:4px 12px;font-size:13px;color:#414d5c;background:#f2f3f3;border-radius:6px;padding:3px 12px}
#tab-plan .pl-sel b{color:#161d26}
#tab-plan .pl-sel .pp-btn{padding:2px 10px;font-size:12px}
#tab-plan .pl-lg{display:inline-flex;align-items:center;gap:5px}
#tab-plan .pl-lg i{display:inline-block;width:12px;height:10px;border-radius:2px;background:#fff}
#tab-plan .pl-iu{box-shadow:0 0 0 2px #161d26}#tab-plan .pl-id{box-shadow:0 0 0 2px #0972d3}
#tab-plan .pl-scroll{overflow-x:auto}
#tab-plan .pl-grid{width:100%;min-width:1080px;border-collapse:separate;border-spacing:0;table-layout:fixed;font-size:12px}
#tab-plan .pl-corner{width:122px}
#tab-plan .pl-ms{text-align:left;font-size:12.5px;font-weight:700;color:#fff;background:#232f3e;padding:3px 10px;border-radius:6px 6px 0 0}
#tab-plan .pl-ms span{font-weight:400;color:#d5dbdb;margin-left:6px;font-variant-numeric:tabular-nums}
#tab-plan .pl-ms-prod{background:#545b64}
#tab-plan .pl-msb{all:unset;cursor:pointer;display:block;width:100%}#tab-plan .pl-msb:hover{text-decoration:underline}
#tab-plan .pl-msb:focus-visible{outline:3px solid #fff;outline-offset:1px;border-radius:2px}
#tab-plan .pl-wh,#tab-plan .pl-pw h3{cursor:pointer}#tab-plan .pl-wh:hover .pl-wn{text-decoration:underline}
#tab-plan .pl-ms-demo{border-right:3px solid #fff}
#tab-plan .pl-wh{text-align:left;vertical-align:top;font-weight:400;padding:5px 7px 6px;background:#f2f3f3;border-bottom:1px solid #d5dbdb;line-height:1.28}
#tab-plan .pl-wn{display:block;font-size:12.5px;color:#161d26;margin:2px 0 0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
#tab-plan .pl-wk{display:inline-block;padding:0 5px;border-radius:9px;background:#232f3e;color:#fff;font-size:11px;font-weight:700;line-height:17px}
#tab-plan .pl-wd{font-size:11px;color:#414d5c;font-variant-numeric:tabular-nums;white-space:nowrap}
#tab-plan .pl-goal{display:block;font-size:11.5px;color:#161d26;margin:2px 0 1px}
#tab-plan .pl-exit,.plx .pl-exit{all:unset;cursor:pointer;display:block;font-size:11.5px;line-height:1.28;color:#034b8c;font-weight:600}
#tab-plan .pl-wh .pl-exit::before{content:"Done when: ";color:#414d5c;font-weight:400}
#tab-plan .pl-exit:hover{text-decoration:underline}
#tab-plan .pl-exit:focus-visible{outline:3px solid #0972d3;outline-offset:2px;border-radius:2px}
#tab-plan .pl-lane{text-align:left;vertical-align:top;font-size:11.5px;font-weight:600;color:#414d5c;padding:5px 6px 3px 0;line-height:1.2;border-bottom:1px solid #eaeded}
#tab-plan .pl-lane span{display:inline-block;min-width:24px;font-weight:700;color:#161d26}
#tab-plan .pl-grid td{vertical-align:top;padding:2px 4px;border-bottom:1px solid #eaeded}
#tab-plan .pl-grid .pl-g{border-left:1px dashed #b5bec9}
#tab-plan .pl-grid .pl-gm{border-left:2px solid #545b64}
#tab-plan .pl-wp{font:inherit;box-sizing:border-box;display:flex;align-items:center;gap:5px;width:100%;height:19px;margin:0 0 2px;padding:0 5px;border:1px solid var(--l);background:var(--f);
  border-radius:4px;color:#161d26;cursor:pointer;text-align:left;font-size:11.5px;line-height:1;position:relative;transition:opacity .15s,box-shadow .15s,background-color .15s}
#tab-plan .pl-wp b{flex:none;font-size:11px}
#tab-plan .pl-n{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#2c3540}
#tab-plan .pl-tag{flex:none;font-size:10px;font-weight:700;color:#414d5c;background:#fff;border:1px solid #d5dbdb;border-radius:7px;padding:0 4px;line-height:13px}
#tab-plan .pl-seq{margin-top:5px}
#tab-plan .pl-seq::before{content:"";position:absolute;left:12px;top:-6px;height:2px;border-left:1.5px solid #687078}
#tab-plan .pl-seq::after{content:"";position:absolute;left:9.2px;top:-4px;border:3.5px solid transparent;border-top:4px solid #687078;border-bottom:0}
#tab-plan .pl-wp:hover{box-shadow:0 1px 4px rgba(0,7,22,.2)}
#tab-plan .pl-wp:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
#tab-plan .pl-wp.pl-on{background:#232f3e;border-color:#232f3e;color:#fff}#tab-plan .pl-wp.pl-on .pl-n{color:#fff}
#tab-plan .pl-wp.pl-up{box-shadow:0 0 0 2px #161d26}
#tab-plan .pl-wp.pl-down{box-shadow:0 0 0 2px #0972d3}
#tab-plan .pl-wp.pl-crit{box-shadow:0 0 0 2px #161d26}
#tab-plan.pl-focus .pl-wp:not(.pl-on):not(.pl-up):not(.pl-down):not(.pl-crit){opacity:.3}
#tab-plan .pl-phone{display:none}
#tab-plan .pl-cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:10px}
#tab-plan .pl-card{border:1px solid #d5dbdb;border-radius:8px;padding:7px 12px;background:#fff}
#tab-plan .pl-card h3{font-size:13px;margin:0 0 3px}
#tab-plan .pl-card ul{list-style:none;margin:0 0 3px;padding:0;font-size:12.5px;line-height:1.3;display:grid;gap:2px}
#tab-plan .pl-card .pp-dbtn{font-size:12.5px}
#tab-plan .pl-rk{display:inline-block;min-width:28px;font-size:11px;font-weight:700;color:#5f6b7a}
.plx .pl-dg{font-size:15px;color:#161d26;margin:0 0 8px}
.plx .pl-dm{font-size:12px;color:#414d5c;margin:0 0 12px;display:flex;flex-wrap:wrap;align-items:center;gap:4px}
.plx .pl-lad{margin:2px 0 0;padding-left:18px;display:grid;gap:4px}
.plx .pl-lad b{margin-right:4px}
.plx .pl-ref{font:inherit;font-size:12px;font-weight:700;padding:0 6px;margin:1px;border:1px solid #d5dbdb;border-radius:4px;background:#fff;color:#034b8c;cursor:pointer}
.plx .pl-ref:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
.plx h4{font-size:14px;margin:12px 0 6px}
.plx .rm-tab{border-collapse:collapse;font-size:12px;display:block;overflow-x:auto}.plx .rm-tab td,.plx .rm-tab th{text-align:left;vertical-align:top;padding:3px 6px;border-bottom:1px solid #eaeded}
.plx ol{padding-left:18px}
.plx .pl-cvt{border-collapse:collapse;font-size:12.5px;width:100%}.plx .pl-cvt th,.plx .pl-cvt td{text-align:left;vertical-align:top;padding:4px 6px;border-bottom:1px solid #eaeded}
.plx .pl-cvt td:nth-child(2){white-space:nowrap;font-variant-numeric:tabular-nums}
.plx .pl-ck{margin-left:4px;color:#037f0c;font-weight:700}
.plx .pl-cvb{font:inherit;font-size:12px;margin:1px 4px 1px 0;padding:1px 7px;border:1px solid #d5dbdb;border-radius:10px;background:#fff;color:#034b8c;cursor:pointer}
.plx .pl-cvb:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
.plx .pl-cvl{margin:0 0 8px;padding-left:18px;font-size:13px;display:grid;gap:3px}
@media (max-width:1250px){#tab-plan .pl-top{grid-template-columns:1fr}}
@media (max-width:700px){
  #tab-plan .view[data-view=plan]{display:flex;flex-direction:column}#tab-plan .pl-top{display:contents}
  #tab-plan .pl-top>div:first-child{margin:0 0 10px}#tab-plan .pl-cards{order:5;margin:6px 0 0}
  #tab-plan .pl-scroll{display:none}#tab-plan .pl-phone{display:block}
  #tab-plan .pl-cards{grid-template-columns:1fr}
  #tab-plan .pl-bar{flex-direction:column;align-items:flex-start}#tab-plan .pl-sel{width:100%;padding:6px 10px}
  #tab-plan .pl-pw{margin:0 0 14px}#tab-plan .pl-pms{margin:4px 0 8px;border-radius:6px}
  #tab-plan .pl-pw h3{font-size:14px;margin:0 0 2px;display:flex;align-items:center;gap:6px}
  #tab-plan .pl-pw .pl-wd{margin-left:auto}
  #tab-plan .pl-pg{font-size:12px;margin:0 0 6px;color:#414d5c}
  #tab-plan .pl-pg .pl-exit{display:inline;font-size:12px}
  #tab-plan .pl-pw ul{list-style:none;margin:0;padding:0;display:grid;grid-template-columns:1fr 1fr;gap:4px}
  #tab-plan .pl-pw .pl-wp{margin:0;height:26px;font-size:12px}
}
@media (prefers-reduced-motion:reduce){#tab-plan .pl-wp{transition:none}}
@media print{#tab-plan .pl-scroll{overflow:visible}#tab-plan.pl-focus .pl-wp{opacity:1!important}}
"""

JS = r"""
var root=document.getElementById('tab-plan'); if(!root) return;
var D=JSON.parse(document.getElementById('plan-data').textContent), W=D.wps;
var bars=[].slice.call(root.querySelectorAll('.pl-wp')), sel=root.querySelector('#pl-sel'), crit=root.querySelector('#pl-crit'), cur=null;
function paint(){
  var up={}, dn={}, cp=crit.getAttribute('aria-pressed')==='true', cs={};
  if(cur){W[cur].d.forEach(function(x){up[x]=1;}); W[cur].u.forEach(function(x){dn[x]=1;});}
  if(cp) D.crit.forEach(function(x){cs[x]=1;});
  bars.forEach(function(b){var w=b.dataset.wp;
    b.classList.toggle('pl-on',w===cur); b.setAttribute('aria-pressed',w===cur?'true':'false');
    b.classList.toggle('pl-up',!!up[w]); b.classList.toggle('pl-down',!!dn[w]); b.classList.toggle('pl-crit',!cur&&!!cs[w]);});
  root.classList.toggle('pl-focus',!!cur||cp);
  if(cur){var d=W[cur];
    sel.innerHTML='<span><b>'+cur+' '+d.n+'</b> · '+d.p+' · '+d.w+' · '+d.h+'</span>'+
      '<span class="pl-lg"><i class="pl-iu"></i>needs '+Object.keys(up).length+' first</span>'+
      '<span class="pl-lg"><i class="pl-id"></i>'+Object.keys(dn).length+' depend on it</span>'+
      '<button type="button" class="pp-btn" data-drawer="pl-wp-'+cur+'">Details</button><button type="button" class="pp-btn" id="pl-clr">Clear</button>';
  } else if(cp){sel.innerHTML='<span><b>Critical path.</b> The longest chain in each wave, plus its live slots, sets the clock hours. '+D.critt+'.</span>';}
  else sel.innerHTML='<span>Select a package: its prerequisites and dependants stay lit.</span>';
}
function pick(w){if(!W[w]) return; cur=w; paint();}
function openWp(w,t){if(window.AIGP&&AIGP.drawer) AIGP.drawer.open('pl-wp-'+w,t); else{var x=document.getElementById('pl-wp-'+w); if(x) x.hidden=false;}}
bars.forEach(function(b){b.addEventListener('click',function(){pick(b.dataset.wp); openWp(b.dataset.wp,b);});});
root.addEventListener('keydown',function(e){if(e.key==='Escape'&&cur&&e.target.closest('.pl-wp')){cur=null;paint();}});
sel.addEventListener('click',function(e){if(e.target.id==='pl-clr'){var w=cur;cur=null;paint();var b=root.querySelector('.pl-wp[data-wp="'+w+'"]');if(b&&b.offsetParent)b.focus();}});
crit.addEventListener('click',function(){var on=crit.getAttribute('aria-pressed')!=='true'; crit.setAttribute('aria-pressed',on?'true':'false'); cur=null; paint();});
document.addEventListener('click',function(e){var a=e.target.closest('[data-pl-go]'); if(a){e.preventDefault(); pick(a.dataset.plGo); openWp(a.dataset.plGo); return;}
  a=e.target.closest('[data-pl-deps]'); if(!a) return; pick(a.dataset.plDeps); if(window.AIGP&&AIGP.drawer) AIGP.drawer.close();});
paint();
"""


def build():
    dm, pm = MS["demo"], MS["prod"]
    assert view("plan", "", "", "").startswith('<div class="view" data-view="plan"><h2>')  # same markup as view()
    cal = {k: CAL[N_IMPL][i].replace(" to ", "–") for i, k in enumerate(("demo", "prod"))}
    lede = (f"Demo first ({cal['demo']} clock hours, expected {CAL[N_IMPL][3]}, with {N_IMPL} implementers), "
            f"then production hardening ({cal['prod']}, expected {CAL[N_IMPL][4]}).")
    d_clk = drawer("pl-clk", "How the clock hours are counted",
                   f"<p>The {N_IMPL} implementers run non-stop and the owner's approvals are batched before each live batch. "
                   "Implementers are people or AI coding assistants.</p>"
                   f'<p><a href="{sec_href(8)}">Lanes and schedule in the plan →</a></p>', "plx")
    sub = (f'<p class="pl-sub">{len(WPS)} work packages · {len(LANES)} lanes · {rng(dm["lo"], dm["hi"])} + {rng(pm["lo"], pm["hi"])} = '
           f'{rng(TOTAL_LO, TOTAL_HI)} work hours · {dbtn("pl-clk", "Clock hours ›")} · '
           f'<a href="{PLAN_MD}">Full plan →</a> · {dbtn("pl-cov", "Deliverables ›")}</p>')
    tools = ('<div class="pl-bar"><button type="button" class="pp-btn" id="pl-crit" aria-pressed="false">Critical path</button>'
             '<div class="pl-sel" id="pl-sel" aria-live="polite"></div></div>')
    data = dict(wps={w: dict(n=SHORTN[w], p=TONE[d["plane"]][2], w=d["wave"], h=d["eff"], d=DEPS[w], u=UNLOCKS[w]) for w, d in WPS.items()},
                crit=CRIT, critt=CRIT_TXT)
    body = ('<div class="view" data-view="plan"><h2>Implementation plan</h2>'
            f'<div class="pl-top"><div><p class="lede pp-lead">{lede}</p>{sub}</div>{cards()}</div>'
            + tools + timeline() + phone() + d_clk + cov_drawers() + "".join(wave_drawer(x) for x in WAVES) + "".join(wp_drawer(w) for w in WPS) + "</div>")
    assert len(re.findall(r'class="pl-wp[ "]', body)) == 2 * sum(len(x["wps"]) for x in WAVES)  # grid and phone list both list every bar
    return wrap("plan", body, CSS, JS, data)


if __name__ == "__main__":
    save("plan", build())
