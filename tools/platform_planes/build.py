"""Assemble docs/platform-planes.html: the shell (5 sections, sub-nav, router, persona, drawer) plus one fragment per view.

Usage: python3 build.py ORIGINAL.html PLATFORM_PLANES.md ARCH_FRAGMENT.html OUT.html
The shell CSS, icons, legend and footer come from ORIGINAL.html. The md argument is kept for the old call signature.
Fragment contract and routes: source/IA-PLAN.md section 6-section 9.
"""
import html
import json
import os
import re
import sys

src, md_path, arch_path, out = sys.argv[1:5]
HERE = os.path.dirname(os.path.abspath(__file__))
FR = os.path.join(HERE, "tabs")
sys.path.insert(0, FR)
from overview import PERSONAS, SUBJOURNEYS  # noqa: E402

sys.path.insert(0, HERE)
from source_digest import META, source_digest  # noqa: E402

t = open(src, encoding="utf-8").read()
css = t[t.index("<style>") + 7 : t.index("</style>")]
defs = re.search(r'<svg width="0" height="0".*?</svg>', t, re.S).group(0)
legend = re.search(r'<p class="legend">.*?</p>', t, re.S).group(0)
footer = re.search(r"<footer>.*?</footer>", t, re.S).group(0)


def frag(name):
    p = arch_path if name == "arch" else os.path.join(FR, name + ".html")
    return open(p, encoding="utf-8").read() if os.path.exists(p) else None


# (section id, label, [(sub slug, label, panel id, fragments, runtime fallback: ids to move in if no fragment)])
SECTIONS = [
    ("overview", "Overview", [("", "Overview", "overview", ["overview"], [])]),
    ("personas", "Personas", []),  # persona sub-tabs are state; see PERSONA_LENSES
    ("how", "How it works", [
        ("architecture", "Architecture", "arch", ["arch"], []),
        ("request", "Governed request", "request", ["request"], []),
        ("onboarding", "Onboarding", "onboard", ["onboard"], []),
        ("flows", "Flows", "flows", ["capabilities-flows"], []),
        ("agents", "AIGP agents", "agents", ["agents"], []),
        ("editions", "Demo vs prod", "editions", ["editions"], []),
        ("blueprints", "Blueprints", "blueprints", ["blueprints"], []),
        ("reference", "Reference", "reference", ["arch-ref", "capabilities-shared"], ["ax-p-s", "ax-p-r"]),
    ]),
    ("gaps", "Gaps", [
        ("scoreboard", "Scoreboard", "score", ["score"], []),
        ("list", "All 67 gaps", "gaps", ["gaps"], []),  # v11: today vs target is in each gap's drawer (old #gaps/status: LEGACY)
        ("options", "Optional capabilities", "optional", ["optional"], []),
        ("targets", "Plane targets", "targets", ["gaps-targets"], ["gp-ptd"]),
    ]),
    ("decide", "Decide", [
        ("decision", "Decision", "hero", ["hero"], []),
        ("roadmap", "Roadmap", "roadmap", ["roadmap"], []),
        ("plan", "Implementation plan", "plan", ["plan"], []),
    ]),
]
PERSONA_LENSES = [("journey", "Journey", "journeys"), ("console", "Console", "console"), ("capabilities", "Capabilities", "capabilities")]
LEGACY = {  # old hash -> new route; "@terms" opens the Terms drawer; a second item opens that drawer after the route
    "arch": "how/architecture", "capabilities": "personas/controller/capabilities", "journeys": "personas",
    "request": "how/request", "onboard": "how/onboarding", "console": "personas/admin/console", "score": "gaps/scoreboard",
    "optional": "gaps/options", "gaps": "gaps/list", "roadmap": "decide/roadmap", "hero": "decide/decision",
    "glossary": "@terms", "build": "personas/builder/capabilities", "control": "personas/controller/capabilities",
    "exec": "personas/executor/capabilities", "demo": "personas/controller/capabilities", "platform": "personas/loop",
    "jflow-1": "personas/loop", "capflow-1": ["personas/controller/capabilities", "capflow-1"],
    "capflow-2": ["personas/builder/capabilities", "capflow-2"], "capflow-3": ["personas/executor/capabilities", "capflow-3"],
    "gaps/status": "gaps/list",
}
E = html.escape


def scope_css(s, pid):
    """Fragment CSS scoped to #tab-X also applies inside the drawer when a node from tab-X is shown there."""
    return re.sub(r"<style>(.*?)</style>", lambda m: "<style>" + re.sub(
        r"#tab-([\w-]+)", r':is(#tab-\1,#aigp-drawer[data-from="tab-\1"])', m.group(1)) + "</style>", s, flags=re.S)


