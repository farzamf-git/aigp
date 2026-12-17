"""Scoreboard tab: effort-by-area chart (stacked by gap) and one scorecard per area.

Run: python3 tools/platform_planes/tabs/score.py  (writes score.html). Cards and bars open the Gaps tab filtered to the area
(data-pp-area, handled by the Gaps tab script); each segment links to #gap-N.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _pp import (AREA_H, AREA_PLANES, AREAS, GAPS, N_GAPS, PLAN_MD, PLANE_COL, PT_LINK, SCORE, TOTAL_HI, TOTAL_LO, WPS, ax_link, dbtn,
                 drawer, esc, gap_link, rng, save, sec_href, view, wrap)

PLANES = ("control", "build", "execution", "observability")  # the four planes; onboarding is a Build function (scored on its own row)
GROUPS = [("The four planes", PLANES + ("onboarding",)), ("Outside the planes", ("console", "infra", "simplification"))]
ROWS = [(k, w, PLANE_COL["Build"] if k == "onboarding" else c) for k, w, c in AREAS] + [("simplification", "Simplification", PLANE_COL["Simplification"])]  # onboarding is a Build function: Build teal
TOTAL = f"{rng(TOTAL_LO, TOTAL_HI)} h"
LABEL = {"onboarding": "Onboarding (Build)", "infra": "Cross-cutting and infra"}

XMAX = int(-(-max(h for _, h in AREA_H.values()) // 10) * 10)  # x axis: the largest area's upper hours, rounded up to 10


def nga(k):
    gs = [g for g in GAPS if g["area"] == k]
    hi = sum(g["sev"] == "h" for g in gs)
    return f'{len(gs)} gaps' + (f' · {hi} high' if hi else '')  # gaps sized by their package are listed in the area drawer


def area_wps(k):
    return sorted((w for w, d in WPS.items() if d["plane"] in AREA_PLANES[k]), key=lambda w: int(w.split("-")[1]))


def chart():
    """Work hours per area, stacked by work package (plan section 10)."""
    rows = []
    for gi, (gname, keys) in enumerate(GROUPS):
        rows.append(f'<p class="sc-gh{" sc-gh2" if gi else ""}">{gname}</p>')
        for k, w, c in [a for a in ROWS if a[0] in keys]:
            lo, hi = AREA_H[k]
            segs = [f'<a class="sc-seg sc-wp" href="#roadmap" data-pp-wp="{x}" style="flex-basis:{WPS[x]["lo"] / XMAX * 100:.3f}%;--c:{c}" '
                    f'title="{x}: {esc(WPS[x]["title_p"])} ({WPS[x]["eff"]})" aria-label="{x}, {WPS[x]["eff"]}">{x.split("-")[1]}</a>' for x in area_wps(k)]
            if hi - lo:
                segs.append(f'<span class="sc-rng" style="flex-basis:{(hi - lo) / XMAX * 100:.3f}%" title="Upper end of the range: +{rng(hi - lo, hi - lo)} h" aria-hidden="true"></span>')
            val = f'{rng(lo, hi)} h' if hi else "in Build"
            np = len(area_wps(k))
            sub = (nga(k) + (f" · {np} packages" if np else "")) if k in SCORE else f"{np} packages"  # blocks are packages, not gaps
            lab = (f'<button type="button" class="sc-lab" data-drawer="sc-{k}" style="--c:{c}" aria-label="{LABEL.get(k, w)}: details">{LABEL.get(k, w)}</button>'
                   if k in SCORE else f'<a class="sc-lab" href="{sec_href(17)}" style="--c:{c}">{w}</a>')
            rows.append(f'<div class="sc-row">{lab}<div class="sc-track">{"".join(segs)}</div><span class="sc-val">{val}<small>{sub}</small></span></div>')
    ticks = "".join(f'<span style="left:{h / XMAX * 100:.2f}%">{h}</span>' for h in range(0, XMAX + 1, 10))
    return (
        '<figure class="sc-chart" aria-labelledby="sc-chart-cap"><figcaption id="sc-chart-cap" class="vh">Work hours per area from the implementation plan. '
        'Each block is one work package (the number is its ID within the plane). Light stripes = upper end of a range. '
        'Select an area name for its scorecard, or a block to open that package on the Roadmap.</figcaption>'
        f'{"".join(rows)}<div class="sc-axis"><span class="sc-axl">work hours</span><div>{ticks}</div></div>'
        '<p class="sc-leg"><span><i class="rng"></i>range</span></p></figure>')


def drawers():
    out = []
    for k, w, c in AREAS:
        d = SCORE[k]
        gs = [g for g in GAPS if g["area"] == k]
        dots = "".join(gap_link(g["n"]) for g in gs)
        ne = [str(g["n"]) for g in gs if not g["hrs"]]
        nenote = ""
        if ne:
            nenote = f'<p class="muted">No review estimate, sized by the package that closes it: gap {", ".join(ne)}' + (" (18 is counted with gap 8)" if "18" in ne else "") + "</p>"
        out.append(drawer(f"sc-{k}", f"{LABEL.get(k, w)} · {d['hrs']} · 🟡 Partial",
            f'<dl><div><dt>Today</dt><dd>{d["today"]}</dd></div><div><dt>Gap</dt><dd>{d["gap"]}</dd></div>'
            f'<div><dt>Should do</dt><dd>{d["should"]}</dd></div><div><dt>Demo vs production</dt><dd>{d["demo"]}</dd></div>'
            f'<div><dt>Evidence</dt><dd>{d["ev"]}</dd></div>'
            f'<div><dt>Work packages ({d["hrs"]})</dt><dd>{" ".join(f'<a class="pp-wpl" href="#roadmap" data-pp-wp="{x}">{x}</a>' for x in area_wps(k)) or "In Build: BLD-3, with the SIM-2 onboarding cut"}</dd></div><div><dt>Gaps ({nga(k)})</dt><dd>{dots}{nenote}</dd></div></dl>'
            f'<p class="sc-acts"><a class="pp-btn dark" href="#gaps/list" data-pp-area="{k}">Open the {len(gs)} {w} gaps →</a> '
            f'{ax_link(d["lane"], "See it in the Architecture")}</p>', "sc-ds"))
    hi = sum(g["sev"] == "h" for g in GAPS)
    out.append(drawer("sc-totals", "How the totals add up",
        f'<p>Hours are work hours from the work-package summary of the <a href="{sec_href(10)}">implementation plan</a>: <b>{TOTAL}</b> over {len(WPS)} packages. '
        'Each package counts once, under its plane; cross-cutting packages (X-) and the simplification packages (SIM-) have their own rows. '
        'Onboarding is a Build function in the plan, so its work is in Build (BLD-3) and in SIM-2.</p>'
        f'<p>All {len(AREAS)} areas are 🟡 Partial ({hi} of the {N_GAPS} gaps are 🔴 High). The earlier gap-hour total (137.5–160.5 h) is superseded; '
        'each gap keeps its review estimate in the gap list.</p>'
        f'<p><a href="{PLAN_MD}">Implementation plan →</a> · <a href="platform-planes.md#scorecard-by-plane">Scorecard in platform-planes.md →</a></p>'))
    return "".join(out)


CSS = """
#tab-score .sc-gh{margin:0;font-size:13px;font-weight:600;color:#414d5c}
.sc-ds .sc-acts{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:14px 0 0}.sc-ds .sc-acts a{text-decoration:none}
#tab-score .sc-chart .sc-gh2{margin-top:16px}
#tab-score .sc-gr{padding:16px 12px 4px 32px;border-bottom:1px solid #eaeded}
#tab-score .sc-pl{margin:0 0 8px;padding-left:18px}#tab-score .sc-pl li{margin:2px 0}
#tab-score .sc-p .sc-ah{font-weight:400;color:#414d5c}
#tab-score .sc-chart{margin:0 0 32px}
#tab-score .sc-row{display:grid;grid-template-columns:130px minmax(0,1fr) 150px;gap:12px;align-items:center;margin:8px 0}
#tab-score .sc-lab{all:unset;cursor:pointer;font-weight:700;font-size:13px;display:flex;gap:8px;align-items:center}
#tab-score .sc-lab::before{content:"";width:10px;height:10px;border-radius:50%;background:var(--c);flex:none}
#tab-score .sc-lab:hover{text-decoration:underline}
#tab-score .sc-lab:focus-visible{outline:3px solid #0972d3;outline-offset:2px}
#tab-score .sc-track{display:flex;height:28px;background:repeating-linear-gradient(90deg,#f7f8f8 0,#f7f8f8 calc(16.666% - 1px),#eaeded calc(16.666% - 1px),#eaeded 16.666%);border-radius:4px}
#tab-score .sc-seg{flex:0 0 auto;display:flex;align-items:center;justify-content:center;font-size:11px;font-weight:700;text-decoration:none;border-right:2px solid #fff;min-width:0;overflow:hidden;white-space:nowrap}
#tab-score .sc-seg:first-child{border-radius:4px 0 0 4px}
#tab-score .sc-seg.sc-wp{background:var(--c);color:#fff}#tab-score .sc-seg.sev-h{background:#d13212;color:#fff}#tab-score .sc-seg.sev-m{background:#f89256;color:#161d26}#tab-score .sc-seg.sev-l{background:#aab7b8;color:#161d26}
#tab-score .sc-seg:hover,#tab-score .sc-seg:focus-visible{outline:3px solid #0972d3;outline-offset:-1px;z-index:1}
#tab-score .sc-rng{flex:0 0 auto;background:repeating-linear-gradient(45deg,#f89256 0,#f89256 3px,#fff 3px,#fff 6px);opacity:.7;border-radius:0 4px 4px 0}
#tab-score .sc-buf{font-size:11px;color:#414d5c;padding-left:6px;align-self:center;white-space:nowrap}
#tab-score .sc-val{font-weight:700;font-size:14px;font-variant-numeric:tabular-nums}#tab-score .sc-val small{display:block;font-size:12px;font-weight:400;color:#414d5c}
#tab-score .sc-axis{display:grid;grid-template-columns:130px minmax(0,1fr) 150px;gap:12px;font-size:11px;color:#414d5c}
#tab-score .sc-axis>div{position:relative;height:16px}#tab-score .sc-axis>div span{position:absolute;transform:translateX(-50%);white-space:nowrap}#tab-score .sc-axis>div span:first-child{transform:none}#tab-score .sc-axis>div span:last-child{transform:translateX(-100%)}
#tab-score .sc-axl{text-align:right}
#tab-score .sc-leg{display:flex;gap:16px;font-size:12px;color:#414d5c;margin:12px 0 0}
#tab-score .sc-leg i{display:inline-block;width:12px;height:12px;border-radius:2px;margin-right:5px;vertical-align:-2px}
#tab-score .sc-leg i.sev-h{background:#d13212}#tab-score .sc-leg i.sev-m{background:#f89256}#tab-score .sc-leg i.sev-l{background:#aab7b8}
#tab-score .sc-leg i.rng{background:repeating-linear-gradient(45deg,#f89256 0,#f89256 3px,#fff 3px,#fff 6px)}
#tab-score .sc-rows{border-top:1px solid #d5dbdb;max-width:900px}
#tab-score .sc-rh,#tab-score .sc-r>summary{display:grid;grid-template-columns:minmax(0,1fr) 170px 130px;gap:12px;align-items:center}
#tab-score .sc-rh{margin:0;padding:8px 12px 8px 32px;font-size:12px;color:#414d5c;border-bottom:1px solid #d5dbdb}
#tab-score .sc-r{border-bottom:1px solid #eaeded}
#tab-score .sc-r>summary{cursor:pointer;list-style:none;padding:12px;position:relative;padding-left:32px}
#tab-score .sc-r>summary::-webkit-details-marker{display:none}
#tab-score .sc-r>summary::before{content:"\\25B8";position:absolute;left:12px;top:12px;font-size:13px;line-height:1.5;color:#687078;transition:transform .15s}
#tab-score .sc-r[open]>summary::before{transform:rotate(90deg)}
#tab-score .sc-r>summary:hover{background:#f7f8f8}
#tab-score .sc-r>summary:focus-visible{outline:3px solid #0972d3;outline-offset:-3px}
#tab-score .sc-an{font-weight:700;display:flex;gap:8px;align-items:center}
#tab-score .sc-an i{width:10px;height:10px;border-radius:50%;background:var(--c)}
#tab-score .sc-ah{font-weight:700;font-variant-numeric:tabular-nums}
#tab-score .sc-ag{font-size:13px;color:#414d5c}
#tab-score .sc-rb{padding:4px 12px 16px 32px;font-size:13px}
#tab-score .sc-rb dl{margin:0;display:grid;gap:8px}
#tab-score .sc-rb dl div{display:grid;grid-template-columns:150px minmax(0,1fr);gap:12px}
#tab-score .sc-rb dt{font-weight:700;color:#414d5c}
#tab-score .sc-rb dd{margin:0}#tab-score .sc-rb dd p{margin:4px 0 0}
#tab-score .sc-acts{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin:12px 0 0}
#tab-score .sc-acts a{text-decoration:none}
@media (max-width:760px){#tab-score .sc-row{grid-template-columns:minmax(0,1fr) auto;gap:4px 8px;margin:12px 0}#tab-score .sc-track{grid-column:1/-1;grid-row:2}
#tab-score .sc-val{text-align:right}#tab-score .sc-val small{display:inline;margin-left:6px}
#tab-score .sc-axis{grid-template-columns:minmax(0,1fr);gap:0}#tab-score .sc-axl{text-align:left;order:2}
#tab-score .sc-seg{font-size:0}#tab-score .sc-val,#tab-score .sc-lab{font-size:12px}
#tab-score .sc-rh,#tab-score .sc-r>summary{grid-template-columns:minmax(0,1fr) 110px}#tab-score .sc-ag,#tab-score .sc-rh span:last-child{display:none}
#tab-score .sc-rb dl div{grid-template-columns:1fr;gap:2px}#tab-score .sc-buf{display:none}}
@media (prefers-reduced-motion:reduce){#tab-score .sc-r>summary::before{transition:none}}
@media print{.sc-ds .sc-acts{display:none}}
"""

JS = ""
def build():
    body = view("scoreboard", "Scoreboard",
        f'Every area is 🟡 Partial. Execution and Control carry the most work: <b>{TOTAL}</b> of work over {len(WPS)} work packages.',
        chart() + '<p class="pp-links">' + dbtn("sc-totals", "How the totals add up") + PT_LINK + '</p>' + drawers())
    return wrap("score", body, CSS, JS)


if __name__ == "__main__":
    save("score", build())
