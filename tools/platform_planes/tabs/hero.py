"""Decision tab (id hero): the decision requested, demo first, as an exec panel.

Run: python3 tools/platform_planes/tabs/hero.py  (writes hero.html). Facts: docs/ROADMAP.md (section 1 summary,
section 7 milestones, section 18 open decisions, section 20 gap coverage), parsed by _pp. Selecting a milestone highlights its gaps and work packages.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import re

from _pp import (CAL, DECISIONS, DEFERRED, G, GAP_PKG, GAP_WP, GAPS, LANES, MS, N_GAPS, N_IMPL, PLAN_MD, TOTAL_HI, TOTAL_LO, WAVE, WAVES, CAL_DAYS, WPS,
                 dbtn, drawer, esc, md_block, md_inline, rng, save, sec, sec_href, view, wp_link, wrap)

PEAK = max(x["busy"] for x in WAVES)
ONE = {"demo": "The full persona loop on one non-production account, with one real demo agent.",
       "prod": "The same code path, hardened, staged (dev, test, prod) and signed."}


def ms_gaps(k):
    return [n for n in sorted(GAP_PKG) if GAP_PKG[n] == k]


def clock(k):
    i = 0 if k == "demo" else 1
    return f'{CAL[N_IMPL][i].replace(" to ", "–")} clock hours, expected {CAL[N_IMPL][3 + i]}'


def card(k):
    m = MS[k]
    gl = " ".join(f'<a class="pp-gl sev-{G[n]["sev"]}" href="#gap-{n}">{n}</a>' for n in ms_gaps(k))
    waves = "".join(f'<li><b>{w} {esc(WAVE[w]["name"])}</b> · {esc(WAVE[w]["hrs"])} · {esc(WAVE[w]["cal"])}: {WAVE[w]["purpose"]}</li>' for w in m["waves"])
    hrs = f'{rng(m["lo"], m["hi"])} h'
    return (
        f'<article class="dc-pkg" data-k="{k}"><button type="button" class="dc-sel" aria-pressed="false" data-k="{k}" '
        f'aria-label="{m["name"]} milestone, {hrs}. Select to highlight its gaps and work packages.">'
        f'<span class="dc-pk" aria-hidden="true">{"1" if k == "demo" else "2"}</span><span class="dc-t">{m["name"]} milestone ({m["range"]})</span>'
        f'<span class="dc-h">{hrs}<small>{sum(WPS[w]["ms"] == k for w in m["wps"])} packages · {clock(k)}</small></span></button>'
        f'<p class="dc-one">{esc(ONE[k])}</p>'
        f'<p class="dc-more">{dbtn("dc-d-" + k, "Waves and exit criteria")}</p>'
        + drawer("dc-d-" + k, f'{m["name"]} milestone ({m["range"]}) · {hrs}',
                 f'<ul class="dc-get">{waves}</ul><p><b>Done when.</b> {m["exit"]}</p>'
                 f'<p>Gaps that close here {gl}</p><p><a href="{sec_href(7)}">Milestones and exit criteria in the plan →</a></p>', "dcx") + '</article>')


def coverage():
    gs = "".join(
        f'<a class="dc-g sev-{g["sev"]}" href="#gap-{g["n"]}" data-n="{g["n"]}" title="Gap {g["n"]}: {esc(g["title_p"])}">{g["n"]}</a>' for g in GAPS)
    ws = "".join(
        f'<a class="dc-w" href="#roadmap" data-pp-wp="{w}" data-w="{w}" title="{esc(w)}: {esc(d["title_p"])}">{w}</a>' for w, d in WPS.items())
    return (
        '<div class="dc-cov"><div><p class="dc-lab" id="dc-cov-g">Gaps closed <span id="dc-gn"></span></p><div class="dc-strip" aria-labelledby="dc-cov-g">' + gs + "</div></div>"
        '<div><p class="dc-lab" id="dc-cov-w">Work packages <span id="dc-wn"></span></p><div class="dc-strip" aria-labelledby="dc-cov-w">' + ws + "</div></div>"
        f'<p class="dc-small">Filled = in the selected milestone (a gap counts where it first closes). Outline color = severity. Gap {", ".join(map(str, DEFERRED))} is deferred.</p></div>')


def decisions():
    if not DECISIONS:  # v15-v19: every decision is closed; plan section 1 lists the latest ones and the owner reviews left
        s1, s18 = sec(1)[1], sec(18)[1]
        m = re.search(r"^\*\*Decided on 4 November \(v17 to v19\):\*\*\n(.+?)\n\n", s1, re.M | re.S)
        assert m, "plan section 1: v17 to v19 block"
        items = re.findall(r"^- \*\*(.+?)\*\* ?(.*?)(?=^- |\Z)", m.group(1), re.M | re.S)
        assert len(items) >= 3, items
        assert "DeletionProtection was set to ACTIVE" in m.group(1) and "X-11" in m.group(1) and "pass through unchanged" in m.group(1), "v17-v19 block changed"
        heads = (f'pool deletion protection on since 4 November, and {wp_link("X-11")} brings the orphaned pool under IaC (v17, v18); '
                 'AWS errors pass through unchanged, with no AIGP mapping (v17, v19); the demo models (v18); '
                 'the owner reviews the plan and this page before implementation (v17)')
        lis = "".join(f'<li><b>{md_inline(h, PLAN_MD)}</b> {md_inline(" ".join(t.split()), PLAN_MD)}</li>' for h, t in items)
        own = re.search(r"^\*\*Still needs the owner:\*\* (.+?)\n\n", s1, re.M | re.S)
        assert own, "plan section 1: Still needs the owner"
        n_closed = len(re.findall(r"^\| \d+ \(closed\) \|", s18, re.M))
        return (f'<section class="dc-od"><h3>No open decisions</h3>'
                f'<p class="dc-ms">Decided 4 Nov: pool protection, {wp_link("X-11")}, error pass-through, demo models. '
                f'{dbtn("dc-v17", "Decisions and owner reviews")}</p></section>'
                + drawer("dc-v17", "Decided on 4 November (v17 to v19), and the owner reviews left",
                         f'<p><b>In short:</b> {heads}.</p><ul class="dc-get">{lis}</ul>'
                         f'<p><b>Owner reviews left:</b> {md_inline(" ".join(own.group(1).split()), PLAN_MD)}</p>'
                         f'<p>{n_closed} numbered decisions were closed in v14 and v15, with the settings and reviews after them: '
                         f'<a href="{sec_href(18)}">the list in plan section 18 →</a></p><p><a href="{sec_href(1)}">Section 1 of the plan →</a></p>', "dcx"))
    lis ="".join(f'<li value="{d["n"]}">{d["d"]} <span class="dc-ms">Recommended: {d["r"]}</span></li>' for d in DECISIONS)
    return (f'<section class="dc-od"><h3>{len(DECISIONS)} open decisions for the owner</h3>'
            f'<p class="dc-ms">Packages build the recommended option until answered. {dbtn("dc-odall", "See all, with the recommendation")}</p></section>'
            + drawer("dc-odall", f"Open decisions ({len(DECISIONS)})", f'<ol class="dc-odl">{lis}</ol><p><a href="{sec_href(18)}">Section 18 of the plan →</a></p>', "dcx"))


CSS = """
#tab-hero .dc-pt{font-size:14px;margin:12px 0;padding:10px 14px;border-radius:8px;background:#f2f3f3;max-width:900px}
#tab-hero .dc-opt{border:1px dashed #879596;border-radius:8px;padding:8px 14px;margin:0 0 16px;background:#fafafa;max-width:900px}
#tab-hero .dc-optt{margin:0 0 4px;display:flex;flex-wrap:wrap;gap:4px 10px;align-items:baseline}
#tab-hero .dc-opt .dc-one,#tab-hero .dc-opt .dc-more{margin:0 0 4px}
#tab-hero .dc-pkgs{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px;margin:0 0 16px}
#tab-hero .dc-kn{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:0 0 16px;padding:0;list-style:none}
#tab-hero .dc-kn li{border:1px solid #d5dbdb;border-radius:8px;padding:8px 12px}#tab-hero .dc-kn b{display:block;font-size:22px;font-variant-numeric:tabular-nums}
#tab-hero .dc-kn span{font-size:12px;color:#414d5c}
#tab-hero .dc-od{margin:0 0 16px;max-width:900px}#tab-hero .dc-od h3{font-size:15px;margin:0 0 6px}#tab-hero .dc-od ol{margin:0;padding-left:20px;font-size:13px}#tab-hero .dc-od li{margin:0 0 4px}
.dcx .dc-odl{padding-left:20px}.dcx .dc-odl li{margin:0 0 6px}
#tab-hero .dc-ms{font-size:12px;color:#414d5c}
#tab-hero .dc-pkg{display:flex;flex-direction:column;border:1px solid #d5dbdb;border-radius:10px;padding:0 16px 8px;transition:opacity .15s,box-shadow .15s;background:#fff}
#tab-hero .dc-pkg.dc-off{opacity:.45}
#tab-hero .dc-pkg.dc-on{box-shadow:0 0 0 2px #0972d3}
#tab-hero .dc-sel{all:unset;box-sizing:border-box;cursor:pointer;display:grid;grid-template-columns:32px 1fr;column-gap:12px;row-gap:4px;width:calc(100% + 32px);margin:0 -16px;padding:16px;border-radius:10px 10px 0 0}
#tab-hero .dc-sel:hover{background:#f7f8f8}
#tab-hero .dc-sel:focus-visible{outline:3px solid #0972d3;outline-offset:-3px}
#tab-hero .dc-sel[aria-pressed=true]{background:#fff7e0}
#tab-hero .dc-pk{grid-row:1/3;width:30px;height:30px;border-radius:50%;background:#232f3e;color:#fff;font-weight:700;text-align:center;line-height:30px}
#tab-hero .dc-t{font-weight:700;font-size:15px}
#tab-hero .dc-h{font-size:26px;font-weight:700;font-variant-numeric:tabular-nums;line-height:1.2}
#tab-hero .dc-h{white-space:nowrap}#tab-hero .dc-h small{white-space:normal;display:block;font-size:12px;font-weight:400;color:#414d5c}
#tab-hero .dc-one{font-size:14px;margin:0 0 4px}
.dcx .dc-items{color:#414d5c}
.dcx .dc-risk{color:#a50e0e}
.dcx .dc-get{margin:0 0 8px;padding-left:16px}.dcx .dc-get li{margin-bottom:4px}
#tab-hero .dc-more{margin:auto 0 8px}
#tab-hero .dc-one{flex:none}
#tab-hero .dc-total{display:flex;flex-wrap:wrap;align-items:baseline;gap:8px 16px;background:#232f3e;color:#fff;border-radius:10px;padding:16px 20px}
#tab-hero .dc-total b{font-size:32px;line-height:1.1;font-variant-numeric:tabular-nums}
#tab-hero .dc-total span{font-size:13px;color:#d5dbdb}
#tab-hero .dc-tl{font-weight:700;color:#fff!important;font-size:15px!important}
#tab-hero .dc-owner{display:flex;flex-wrap:wrap;gap:32px;font-size:15px;margin:12px 0;padding:12px 20px;border:2px dashed #879596;border-radius:10px}
#tab-hero .dc-blank{display:inline-block;width:220px;border-bottom:1px solid #161d26;height:1.1em;vertical-align:-3px;margin-left:8px}
#tab-hero .dc-acts{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;margin:0}
#tab-hero .dc-acts a{text-decoration:none}
.dcx .dc-cov{display:grid;grid-template-columns:1fr;gap:12px;margin:8px 0}
.dcx .dc-cov .pp-kicker{text-transform:none;letter-spacing:0;font-size:12px}
.dcx .dc-strip{display:flex;flex-wrap:wrap;gap:4px}
.dcx .dc-g,.dcx .dc-w{display:inline-block;min-width:30px;height:26px;line-height:22px;text-align:center;font-size:12px;font-weight:700;text-decoration:none;border:2px solid #aab7b8;border-radius:5px;color:#414d5c;background:#fff;transition:background .15s}
.dcx .dc-g.sev-h{border-color:#d13212}.dcx .dc-g.sev-m{border-color:#f89256}
.dcx .dc-w{border-color:#0972d3;min-width:38px}.dcx .dc-w.dec{border-style:dashed;border-color:#687078}
.dcx .dc-g.dc-in{background:#232f3e;color:#fff}.dcx .dc-w.dc-in{background:#0972d3;color:#fff}
.dcx .dc-g:focus-visible,.dcx .dc-w:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
.dcx .dc-small{grid-column:1/-1;font-size:12px;color:#414d5c;margin:0}
.dcx .dc-scale{margin:8px 0}
.dcx .dc-bar{display:flex;height:22px;background:#f2f3f3;border-radius:4px;overflow:hidden}
.dcx .dc-seg{flex:0 0 auto;background:#232f3e;color:#fff;font-size:11px;font-weight:700;text-align:center;line-height:22px;border-right:2px solid #fff;transition:background .15s}
.dcx .dc-seg.dc-in{background:#0972d3;color:#fff}
.dcx .dc-seg.rng{background:repeating-linear-gradient(45deg,#232f3e 0,#232f3e 3px,#fff 3px,#fff 6px);opacity:.6}
.dcx .dc-marks{position:relative;height:56px;margin-top:4px}
.dcx .dc-mark{position:absolute;top:0;height:8px;background:#0972d3;border-radius:2px;min-width:3px}
.dcx .dc-mark span{position:absolute;top:10px;left:0;font-size:11px;color:#414d5c;white-space:nowrap}
.dcx .dc-mark:last-child span{left:auto;right:0;text-align:right}
.dcx .dc-mark b{display:block;font-size:13px;color:#161d26}
.dcx .dc-scale figcaption{font-size:12px;color:#414d5c}
@media (max-width:980px){#tab-hero .dc-pkgs,#tab-hero .dc-kn{grid-template-columns:1fr 1fr}#tab-hero .dc-blank{width:160px}}
@media (max-width:600px){#tab-hero .dc-pkgs{grid-template-columns:1fr}}
@media (prefers-reduced-motion:reduce){#tab-hero .dc-pkg,.dcx .dc-g,.dcx .dc-w,.dcx .dc-seg{transition:none}}
@media print{#tab-hero .dc-acts{display:none}#tab-hero .dc-pkg.dc-off{opacity:1}}
"""

JS = r"""
var root=document.getElementById('tab-hero'); if(!root) return;
var D=JSON.parse(document.getElementById('hero-data').textContent), cur='';
var CG=[].slice.call(document.querySelectorAll('#dc-cov .dc-g')), CW=[].slice.call(document.querySelectorAll('#dc-cov .dc-w')), $=function(i){return document.getElementById(i);};
function paint(){
  var ks=cur?[cur]:['demo','prod'], g={}, w={};
  ks.forEach(function(k){D.gaps[k].forEach(function(n){g[n]=1;}); D.wps[k].forEach(function(x){w[x]=1;});});
  root.querySelectorAll('.dc-sel').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.k===cur?'true':'false');});
  root.querySelectorAll('.dc-pkg').forEach(function(p){p.classList.toggle('dc-on',p.dataset.k===cur); p.classList.toggle('dc-off',!!cur&&p.dataset.k!==cur);});
  CG.forEach(function(a){a.classList.toggle('dc-in',!!g[a.dataset.n]);});
  CW.forEach(function(a){a.classList.toggle('dc-in',!!w[a.dataset.w]);});
  $('dc-gn').textContent='· '+Object.keys(g).length+' of '+D.ngaps+(cur?' ('+D.names[cur]+')':' (both milestones)');
  $('dc-wn').textContent='· '+Object.keys(w).length+' of '+D.nwps+(cur?' ('+D.names[cur]+')':'');
  var ga=root.querySelector('#dc-go-g'); ga.textContent=cur?'Show the '+D.names[cur]+' gaps →':'Show the demo gaps →'; ga.dataset.ppPkg=cur||'demo';
  root.querySelector('#dc-live').textContent=cur?D.names[cur]+' selected':'Both milestones shown';
}
root.addEventListener('click',function(e){var b=e.target.closest('.dc-sel'); if(b){cur=cur===b.dataset.k?'':b.dataset.k; paint();}});
root.addEventListener('keydown',function(e){if(e.key==='Escape'&&cur){cur=''; paint();}});
paint();
"""


def build():
    data = dict(gaps={k: ms_gaps(k) for k in MS}, wps={k: MS[k]["wps"] for k in MS}, names={k: MS[k]["name"].lower() + " milestone" for k in MS},
                ngaps=N_GAPS, nwps=len(WPS))
    dm, pm = MS["demo"], MS["prod"]
    cov = drawer("dc-cov", "Coverage: which gaps and work packages each milestone carries",
        '<p class="dc-small">Select a milestone to see its gaps and work packages fill in here. Select it again (or press Escape) to show both.</p>'
        + coverage(), "dcx")
    t1, s1 = sec(1)
    summ = drawer("dc-sum", "Plan summary", md_block(s1) + f'<p><a href="{sec_href(1)}">Section 1 of the plan →</a></p>', "dcx")
    kn = (f'<ul class="dc-kn"><li><b>{len(WPS)}</b><span>work packages</span></li><li><b>{len(LANES)}</b><span>lanes; peak {PEAK} busy at once</span></li>'
          f'<li><b>{len(GAP_WP)} of {N_GAPS}</b><span>gaps mapped (gap {", ".join(map(str, DEFERRED))} deferred)</span></li>'
          f'<li><b>{rng(TOTAL_LO, TOTAL_HI)} h</b><span>of work in all; {CAL[N_IMPL][2].split(" (")[0].replace(" to ", "–")} clock hours (about {CAL_DAYS[N_IMPL]}) with {N_IMPL} parallel implementers running non-stop, about {CAL_DAYS[1]} with one implementer</span></li></ul>')
    body = view("decision", "Decision: fund the demo milestone first, then production",
        "Prove the persona loop on a demo account first; production follows on the same code path.",
        '<div class="dc-pkgs">' + card("demo") + card("prod") + "</div>" + kn +
        '<p class="vh" aria-live="polite" id="dc-live"></p>'
        f'<div class="dc-total"><span class="dc-tl">Ask</span><b>{rng(dm["lo"], dm["hi"])} h</b>'
        f'<span>for the demo now ({clock("demo")}, with {N_IMPL} implementers and the owner\'s approvals batched); {rng(pm["lo"], pm["hi"])} h for production after the demo exit '
        f'({clock("prod")}).</span></div>'
        + decisions() +
        '<div class="dc-acts"><a class="pp-btn dark" id="dc-go-g" href="#gaps/list" data-pp-pkg="demo">Show the demo gaps →</a>'
        '<a class="pp-btn" href="#decide/roadmap">Roadmap →</a>'
        + dbtn("dc-cov", "Coverage") + dbtn("dc-sum", "Plan summary") + f'<a class="pp-tl" href="{PLAN_MD}">Implementation plan →</a></div>' + cov + summ)
    return wrap("hero", body, CSS, JS, data)


if __name__ == "__main__":
    save("hero", build())