subs_meta, panels_html, subnav_html, top_btns = {}, [], [], []
for si, (sid, label, subs) in enumerate(SECTIONS):
    top_btns.append(f'<li role="presentation"><button type="button" role="tab" id="sec-{sid}-t" aria-controls="sec-{sid}" '
                    f'aria-selected="{"true" if si == 0 else "false"}" tabindex="{0 if si == 0 else -1}">{label}</button></li>')
    inner, btns = [], []
    if sid == "personas":
        pick = frag("personas")
        assert pick, "run tabs/overview.py first"
        inner.append(f'<section class="subpanel tabpanel" role="tabpanel" id="tab-personas" aria-label="Pick a persona" tabindex="-1">{pick}</section>')
        inner.append(None)  # persona header slot
        for lens, ll, pid in PERSONA_LENSES:
            body = frag(pid) or f"<p>Missing fragment tabs/{pid}.html</p>"
            inner.append(f'<section class="subpanel tabpanel" role="tabpanel" id="tab-{pid}" aria-labelledby="tab-{pid}-t" tabindex="-1" hidden>{scope_css(body, pid)}</section>')
        for p in PERSONAS + [("loop", "Hand-off loop")]:
            btns.append(f'<li role="presentation"{" class=sep-l" if p[0] == "loop" else ""}><button type="button" role="tab" id="pt-{p[0]}" '
                        f'data-persona-tab="{p[0]}" aria-controls="sec-personas" aria-selected="false" tabindex="-1">{E(p[1])}</button></li>')
    else:
        kept = []
        for slug, sl, pid, names, move in subs:
            bodies = [b for b in map(frag, names) if b]
            if not bodies and not move:
                print(f"skip sub-tab {sid}/{slug}: no fragment {names}", file=sys.stderr)
                continue
            kept.append(slug)
            subs_meta[pid] = [sid, slug, move if not bodies else []]
            inner.append(f'<section class="subpanel tabpanel" role="tabpanel" id="tab-{pid}" aria-labelledby="tab-{pid}-t" tabindex="-1" hidden>'
                         + "".join(scope_css(b, pid) for b in bodies) + "</section>")
            btns.append(f'<li role="presentation"><button type="button" role="tab" id="tab-{pid}-t" data-route="{sid}/{slug}" '
                        f'aria-controls="tab-{pid}" aria-selected="false" tabindex="-1">{E(sl)}</button></li>')
        SECTIONS[si] = (sid, label, [s for s in subs if s[0] in kept])
    if len(btns) > 1:
        subnav_html.append(f'<ul class="subtabs shell-tabs" role="tablist" data-sec="{sid}" aria-label="{E(label)}" hidden>{"".join(btns)}</ul>')
    panels_html.append((sid, inner))

# Persona header: ident, goal and "See on AWS" per persona; lens control; sub-journey switches.
ph = ['<div class="ph" id="pp-head" hidden><div class="ph-row"><div class="ph-id">']
for pid, name, plane, col, today, _s, goal, lane in PERSONAS:
    ph.append(f'<div data-persona="{pid}"><h2 class="ph-n"><span class="ph-dot" style="background:{col}" aria-hidden="true"></span>{E(name)}'
              f'<span class="ph-pl"> · {E(plane)}</span></h2></div>')
ph.append('<div data-persona="loop"><h2 class="ph-n">Hand-off loop<span class="ph-pl"> · all personas</span></h2></div></div>')
ph.append('<div class="seg ph-lens" role="group" aria-label="Lens">' + "".join(
    f'<button type="button" id="tab-{pid}-t" data-lens="{lens}" aria-pressed="{"true" if lens == "journey" else "false"}">{ll}</button>'
    for lens, ll, pid in PERSONA_LENSES) + "</div></div>")
for pid, name, plane, col, today, _s, goal, lane in PERSONAS:
    ph.append(f'<p class="ph-goal" data-persona="{pid}">{E(goal)} <a href="#how/architecture" data-ax-lane="{lane}">See on AWS →</a></p>')
ph.append('<p class="ph-goal" data-persona="loop">Who hands what to whom, from Console setup to tightened bundles.</p>')
for pid, (lab, opts) in SUBJOURNEYS.items():
    ph.append(f'<div class="seg ph-sj" data-persona="{pid}" role="group" aria-label="{lab}"><span class="ph-sjl">{lab}</span>' + "".join(
        f'<button type="button" data-sj="{k}" aria-pressed="{"true" if i == 0 else "false"}">{E(v)}</button>' for i, (k, v) in enumerate(opts)) + "</div>")
