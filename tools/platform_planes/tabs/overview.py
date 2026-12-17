"""Overview view, Personas picker and persona header (WP-A). Facts: source/JOURNEYS-MODEL.md v2.

Writes tabs/overview.html and tabs/personas.html. build.py imports PERSONAS and SUBJOURNEYS (no side effects on import).
"""
import html

import _pp

# id, name, plane, colour, today's role (shown only in Gaps), card line (<=4 w), goal (<=20 w), Architecture lane
PERSONAS = [  # the 5 personas since #822 (Console labels); Observer's views moved under Execute
    ("admin", "Owner (platform)", "Outside the planes", "#232f3e", "console-identity-admin", "Runs the Console",
     "Runs the Console UI: Cognito sign-in, users, personas, scopes with a Controller line, and settings.", "admin"),
    ("controller", "Control", "Control", "#6741ae", "console-admin", "Defines what is allowed",
     "Defines everything allowed at the hub, extends it per spoke, approves use cases and pushes each change to Build and Execution.", "control"),
    ("builder", "Build", "Build", "#006b70", "console-builder", "Proves code complies",
     "Onboards a build: uploads code, proves in CI that it meets the hub and spoke controls, submits a KMS-signed package. No coding.", "build"),
    ("executor", "Execute", "Execution", "#9f4c08", "console-operator", "Runs and watches the bundles",
     "Sets up the shared platform, deploys and enforces only what the signed bundles allow, then watches health, cost and traces.", "exec"),
    ("superuser", "Super user", "All planes", "#0972d3", "console-superuser", "Sees every persona",
     "Sees every persona's menu and reads everything; each action still needs that persona's grant.", "admin"),
]
P = {p[0]: p for p in PERSONAS}
# Sub-journey switch above the Journey lens (IA-PLAN section 12). First entry is the default.
SUBJOURNEYS = {
    "controller": ("Journey", [("c1", "C1 Hub setup"), ("c2", "C2 Spoke setup"), ("c3", "C3 Approve use cases")]),
    "executor": ("Journey", [("ov", "Overview"), ("e1", "Execute universal"), ("sp", "Execute spoke"),
                             ("e2", "Deploy lifecycle"), ("dw", "Durable workflows"), ("ob", "Observe")]),
}
# The hand-off loop, JOURNEYS-MODEL.md v2 "Hand-off loop": (from, to, label)
LOOP = [
    ("admin", "controller", "Sets up the Console and personas"),
    ("controller", "executor", "Publishes the hub, then spoke bundles"),
    ("executor", "builder", "Sets up the shared platform"),
    ("builder", "controller", "Uploads code, proves compliance"),
    ("controller", "executor", "Approves the use case"),
    ("executor", "controller", "Deploys, enforces, watches all use cases; raises findings"),
    ("controller", "controller", "Accepts evidence or tightens the bundles"),
]
E = html.escape


def dot(c):
    return f'<span class="ov-dot" style="background:{c}" aria-hidden="true"></span>'


