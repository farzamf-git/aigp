"""Shared data and builders for the score, optional, gaps, roadmap, hero (Decision) and glossary tabs.

Each <id>.py builds its fragment and calls save(<id>, html), which writes tools/platform_planes/tabs/<id>.html (the whole inner HTML of tab-<id>).
Facts come from docs/platform-planes.md (gap table, scorecard, decision, glossary, optional capabilities),
docs/ROADMAP.md (work packages, waves D0-P3, lanes, open decisions, old-to-new mapping, gap coverage) and
docs/production-hardening.md (optional capability rows 1-12). Self-checks assert the totals the page states.
"""
import html
import json
import os
import re
from pathlib import Path

DOCS = str(Path(__file__).resolve().parents[3] / "docs")
OUT = os.path.dirname(os.path.abspath(__file__))
MD = open(os.path.join(DOCS, "platform-planes.md"), encoding="utf-8").read()
PLAN = open(os.path.join(DOCS, "ROADMAP.md"), encoding="utf-8").read()
PLAN = PLAN.replace('no "harness" on screen', "screens use plain words")  # the page never shows the internal code name (gap 23)


def esc(s):
    return html.escape(str(s), quote=True)


def cur(s):
    """The docs still name the Observer persona; since #822 its views sit under Execute. Text that cites #822 is history and stays."""
    if "#822" in s:
        return s
    return re.sub(r"\bObservers?\b", "Execute", re.sub(r"\b(?:[Aa]n|[Tt]he|[Oo]ne) Observer\b", "Execute", s))