ph.append("</div>")

main = []
for si, (sid, inner) in enumerate(panels_html):
    body = "".join("".join(ph) if x is None else x for x in inner)
    main.append(f'<div class="section" id="sec-{sid}" role="tabpanel" aria-labelledby="sec-{sid}-t"{"" if si == 0 else " hidden"}>{body}</div>')
glossary = frag("glossary") or ""
main.append(f'<div class="drawer-src" id="tab-glossary" data-title="Terms" hidden>{glossary}</div>')

ROUTES = {
    "secs": {sid: [s[0] for s in subs] for sid, _, subs in SECTIONS},
    "panels": subs_meta,  # panel id -> [section, sub, ids to move in at load]
    "lenses": {lens: pid for lens, _, pid in PERSONA_LENSES},
    "personas": [p[0] for p in PERSONAS] + ["loop"],
    "sj": {k: [o[0] for o in v[1]] for k, v in SUBJOURNEYS.items()},
    "legacy": LEGACY,
}

NEW_CSS = """
body{background:#fff}@media (min-width:1500px){html{font-size:17px}body{font-size:17px}}
::selection{background:#cfe3fb}
:focus-visible{outline-color:#0972d3}
.top{position:sticky;top:0;z-index:20;background:var(--ink);color:#fff}
.top .in{max-width:min(1840px,100%);margin:0 auto;padding:0 24px;display:flex;align-items:center;gap:18px;height:52px}
.top .brand{color:#fff;text-decoration:none;font-weight:700;font-size:16px;white-space:nowrap}
.top .brand span{font-weight:400;color:#d5dbdb}
.hdr-r{margin-left:auto;display:flex;align-items:center;gap:10px}
.hbtn{all:unset;cursor:pointer;font-size:13px;color:#fff;padding:5px 12px;border:1px solid #5f6b7a;border-radius:16px;white-space:nowrap}
.hbtn:hover,.hbtn[aria-expanded=true]{background:#37475a}
.hbtn:focus-visible,.top button:focus-visible{outline:3px solid #539fe5;outline-offset:1px}
.prof{display:inline-flex;border:1px solid #5f6b7a;border-radius:16px;overflow:hidden}
.prof button{all:unset;cursor:pointer;font-size:13px;padding:5px 11px;color:#d5dbdb}
.prof button[aria-pressed=true]{background:#fff;color:var(--ink);font-weight:700}
.keypop{max-width:min(1840px,100%);margin:0 auto;padding:12px 24px 16px;color:#fff}
.keypop .legend{margin:0 0 8px}.keypop .kp-d{margin:0;font-size:12px;color:#d5dbdb}
.tabs{display:flex;flex-wrap:nowrap;margin:0;padding:0;list-style:none;overflow-x:auto;scrollbar-width:none;align-self:stretch;min-width:0}
.tabs::-webkit-scrollbar,.subtabs::-webkit-scrollbar{display:none}
.tabs li{display:flex}
.tabs button{all:unset;cursor:pointer;display:flex;align-items:center;white-space:nowrap;padding:0 12px;font-size:14px;color:#d5dbdb;border-bottom:3px solid transparent}
.tabs button:hover{background:#37475a;color:#fff}
.tabs button[aria-selected=true]{color:#fff;font-weight:700;border-bottom-color:var(--or)}
.subnav{background:#fff;border-bottom:1px solid var(--bd)}
.subnav .in{height:40px;max-width:min(1840px,100%);margin:0 auto;padding:0 24px;display:flex;align-items:stretch}
.subnav[hidden],.subtabs[hidden]{display:none}
.subtabs{display:flex;gap:2px;margin:0;padding:0;list-style:none;overflow-x:auto;scrollbar-width:none}
.subtabs li{display:flex}.subtabs li.sep-l{margin-left:14px;padding-left:14px;border-left:1px solid var(--bd)}
.subtabs button{all:unset;cursor:pointer;display:flex;align-items:center;white-space:nowrap;padding:0 10px;font-size:13.5px;color:var(--mu);border-bottom:2px solid transparent}
.subtabs button:hover{color:var(--tx);background:#f2f3f3}
.subtabs button[aria-selected=true]{color:var(--tx);font-weight:700;border-bottom-color:var(--ink)}
.subtabs button:focus-visible{outline:2px solid #0972d3;outline-offset:-2px}
@media (max-width:700px){.tabs,.subtabs{min-width:0;overflow-x:auto;-webkit-overflow-scrolling:touch;padding-right:28px;-webkit-mask-image:linear-gradient(90deg,#000 calc(100% - 32px),transparent);mask-image:linear-gradient(90deg,#000 calc(100% - 32px),transparent)}}  /* 390 px: right-edge fade = scroll cue */
main{max-width:min(1840px,100%);margin:0 auto;padding:0 24px 40px}
.subpanel{padding:24px 0 8px}.subpanel:focus{outline:none}
.subpanel>h2:first-child,.subpanel>.view>h2:first-child,.subpanel>.archwrap>h2:first-child{margin-top:0}
.lede,.view>.lede{font-size:15px;color:var(--mu);margin:0 0 14px;max-width:70ch}
.lede2{font-size:15px;color:var(--mu);margin:0 0 14px;max-width:860px}
.callout{border:1px solid #a6c3e5;border-radius:6px}.callout.warn{border-color:#e6cf86}
.tw{overflow-x:auto}
@media screen{.aigp-off{display:none!important}}
.ph{padding:20px 0 0}
.ph-row{display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.ph-id>div{display:flex;align-items:baseline;gap:12px;flex-wrap:wrap}
.ph-n{font-size:22px;margin:0;display:flex;align-items:center}.ph-pl{font-weight:400;color:var(--mu);font-size:16px;margin-left:6px}
.ph-dot{width:12px;height:12px;border-radius:50%;margin-right:10px;flex:none}
.ph-today{font-size:13px;color:var(--mu)}
.ph-goal{margin:6px 0 0;font-size:15px;max-width:75ch}.ph-goal a{white-space:nowrap;margin-left:6px}
.seg{display:inline-flex;border:1px solid #8d99a8;border-radius:8px;overflow:hidden;flex:none}
.seg button{all:unset;cursor:pointer;font-size:13px;padding:6px 12px;border-left:1px solid #d5dbdb;white-space:nowrap}
.seg button:first-of-type{border-left:0}
.seg button:hover{background:#f2f3f3}
.seg button[aria-pressed=true]{background:var(--ink);color:#fff;font-weight:700}
.seg button:focus-visible{outline:2px solid #0972d3;outline-offset:-2px}
.ph-lens{margin-left:auto}
.ph-sj{margin-top:12px;align-items:center;flex-wrap:wrap}.ph-sjl{font-size:12px;color:var(--mu);padding:0 10px}
.ph[data-p=loop] .ph-lens,.ph:not([data-lens=journey]) .ph-sj{display:none}
.drawer-src[hidden]{display:none}
#aigp-drawer{position:fixed;top:0;right:0;bottom:0;width:480px;max-width:100%;z-index:40;background:#fff;box-shadow:-4px 0 24px rgba(0,7,22,.18);display:flex;flex-direction:column}
#aigp-drawer[hidden]{display:none}
.dr-h{display:flex;align-items:center;gap:12px;padding:14px 18px;border-bottom:1px solid var(--bd)}
.dr-h h2{font-size:17px;margin:0;flex:1}
.dr-x{all:unset;cursor:pointer;width:32px;height:32px;display:grid;place-items:center;border-radius:6px;font-size:20px;color:var(--mu)}
.dr-x:hover{background:#f2f3f3}.dr-x:focus-visible{outline:2px solid #0972d3}
.dr-b{overflow:auto;padding:16px 18px 28px;flex:1;overscroll-behavior:contain}
.dr-scrim{position:fixed;inset:0;z-index:39;background:rgba(0,7,22,.28)}.dr-scrim[hidden]{display:none}
.subtabs[role=tablist]:not(.shell-tabs){border-bottom:1px solid var(--bd);margin:0 0 12px;height:36px}
.sel-panel{border:1px solid var(--bd);border-radius:8px;padding:14px 16px;margin:14px 0}
@media (max-width:900px){#aigp-drawer{width:100%}}
@media (max-width:700px){main{padding:0 12px 30px}.top .in{flex-wrap:wrap;height:auto;padding:6px 12px 0;gap:6px 10px}
.top .brand span{display:none}.tabs{order:3;flex-basis:100%;height:40px}.subnav .in{padding:0 12px}.keypop{padding:10px 12px 14px}
.hbtn,.prof button{padding:4px 9px;font-size:12px}.ph-lens{margin-left:0}
.subpanel :where(div,p,li,article,section,span,dd,dt,td,th,h3,h4,h5,ul,ol,a,b,code){min-width:0;overflow-wrap:anywhere}
/* cells and controls keep words whole; the table scrolls instead (code such as ARNs still breaks) */
.subpanel :where(td,th,button,label){overflow-wrap:break-word}.subpanel :where(td,th,button,label) :where(span,b,a){overflow-wrap:inherit}
.subpanel table{display:block;overflow-x:auto;max-width:100%}.subpanel select{max-width:100%}
/* tap targets of about 40 px on phones */
.subpanel :where(button,select,summary,[role=tab]),.ph .seg button{min-height:40px}.dr-x{width:40px;height:40px}}
@media print{.top{position:static}.tabs,.subnav,.hdr-r,.ph-lens,.ph-sj,#aigp-drawer,.dr-scrim{display:none!important}
.section[hidden],.subpanel[hidden],.drawer-src[hidden],.ph[hidden],.keypop[hidden]{display:block!important}.subpanel{break-before:page}}
"""