def loop_svg():
    # Controller in the centre (it is on 5 of the 7 hand-offs); edges never cross.
    pos = {"admin": (90, 190), "controller": (330, 190), "executor": (570, 190), "builder": (450, 50)}
    paths = [  # (path d, badge x, badge y) per LOOP step
        ("M165 190 H236", 202, 190),
        ("M422 178 H492", 457, 178),
        ("M570 168 Q570 60 528 52", 572, 92),
        ("M400 62 Q340 90 335 168", 352, 102),
        ("M422 204 H492", 457, 204),
        ("M570 212 Q570 300 450 300 Q360 300 345 214", 450, 300),
        ("M300 212 Q270 262 315 262 Q345 262 340 214", 290, 262),
    ]
    out = ['<svg class="ov-loop" viewBox="0 0 660 380" role="group" aria-labelledby="ov-loop-t">'
           '<title id="ov-loop-t">Hand-off loop: 7 hand-offs between 4 personas; the Super user reads all</title>'
           '<defs><marker id="ov-ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto">'
           '<path d="M0 0L10 5L0 10z" fill="#5f6b7a"/></marker></defs>']
    for i, (d, bx, by) in enumerate(paths, 1):
        out.append(f'<path d="{d}" class="ov-e" marker-end="url(#ov-ah)"/>'
                   f'<circle cx="{bx}" cy="{by}" r="10" class="ov-b"/><text x="{bx}" y="{by + 4}" class="ov-bn">{i}</text>')
    for pid, (x, y) in pos.items():
        _, name, plane, col, *_ = P[pid]
        w = 184 if pid == "controller" else 156
        out.append(f'<a href="#personas/{pid}" class="ov-n" aria-label="{E(name)}, {E(plane)}: open this persona">'
                   f'<rect x="{x - w / 2}" y="{y - 22}" width="{w}" height="44" rx="22" style="stroke:{col}"/>'
                   f'<circle cx="{x - w / 2 + 20}" cy="{y}" r="6" style="fill:{col}"/>'
                   f'<text x="{x - w / 2 + 34}" y="{y + 5}" class="ov-nt">{E(name)}</text></a>')
    out.append('<text x="418" y="232" class="ov-bun">signs hub + spoke bundles</text></svg>')
    return "".join(out)


def loop_list():
    li = "".join(f'<li><span class="ov-li-n">{i}</span>{dot(P[a][3])}<span><b>{E(P[a][1])}</b> {E(t[0].lower() + t[1:])}</span></li>'
                 for i, (a, b, t) in enumerate(LOOP, 1))
    return f'<ol class="ov-steps" aria-label="The 8 hand-offs">{li}</ol>'


def card(p, long=False):
    pid, name, plane, col, today, short, goal, _ = p
    extra = (f'<span class="ov-c-goal">{E(goal)}</span>'
             if long else f'<span class="ov-c-goal">{E(short)}</span>')
    return (f'<li><a class="ov-card" href="#personas/{pid}" style="--pc:{col}"><span class="ov-c-name">{E(name)}</span>'
            f'<span class="ov-c-plane">{dot(col)}{E(plane)}</span>{extra}</a></li>')


def hub_svg():
    spokes = [("Retail Banking", 3), ("HR", 2)]
    out = ['<svg class="ov-hub" viewBox="0 0 300 96" role="img" aria-label="One hub, spokes as Cognito groups per line of business, use cases per spoke">'
           '<rect x="2" y="30" width="78" height="36" rx="6" class="ov-hb"/><text x="41" y="53" class="ov-ht">Hub</text>']
    for i, (s, n) in enumerate(spokes):
        y = 4 + i * 52
        out.append(f'<path d="M80 48 L120 {y + 18}" class="ov-hl"/><rect x="120" y="{y}" width="104" height="36" rx="6" class="ov-sb"/>'
                   f'<text x="172" y="{y + 23}" class="ov-ht">{s}</text>')
        for j in range(n):
            out.append(f'<path d="M224 {y + 18} L{246 + j * 18} {y + 18}" class="ov-hl"/><circle cx="{252 + j * 18}" cy="{y + 18}" r="6" class="ov-uc"/>')
    return "".join(out) + "</svg>"


# Who owns what (identity and DR18 plan, owner-approved 14 Nov 2026). The SDK is a helper, not a plane.
OWNS = [
    ("Use-case developer", "Makes the agent compliant: it passes the conversation ID (and a job ID, if any) on every call and declares the header allowlists in its kit."),
    ("Build", "Checks the use case before and during hook-up and refuses one that fails. It never fixes the agent. “Try the agent” lives here: a smoke test that calls the agent like any consumer."),
    ("Execution", "Enforces, through the Gateway, its policy engine (Cedar and Dogwood) and the interceptors. Asserts the verified user and client to targets and keeps the money ledger."),
    ("Control", "Defines the policies, budgets, rate limits and guardrail settings that Execution enforces."),
    ("AIGP SDK", "An optional helper library, not a plane. One call binds the incoming IDs; its Gateway clients add the headers on every outgoing call. AIGP never depends on it."),
]
RULES = [
    ("Readers before writers", "Deploy the code that reads a new format before the code that writes it. Example: the use case adds its header allowlists before any interceptor sets the new headers, and the hook-up Lambda must know a kit format before hookup-request signs one."),
    ("One owner per value", "Each value has one owner: Control defines, Execution enforces. Everything else reads it from that owner (the live-state register, stack outputs, np.toml or the hub). Two copies of a value are a finding."),
]