def md_inline(s, base="platform-planes.md"):
    s = html.escape(cur(s), quote=False)
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\[([^\]]+)\]\((#[^)]+)\)", rf'<a href="{base}\2">\1</a>', s)
    s = re.sub(r"\[([^\]]+)\]\(([\w.-]+\.md[^)]*)\)", r'<a href="\2">\1</a>', s)
    return s


def plain(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", s)).split())


def no_h(s):
    """Visible text must not name the internal code name (gap 23 quotes it; WP-08 goal too)."""
    s = s.replace('and no screen says "harness"', "and screens use plain words")
    assert "harness" not in plain(s).lower(), s
    return s


# ---------------------------------------------------------------- areas (scorecard rows)
AREAS = [
    ("control", "Control", "#6741ae"),
    ("build", "Build", "#006b70"),
    ("execution", "Execution", "#9f4c08"),
    ("observability", "Observability", "#1d6fa5"),
    ("onboarding", "Onboarding", "#0972d3"),
    ("console", "Console", "#232f3e"),
    ("infra", "Platform infra", "#687078"),
]
AREA_KEY = {w: k for k, w, _ in AREAS} | {"All planes": "console"}  # gap 38: the AIGP agents live in the Console
AREA_WORD = {k: w for k, w, _ in AREAS}
AREA_COL = {k: c for k, _, c in AREAS}

# Scorecard: today/gap wording from the current tab; should/demo/evidence from platform-planes.md "Scorecard by plane".
SCORE = {
    "control": dict(today="Digest-bound profiles gate Build; active controls recorded, not distributed.",
                    gap="No control bundle reaches the runtime; evaluations not Control-owned; no release qualification, catalog or spokes.", hrs="36–44 h", lo=36, hi=44,
                    should="Define the baseline, qualify and register releases, constrain live work, act on evidence.",
                    ev="<code>control_profiles.py:22-68</code>, <code>enterprise.py:135-197</code>",
                    demo="Same logic. The demo profile deletes control history with the stack.", lane=("control", 3)),
    "build": dict(today="Release gate refuses unevaluated candidates.",
                  gap="Synthetic <code>console-local-validation</code> pass; hand-written adoption code; no Build Review agent.", hrs="33.5–39.5 h", lo=33.5, hi=39.5,
                  should="Turn a use case into a versioned candidate from an approved pattern, and submit it to Control.",
                  ev="<code>ci/release/candidates.py:50-118</code>. No runnable patterns, no generic CI worker.",
                  demo="The demo profile skips production-only tests and four gate steps.", lane=("build", 1)),
    "execution": dict(today="Guarded change-set deploys; shared Gateway with Cedar <code>ENFORCE</code> and fail-closed interceptors.",
                      gap="Executor overrides stored, not enforced; the gate does not check the bundles.", hrs="21–24 h", lo=21, hi=24,
                      should="Deploy only Control-approved releases in the signed bundle, run the live data plane and enforce Control's rules without deviating.",
                      ev="<code>cloudformation_review.py:142-379</code>, <code>shared-services.yaml:144-171</code> (Gateway, Cedar <code>ENFORCE</code>), <code>shared_gateway.py:419-545</code>",
                      demo="Demo approvals carry an unsigned digest proof (item D). Data is deleted with the stack.", lane=("exec", 4)),
    "observability": dict(today="Four alarms and per-scope dashboards over the observations table.",
                          gap="No platform-wide view, no LoB filter, no CloudWatch Omni; no online evaluations; no Raise finding.", hrs="12–16 h (est.)", lo=12, hi=16,
                          should="One platform-wide Observe view in Execute through the sinks Control approved: health, cost, logs and traces, quality, findings.",
                          ev="<code>console.yaml</code> (four alarms); per-scope Console dashboards.",
                          demo="Same in both profiles.", lane=("governed", 6)),
    "onboarding": dict(today="Fail-closed lifecycle; compile, plan and approve return <code>503</code> without host adapters.",
                       gap="No templates, no hello-world script.", hrs="8–10 h (est.)", lo=8, hi=10,
                       should="Give a new team one governed path from source to live traffic.",
                       ev="<code>onboarding/service.py</code>",
                       demo="The demo profile swaps KMS provenance for an HMAC demo key. The <code>503</code> stays in both.", lane=("onboard", 5)),
    "console": dict(today="Main journey works in hosted e2e, reference path only.",
                    gap="No “Pause traffic” or version-history screen.", hrs="20 h", lo=20, hi=20,
                    should="One place for the Owner (platform), Control, Build, Execute and Super user journeys.",
                    ev="<code>hosted-e2e/journey.spec.ts:18-192</code>. No pause, no control history, hidden screens; navigation not plane-aligned.",
                    demo="Looks the same in both profiles. No profile banner.", lane=("console", 1)),
    "infra": dict(today="Templates exist; tiers are implicit.",
                  gap="No <code>aigp:lifecycle-tier</code> tag; Guard rules not run in the gate.", hrs="7 h + findings buffer", lo=7, hi=7,
                  should="Clear permanent, temporary and use-case-specific tiers.",
                  ev="Templates exist; no tier tag.",
                  demo="<code>host.py</code> applies the profile to <code>console.yaml</code>; other templates use the generated override file.", lane=("release", 1)),
}

# ---------------------------------------------------------------- gaps (parsed from the md table)
SEV = {"🔴": ("h", "High"), "🟠": ("m", "Medium"), "⚪": ("l", "Low")}
PKG_GAPS = {"a": [1, 2, 3], "b": [4, 5, 6], "c": [9, 10, 11, 12]}
GAP_PKG = {g: p for p, gs in PKG_GAPS.items() for g in gs}
# Related Architecture lane and step (lanes from tabs/ARCH_LANES.md). None = not drawn in the Architecture tab.
GAP_LANE = {1: ("governed", 3), 2: ("control", 4), 3: ("control", 2), 4: ("build", 1), 5: ("control", 1), 6: ("build", 3),
            7: ("governed", 6), 8: ("exec", 2), 9: ("build", 2), 10: ("build", 1), 11: ("onboard", 5), 12: ("onboard", 5),
            13: ("control", 1), 14: ("control", 3), 15: ("governed", 6), 16: ("exec", 4), 17: ("control", 2), 18: ("console", 1),
            19: None, 20: ("release", 1), 21: None, 22: ("console", 1), 23: ("console", 1), 24: ("console", 1),
            25: ("build", 1), 26: ("governed", 3), 27: ("release", 2)}
PLANE_LANES = ("control", "build", "exec")
LANE_WORD = {"control": "Control lane", "build": "Build lane", "exec": "Execution lane", "console": "Console lane",
             "onboard": "Onboarding lane", "governed": "Governed request lane", "release": "Release lane"}


def effort_hours(e):
    """'10–12 h' -> (10, 12); '6 h + 3 h' -> (9, 9); 'in gap 8 ...', 'in CTL-4 (3–4 h)' (no review estimate) or 'deferred ...' -> None."""
    assert "pending" not in e and "not estimated" not in e, e  # the plan estimates every package (v19)
    if e.startswith("in ") or e.startswith("deferred"):
        return None
    lo = hi = 0.0
    for part in e.split("+"):
        m = re.match(r"\s*(\d+(?:\.\d+)?)(?:–(\d+(?:\.\d+)?))?\s*h", part)
        if not m:
            continue
        lo += float(m.group(1))
        hi += float(m.group(2) or m.group(1))
    assert lo, e
    return (lo, hi)


PERSONAS5 = ("admin", "controller", "builder", "executor", "superuser")  # since #822; Execute merged into Execute
LAUNCH = ("demo-needed", "prod-needed", "later")
BLOCKS = {"Both": ("demo", "prod"), "Demo": ("demo",), "Prod": ("prod",)}
N_GAPS = 67


def personas_of(s):
    """'Platform Controller, Builder' -> ['controller', 'builder']; 'All five' -> all five."""
    if s.startswith("All"):
        return list(PERSONAS5)
    # the gap table still says Execute for views that moved to Execute in #822
    out = list(dict.fromkeys(k for k, w in (("admin", "Admin"), ("controller", "Controller"), ("builder", "Builder"), ("executor", "Executor"), ("executor", "Execute")) if w in s))
    assert out, s
    return out


def parse_gaps():
    """The 67-gap table (v11): # | Gap | Plane | Personas | Severity | Launch | Blocks | WP | Effort | Fix | Details."""
    block = MD[MD.index("## Consolidated gap table"): MD.index("## Plane-model targets")]
    rows = [l for l in block.splitlines() if re.match(r"\| \d+ \|", l)]  # noqa: E741
    assert len(rows) == N_GAPS, len(rows)
    gaps = []
    for r in rows:
        c = [x.strip() for x in r.strip("|").split("|")]
        assert len(c) == 11, c[0]
        n = int(c[0])
        m = re.match(r"\*\*(.+?)\*\*\s*(.*)", c[1])
        title, rest = m.group(1), m.group(2)
        area = AREA_KEY[re.split(r"[→+/(,]", c[2])[0].strip()]
        sk, sw = SEV[c[4][:1]]
        assert c[5] in LAUNCH and c[6] in BLOCKS, (n, c[5], c[6])
        gaps.append(dict(n=n, title=no_h(md_inline(title.rstrip(".")) ), title_p=plain(md_inline(title.rstrip("."))),
                         rest=no_h(md_inline(rest)), plane=md_inline(c[2]), area=area, sev=sk, sevw=sw, sevraw=c[4],
                         pers=personas_of(c[3]), persw=cur(c[3]), launch=c[5], blocks=c[6], wps=list(dict.fromkeys(re.findall(r"\b(?:X|SIM|CTL|CON|BLD|EXE|OBS)-\d+\b", c[7]))), wpraw=c[7],
                         eff=md_inline(c[8]), hrs=effort_hours(c[8]), fix=no_h(md_inline(c[9])), det=md_inline(c[10])))
    assert [g["n"] for g in gaps] == list(range(1, N_GAPS + 1))
    return gaps


GAPS = parse_gaps()
G = {g["n"]: g for g in GAPS}

# Architecture lane for gaps 28-66: the plane lane of their area (plane lanes link to the lane only).
AREA_LANE = {"control": ("control", 1), "build": ("build", 1), "execution": ("exec", 1), "observability": ("governed", 6)}


def gap_lane(g):
    return GAP_LANE[g["n"]] if g["n"] in GAP_LANE else AREA_LANE.get(g["area"])


# ---------------------------------------------------------------- agreed plane model (tabs/PLANES-MODEL.md, 2 Nov 2026)
# Plane-model targets P1-P13: since v11 (JOURNEYS-MODEL.md, 3 Nov 2026) each is a numbered gap (28-42); the P-id is an alias.
def parse_ptargets():
    """P1-P13 from the md table 'Plane-model targets' (columns ID | Target | Plane | Today | Now gap)."""
    block = MD[MD.index("## Plane-model targets"): MD.index("## Contents")]
    out = []
    for r in [l for l in block.splitlines() if re.match(r"\| P\d+ \|", l)]:  # noqa: E741
        c = [x.strip() for x in r.strip("|").split("|")]
        m = re.match(r"\*\*(.+?)\.?\*\*\s*(.*)", c[1])
        out.append(dict(k=c[0], t=m.group(1).rstrip("."), what=md_inline(m.group(2)), plane=md_inline(c[2]),
                        today=md_inline(c[3]), st=c[3][:1], gaps=[int(x) for x in re.findall(r"\d+", c[4])],
                        wps=re.findall(r"To be built: ((?:CTL|BLD|EXE|OBS|CON)-\d+)", c[3])))
    assert [d["k"] for d in out] == [f"P{i}" for i in range(1, 14)], [d["k"] for d in out]
    assert sorted(n for d in out for n in d["gaps"]) == list(range(28, 43)), "P1-P13 must map onto gaps 28-42"
    return out


PT = parse_ptargets()
GAP_PT = {n: d["k"] for d in PT for n in d["gaps"]}
PTARGETS = [(d["k"], d["t"]) for d in PT]
PT_RANGE = f"{PTARGETS[0][0]}–{PTARGETS[-1][0]}"
PCOL = {"Control": "#6741ae", "Build": "#006b70", "Execution": "#9f4c08"}
# Model mapping (defined in, enforced/runs in) for gaps the model places differently from, or across more planes than,
# the md's plane column. The md column stays as recorded. Gap 7: Control holds evidence; the records come from Execution.
# Gap 14: Control checks the Execution enforcement points. Gaps 11, 12: onboarding is a Build function in the model.
# Gap 3: Control defines the mode; the runtime SDK settings (LOG_ONLY, observe) apply it in Execution.
GAP_MODEL = {1: ("Control", "Execution"), 2: ("Control", "Execution"), 3: ("Control", "Execution"), 5: ("Control", "Build"), 7: ("Control", "Execution"),
             14: ("Control", "Execution"), 11: ("Build", "Build"), 12: ("Build", "Build")}


def ptargets_html():
    return "".join(f'<li><b>{k}</b> {esc(t)}</li>' for k, t in PTARGETS)


def drawer(did, title, body, cls=""):
    """Layer-3 content (fragment contract): the shell moves it into the details drawer; ids survive."""
    return f'<div class="drawer-src pp-ds {cls}" id="{did}" data-title="{esc(title)}" hidden>{body}</div>'


def dbtn(did, label, cls="pp-dbtn"):
    return f'<button type="button" class="{cls}" data-drawer="{did}">{label}</button>'


def view(sub, h2, lede, body):
    return f'<div class="view" data-view="{sub}"><h2>{h2}</h2><p class="lede pp-lead">{lede}</p>{body}</div>'


PT_LINK = f'<a class="pp-tl" href="#gaps/targets" data-pp-ptargets>Plane targets {PT_RANGE} →</a>'
# ---------------------------------------------------------------- work packages (parsed from docs/ROADMAP.md)
PLAN_MD = "ROADMAP.md"
WP_RX = r"\b(?:X|SIM|CTL|CON|BLD|EXE|OBS)-\d+\b"
# The stated milestone totals (plan section 1). The parser re-adds them from the WP table and the wave tables.
EXPECT = {"demo": (56.5, 83), "prod": (13.5, 33)}  # prod re-estimated 11 Dec against main; v28 prod 22.75-37.25; v28: full coverage per milestone, 4 Nov 2026 (v27 40.5-63.5, 29.5-47.5; v26 40-63, 29-47; v24 and v25 39.5-62.5, 29-47; v23 36.5-59.5, 28.5-46.5; v23 review 35-57, 30-49; v22 32-54, 30.5-49.5; v20 111.5-165, 81-124)


def fh(x):
    return (f"{x:g}")


def rng(lo, hi):
    return f"{fh(lo)}–{fh(hi)}" if lo != hi else fh(lo)


def slug(h):
    s = re.sub(r"[^\w\- ]", "", h.lower().replace("`", ""))
    return s.replace(" ", "-")


def sec(n):
    """'## 10. Work package summary' -> the section body (up to the next '## ')."""
    m = re.search(rf"^## {n}\. (.+)$", PLAN, re.M)
    assert m, n
    body = PLAN[m.end():]
    return m.group(1), body[:body.index("\n## ")] if "\n## " in body else body


def sec_href(n):
    t, _ = sec(n)
    return f"{PLAN_MD}#{slug(f'{n}. {t}')}"


def rows(block, first):
    """Markdown table rows whose first cell matches the regex `first`, as lists of stripped cells."""
    return [[x.strip() for x in l.strip().strip("|").split("|")] for l in block.splitlines() if re.match(rf"\| {first} \|", l)]  # noqa: E741


def hours(s):
    m = re.match(r"(\d+(?:\.\d+)?)(?:\s*(?:–|to)\s*(\d+(?:\.\d+)?))?", s)
    assert m, s
    return float(m.group(1)), float(m.group(2) or m.group(1))


def status_hours():
    """Section 7 '11 Dec status' table: package ID -> its 'New hours' cell (the Est. cells that say 'see 11 Dec status')."""
    body = sec(7)[1]
    table = body[body.index("#### Production-readiness status (11 Dec)"):]
    return {c[1].split()[0]: c[3] for c in rows(table, r"P\d")}


def parse_plan_wps():
    """Section 10 table: ID | Plane | Wave | Lane | Implementers | Est. | Depends on | Gaps; titles and goals from section 11."""
    out = {}
    later = status_hours()
    for c in rows(sec(10)[1], r"(?:X|SIM|CTL|CON|BLD|EXE|OBS)-\d+"):
        assert len(c) == 8, c
        lo, hi = hours(later[c[0]] if c[5].startswith("see [11 Dec status]") else c[5])
        out[c[0]] = dict(id=c[0], plane=re.split(r"[ /(]", c[1])[0], planeraw=c[1], waves=re.findall(r"[DP]\d", c[2]),
                         restated="[11 Dec status]" in c[5], lanes=re.findall(r"L\d+b?", c[3]), agents=int(c[4]), lo=lo, hi=hi, eff=f"{rng(lo, hi)} h",
                         after=re.findall(WP_RX, c[6]), afterraw=c[6],
                         g=[int(x) for x in re.findall(r"\d+", re.sub(r"\(.*?\)", "", c[7]))],
                         gfull=[int(x) for x in re.findall(r"\*\*(\d+)\*\*", c[7])], graw=c[7])
    body = sec(11)[1]
    for wid, title, text in re.findall(r"^#### (\S+) ([^\n]+)\n(.*?)(?=^#### |^### |\Z)", body, re.M | re.S):
        if wid in out:
            m = re.search(r"\*\*Goal:\*\* (.+)", text)
            g = m.group(1).strip() if m else ""
            out[wid].update(t=md_inline(title, PLAN_MD), title_p=cur(title.replace("`", "")), goal=md_inline(g[:1].upper() + g[1:], PLAN_MD),
                            href=f"{PLAN_MD}#{slug(wid + ' ' + title)}")
    missing = [w for w, d in out.items() if "t" not in d]
    assert not missing, missing
    return out


WPS = parse_plan_wps()
N_WPS = int(re.search(r"\| Work packages \| (\d+)", sec(1)[1]).group(1))
assert len(WPS) == N_WPS, (len(WPS), N_WPS)
SHORT = {w: d["title_p"] for w, d in WPS.items()}
PLANE_ORDER = ["Control", "Build", "Execution", "Observability", "Console", "Cross-cutting", "Simplification"]
PLANE_COL = {"Control": "#6741ae", "Build": "#006b70", "Execution": "#9f4c08", "Observability": "#1d6fa5", "Console": "#232f3e",
             "Cross-cutting": "#687078", "Simplification": "#545b64"}
assert {d["plane"] for d in WPS.values()} <= set(PLANE_ORDER), {d["plane"] for d in WPS.values()}
OWNER_OF = {"Control": "controller", "Build": "builder", "Execution": "executor", "Observability": "executor", "Console": "admin"}
PERSONA_WORD = {"controller": "Control", "builder": "Build", "executor": "Execute", "superuser": "Super user",
                "admin": "Owner (platform)"}


def parse_milestones():
    """Section 7 wave tables (Wave | Purpose | Packages | Work hours | Calendar) and the 'D0 exit:' paragraphs."""
    body = sec(7)[1]
    waves = []
    for c in rows(body, r"[DP]\d [^|]+"):
        k, name = c[0].split(" ", 1)
        waves.append(dict(k=k, name=name, purpose=md_inline(c[1], PLAN_MD), wps=re.findall(WP_RX, c[2]), pkgraw=c[2],
                          lo=hours(c[3])[0], hi=hours(c[3])[1], code=hours(re.sub(r"^.*?\(coding ", "", c[3])), hrs=c[3].replace(" to ", "–") + " h", cal=c[4],
                          ms="demo" if k[0] == "D" else "prod"))
    assert [w["k"] for w in waves] == ["D0", "D1", "D2", "D3", "P0", "P1", "P2", "P3"], [w["k"] for w in waves]

    def para(label, need=True):
        m = re.search(rf"^\*\*{re.escape(label)}\*\* (.+?)(?=\n\n|\Z)", body, re.M | re.S)
        assert m or not need, label
        return md_inline(" ".join(m.group(1).split()), PLAN_MD) if m else ""
    exits = {"demo": para("Demo milestone exit (end of D3):"), "prod": para("Production-readiness milestone exit (end of P3):")}
    for w in waves:  # the last wave of a milestone has no own exit line: the milestone exit is its exit
        w["exit"] = para(f"{w['k']} exit:", need=False) or exits[w["ms"]]
        assert w["exit"], w["k"]
    return waves, exits


WAVES, MS_EXIT = parse_milestones()
WAVE = {w["k"]: w for w in WAVES}
for _w, _d in WPS.items():
    assert _d["waves"] and all(k in WAVE and _w in WAVE[k]["wps"] for k in _d["waves"]), (_w, _d["waves"])
assert sorted({w for x in WAVES for w in x["wps"]}) == sorted(WPS), "wave tables vs section 10"

# Hours per (wave, WP): a WP in one wave counts in full; a WP split over waves (X-7) takes the rest of each wave's stated hours.
# A P wave states "N to M (coding a to b; batch ...)": its packages sum to the coding hours, the batch is the wave's own.
WAVE_H = {}
for _x in WAVES:
    _x = dict(_x, lo=_x["code"][0], hi=_x["code"][1])
    _single = [w for w in _x["wps"] if len(WPS[w]["waves"]) == 1]
    _split = [w for w in _x["wps"] if len(WPS[w]["waves"]) > 1]
    _lo, _hi = sum(WPS[w]["lo"] for w in _single), sum(WPS[w]["hi"] for w in _single)
    for w in _single:
        WAVE_H[(_x["k"], w)] = (WPS[w]["lo"], WPS[w]["hi"])
    assert len(_split) <= 1, _split
    if _split:
        WAVE_H[(_x["k"], _split[0])] = (_x["lo"] - _lo, _x["hi"] - _hi)
    else:
        assert (_lo, _hi) == (_x["lo"], _x["hi"]), (_x["k"], _lo, _hi)
for _w, _d in WPS.items():
    if len(_d["waves"]) > 1:
        _parts = [WAVE_H[(k, _w)] for k in _d["waves"]]
        assert all(a > 0 and b >= a for a, b in _parts), (_w, _parts)
        # The P part of a package re-estimated in the 11 Dec status table no longer adds up to its section 10 total.
        assert _d["restated"] or (sum(a for a, _ in _parts), sum(b for _, b in _parts)) == (_d["lo"], _d["hi"]), (_w, _parts)


def _stated(label):
    m = re.search(rf"\| {label} \| (\d+(?:\.\d+)?) to (\d+(?:\.\d+)?) work hours[^|]*?Clock time:? ([^|]+)\|", sec(1)[1])
    assert m, label
    return (float(m.group(1)), float(m.group(2))), m.group(3).strip()


MS = {}
for _ms, _label, _name in (("demo", r"Demo milestone \(D0 to D3\)", "Demo"), ("prod", r"Production-readiness milestone \(P0 to P3\)", "Production")):
    _ws = [x for x in WAVES if x["ms"] == _ms]
    _sum = (sum(x["lo"] for x in _ws), sum(x["hi"] for x in _ws))
    _st, _cal = _stated(_label)
    assert _sum == _st == EXPECT[_ms], (_ms, _sum, _st, EXPECT[_ms])
    MS[_ms] = dict(k=_ms, name=_name, waves=[x["k"] for x in _ws], lo=_sum[0], hi=_sum[1], cal=_cal,
                   wps=[w for x in _ws for w in x["wps"] if w not in [v for y in _ws[: _ws.index(x)] for v in y["wps"]]],
                   exit=MS_EXIT[_ms], range=f"{_ws[0]['k']}–{_ws[-1]['k']}")
TOTAL_LO, TOTAL_HI = MS["demo"]["lo"] + MS["prod"]["lo"], MS["demo"]["hi"] + MS["prod"]["hi"]
# The package hours add up to the waves' coding hours; P waves also state their batch hours, so they sum higher.
WP_LO, WP_HI = sum(d["lo"] for d in WPS.values()), sum(d["hi"] for d in WPS.values())
assert TOTAL_LO >= WP_LO and TOTAL_HI >= WP_HI, (TOTAL_LO, TOTAL_HI, WP_LO, WP_HI)
for _w, _d in WPS.items():
    _d["wave"] = _d["waves"][0] if len(_d["waves"]) == 1 else " and ".join(_d["waves"])
    _d["ms"] = WAVE[_d["waves"][0]]["ms"]
    _d["owner"] = OWNER_OF.get(_d["plane"], "")


def parse_lanes():
    """Section 8.1 lanes (Lane | Owner plane | Packages | Files) and 8.2 schedule (Wave | Slot 1 | Slot 2) -> lane per (wave, WP)."""
    body = sec(8)[1]
    lanes = [dict(k=c[0].split(" ", 1)[0], name=c[0].split(" ", 1)[1], plane=c[1], files=md_inline(c[3], PLAN_MD)) for c in rows(body, r"L\d+ [^|]+")]
    sched, busy = {}, {}
    for c in rows(body[body.index("### 8.2 "): body.index("### 8.3 ")], r"[DP]\d"):  # 8.2 only: 8.3 has its own per-wave rows
        n = 0
        for part in re.split(r" · ", c[1]) + ([] if c[2].startswith("(none") else re.split(r" · ", c[2])):
            m = re.match(r"(L\d+b?)(?: and (L\d+b?))?: (.+)$", part.strip())
            if not m:  # free text such as "other lanes on fix-forward only": no lane, no bar
                continue
            ids = re.findall(WP_RX, m.group(3))
            if part in c[1].split(" · "):
                a = re.search(r"\((\d+) implementers\)", part)
                n += (int(a.group(1)) if a else 1) + (1 if m.group(2) else 0)
            if ids and ids[0] in WAVE[c[0]]["wps"]:
                sched[(c[0], ids[0])] = m.group(1)
        busy[c[0]] = n
    assert len(busy) == 8 and all(busy.values()), busy
    return lanes, sched, busy


LANES, LANE_OF, BUSY = parse_lanes()
for _x in WAVES:
    _x["busy"] = BUSY[_x["k"]]
    for w in _x["wps"]:
        if (_x["k"], w) not in LANE_OF:  # not named in the schedule: the lane from section 10, by wave position
            _ls = WPS[w]["lanes"]
            LANE_OF[(_x["k"], w)] = _ls[min(WPS[w]["waves"].index(_x["k"]), len(_ls) - 1)]
assert {LANE_OF[k][:3].rstrip("b") for k in LANE_OF} <= {l["k"] for l in LANES}  # noqa: E741


def parse_calendar():
    """Section 8.3 (v29 clock hours): Implementers | Demo | Production | Total | Demo expected | Production expected
    -> {n: (demo, prod, total, demo expected, prod expected)}; the planned row is marked."""
    body = sec(8)[1]
    body = body[body.index("### 8.3 "): body.index("### 8.4 ")]
    cal, planned = {}, None
    for c in rows(body, r"\d+(?: \(planned\))?"):
        n = int(c[0].split()[0])
        cal[n] = (c[1].replace(" clock hours", ""), c[2], c[3], c[4], c[5])
        planned = n if "planned" in c[0] else planned
    assert planned and 1 in cal, cal
    for _d, _p, _t, _de, _pe in cal.values():  # expected inside its range; the total is the sum of the two ranges
        (dl, dh), (pl, ph), (tl, th) = (tuple(map(float, x.split(" (")[0].split(":")[0].split(" to "))) for x in (_d, _p, _t))
        assert dl <= float(_de) <= dh and pl <= float(_pe) <= ph and (tl, th) == (dl + pl, dh + ph), (_d, _p, _t)
    return cal, planned


CAL, N_IMPL = parse_calendar()
# Section 1 re-estimated the production milestone on 11 Dec against main; sections 7 (P waves) and 8.3 keep the
# planning-time clock hours, so the cross-section clock checks below hold for the demo milestone only.
_CHECKED = {k: m for k, m in MS.items() if k == "demo" or "re-estimated on 11 Dec" not in m["cal"] + sec(1)[1]}
for _k, _m in _CHECKED.items():  # section 1 states the same clock hours as the 8.3 row for the planned implementer count
    _i = 0 if _k == "demo" else 1
    assert _m["cal"].startswith(f"{CAL[N_IMPL][_i]} clock hours with {N_IMPL} parallel implementers"), (_k, _m["cal"])
    assert f"expected {CAL[N_IMPL][3 + _i]}," in _m["cal"], (_k, _m["cal"])
CAL_DAYS = {n: re.search(r"about ([^)]+calendar days)", t).group(1) for n, (_, _, t, _, _) in CAL.items()}
for _k, _m in _CHECKED.items():  # section 7 wave clock hours ("lo to hi h (expected e: ...") add up to the milestone's best, expected and pessimistic
    _wc = [re.match(r"(\d+(?:\.\d+)?) to (\d+(?:\.\d+)?) h \(expected (\d+(?:\.\d+)?)[:;]", WAVE[w]["cal"]) for w in _m["waves"]]
    assert all(_wc), [WAVE[w]["cal"] for w in _m["waves"]]
    _i = 0 if _k == "demo" else 1
    _lo, _hi = map(float, CAL[N_IMPL][_i].split(" to "))
    assert (sum(float(x.group(1)) for x in _wc), sum(float(x.group(3)) for x in _wc), sum(float(x.group(2)) for x in _wc)) == (_lo, float(CAL[N_IMPL][3 + _i]), _hi), _k


def parse_decisions():
    """Section 18: # | Decision | Recommended."""
    return [dict(n=int(c[0]), d=md_inline(c[1], PLAN_MD), r=md_inline(c[2], PLAN_MD)) for c in rows(sec(18)[1], r"\d+")]


DECISIONS = parse_decisions()


def parse_old_map():
    """Section 19: Old | Title | New | Note (WP-01 to WP-36 plus the live-check list and owner questions)."""
    return [dict(old=c[0], t=c[1], new=re.findall(WP_RX, c[2]), newraw=c[2], note=c[3]) for c in rows(sec(19)[1], r"WP-\d+\w?")]


OLD_MAP = parse_old_map()
assert [d["old"] for d in OLD_MAP][:1] == ["WP-01"] and OLD_MAP[-1]["old"] == "WP-36", [d["old"] for d in OLD_MAP]
assert all(w in WPS for d in OLD_MAP for w in d["new"]), "section 19 names an unknown package"


def parse_coverage():
    """Section 20: # | Gap | Blocks | Sev. | Package | Milestone."""
    out = {}
    for c in rows(sec(20)[1], r"\d+"):
        out[int(c[0])] = dict(wps=list(dict.fromkeys(re.findall(WP_RX, c[4]))), ms=re.findall(r"[DP]\d", c[5]), deferred="Deferred" in c[4])
    return out


COVER = parse_coverage()
assert sorted(COVER) == list(range(1, N_GAPS + 1)), sorted(COVER)
for _n, _c in COVER.items():
    assert G[_n]["wps"] == _c["wps"], (_n, G[_n]["wps"], _c["wps"])  # platform-planes.md WP column = plan section 20
    assert all(w in WPS for w in _c["wps"]), (_n, _c["wps"])
GAP_WP = {n: c["wps"] for n, c in COVER.items() if c["wps"]}
DEFERRED = [n for n, c in COVER.items() if c["deferred"]]
assert DEFERRED == [29] and len(GAP_WP) == N_GAPS - 1, (DEFERRED, len(GAP_WP))
def parse_journey_coverage():
    """Section 23 (v28): # | Item | Demo: package (wave) | Prod: package (wave) | Fix. Every item needs a package; a demo item only D waves."""
    body = sec(23)[1]
    out = []
    for c in rows(body, r"[JSTANCE]\d+"):
        assert len(c) == 5, c
        r = dict(k=c[0], kind=c[0][0], item=c[1], fix=c[4])
        for ed, cell in (("demo", c[2]), ("prod", c[3])):
            pairs = re.findall(rf"({WP_RX}) \(([DP]\d(?:, [DP]\d)*)\)", cell)
            assert pairs and len(pairs) == len(re.findall(WP_RX, cell)), ("item without a package (wave)", c[0], ed, cell)
            for w, ws in pairs:  # the stated wave is the package's wave in section 10
                assert w in WPS and set(ws.split(", ")) <= set(WPS[w]["waves"]), (c[0], w, ws, WPS.get(w, {}).get("waves"))
            r[ed] = [w for w, _ in pairs]
            r[ed + "_waves"] = [x for _, ws in pairs for x in ws.split(", ")]
        assert all(x[0] == "D" for x in r["demo_waves"]), ("demo item lands in a P wave", c[0], c[2])
        out.append(r)
    kinds = {c[0]: tuple(int(x) for x in c[1:4]) for c in rows(body, r"[JSTANCE]")}
    for k, (n, d_ok, p_ok) in kinds.items():
        ks = [r["k"] for r in out if r["kind"] == k]
        assert ks == [f"{k}{i}" for i in range(1, n + 1)] and d_ok == p_ok == n, (k, n, d_ok, p_ok, len(ks))
    m = re.search(r"\*\*Coverage counts:\*\* (\d+) items; demo (\d+) OK, 0 LATE, 0 PARTIAL, 0 MISSING, 0 NO-SCREEN; prod (\d+) OK, 0 PARTIAL", body)
    assert m and int(m.group(1)) == int(m.group(2)) == int(m.group(3)) == len(out) == sum(v[0] for v in kinds.values()) == N_COVER_ITEMS, (m and m.groups(), len(out))
    return out


N_COVER_ITEMS = 339  # COVERAGE-AUDIT.md: 71 steps, 24 screens, 21 tabs, 82 actions, 63 nodes, 56 capabilities, 22 demo vs prod rows
JCOVER = parse_journey_coverage()

# Milestone a gap closes in (first wave named): demo or prod. Used as the Gaps tab "Milestone" filter.
GAP_PKG = {n: ("demo" if c["ms"][0][0] == "D" else "prod") for n, c in COVER.items() if c["ms"]}
PKG_T = {"demo": "Demo milestone (D0–D3)", "prod": "Production-readiness milestone (P0–P3)"}
for _w, _d in WPS.items():
    _d["after"] = [a for a in _d["after"] if a in WPS]
    _d["unlocks"] = [b for b, x in WPS.items() if _w in x["after"]]
    _d["covers"] = [n for n, ws in GAP_WP.items() if _w in ws]

# Scorecard hours per area from the WP estimates (plan section 10). Onboarding is a Build function in the plan.
AREA_PLANES = {"control": ["Control"], "build": ["Build"], "execution": ["Execution"], "observability": ["Observability"],
               "onboarding": [], "console": ["Console"], "infra": ["Cross-cutting"], "simplification": ["Simplification"]}
AREA_H = {k: (sum(d["lo"] for d in WPS.values() if d["plane"] in ps), sum(d["hi"] for d in WPS.values() if d["plane"] in ps))
          for k, ps in AREA_PLANES.items()}
for _k, _d in SCORE.items():
    _lo, _hi = AREA_H[_k]
    _d.update(lo=_lo, hi=_hi, hrs=f"{rng(_lo, _hi)} h" if _hi else "in Build")
assert sum(v[0] for v in AREA_H.values()) == WP_LO and sum(v[1] for v in AREA_H.values()) == WP_HI
_pkg_h = {k: (m["lo"], m["hi"]) for k, m in MS.items()}  # overview.py: the ask (demo first)

# Gap-level review estimates stay in the gap table; they are not summed any more (the plan supersedes them).
# IN_WP: no review estimate; the Effort cell names the closing packages with their plan hours, checked here against section 10.
IN_WP = [g["n"] for g in GAPS if not g["hrs"] and plain(g["eff"]).startswith("in ") and not plain(g["eff"]).startswith("in gap")]
for _g in GAPS:
    for _w, _h in re.findall(rf"({WP_RX}) \(([\d.]+–[\d.]+ h)\)", plain(_g["eff"])):
        assert _w in _g["wps"] and (WPS[_w]["restated"] or WPS[_w]["eff"] == _h), (_g["n"], _w, _h, WPS.get(_w, {}).get("eff"))
GREW = [g["n"] for g in GAPS if "scope grew" in g["eff"]]
assert sum(g["sev"] == "h" for g in GAPS) == 16 and sum(g["sev"] == "l" for g in GAPS) == 11


def md_block(md):
    """Small markdown renderer for plan section 5: ### headings, tables and paragraphs."""
    out, para = [], []

    def flush():
        if para:
            out.append(f'<p>{md_inline(" ".join(para), PLAN_MD)}</p>')
            para.clear()
    lines = md.strip().splitlines()
    i = 0
    while i < len(lines):
        l = lines[i].strip()  # noqa: E741
        if l.startswith("### "):
            flush()
            out.append(f'<h4>{md_inline(l[4:], PLAN_MD)}</h4>')
        elif l.startswith("|"):
            flush()
            tb = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                tb.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            i -= 1
            th = "".join(f'<th scope="col">{md_inline(c, PLAN_MD)}</th>' for c in tb[0])
            trs = "".join("<tr>" + "".join(f"<td>{md_inline(c, PLAN_MD)}</td>" for c in r) + "</tr>" for r in tb[2:])
            out.append(f'<table class="rm-tab"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>')
        elif not l:
            flush()
        else:
            para.append(l)
        i += 1
    flush()
    return "".join(out)


def wp_link(w, cls="pp-wpl"):
    return f'<a class="{cls}" href="#roadmap" data-pp-wp="{w}" title="{esc(SHORT.get(w, w))}">{w}</a>'


def gap_link(n, cls="pp-gl", label=None):
    g = G[n]
    return (f'<a class="{cls} sev-{g["sev"]}" href="#gap-{n}" title="Gap {n}: {esc(g["title_p"])}">'
            f'{label or n}</a>')


def ax_link(lane_step, text=None):
    if not lane_step:
        return '<span class="muted">Not drawn in the Architecture tab</span>'
    l, s = lane_step  # noqa: E741
    if l in PLANE_LANES:  # plane-lane step lists are being redrawn: link to the lane only
        return f'<button type="button" class="pp-ax" data-ax-lane="{l}">{text or LANE_WORD[l]} ↗</button>'
    return (f'<button type="button" class="pp-ax" data-ax-lane="{l}" data-ax-step="{s}">'
            f'{text or f"{LANE_WORD[l]}, step {s}"} ↗</button>')


# Shared look for every tab I own (each tab carries its own copy so a fragment works alone).
BASE_CSS = """
.pp-gl{display:inline-block;min-width:22px;padding:0 5px;margin:1px;border-radius:10px;font-size:12px;font-weight:700;text-align:center;text-decoration:none;border:1px solid}
.pp-gl.sev-h{background:#fff0f0;color:#a50e0e;border-color:#f2a9a9}.pp-gl.sev-m{background:#fff2e5;color:#8a3f06;border-color:#e6bc90}.pp-gl.sev-l{background:#f2f3f3;color:#414d5c;border-color:#d5dbdb}
.pp-wpl{display:inline-block;padding:0 6px;margin:1px;border-radius:4px;font-size:12px;font-weight:700;text-decoration:none;border:1px solid #d5dbdb;color:#034b8c;background:#fff;white-space:nowrap}
.pp-wpl.dashed{border-style:dashed}
.pp-ax{font:inherit;font-size:12px;border:1px solid #a6c3e5;background:#eaf2fc;color:#034b8c;border-radius:12px;padding:1px 9px;cursor:pointer}
.pp-btn{font:inherit;font-size:13px;padding:5px 11px;border:1px solid #d5dbdb;border-radius:6px;background:#fff;color:#161d26;cursor:pointer}
.pp-btn.dark{background:#232f3e;color:#fff;border-color:#232f3e}
.pp-btn[aria-pressed=true]{background:#232f3e;color:#fff;border-color:#232f3e}
.pp-gl:focus-visible,.pp-wpl:focus-visible,.pp-ax:focus-visible,.pp-btn:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
.pp-out{font-size:17px;margin:0 0 14px;max-width:900px}
.pp-out b{color:#161d26}
.pp-lead{font-size:16px;margin:0 0 20px;max-width:72ch;color:#161d26}
.pp-dbtn{all:unset;cursor:pointer;font-size:13px;font-weight:600;color:#034b8c}.pp-dbtn:hover{text-decoration:underline}
.pp-dbtn:focus-visible{outline:3px solid #0972d3;outline-offset:2px;border-radius:2px}
.pp-links{display:flex;flex-wrap:wrap;gap:6px 20px;align-items:center;margin:16px 0 0;font-size:13px}
.pp-tl{font-size:13px;font-weight:600}
.pp-ds{font-size:14px;line-height:1.5}.pp-ds p{margin:0 0 10px}.pp-ds ul{margin:0 0 10px;padding-left:18px}
.pp-ds dl{margin:0;display:grid;gap:10px}.pp-ds dt{font-weight:700;color:#414d5c;font-size:12px}.pp-ds dd{margin:0}
.pp-ds:not([hidden]){display:block}
.pp-row{all:unset;box-sizing:border-box;cursor:pointer;display:grid;align-items:center;gap:12px;width:100%;padding:5px 8px;border-bottom:1px solid #eaeded;font-size:13px}
.pp-row:hover{background:#f7f8f8}.pp-row:focus-visible{outline:3px solid #0972d3;outline-offset:-3px}
.pp-dot{display:inline-block;width:9px;height:9px;border-radius:50%;background:var(--c);flex:none}
.pp-more{margin:12px 0}
.pp-more>summary{cursor:pointer;list-style:none;display:inline-flex;gap:6px;align-items:baseline;font-size:13px;font-weight:600;color:#034b8c;padding:4px 0}
.pp-more>summary::-webkit-details-marker{display:none}
.pp-more>summary::before{content:"\\25B8";color:#687078;transition:transform .15s;display:inline-block}
.pp-more[open]>summary::before{transform:rotate(90deg)}
.pp-more>summary:focus-visible{outline:3px solid #0972d3;outline-offset:2px;border-radius:3px}
.pp-more>summary:hover{text-decoration:underline}
.pp-more>div{padding:8px 0 4px 16px;font-size:13px;max-width:900px}
.pp-more>div p{margin:0 0 8px}
@media (prefers-reduced-motion:reduce){.pp-more>summary::before{transition:none}}
"""


def wrap(tid, body, css, js, data=None):
    blob = ""
    if data is not None:
        blob = (f'<script type="application/json" id="{tid}-data">'
                + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + "</script>")
    # Print shows every disclosure: open closed <details> before print and restore them after.
    pr = (f"var P=document.getElementById('tab-{tid}');if(P){{window.addEventListener('beforeprint',function(){{"
          "P.querySelectorAll('details:not([open])').forEach(function(d){d.setAttribute('data-pp-po','');d.open=true;});});"
          "window.addEventListener('afterprint',function(){P.querySelectorAll('details[data-pp-po]').forEach(function(d){"
          "d.removeAttribute('data-pp-po');d.open=false;});});}")
    # Until the shell lands (WP-A), a [data-drawer] trigger toggles its source inline so previews still work.
    fb = ("if(!window.__ppDrawerFb){window.__ppDrawerFb=1;document.addEventListener('click',function(e){"
          "var b=e.target.closest('[data-drawer]');if(!b||(window.AIGP&&AIGP.drawer))return;"
          "var d=document.getElementById(b.dataset.drawer);if(d){d.hidden=!d.hidden;}});}")
    return f"<style>{BASE_CSS}{css}</style>{body}{blob}<script>(function(){{{pr}{fb}}})();(function(){{{js}}})();</script>"


DRAWER_JS = ("function openD(id){var d=document.getElementById(id);if(!d)return;"
             "if(window.AIGP&&AIGP.drawer)AIGP.drawer.open(id);else d.hidden=false;}")


def save(tid, s):
    vis = plain(re.sub(r"<(script|style)\b.*?</\1>", "", s, flags=re.S)).lower()
    assert "harness" not in vis, "visible text says harness"
    for cls in ("flow", "fsteps", "fpanel"):
        assert not re.search(rf'class="[^"]*\b{cls}\b', s), cls
    path = os.path.join(OUT, tid + ".html")
    open(path, "w", encoding="utf-8").write(s)
    print("wrote", path, len(s))


# ---------------------------------------------------------------- plan tab helpers (tabs/plan.py): section 11 fields, 8.3 chains, 3.3 rules, 13.2 checks
def parse_wp_fields():
    """Section 11: each WP's bullets as {label: markdown text}; inline labels ('**Gaps:** .. **Race fixes:** ..') split too."""
    out = {}
    for wid, _t, text in re.findall(r"^#### (\S+) ([^\n]+)\n(.*?)(?=^#### |^### |\Z)", sec(11)[1], re.M | re.S):
        if wid not in WPS:
            continue
        f, bullets = {}, re.split(r"^- ", text.strip(), flags=re.M)
        for b in bullets:
            parts = re.split(r"\*\*([^*]+?):\*\*", " ".join(b.split()))
            for label, val in zip(parts[1::2], parts[2::2]):
                f[label.strip()] = (f.get(label.strip(), "") + " " + val.strip()).strip()
        out[wid] = f
    assert sorted(out) == sorted(WPS), set(WPS) ^ set(out)
    return out


def ladder(s):
    """'Local: a. Isolated: b. Live (np): c.' -> [(rung, text)] for the rungs the text names (prefix text kept on the first)."""
    parts = re.split(r"\b(Local|Isolated|Live)(?: \([^)]*\))?:", s)
    rungs = [(k, v.strip()) for k, v in zip(parts[1::2], parts[2::2])]
    if rungs and parts[0].strip():
        rungs[0] = (rungs[0][0], parts[0].strip() + " " + rungs[0][1])
    return rungs


def parse_chains():
    """Section 8.3 wave table: Wave | Work hours | Longest chain | Serial np live slots -> {wave: (chain WPs, chain md, slots md)}."""
    body = sec(8)[1]
    body = body[body.index("### 8.3 "): body.index("### 8.4 ")]
    out = {c[0].split()[0]: (re.findall(WP_RX, c[2]), c[2], c[3]) for c in rows(body, r"[DP]\d wave")}
    assert sorted(out) == sorted(WAVE), sorted(out)
    for k, (ws, _, _) in out.items():
        assert ws and all(w in WAVE[k]["wps"] for w in ws), (k, ws)
    return out


def parse_rules():
    """Section 3.3: # | Rule | How it is checked (G1..)."""
    _, body = sec(3)
    body = body[body.index("### 3.3 "): body.index("### 3.4 ")]
    r = [dict(k=c[0], rule=c[1], check=c[2]) for c in rows(body, r"G\d+")]
    assert [x["k"] for x in r] == [f"G{i}" for i in range(1, len(r) + 1)], [x["k"] for x in r]
    return r, body[body.index("\n") + 1:]


def parse_wave_checks():
    """Section 13.2: the numbered wave-gate list and the Wave | Live checks (np only) table."""
    _, body = sec(13)
    body = body[body.index("### 13.2 "): body.index("### 13.3 ")]
    items = [" ".join(x.split()) for x in re.findall(r"^\d+\. (.+?)(?=^\d+\. |^\||\Z)", body, re.M | re.S)]
    live = {c[0]: c[1] for c in rows(body, r"[DP]\d")}
    assert len(items) >= 5 and sorted(live) == sorted(WAVE), (len(items), sorted(live))
    return items, live


PF_KEYS = ("What it is", "Why it's needed", "What it develops", "Blueprints", "AWS services")


def parse_wp_plain(fields=None):
    """Section 11 plain-first fields per WP: {wp: {label: markdown}} for the PF_KEYS the plan states (absent = not specified)."""
    fields = fields or parse_wp_fields()
    return {w: {k: f[k].strip() for k in PF_KEYS if f.get(k, "").strip()} for w, f in fields.items()}


def split_items(s, commas=True):
    """A list field as items: sub-bullets ('- a - b', joined by parse_wp_fields) or ';' (and top-level ',') separated, outside () and ``."""
    s = s.strip().rstrip(".")
    if not s:
        return []
    if s.startswith("- "):
        return [x.strip().rstrip(";.") for x in re.split(r"(?:^|\s)- (?=\S)", s) if x.strip()]
    s = re.sub(r"\. (?=[A-Z0-9])", "; ", s)  # a sentence break is an item break too
    out, buf, depth, code = [], "", 0, False
    for ch in s:
        if ch == "`":
            code = not code
        elif not code and ch in "([":
            depth += 1
        elif not code and ch in ")]":
            depth -= 1
        if ch in (";," if commas else ";") and not depth and not code:
            out.append(buf)
            buf = ""
        else:
            buf += ch
    return [re.sub(r"^and ", "", x.strip()).rstrip(".") for x in out + [buf] if x.strip()]


# Blueprint tags defined in plan section 11: (a) platform blueprint (5.1), (b) agent-building blueprint (5.2).
BP_KIND = {"a": "platform blueprint", "b": "agent-building blueprint", "b used as a": "agent-building blueprint run by the platform"}


def split_blueprints(s):
    """'(a) shared/core, delivery/cd. No doc change.' -> ('platform blueprint', ['shared/core', 'delivery/cd'], 'No doc change.'); 'None (docs only).' -> ('', [], s)."""
    m = re.match(r"\(([ab](?: used as a)?)\) (.*)$", s.strip())
    if not m:
        return "", [], s.strip()
    parts = re.split(r"\. (?![^(`]*[)`])", m.group(2).rstrip("."), maxsplit=1)
    return BP_KIND[m.group(1)], split_items(parts[0]), (parts[1] + ".") if len(parts) > 1 else ""


assert split_blueprints("(b used as a) x/y (p. q), z. No change.") == (BP_KIND["b used as a"], ["x/y (p. q)", "z"], "No change.")
assert split_items("- a, b - c") == ["a, b", "c"] and split_items("`x, y` (p, q), r; s.") == ["`x, y` (p, q)", "r", "s"]