JS = r"""
/* Shell API (IA-PLAN section 6-section 7).
   AIGP.profile.get()/set(v)  -> 'demo'|'production', event 'aigp:profile' {profile}.
   AIGP.persona.get()/set(id) -> admin|controller|builder|executor|superuser|loop, event 'aigp:persona' {persona, sub}.
   AIGP.persona.sub()/setSub(id) -> current sub-journey or scope (c1..c3, e1..e4, ob for Observe), event 'aigp:subjourney' {persona, sub}.
   AIGP.drawer.open(id[, trigger])/close(): shows .drawer-src#id in the right drawer, event 'aigp:drawer' {id, open}.
   AIGP.go(route) e.g. 'gaps/list', 'personas/builder/console'; AIGP.openTab(oldId) opens the view holding #tab-<oldId>.
   Declarative: [data-persona="a b"] and [data-subjourney="c2"] are hidden unless they match; [data-drawer=ID] opens a drawer;
   [data-go-persona=p] opens that persona; [data-ax-lane] (+ data-ax-step) opens Architecture on that lane.
   Deep link #<id>: show its view, fire 'aigp:reveal' {id, scrolled} (sync; a module may unhide and scroll, then set scrolled=true), open its drawer. */
(function(){
var R=JSON.parse(document.getElementById('aigp-routes').textContent);
var $=function(s,r){return (r||document).querySelector(s);}, $$=function(s,r){return [].slice.call((r||document).querySelectorAll(s));};
function fire(n,d){document.dispatchEvent(new CustomEvent(n,{detail:d}));}
var PK='aigp-planes-profile',SK='aigp-planes-persona',prof='demo',last='admin';
try{prof=localStorage.getItem(PK)||'demo';last=sessionStorage.getItem(SK)||'admin';}catch(e){}
var st={sec:'overview',sub:'',p:'',lens:'journey',sj:{}};
function sjOf(p){var o=R.sj[p];return o?(st.sj[p]||o[0]):'';}
/* panels moved in at load when a WP has not emitted its own fragment yet */
Object.keys(R.panels).forEach(function(pid){(R.panels[pid][2]||[]).forEach(function(id){var el=document.getElementById(id),P=document.getElementById('tab-'+pid);if(el&&P){P.appendChild(el);el.hidden=false;}});});
function panelFor(s){if(s.sec==='personas') return !s.p?'tab-personas':'tab-'+R.lenses[s.p==='loop'?'journey':s.lens];
  for(var pid in R.panels){var m=R.panels[pid];if(m[0]===s.sec&&m[1]===s.sub) return 'tab-'+pid;} return null;}
function hashOf(s){if(s.sec==='personas'){if(!s.p) return 'personas'; if(s.p==='loop') return 'personas/loop';
  var h='personas/'+s.p+'/'+s.lens, sj=sjOf(s.p); if(R.sj[s.p]&&sj!==R.sj[s.p][0]&&s.lens==='journey') h+='/'+sj; return h;}
  return s.sec+(s.sub?'/'+s.sub:'');}
function parse(h){var a=h.split('/'),sec=a[0];if(!(sec in R.secs)) return null;var s={sec:sec,sub:'',p:'',lens:'journey',sj:st.sj};
  if(sec==='personas'){if(a[1]==='observer'){a=['personas','executor',a[2]||'journey','ob'];} /* #822: Observer's views moved to Execute */
    if(a[1]){if(R.personas.indexOf(a[1])<0) return null;s.p=a[1];}
    if(a[2]){if(!R.lenses[a[2]]) return null;s.lens=a[2];}
    if(a[3]&&R.sj[s.p]&&R.sj[s.p].indexOf(a[3])>=0){s.sj=Object.assign({},st.sj);s.sj[s.p]=a[3];}
    return s;}
  var subs=R.secs[sec];if(a[1]&&subs.indexOf(a[1])<0) return null;s.sub=a[1]||subs[0]||'';return s;}
function declarative(){var p=st.p||last,sj=sjOf(p);
  $$('[data-persona]').forEach(function(el){el.classList.toggle('aigp-off',el.dataset.persona.split(' ').indexOf(p)<0);});
  var known=[].concat.apply([],Object.keys(R.sj).map(function(k){return R.sj[k];}));
  $$('[data-subjourney]').forEach(function(el){el.classList.toggle('aigp-off',known.indexOf(el.dataset.subjourney)>=0&&el.dataset.subjourney!==sj);});}
function sel(btns,on){btns.forEach(function(b){var y=on(b);b.setAttribute('aria-selected',y?'true':'false');b.tabIndex=y?0:-1;});}
function apply(s,o){o=o||{};var prevP=st.p||last,prevSj=sjOf(prevP);
  if(!o.keepDrawer) drawer.close(true);
  st=s;if(s.p){last=s.p;try{sessionStorage.setItem(SK,s.p);}catch(e){}}
  sel($$('.tabs [role=tab]'),function(b){return b.id==='sec-'+s.sec+'-t';});
  $$('.section').forEach(function(x){x.hidden=x.id!=='sec-'+s.sec;});
  var nav=$('.subtabs[data-sec="'+s.sec+'"]');$$('.subnav .subtabs').forEach(function(x){x.hidden=x!==nav;});$('.subnav').hidden=!nav;
  var pid=panelFor(s);$$('.subpanel').forEach(function(x){x.hidden=x.id!==pid;});
  if(s.sec==='personas') sel($$('[data-persona-tab]'),function(b){return b.dataset.personaTab===s.p;});
  else if(nav) sel($$('[role=tab]',nav),function(b){return b.dataset.route===s.sec+'/'+s.sub;});
  var ph=$('#pp-head');ph.hidden=!(s.sec==='personas'&&s.p);ph.dataset.p=s.p;ph.dataset.lens=s.p==='loop'?'journey':s.lens;
  $$('[data-lens]',ph).forEach(function(b){b.setAttribute('aria-pressed',b.dataset.lens===s.lens?'true':'false');});
  var cp=st.p||last,csj=sjOf(cp);$$('.ph-sj[data-persona="'+cp+'"] [data-sj]').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.sj===csj?'true':'false');});
  declarative();
  history.replaceState(null,'','#'+hashOf(s));
  if(!o.keepScroll) window.scrollTo(0,0);
  if(cp!==prevP) fire('aigp:persona',{persona:cp,sub:csj});
  else if(csj!==prevSj) fire('aigp:subjourney',{persona:cp,sub:csj});}
function go(route,o){var s=parse(route);if(!s) return false;apply(s,o);return true;}
/* drawer */
var D=$('#aigp-drawer'),DB=$('.dr-b',D),DT=$('#aigp-drawer-t'),SC=$('.dr-scrim'),cur=null,ph0=null,trig=null;
var drawer={open:function(id,t){var el=document.getElementById(id);if(!el) return false;if(!el.classList.contains('drawer-src')){var c=el.closest('.drawer-src');if(!c) return false;el=c;}
  if(cur===el) return true;drawer.close(true);trig=t||document.activeElement;var from=el.closest('.subpanel');D.dataset.from=from?from.id:'';
  ph0=document.createComment('drawer');el.parentNode.insertBefore(ph0,el);DB.appendChild(el);el.hidden=false;cur=el;
  DT.textContent=el.dataset.title||'Details';D.hidden=false;SC.hidden=false;DB.scrollTop=0;$('.dr-x',D).focus();fire('aigp:drawer',{id:el.id,open:true});return true;},
 close:function(quiet){if(!cur) return;var el=cur;cur=null;el.hidden=true;ph0.parentNode.insertBefore(el,ph0);ph0.remove();D.hidden=true;SC.hidden=true;
  if(!quiet&&trig&&trig.focus) trig.focus();fire('aigp:drawer',{id:el.id,open:false});}};
D.addEventListener('keydown',function(e){if(e.key!=='Tab') return;var f=$$('a[href],button,input,select,textarea,[tabindex]:not([tabindex="-1"]),summary',D).filter(function(x){return x.offsetParent!==null;});
  if(!f.length) return;var a=f[0],z=f[f.length-1];if(e.shiftKey&&document.activeElement===a){e.preventDefault();z.focus();}else if(!e.shiftKey&&document.activeElement===z){e.preventDefault();a.focus();}});
/* routing of any id */
function reveal(id){var el=document.getElementById(id);if(!el) return false;
  if(!D.contains(el)){var P=el.closest('.subpanel');
    if(P){var s;if(P.id==='tab-personas') s=parse('personas');else{var lens=null;for(var k in R.lenses) if('tab-'+R.lenses[k]===P.id) lens=k;
      if(lens){var dp=el.closest('[data-persona]'),p=dp?dp.dataset.persona.split(' ')[0]:(st.p&&st.p!=='loop'?st.p:last);s=parse('personas/'+p+'/'+lens);}
      else{var m=R.panels[P.id.slice(4)];s=m&&parse(m[0]+'/'+m[1]);}}
      if(s) apply(s,{keepScroll:true});}
    else if(!el.closest('#tab-glossary')&&!el.closest('.section')) return false;}
  /* the view is shown: let its module reveal the target (clear filters, expand, highlight, scroll) before the drawer opens */
  var ev={id:id,scrolled:false};fire('aigp:reveal',ev);
  var src=el.closest('.drawer-src');if(src) drawer.open(src.id);else if(el.dataset.drawer) drawer.open(el.dataset.drawer,el);
  if(!ev.scrolled&&!el.classList.contains('subpanel')&&!el.classList.contains('drawer-src')) el.scrollIntoView({block:'start'});
  return true;}
function route(h){if(!h) return false;var L=R.legacy[h];
  if(L){var r=typeof L==='string'?L:L[0];if(r==='@terms') return drawer.open('tab-glossary');
    go(r);if(typeof L!=='string') reveal(L[1]);return true;}
  return go(h)||reveal(h);}
var booted=0;function fromHash(){var h=decodeURIComponent(location.hash.slice(1));if(!booted){booted=1;apply(st);}if(!route(h)) go('overview');}
/* profile */
function syncProf(){document.documentElement.dataset.profile=prof;$$('.prof [data-profile]').forEach(function(b){b.setAttribute('aria-pressed',b.dataset.profile===prof?'true':'false');});}
var api={
 profile:{get:function(){return prof;},set:function(v){if(v===prof) return;prof=v;try{localStorage.setItem(PK,v);}catch(e){}syncProf();fire('aigp:profile',{profile:v});}},
 persona:{get:function(){return st.p||last;},
  set:function(id){if(R.personas.indexOf(id)<0) return;
    if(st.sec==='personas'&&st.p){if(st.p!==id) apply(Object.assign({},st,{p:id}),{keepScroll:true,keepDrawer:true});return;}
    var prev=st.p||last;if(prev===id) return;last=id;try{sessionStorage.setItem(SK,id);}catch(e){}declarative();fire('aigp:persona',{persona:id,sub:sjOf(id)});},
  sub:function(){return sjOf(st.p||last);},
  setSub:function(v){var p=st.p||last;if(!R.sj[p]||R.sj[p].indexOf(v)<0||v===sjOf(p)) return;var sj=Object.assign({},st.sj);sj[p]=v;apply(Object.assign({},st,{sj:sj}),{keepScroll:true,keepDrawer:true});}},
 drawer:drawer,go:go,
 openTab:function(id){var P=document.getElementById('tab-'+id);if(id==='glossary') return route('glossary');if(!P) return;
   if(P.id==='tab-personas') return go('personas');for(var k in R.lenses) if(R.lenses[k]===id){var p=st.p&&st.p!=='loop'?st.p:(R.legacy[id]||'').split('/')[1]||last;return go('personas/'+p+'/'+k);}
   var m=R.panels[id];if(m) go(m[0]+'/'+m[1]);}};
window.AIGP=api;syncProf();
/* clicks */
document.addEventListener('click',function(e){var x;
  if((x=e.target.closest('.keybtn'))){var pop=$('#keypop'),o=pop.hidden;pop.hidden=!o;x.setAttribute('aria-expanded',o?'true':'false');return;}
  var pop=$('#keypop');if(!pop.hidden&&!e.target.closest('#keypop')){pop.hidden=true;$('.keybtn').setAttribute('aria-expanded','false');}
  if((x=e.target.closest('.dr-x'))||e.target===SC){drawer.close();return;}
  if((x=e.target.closest('.prof [data-profile]'))){api.profile.set(x.dataset.profile);return;}
  if((x=e.target.closest('.termsbtn'))){drawer.open('tab-glossary',x);return;}
  if((x=e.target.closest('.tabs [role=tab]'))){var sid=x.id.slice(4,-2);go(sid==='personas'?'personas':sid+'/'+(R.secs[sid][0]||''));return;}
  if((x=e.target.closest('[data-route]'))){go(x.dataset.route);return;}
  if((x=e.target.closest('[data-persona-tab]'))){var p=x.dataset.personaTab;go('personas/'+p+(p==='loop'?'':'/'+st.lens));return;}
  if((x=e.target.closest('#pp-head [data-lens]'))){go('personas/'+st.p+'/'+x.dataset.lens,{keepScroll:true});return;}
  if((x=e.target.closest('#pp-head [data-sj]'))){api.persona.setSub(x.dataset.sj);return;}
  if((x=e.target.closest('[data-go-persona]'))){e.preventDefault();go('personas/'+x.dataset.goPersona+'/journey');return;}
  if((x=e.target.closest('[data-drawer]'))){e.preventDefault();drawer.open(x.dataset.drawer,x);return;}
  if((x=e.target.closest('[data-ax-lane]'))){e.preventDefault();go('how/architecture');if(window.axGo) window.axGo(x.dataset.axLane,x.dataset.axStep?+x.dataset.axStep:0);return;}
  if((x=e.target.closest('.subtabs:not(.shell-tabs) [role=tab][aria-controls]'))){var l=x.closest('[role=tablist]');
    $$('[role=tab]',l).forEach(function(b){var y=b===x;b.setAttribute('aria-selected',y?'true':'false');b.tabIndex=y?0:-1;var q=document.getElementById(b.getAttribute('aria-controls'));if(q) q.hidden=!y;});return;}
  if((x=e.target.closest('a[href^="#"]'))){var h=decodeURIComponent(x.getAttribute('href').slice(1));if(h&&route(h)) e.preventDefault();}
});
/* keyboard: every tablist gets ←/→ Home/End; Esc closes the drawer, then the Key */
document.addEventListener('keydown',function(e){
  if(e.key==='Escape'){if(cur){drawer.close();return;}var pop=$('#keypop');if(!pop.hidden){pop.hidden=true;var k=$('.keybtn');k.setAttribute('aria-expanded','false');k.focus();}return;}
  var t=e.target.closest&&e.target.closest('[role=tab]');if(!t) return;var l=t.closest('.tabs,.subtabs');if(!l) return;
  var b=$$('[role=tab]',l),i=b.indexOf(t),j=i;if(e.key==='ArrowRight')j=(i+1)%b.length;else if(e.key==='ArrowLeft')j=(i-1+b.length)%b.length;else if(e.key==='Home')j=0;else if(e.key==='End')j=b.length-1;else return;
  e.preventDefault();b[j].focus();b[j].click();});
/* print: everything visible, every details open */
var opened=[];window.addEventListener('beforeprint',function(){drawer.close(true);opened=$$('details:not([open])');opened.forEach(function(d){d.open=true;});});
window.addEventListener('afterprint',function(){opened.forEach(function(d){d.open=false;});opened=[];});
window.addEventListener('hashchange',fromHash);
fromHash();
})();
"""