def owns_html():
    rows = "".join(f"<tr><th scope=\"row\">{E(a)}</th><td>{E(b)}</td></tr>" for a, b in OWNS)
    return f"<table><tbody>{rows}</tbody></table>"


def rules_html():
    return "".join(f'<div class="callout"><b>{E(a)}.</b> {E(b)}</div>' for a, b in RULES)


CSS = """
#tab-overview h2{font-size:28px;line-height:1.2;margin:0 0 6px;letter-spacing:-.01em;text-wrap:balance}
.ov-lede{font-size:16px;color:var(--mu);margin:0 0 18px;max-width:75ch}
.ov-dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px;vertical-align:1px;flex:none}
.ov-fig{display:grid;grid-template-columns:minmax(0,1.35fr) minmax(0,1fr);gap:24px;align-items:center;margin:0 0 18px}
.ov-loop{width:100%;height:auto;max-height:340px;display:block}
.ov-e{fill:none;stroke:#8d99a8;stroke-width:1.6}
.ov-b{fill:#fff;stroke:#5f6b7a;stroke-width:1.2}.ov-bn{font-size:11px;font-weight:700;text-anchor:middle;fill:#161d26}
.ov-n rect{fill:#fff;stroke-width:2;transition:fill .15s ease-out}.ov-n:hover rect,.ov-n:focus-visible rect{fill:#f2f8fd}
.ov-n:focus{outline:none}.ov-n:focus-visible rect{stroke:#0972d3!important;stroke-width:3}
.ov-nt{font-size:14px;font-weight:700;fill:#161d26}.ov-n{cursor:pointer}
.ov-bun{font-size:11px;fill:#414d5c}
.ov-steps{list-style:none;margin:0;padding:0;display:grid;gap:7px;font-size:14px}
.ov-steps li{display:flex;align-items:baseline;gap:4px}
.ov-li-n{flex:none;width:20px;height:20px;line-height:20px;border-radius:50%;border:1px solid #5f6b7a;font-size:11px;font-weight:700;text-align:center;margin-right:6px;font-variant-numeric:tabular-nums}
.ov-cards{list-style:none;margin:0 0 18px;padding:0;display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:12px}
.ov-card{display:flex;flex-direction:column;gap:3px;height:100%;box-sizing:border-box;padding:12px 14px;border:1px solid var(--bd);border-top:3px solid var(--pc);border-radius:8px;color:var(--tx);text-decoration:none;transition:box-shadow .15s ease-out}
.ov-card:hover{box-shadow:0 2px 8px rgba(0,7,22,.12)}.ov-card:focus-visible{outline:3px solid #0972d3;outline-offset:2px}
.ov-c-name{font-weight:700;font-size:15px}.ov-c-plane{font-size:12px;color:var(--mu)}.ov-c-goal{font-size:13px}
.ov-c-role{font-size:12px;color:var(--mu);margin-top:auto;padding-top:4px}
.ov-foot{display:grid;grid-template-columns:minmax(0,1fr) 300px;gap:24px;align-items:center;border-top:1px solid var(--bd);padding-top:14px}
.ov-today{margin:0 0 6px;font-size:14px}.ov-today a{font-weight:700}
.ov-hi{display:inline-block;width:8px;height:8px;border-radius:50%;background:#d13212;margin:0 3px 0 4px}
.ov-hubcap{font-size:12px;line-height:1.35;color:var(--mu);margin:4px 0 0}.ov-hubcap .ov-link{font-size:12px}
.ov-hub{width:100%;height:auto;display:block}.ov-hb{fill:#f4f0fa;stroke:#6741ae}.ov-sb{fill:#fff;stroke:#6741ae;stroke-dasharray:3 2}
.ov-ht{font-size:12px;font-weight:700;text-anchor:middle;fill:#161d26}.ov-hl{stroke:#8d99a8;stroke-width:1.2}.ov-uc{fill:#fff;stroke:#5f6b7a}
.ov-link{all:unset;cursor:pointer;color:#0972d3;font-size:13px}.ov-link:hover{text-decoration:underline}.ov-link:focus-visible{outline:3px solid #0972d3;outline-offset:2px}
@media (max-width:900px){.ov-fig,.ov-foot{grid-template-columns:1fr}.ov-cards{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media (max-width:480px){.ov-loop{display:none}  /* phones: the numbered list beside it carries the same 8 hand-offs */
.ov-link{display:inline-block;padding:10px 0}.ov-cards{grid-template-columns:1fr}#tab-overview h2{font-size:23px}}
"""


def overview_html():
    body = (
        '<div class="view" data-view="overview">'
        "<h2>AIGP: one governed path for an enterprise's agents</h2>"
        '<p class="ov-lede">Control defines what is allowed, Build uses only that, Execution runs it, and Observability watches.</p>'
        f'<div class="ov-fig">{loop_svg()}{loop_list()}</div>'
        f'<ul class="ov-cards" aria-label="The 5 personas">{"".join(card(p) for p in PERSONAS)}</ul>'
        '<div class="ov-foot"><div>'
        '<p class="ov-today">What exists today and what is missing: <a href="#gaps/scoreboard">See the gaps</a></p>'
        '<p class="ov-today">Roles: <button type="button" class="ov-link" data-drawer="ov-owns">Who owns what</button> · '
        '<button type="button" class="ov-link" data-drawer="ov-rules">Two working rules</button></p>'
        f'<p class="ov-today">Ask: fund the demo milestone first, {_pp.rng(*_pp._pkg_h["demo"])} work hours · <a href="#decide/decision">See the decision</a></p>'
        '</div><figure style="margin:0">' + hub_svg() +
        '<figcaption class="ov-hubcap">Spokes are Cognito groups, one per LoB, with Console-enforced scopes; they never contradict the hub. Build and Execution verify both signed bundles. '
        '<button type="button" class="ov-link" data-drawer="ov-planes">Two meanings of “plane”</button></figcaption></figure></div>'
        f'<div class="drawer-src" id="ov-owns" data-title="Who owns what" hidden>{owns_html()}</div>'
        f'<div class="drawer-src" id="ov-rules" data-title="Two working rules" hidden>{rules_html()}</div>'
        '<div class="drawer-src" id="ov-planes" data-title="Two meanings of “plane”" hidden>'
        "<p>Control, Build and Execution are Console workspaces inside the Console API. In the SDK, the package "
        "<code>control_plane</code> is the Gateway, Registry and Routing. Evaluations belong to Governance.</p></div>"
        "</div>"
    )
    return f"<style>{CSS}</style>{body}"


PCSS = """
#tab-personas h2{font-size:24px;margin:0 0 6px}
#tab-personas .ov-cards{grid-template-columns:repeat(3,minmax(0,1fr))}
.pp-alt{display:flex;flex-wrap:wrap;gap:8px 24px;font-size:14px}
@media (max-width:900px){#tab-personas .ov-cards{grid-template-columns:1fr}}
"""


def personas_html():
    loop = ('<li><a class="ov-card" href="#personas/loop" style="--pc:#5f6b7a"><span class="ov-c-name">Hand-off loop</span>'
            '<span class="ov-c-plane">all personas</span><span class="ov-c-goal">The end-to-end map: who hands what to whom.</span></a></li>')
    return (f"<style>{CSS}{PCSS}</style>"
            '<div class="view" data-view="personas"><h2>Personas</h2>'
            '<p class="ov-lede">Pick one persona to follow its journey, its Console and its capabilities.</p>'
            f'<ul class="ov-cards" aria-label="Pick a persona">{"".join(card(p, True) for p in PERSONAS)}{loop}</ul></div>')


if __name__ == "__main__":
    for name, s in (("overview", overview_html()), ("personas", personas_html())):
        _pp.save(name, s)