head = t[: t.index("<body>")].replace(css, css + NEW_CSS)
head = head.replace('<meta charset="utf-8">', f'<meta charset="utf-8"><meta name="{META}" content="{source_digest()}">', 1)  # checked by tests/unit/test_platform_planes_freshness.py
header = (
    '<header class="top"><div class="in">'
    '<a class="brand" href="#overview" aria-label="AIGP platform planes, go to Overview">AIGP <span>planes</span></a>'
    f'<ul class="tabs" role="tablist" aria-label="Sections">{"".join(top_btns)}</ul>'
    '<div class="hdr-r"><div class="prof" role="group" aria-label="Profile">'
    '<button type="button" data-profile="demo" aria-pressed="true">Demo</button>'
    '<button type="button" data-profile="production" aria-pressed="false">Production</button></div>'
    '<button type="button" class="hbtn termsbtn">Terms</button>'
    '<button type="button" class="hbtn keybtn" aria-expanded="false" aria-controls="keypop">Key</button></div></div>'
    f'<nav class="subnav" aria-label="Sub-sections" hidden><div class="in">{"".join(subnav_html)}</div></nav>'
    f'<div class="keypop" id="keypop" role="region" aria-label="Key" hidden>{legend}'
    '<p class="kp-d">Review of 30 October 2026; architecture rechecked against the code on 2 November 2026; '
    "personas and journeys per the 3 November 2026 model.</p></div></header>"
)
drawer = ('<div class="dr-scrim" hidden></div><aside id="aigp-drawer" role="dialog" aria-modal="true" aria-labelledby="aigp-drawer-t" hidden>'
          '<div class="dr-h"><h2 id="aigp-drawer-t">Details</h2><button type="button" class="dr-x" aria-label="Close details">×</button></div>'
          '<div class="dr-b"></div></aside>')
page = (head + "<body>" + defs + header + "<main>" + "".join(main) + footer + "</main>" + drawer
        + f'<script type="application/json" id="aigp-routes">{json.dumps(ROUTES)}</script><script>{JS}</script></body></html>')
open(out, "w", encoding="utf-8").write(page)
print("wrote", out, len(page))
