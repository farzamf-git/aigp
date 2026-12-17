"""Shared journey-map renderer for the Journey lens, the Hand-off loop and How › Onboarding.

render(P, view, blocks, stages, lanes, title, lede) returns one fragment (<style> + markup + <script>)
coded to the IA section 9 fragment contract:
- root `div.view[data-view]`; persona blocks carry `data-persona` and follow `AIGP.persona` / `aigp:persona`
  (default `admin` when the shell is missing); profile is CSS on html[data-profile] plus `aigp:profile`.
- layer 1: one rail per journey (one lane, with hand-off chips in and out; or the multi-lane map);
- layer 2: a selection panel per step (60 words or fewer);
- layer 3: `.drawer-src[hidden][data-title]` "Step details" with Evidence · Blockers · Demo vs prod · Infra · Code,
  opened by `[data-drawer]`. Without `AIGP.drawer` the source opens inline (preview fallback).
All content is static HTML so print shows everything.
"""
import html
import json
import os
import re

ST = {"ok": ("✅", "Works"), "part": ("🟡", "Partial"), "lack": ("❌", "Lacking"),
      "tgt": ("🎯", "Target"), "na": ("n/a", "Not reached")}
PROFILES = (("demo", "Demo"), ("production", "Production"))
# plane -> (label, color, today -> target placement). Source: PLANES-MODEL.md (decision 2B).
# The placement texts are the target; today's placement goes to status_data.json (v4 rule).
PLANES = {"control": ("Control", "#6741ae", "The platform account (one account; Control in its own account is a later option)."),
          "build": ("Build", "#006b70", ""),
          "exec": ("Execution", "#9f4c08", "The platform account: a use case's dev, test and prod are environments in it (v10), with the runtime in an Agent Island VPC that has no direct exits."),
          "obs": ("Observability", "#0972d3", "Read through the sinks Control approved (CloudWatch, Observations table)."),
          "out": ("Outside the planes", "#232f3e", "The platform account (Console and shared foundation).")}
# v16 stage window: set once here; journeys.py, onboard.py and console.py all read it.
# v21: the default differs per profile (8 h in demo, the top of the range; 4 h in production).
WINDOW_H = {"demo": 8, "production": 4}
WINDOW_RULE = (f"One signed approval per stage opens a window ({WINDOW_H['demo']} h in demo, {WINDOW_H['production']} h in production; 1–8 h per hub, spokes only shorten). "
               "It covers approval → apply → read back. Retries reuse it, a failed step does not restart it, "
               "and on expiry one click re-approves the same digest. The flow runs on its own role.")
# v21: IAM analysis is report-only in demo and blocking in production.
IAM_MODE = ("Both editions block on a ValidatePolicy error, a role without the Control permissions boundary, or a CheckAccessNotGranted failure (a hub-denied action). "
            "Demo: the advisory findings (unused, external and new access) are report-only; the IAM Review agent explains them. Production: they block too.")
# lane code -> persona id used by AIGP.persona (IA section 6.2)
PERSONA_OF = {"ad": "admin", "pc": "controller", "bu": "builder", "ex": "executor", "su": "superuser"}
# AIGP assistive agents (JOURNEYS-MODEL.md v2): key -> (name, connects to, never).
AGENTS = {"policy": ("Policy Drafting agent", "AgentCore Policy", "publish"),
          # v8: a separate agent, run with the deterministic check before a spoke can Confirm.
          "contra": ("Contradiction Check agent", "AgentCore Policy, the hub and spoke bundles", "pass a spoke the deterministic check refuses, or confirm"),
          "evidence": ("Evidence Review agent", "AgentCore Evaluations, AWS Security Agent findings", "approve or reject"),
          "review": ("Build Review agent", "AWS Security Agent (design and code review against the security standards (no secrets in code, least privilege, encryption, no PII in logs or prompts, no critical CVEs, OWASP Top 10 for LLM applications))", "write code into the repo, or use anything outside the catalog"),
          "deploy": ("Deployment Planning agent", "CloudFormation change sets, Step Functions preflight results", "act as the gate, deviate from the bundles, or approve"),
          # v13: helps the Builder (Build) and the Executor (Execution plans).
          "iam": ("IAM Review agent", "IAM Access Analyzer (policy validation, custom policy checks, external and unused access findings)", "approve; the deterministic checks are the gate"),
          "triage": ("Observability Triage agent", "AWS DevOps Agent investigations over CloudWatch, X-Ray and AgentCore Observability", "change anything")}
# v5: every persona has its own Assistant (replaces Welcome), listed with the agents in each journey.
ASSISTANT = ("a chatbot agent for this persona. Ask it about this step, the plane's config, your use cases, setup and dashboards; "
             "answers are scoped to your persona and scopes. It reads AIGP config and data, read only: " + "the Console state table (DynamoDB), the manifest bucket (S3), the Observations table, the signed hub and spoke bundles (AWS AppConfig) and the AWS Agent Registry. "
             "It proposes changes and you apply them; it never acts.")
BOUND = ("Deploys only what the signed hub and spoke bundles define; cannot change policies, catalogs or limits. "
         "The deployment gate checks every plan against the bundles and refuses any addition, change or omission. "
         "Each stage (dev → test → prod) runs the same signed digest; test → prod needs a human approver who is not the preparer.")
BOUND_TODAY = "Today the gate checks the exact `plan_digest`, not the plan against the bundles (P10)."
TIERS = {"permanent": "Permanent", "temporary": "Temporary", "use-case": "Per use case",
         "optional": "Permanent, optional"}


# v4 rule: views show the target only. Status words that mark a sentence or a bracket as today's state.
TODAY_RE = re.compile(r"🎯|✅|🟡|❌|\b[Tt]oday\b|\b[Nn]ot built\b|\b[Nn]ot reached\b|\bno AIGP code\b|\bnot provisioned\b|\bgaps? \d|\bP\d+\b|\bWP-\d+|\b(?:X|SIM|CTL|CON|BLD|EXE|OBS)-\d+\b|"
                      r"\bto be built\b|\bitem [A-Z0-9]\b|\b503\b|\bnot yet\b|\bnever (?:reads|receives|shows)\b|\bno (?:spoke|catalog|screen)s?\b|"
                      r"\bNothing\b|\bNo \w+ (?:step|exists|screen)|\bstops? (?:at|here)\b|\bunconfirmed\b|\bSDK (?:adapter )?only\b")


def target_only(s):
    """Drop today's facts from one text: status brackets, then sentences that state today's state, then markers."""
    if not s:
        return ""
    s = re.sub(r"(?:🎯|✅|🟡|❌)\s*(?:Target\b\s*)?(?:\([^()]*\))?:?\s*", "", s)  # a leading marker, not the sentence
    s = re.sub(r"(?:^|(?<=\. ))(?:Build → Control )?P\d+(?:, P\d+)*(?: in both profiles)?:\s*", "", s)
    s = re.sub(r"\s*\([^()]*\)", lambda m: "" if TODAY_RE.search(m.group(0)) else m.group(0), s)
    keep = [x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z`*(])", s) if not TODAY_RE.search(x)]
    return re.sub(r"\s{2,}", " ", " ".join(keep)).strip()


TBI_RE = re.compile(r'(?:"|&quot;)?AIGP: ToBeImplemented(?:"|&quot;)?([).,;:]*)')
TBI_CHIP = '<span class="tbi">To be implemented</span>'
TBI_CSS = ".tbi{display:inline-block;white-space:nowrap;font-size:11px;font-weight:600;line-height:1.5;padding:0 7px;border-radius:999px;background:#f2f8fd;color:#033160;border:1px solid #a6c3e5}"


def tbi(s):
    """The model's status token "AIGP: ToBeImplemented" as a readable chip (input is already HTML)."""
    # trailing punctuation stays glued to the chip, so ")" never wraps onto its own line
    return TBI_RE.sub(lambda m: f'<span style="white-space:nowrap">{TBI_CHIP}{m[1]}</span>' if m[1] else TBI_CHIP, s)


def fmt(s):
    """Escape, then `code`, then **bold**. Gap numbers are not linked: status lives in Gaps (v4 rule)."""
    s = html.escape(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    return tbi(re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", s))


def tfmt(s):
    return fmt(target_only(s))


STATUS_JSON = os.path.join(os.path.dirname(os.path.abspath(__file__)), "status_data.json")
P_RE = re.compile(r"\bP(\d+)\b")


def status_text(st):
    """{'demo': (code, note), 'production': ...} -> one honest status string."""
    def one(c):
        return f'{ST[c[0]][0]} {ST[c[0]][1]}' + (f" ({c[1]})" if c[1] else "")
    if st["demo"] == st["production"]:
        return one(st["demo"])
    return "; ".join(f"{lab}: {one(st[p])}" for p, lab in PROFILES)


def export_status(view, records):
    """Write this view's records into status_data.json for the Gaps tab, keeping other views' records."""
    try:
        old = json.load(open(STATUS_JSON, encoding="utf-8"))
    except FileNotFoundError:
        old = []
    out = [r for r in old if r.get("view") != view] + records
    order = ["journeys", "onboarding", "capabilities"]
    out.sort(key=lambda r: order.index(r["view"]) if r["view"] in order else 9)
    with open(STATUS_JSON, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("wrote", STATUS_JSON, len(records), "records for", view)


def step_record(view, persona, journey, s):
    """One Gaps record for a journey step, from today's facts before they are stripped from the view."""
    diff = s["diff"]
    today = [s["behind"]] if s.get("blbl") == "Today" else []
    today += [f"Screen: {s['screen']}", f"Evidence: {s['evidence']}"] + list(s.get("pains", []))
    today += [f"Demo vs prod: {diff['same']}"] if "same" in diff else [f"{lab}: {diff[p]}" for p, lab in PROFILES if diff.get(p)]
    today += [f"Stop ({p}): {m}" for p, m in s.get("stop", {}).items()] + [f"Hand-off note: {x}" for x in s.get("handoff") or []]
    if s.get("place"):
        today.append(f"Placement: {s['place']}")
    if s.get("bound"):
        today.append(BOUND_TODAY)
    if s.get("agent"):
        today.append("Agent: today the Console assistant makes proposals at `/v1/assistant/proposals` (`main.py:905`); this agent is target P9.")
    if s.get("refs"):
        today.append(f"Evidence in code: {s['refs']}")
    texts = today + [s["action"], s.get("target", ""), *diff.values(), (s.get("hook") or {}).get("text", "")]
    tg = sorted({int(n) for t in texts for n in P_RE.findall(t or "")} | ({9} if s.get("agent") else set()) | ({10} if s.get("bound") else set()))
    return dict(view=view, persona=persona, journey=journey, step=s["title"], status=status_text(s["status"]),
                today=" · ".join(t for t in today if t), gaps=gap_nums(*texts), targets=[f"P{n}" for n in tg]
                + ([s["target"]] if s.get("target") else []))


def chip(code, note=""):
    ico, lab = ST[code]
    return f'<span class="chip {code}">{ico} {html.escape(note or lab)}</span>'


def first(s):
    """The first sentence, for the selection panel (the rest is in the drawer). A break inside brackets does not count."""
    for m in re.finditer(r"(?<=[.:])\s+(?=[A-Z`(])", s):
        if s.count("(", 0, m.start()) == s.count(")", 0, m.start()):
            return s[:m.start()]
    return s


def merge(bs, **kw):
    """Merge today's facts from older stage dicts `bs` into one stage; kw are the new stage's fields.
    `today` and `pre` are prepended to the merged 'Today' text. Nothing from bs is dropped."""
    multi = len(bs) > 1
    pre, today = kw.pop("pre", ""), kw.pop("today", None)
    d = dict(blbl="Today")
    d["behind"] = " ".join(([pre] if pre else []) + ([today] if today else [])
                           + [(f"**{b['title']}:** " if multi else "") + f"{b['action']} {b['behind']}" for b in bs])
    d["screen"] = " · ".join(b["screen"] for b in bs) or kw.pop("screen", "No screen today.")
    d["evidence"] = " ".join(b["evidence"] for b in bs) or kw.pop("evidence", "None today.")
    if bs and all("same" in b["diff"] for b in bs):
        d["diff"] = {"same": " ".join(b["diff"]["same"] for b in bs)}
    elif bs:
        d["diff"] = {p: " ".join(b["diff"].get(p, b["diff"].get("same", "")) for b in bs) for p in ("demo", "production")}
    else:
        d["diff"] = kw.pop("diff", {"same": "Same in both profiles."})
    d["pains"] = [x for b in bs for x in b.get("pains", [])] + kw.pop("pains", [])
    d["handoff"] = [x for b in bs for x in b.get("handoff", [])]
    d["infra"] = [r for b in bs for r in b.get("infra", [])] + kw.pop("infra", [])
    d["refs"] = "; ".join([b["refs"] for b in bs if b.get("refs")] + ([kw.pop("refs")] if "refs" in kw else []))
    d["ax"] = list(dict.fromkeys(a for b in bs for a in b.get("ax", []))) + kw.pop("ax", [])
    tg = [b["target"] for b in bs if b.get("target")] + ([kw.pop("target")] if "target" in kw else [])
    if tg:
        d["target"] = " ".join(tg)
    for b in bs:
        for k in ("hook", "place", "stop"):
            if b.get(k) and k not in d and k not in kw:
                d[k] = b[k]
    d.update(kw)
    return d


def css(P):
    return """
.P-root{--P-lw:136px}
.P-root section.P-j{padding:0;border:0}
.P-root h2.P-jh{margin:0 0 2px;font-size:20px}
.P-root .lede{margin:0 0 12px;color:var(--mu);font-size:14px;max-width:760px}
.P-root .subtabs{display:flex;flex-wrap:wrap;gap:0;border-bottom:1px solid var(--bd);margin:0 0 16px;padding:0;list-style:none}
.P-root .subtabs button{font:inherit;font-size:13px;padding:6px 14px;border:0;border-bottom:3px solid transparent;background:none;cursor:pointer;color:var(--mu);margin-bottom:-1px}
.P-root .subtabs button[aria-selected=true]{color:var(--tx);font-weight:700;border-bottom-color:#0972d3}
.P-root .subtabs button:focus-visible{outline:3px solid #0972d3;outline-offset:-3px}
.P-meta{display:flex;flex-wrap:wrap;gap:6px 14px;align-items:center;font-size:13px;color:var(--mu);margin:0 0 12px}
.P-meta .sep{color:#d5dbdb}
.P-tally{white-space:nowrap}
.P-ctl{margin-left:auto;display:flex;gap:6px;align-items:center}
.P-btn{font:inherit;font-size:13px;padding:5px 12px;border:1px solid var(--bd);border-radius:6px;background:#fff;cursor:pointer;color:var(--tx)}
.P-btn:hover{border-color:#0972d3;color:#034b8c}
.P-btn.go{background:#0972d3;border-color:#0972d3;color:#fff;font-weight:700}
.P-btn.go:hover{background:#034b8c;color:#fff}
.P-btn:focus-visible,.P-link:focus-visible,.P-hc:focus-visible{outline:3px solid #0972d3;outline-offset:2px}
.P-btn[aria-pressed=true]{background:#232f3e;color:#fff;border-color:#232f3e}
.P-link{font:inherit;font-size:13px;border:0;background:none;padding:0;color:#0972d3;cursor:pointer;font-weight:600}
.P-link:hover{text-decoration:underline;text-underline-offset:3px}
.P-pos{font-size:13px;color:var(--mu);min-width:4.5em;font-variant-numeric:tabular-nums}
.P-flow{display:flex;align-items:center;gap:12px;margin:0 0 12px}
.P-flow>.P-scroll{flex:1 1 auto;min-width:0;margin:0}
.P-hc{flex:0 0 150px;font:inherit;font-size:12px;line-height:1.35;text-align:left;border:1px dashed #9ba7b6;border-radius:8px;background:#fff;padding:7px 10px;color:var(--mu);cursor:pointer}
.P-hc b{display:block;color:var(--tx);font-weight:600;font-size:13px}
.P-hc .sw{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:5px;vertical-align:0}
.P-hc.out{text-align:right}
.P-hc[disabled]{cursor:default}
.P-hc:not([disabled]):hover{border-color:#0972d3;border-style:solid;color:#034b8c}
.P-scroll{overflow-x:auto;border:1px solid #e9ebed;border-radius:8px;/* scroll cue: a right-edge shade that the local white cover hides once scrolled to the end */background:linear-gradient(270deg,#fff 40%,rgba(255,255,255,0)) 100% 0/32px 100% no-repeat local,linear-gradient(270deg,rgba(0,7,22,.14),rgba(0,7,22,0)) 100% 0/16px 100% no-repeat scroll,#fff;position:relative;margin-bottom:12px;scrollbar-width:thin;scrollbar-color:#c6ccd2 transparent}
.P-map{display:grid;position:relative;min-width:min-content;padding:6px 0 8px}
.P-ph{grid-row:1;text-align:left;font-size:12px;font-weight:600;color:var(--mu);border-left:1px solid #e9ebed;margin:6px 0 2px;padding:0 10px}
.P-band{grid-column:1/-1;border-top:1px solid #f2f3f3;z-index:0}
.P-lane{grid-column:1;position:sticky;left:0;z-index:4;display:flex;align-items:center;gap:8px;padding:0 12px;font-size:12px;font-weight:600;color:var(--mu);background:#fff}
.P-lane .sw{width:3px;height:16px;border-radius:2px;flex:none}
.P-lane.cur{color:var(--tx);font-weight:700}
.P-svg{position:absolute;left:0;top:0;pointer-events:none;z-index:1;overflow:visible}
.P-svg path{fill:none;stroke:#d5dbdb;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
.P-svg path.done{stroke:#5f6b7a}
.P-svg path.ho{stroke-dasharray:5 5}
.P-svg path.blk{stroke:#d13212;stroke-dasharray:2 5;opacity:.55}
.P-node{z-index:2;align-self:start;justify-self:center;display:flex;flex-direction:column;align-items:center;gap:6px;font:inherit;background:none;border:0;padding:6px 2px;cursor:pointer;width:100%;max-width:104px;color:var(--tx);border-radius:8px}
.P-node:hover .P-dot{box-shadow:0 0 0 4px #f2f8fd}
.P-node:focus-visible{outline:3px solid #0972d3;outline-offset:1px}
.P-dot{width:26px;height:26px;border-radius:50%;background:#fff;border:2px solid var(--lc);color:var(--lc);display:grid;place-items:center;font-weight:700;font-size:11px;position:relative;transition:transform .25s cubic-bezier(.16,1,.3,1)}
.P-sd{display:inline-block;width:8px;height:8px;border-radius:50%;vertical-align:0;margin-right:4px;background:#8d99a8}
.P-sd.ok{background:#037f0c}.P-sd.part{background:#d49b00}.P-sd.lack{background:#d13212}.P-sd.tgt{background:#0972d3}.P-sd.na{background:#fff;box-shadow:inset 0 0 0 1px #8d99a8}
.P-dot .P-sd{position:absolute;right:-4px;bottom:-2px;margin:0;width:8px;height:8px;box-shadow:0 0 0 2px #fff}
.P-dot .P-sd.na{box-shadow:0 0 0 2px #fff,inset 0 0 0 1px #8d99a8}
.P-node.done .P-dot{background:var(--lc);color:#fff}
.P-node[aria-expanded=true] .P-dot{transform:scale(1.2);background:var(--lc);color:#fff;box-shadow:0 0 0 3px #fff,0 0 0 5px #0972d3}
.P-nt{font-size:12px;line-height:1.25;text-align:center;color:var(--mu);text-wrap:balance}
.P-node.done .P-nt{color:var(--tx)}
.P-node[aria-expanded=true] .P-nt{font-weight:700;color:var(--tx)}
.P-stop{font-size:10px;font-weight:700;color:#d13212;letter-spacing:.04em}
.P-ho{align-self:start;justify-self:center;z-index:2;font-size:11px;line-height:1.3;color:var(--mu);border-radius:10px;padding:2px 8px;margin:4px 2px;text-align:center;max-width:180px;transition:background .3s,color .3s}
.P-ho::before{content:"⇢ ";color:#8d99a8}
.P-ho.flash{background:#f2f8fd;color:#034b8c;font-weight:700}
.P-hof{display:none}
.P-map.althl .P-node:not(.inalt){opacity:.3}
.P-map.althl .P-node.inalt .P-dot{box-shadow:0 0 0 3px #fff,0 0 0 5px #0972d3}
.P-alt{display:flex;flex-wrap:wrap;align-items:center;gap:8px 12px;margin:-4px 0 12px;font-size:13px}
.P-panel{border:1px solid #e9ebed;border-radius:8px;padding:14px 20px 14px;background:#fff;max-width:900px;box-shadow:0 1px 3px rgba(0,7,22,.06)}
.P-ph3{display:flex;flex-wrap:wrap;gap:6px 12px;align-items:center;margin:0 0 8px}
.P-ph3 h3{margin:0;font-size:16px;line-height:1.3}
.P-ph3 .n{display:inline-grid;place-items:center;width:22px;height:22px;border-radius:50%;background:var(--lc);color:#fff;font-size:11px;font-weight:700;margin-right:8px;vertical-align:1px}
.P-gaps{font-size:12px;color:var(--mu);display:inline-flex;gap:4px;align-items:center;flex-wrap:wrap}
.P-vo{font-size:12px;color:var(--mu);border:1px solid #d5dbdb;border-radius:10px;padding:0 8px}
.P-bound{font-size:12px;font-weight:600;color:#8a3f06;border:1px solid #e6bc90;border-radius:10px;padding:0 8px}
.P-panel p{margin:0 0 6px;font-size:14px;max-width:75ch}
.P-panel p b.k{font-weight:600;color:var(--mu);margin-right:6px}
.P-agent{color:#4b2e83}
.P-agent .k{color:#6741ae!important}
.P-nextbar{display:flex;flex-wrap:wrap;gap:8px 16px;align-items:center;justify-content:space-between;border-top:1px solid #f2f3f3;margin-top:10px;padding-top:10px;font-size:13px}
.P-nextbar .P-hout{color:#034b8c}
.P-nextbar .P-hout.stop{color:#a50e0e}
.P-root .drawer-src:not([hidden]){border:1px solid #d5dbdb;border-radius:8px;padding:12px 16px;margin:10px 0 0;background:#fafbfb;max-width:900px}
.P-dx{font-size:14px}.P-dx p{margin:0 0 8px}.P-dx ul{margin:0 0 8px;padding-left:18px}.P-dx li{margin:4px 0}
.P-dx .k{font-weight:700;color:var(--mu);margin-right:6px}
.P-dx code,.P-panel code,.P-hc code{overflow-wrap:anywhere}
.P-dx .agent{border:1px dashed #b4a1d6;border-radius:6px;padding:8px 12px;background:#faf8fd}
.P-cph{display:none;font-size:13px;color:var(--mu);margin:12px 0 4px}
.P-root .xgap,.P-dx .xgap{font-weight:700;background:#fff5f5;border-radius:8px;padding:0 5px;text-decoration:none;color:#a50e0e}
.P-root .xgap:hover,.P-root .xgap:focus-visible,.P-dx .xgap:hover,.P-dx .xgap:focus-visible{background:#a50e0e;color:#fff}
.P-it{width:100%;border-collapse:collapse;font-size:13px}
.P-it th,.P-it td{text-align:left;border-top:1px solid #eaeded;padding:4px 6px;vertical-align:top}
.P-it th{font-size:12px;color:var(--mu);border-top:0;background:none;font-weight:700}
.P-tier{font-size:11px;font-weight:700;border-radius:3px;padding:0 5px;white-space:nowrap;border:1px solid}
.P-tier.permanent{background:#232f3e;color:#fff;border-color:#232f3e}.P-tier.optional{background:#fff;color:#232f3e;border-color:#232f3e}
.P-tier.temporary{background:#fff;color:#8a3f06;border-color:#e6bc90;border-style:dashed}.P-tier.use-case{background:#e6f2f2;color:#006b70;border-color:#7fb5b7}
.P-foot{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-top:8px;font-size:13px}
.P-ax{font:inherit;font-size:13px;padding:5px 10px;border:1px solid #0972d3;color:#0972d3;background:#fff;border-radius:6px;cursor:pointer}
.P-ax:hover,.P-ax:focus-visible{background:#0972d3;color:#fff}
.P-refs{font-size:13px;color:var(--mu)}
html[data-profile=demo] [data-p=production],html[data-profile=production] [data-p=demo]{display:none}
html:not([data-profile]) [data-p=production]{display:none}
html[data-profile=demo] .P-it [data-p=production],html[data-profile=production] .P-it [data-p=demo]{display:block;font-size:11px;color:var(--mu)}
html[data-profile=demo] .P-map [data-unreached~=demo],html[data-profile=production] .P-map [data-unreached~=production]{opacity:.5}
.P-it [data-p]::before{content:attr(data-pl) ": ";font-weight:600}
.P-sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
@media (max-width:700px){.P-btn{min-width:40px}.P-root{--P-lw:92px}.P-lane{padding:0 6px}.P-ctl{margin-left:0}
 .P-flow{flex-wrap:wrap;gap:8px}.P-flow>.P-scroll{flex-basis:100%;order:2}.P-hc{flex:1 1 40%;order:1}.P-hc.out{order:3;text-align:left}
 .P-panel{padding:12px 14px}}
@media (prefers-reduced-motion:reduce){.P-dot,.P-ho{transition:none}}
@media print{.P-ctl,.P-alt button,.P-root .subtabs,[data-drawer]{display:none!important}
 .P-root [data-persona][hidden],.P-root .aigp-off,.P-j[hidden],.P-panel[hidden],.P-cp[hidden]{display:block!important}.P-cph{display:block}.P-scroll{overflow:visible;border:0}
 .P-j{break-before:page}.P-panel{break-inside:avoid;max-width:none;box-shadow:none}
 .P-j[data-dup] .P-details{display:none}.P-hof{display:inline}.P-ho{max-width:none}
 html [data-p]{display:block!important;opacity:1!important}
 html .chip[data-p],html .P-sd[data-p],html .P-stop[data-p],html span[data-p]{display:inline-block!important}}
""".replace("P-", P + "-") + TBI_CSS + "\n"


JS = r"""
(function(){
var P='__P__', root=document.getElementById(P+'-root'); if(!root) return;
var RM=window.matchMedia&&matchMedia('(prefers-reduced-motion: reduce)').matches;
var prof=function(){return (window.AIGP&&AIGP.profile&&AIGP.profile.get())||document.documentElement.dataset.profile||'demo';};
var J={};
function center(el,map){var r=el.getBoundingClientRect(),m=map.getBoundingClientRect();return [r.left-m.left+r.width/2,r.top-m.top+r.height/2];}
function elbow(a,b){if(Math.abs(a[1]-b[1])<2) return [a,b]; var mx=(a[0]+b[0])/2; return [a,[mx,a[1]],[mx,b[1]],b];}
function setup(sec){
  var map=sec.querySelector('.'+P+'-map'), svg=map.querySelector('svg');
  var nodes=[].slice.call(map.querySelectorAll('.'+P+'-node')), scroll=sec.querySelector('.'+P+'-scroll');
  var panels=nodes.map(function(n){return document.getElementById(n.getAttribute('aria-controls'));});
  var pos=sec.querySelector('.'+P+'-pos'), play=sec.querySelector('.'+P+'-play');
  var st={i:0,timer:null};
  function stopAt(i){return (nodes[i].dataset.stop||'').split(' ').indexOf(prof())>=0;}
  function firstStop(){for(var k=0;k<nodes.length;k++) if(stopAt(k)) return k; return -1;}
  function draw(){
    if(!map.offsetWidth) return;
    svg.setAttribute('width',map.scrollWidth); svg.setAttribute('height',map.scrollHeight);
    var c=nodes.map(function(n){return center(n.querySelector('.'+P+'-dot'),map);}), fs=firstStop(), h='';
    for(var k=0;k<c.length-1;k++){
      var pts=elbow(c[k],c[k+1]), cls=(fs>=0&&k>=fs)?'blk':(nodes[k].dataset.lane!==nodes[k+1].dataset.lane?'ho':(k<st.i?'done':''));
      h+='<path class="'+cls+'" d="M'+pts.map(function(p){return p[0].toFixed(1)+' '+p[1].toFixed(1);}).join(' L')+'"/>';
    }
    svg.innerHTML=h;
  }
  function select(i,o){
    o=o||{}; var from=st.i; st.i=i;
    nodes.forEach(function(n,k){var on=k===i;n.setAttribute('aria-expanded',on?'true':'false');n.tabIndex=on?0:-1;n.classList.toggle('done',k<i);panels[k].hidden=!on;});
    [].forEach.call(map.querySelectorAll('.'+P+'-ho'),function(b){b.classList.toggle('flash',b.dataset.to===nodes[i].dataset.sid&&b.dataset.from===nodes[from].dataset.sid);});
    [].forEach.call(map.querySelectorAll('.'+P+'-lane[data-lane]'),function(l){l.classList.toggle('cur',l.dataset.lane===nodes[i].dataset.lane);});
    draw();
    var n=nodes[i]; if(scroll.scrollWidth>scroll.clientWidth) scroll.scrollTo({left:Math.max(0,n.offsetLeft-scroll.clientWidth/2+n.offsetWidth/2),behavior:RM?'auto':'smooth'});
    if(pos) pos.textContent=(i+1)+' of '+nodes.length+(stopAt(i)?' · '+n.dataset.stopmsg:'');
    if(o.focus) n.focus();
    if(o.reveal){var r=panels[i].getBoundingClientRect();if(r.top>innerHeight-120)panels[i].scrollIntoView({block:'nearest',behavior:RM?'auto':'smooth'});}
  }
  function halt(){if(st.timer){clearTimeout(st.timer);st.timer=null;} if(play){play.setAttribute('aria-pressed','false');play.textContent='▶ Play';}}
  function tick(){
    if(stopAt(st.i)){halt(); if(pos) pos.textContent='Stopped at '+(st.i+1)+': '+nodes[st.i].dataset.stopmsg; return;}
    if(st.i>=nodes.length-1){halt(); if(pos) pos.textContent='Done · '+nodes.length+' steps'; return;}
    var ho=nodes[st.i].dataset.lane!==nodes[st.i+1].dataset.lane;
    select(st.i+1,{}); st.timer=setTimeout(tick,ho?4200:3000);
  }
  if(play) play.addEventListener('click',function(){
    if(st.timer){halt();return;}
    play.setAttribute('aria-pressed','true'); play.textContent='❚❚ Pause';
    if(st.i>=nodes.length-1||stopAt(st.i)) select(0,{}); st.timer=setTimeout(tick,1400);
  });
  sec.querySelector('.'+P+'-prev').addEventListener('click',function(){halt();if(st.i>0)select(st.i-1,{});});
  sec.querySelector('.'+P+'-next').addEventListener('click',function(){halt();if(st.i<nodes.length-1)select(st.i+1,{});});
  nodes.forEach(function(n,k){
    n.addEventListener('click',function(){halt();select(k,{reveal:true});});
    n.addEventListener('keydown',function(e){var j=k;
      if(e.key==='ArrowRight'||e.key==='ArrowDown')j=Math.min(k+1,nodes.length-1);else if(e.key==='ArrowLeft'||e.key==='ArrowUp')j=Math.max(k-1,0);
      else if(e.key==='Home')j=0;else if(e.key==='End')j=nodes.length-1;else if(e.key==='Escape'){halt();return;}else return;
      e.preventDefault();halt();select(j,{focus:true});});
  });
  sec.addEventListener('click',function(e){var g=e.target.closest('[data-stage]');if(!g)return;halt();select(+g.dataset.stage,{reveal:true,focus:true});});
  var alt=sec.querySelector('.'+P+'-altbtn');
  if(alt) alt.addEventListener('click',function(){var on=alt.getAttribute('aria-pressed')!=='true';alt.setAttribute('aria-pressed',on?'true':'false');map.classList.toggle('althl',on);});
  if(window.ResizeObserver) new ResizeObserver(draw).observe(map); else window.addEventListener('resize',draw);
  st.draw=draw; st.halt=halt; select(0,{}); return st;
}
[].forEach.call(root.querySelectorAll('.'+P+'-j'),function(s){J[s.id]=setup(s);});
function each(f){Object.keys(J).forEach(function(k){f(J[k],document.getElementById(k));});}
function refresh(){each(function(j,s){if(!s.offsetParent)j.halt();else setTimeout(j.draw,0);});}
function tablist(list){
  var tabs=[].slice.call(list.querySelectorAll('[role=tab]'));
  function show(t){tabs.forEach(function(b){var on=b===t;b.setAttribute('aria-selected',on?'true':'false');b.tabIndex=on?0:-1;
    document.getElementById(b.getAttribute('aria-controls')).hidden=!on;}); refresh();}
  tabs.forEach(function(b,i){b.addEventListener('click',function(){show(b);});
    b.addEventListener('keydown',function(e){var j=i;if(e.key==='ArrowRight')j=(i+1)%tabs.length;else if(e.key==='ArrowLeft')j=(i-1+tabs.length)%tabs.length;else if(e.key==='Home')j=0;else if(e.key==='End')j=tabs.length-1;else return;e.preventDefault();tabs[j].focus();show(tabs[j]);});});
}
[].forEach.call(root.querySelectorAll('.subtabs[role=tablist]'),tablist);
// persona blocks and sub-journeys follow AIGP.persona (the shell owns both switches); 'admin' and the first sub-journey without it
var blocks=[].slice.call(root.querySelectorAll('[data-persona]'));
function showP(p,sj){
  if(blocks.length){
    if(!blocks.some(function(b){return b.dataset.persona===p;})) p='admin';
    blocks.forEach(function(b){b.hidden=b.dataset.persona!==p;
      var js=[].slice.call(b.querySelectorAll('[data-subjourney]'));
      js.forEach(function(x,k){x.hidden=sj?x.dataset.subjourney.split(' ').indexOf(sj)<0:k>0;});});
  }
  refresh();
}
function cur(){var e=window.AIGP&&AIGP.persona;return [(e&&e.get())||'admin',(e&&e.sub&&e.sub())||''];}
document.addEventListener('aigp:persona',function(e){var d=e.detail||{};showP(d.persona||'admin',d.sub||'');});
document.addEventListener('aigp:subjourney',function(e){var d=e.detail||{};showP(d.persona||cur()[0],d.sub||'');});
showP.apply(null,cur());
document.addEventListener('aigp:profile',function(){each(function(j){j.draw();});});
root.addEventListener('click',function(e){
  var g=e.target.closest('[data-goto]');
  if(g){if(window.AIGP&&AIGP.persona)AIGP.persona.set(g.dataset.goto);else showP(g.dataset.goto,'');return;}
  var o=e.target.closest('[data-open-tab]');if(o&&window.AIGP){e.preventDefault();AIGP.openTab(o.dataset.openTab);return;}
  // preview fallback: without the shell drawer, open the drawer source inline
  var d=e.target.closest('[data-drawer]');if(!d||(window.AIGP&&AIGP.drawer))return;
  var src=document.getElementById(d.dataset.drawer);if(!src)return;
  src.hidden=!src.hidden;d.setAttribute('aria-expanded',src.hidden?'false':'true');if(!src.hidden)src.scrollIntoView({block:'nearest'});
});
var panel=root.closest('[role=tabpanel]');
if(panel&&window.MutationObserver) new MutationObserver(refresh).observe(panel,{attributes:true,attributeFilter:['hidden']});
})();
"""

GAP_RE = re.compile(r"\bgaps? (\d+(?:(?:, | and |–)\d+)*)")


def gap_nums(*texts):
    out = set()
    for t in texts:
        for m in GAP_RE.finditer(t or ""):
            for a, b in re.findall(r"(\d+)(?:–(\d+))?", m.group(1)):
                out.update(range(int(a), int(b or a) + 1))
    return sorted(out)


def sd(P, code):
    return f'<span class="{P}-sd {code}" aria-hidden="true"></span>'


def render(P, view, blocks, stages, lanes, title=None, lede=None):
    """blocks: [(persona id or None, switch label or None, [journey, ...])].
    journey: id, label (switch), title (h2), lede, lanes, focus, phases[(label,[sid],plane?)], handoffs{(a,b):text},
    entry/exit (lane code or None, short, full), start, persona{outcome{demo,production}|{same}, notes[]}, source, alt, dup."""
    out = [f"<style>{css(P)}</style>", f'<div class="view {P}-root" data-view="{view}" id="{P}-root">']
    if title:
        out.append(f"<h2>{html.escape(title)}</h2>" + (f'<p class="lede">{lede}</p>' if lede else ""))
    recs = []
    for persona, label, journeys in blocks:
        for j in journeys:
            if not j.get("dup"):
                recs += [step_record(view, lanes[stages[sid]["lane"]][0], j.get("title") or j["label"], stages[sid])
                         for _, ss, *_ in j["phases"] for sid in ss]
        bid = f"{P}-p-{persona or 'all'}"
        out.append(f'<div class="{P}-pb" id="{bid}"' + (f' data-persona="{persona}"' if persona else "") + ">")
        for k, j in enumerate(journeys):
            out.append(journey(P, j, stages, lanes, len(journeys) > 1, k, bool(title)))
        out.append("</div>")
    out.append("</div>")
    out.append("<script>" + JS.replace("__P__", P) + "</script>")
    export_status(view, recs)
    return "\n".join(out)


def hchip(P, end, lanes, cls):
    code, short, full = end
    who = lanes[code][0] if code in lanes else ""
    sw = f'<span class="sw" style="background:{lanes[code][1]}"></span>' if who else ""
    lab = (f"from {who}" if cls == "in" else f"to {who}") if who else ("Starts here" if cls == "in" else "Ends here")
    lab = "" if not who and short.startswith("from ") else lab  # the short text already says where it starts
    goto = f' data-goto="{PERSONA_OF[code]}"' if code in PERSONA_OF else " disabled"
    full = target_only(full)
    tip = html.escape(re.sub("[`*]", "", full))
    return (f'<button type="button" class="{P}-hc {cls}"{goto} title="{tip}" aria-label="{"Hand-off in" if cls == "in" else "Hand-off out"}: {tip}">'
            f'{"⇢ " if cls == "in" else ""}{sw}{html.escape(lab)}{" ⇢" if cls == "out" else ""}<b>{tfmt(short)}</b></button>')


def journey(P, j, stages, lanes, multi, k, titled):
    jid = j["id"]
    seq = [s for _, ss, *_ in j["phases"] for s in ss]
    lane_ids = j["lanes"]
    single = len(lane_ids) == 1
    row = {l: i + 2 for i, l in enumerate(lane_ids)}  # noqa: E741
    ho_row = len(lane_ids) + 2
    attrs = f' data-subjourney="{j["sj"]}"' if j.get("sj") else ""  # space-separated: a journey can answer several sub-journey codes
    o = [f'<section class="{P}-j" id="{P}-j-{jid}"{attrs}{" data-dup" if j.get("dup") else ""} aria-label="{html.escape(j.get("title") or j["label"])}">']
    if j.get("title"):
        o.append(f'<{"h3" if titled else "h2"} class="{P}-jh">{html.escape(j["title"])}</{"h3" if titled else "h2"}>')
    if j.get("lede"):
        o.append(f'<p class="lede">{j["lede"]}</p>')
    # one meta line: start, journey details, play controls (no status counts: v4 rule)
    tally = f'<span class="{P}-tally">{len(seq)} steps</span>'
    about = f"{P}-about-{jid}"
    o.append(f'<div class="{P}-meta">' + (f'<span>Starts at {tfmt(j["start"])}</span><span class="sep" aria-hidden="true">·</span>' if j.get("start") else "")
             + tally + f'<button type="button" class="{P}-link" data-drawer="{about}">About this journey</button>'
             f'<span class="{P}-ctl"><button type="button" class="{P}-btn {P}-play" aria-pressed="false">▶ Play</button>'
             f'<button type="button" class="{P}-btn {P}-prev" aria-label="Previous step">◀</button>'
             f'<button type="button" class="{P}-btn {P}-next" aria-label="Next step">▶</button>'
             f'<span class="{P}-pos" role="status" aria-live="polite"></span></span></div>')
    o.append(about_src(P, j, about, lanes))
    # hand-offs: chips at the rail ends (one lane) or a hand-off row (multi-lane)
    hos, hand_in, hand_out = [], {}, {}
    entry, exit_ = j.get("entry"), j.get("exit")
    if entry:
        hand_in.setdefault(seq[0], []).append(("Receives", entry[2]))
    for i in range(len(seq) - 1):
        a, b = seq[i], seq[i + 1]
        if stages[a]["lane"] != stages[b]["lane"] and j["handoffs"].get((a, b)):
            t = j["handoffs"][(a, b)]
            hos.append((i + 2 - single, 2, t.split(" → ")[0], t, a, b))
            hand_in.setdefault(b, []).append((f"From {lanes[stages[a]['lane']][0]}", t))
            hand_out[a] = (lanes[stages[b]["lane"]][0], t)
    if exit_:
        hand_out[seq[-1]] = (lanes[exit_[0]][0] if exit_[0] in lanes else "", exit_[2])
    ends, placed = [], []
    for h in hos:
        r = next((q for q, e in enumerate(ends) if e <= h[0]), None)
        if r is None:
            ends.append(0)
            r = len(ends) - 1
        ends[r] = h[0] + h[1]
        placed.append((r, h))
    if single:
        cols = f"repeat({len(seq)}, minmax(76px, 1fr))"
        rows = "auto"
    else:
        cols = f"var(--{P}-lw) repeat({len(seq)}, minmax(80px, 1fr))"  # 80px: the 18-step loop fits at 1680
        rows = "auto " + " ".join("64px" for _ in lane_ids) + " auto" * max(1, len(ends))
    o.append(f'<div class="{P}-flow">' + (hchip(P, entry, lanes, "in") if single and entry else ""))
    o.append(f'<div class="{P}-scroll"><div class="{P}-map" style="grid-template-columns:{cols};grid-template-rows:{rows}">')
    o.append(f'<svg class="{P}-svg" aria-hidden="true"></svg>')
    if not single:
        o.append(f'<div class="{P}-lane" style="grid-row:1;border:0"></div>')
        col = 2
        for label, ss, *_ in j["phases"]:
            o.append(f'<div class="{P}-ph" style="grid-column:{col}/span {len(ss)}">{html.escape(label)}</div>')
            col += len(ss)
        for i, l in enumerate(lane_ids):  # noqa: E741
            name, colr = lanes[l]
            o.append(f'<div class="{P}-band" style="grid-row:{row[l]}"></div>')
            o.append(f'<div class="{P}-lane" data-lane="{l}" style="grid-row:{row[l]}"><span class="sw" style="background:{colr}"></span>{html.escape(name)}</div>')
        o.append(f'<div class="{P}-lane" style="grid-row:{ho_row}/span {max(1, len(ends))};font-weight:400">Hand-offs</div>')
    for i, sid in enumerate(seq):
        s = stages[sid]
        name, colr = lanes[s["lane"]]
        grow = 1 if single else row[s["lane"]]
        o.append(f'<button type="button" class="{P}-node" style="grid-row:{grow};grid-column:{i + 1 + (not single)};--lc:{colr}" '
                 f'id="{P}-n-{jid}-{sid}" aria-controls="{P}-d-{jid}-{sid}" aria-expanded="false" tabindex="-1" '
                 f'data-sid="{sid}" data-lane="{s["lane"]}"'
                 + f'><span class="{P}-dot">{i + 1}</span><span class="{P}-nt">{html.escape(s["title"])}</span>'
                 + ("" if single else f'<span class="{P}-sr">, {html.escape(name)}.</span>') + '</button>')  # one-lane journeys: the heading already names the persona
    for r, (c, sp, lab, txt, a, b) in placed:
        txt = target_only(txt)
        o.append(f'<div class="{P}-ho" style="grid-row:{ho_row + r};grid-column:{c}/span {sp}" data-from="{a}" data-to="{b}" title="{html.escape(re.sub("[`*]", "", txt))}">{tfmt(lab)}<span class="{P}-hof">: {fmt(txt)}</span></div>')
    o.append("</div></div>" + (hchip(P, exit_, lanes, "out") if single and exit_ else "") + "</div>")
    o.append(f'<div class="{P}-details">')
    for i, sid in enumerate(seq):
        nxt = stages[seq[i + 1]] if i + 1 < len(seq) else None
        o.append(step(P, jid, sid, stages[sid], lanes, i, hand_in.get(sid, []), nxt, hand_out.get(sid)))
    o.append("</div></section>")
    return "\n".join(o)


def about_src(P, j, did, lanes):
    pr = j.get("persona", {})
    det = []
    oc = pr.get("outcome", {})
    if "same" in oc:
        det.append(f'<p><span class="k">Outcome</span>{tfmt(oc["same"])}</p>')
    else:
        det += [f'<p><span class="k">{lab} outcome</span>{tfmt(oc[p])}</p>' for p, lab in PROFILES if p in oc]
    for key, lab in (("entry", "Receives"), ("exit", "Hands on")):
        if j.get(key):
            det.append(f'<p><span class="k">{lab}</span>{tfmt(j[key][2])}</p>')
    who = "Each persona" if len(j["lanes"]) > 1 else f'The {lanes[j["lanes"][0]][0]}'
    det.append(f'<p class="agent"><span class="k">Assistant</span>{html.escape(who)} has its own Assistant: {html.escape(ASSISTANT)}</p>')
    notes = [target_only(n) for n in pr.get("notes", [])]
    if any(notes):
        det.append("<ul>" + "".join(f"<li>{fmt(n)}</li>" for n in notes if n) + "</ul>")
    if j.get("source"):
        det.append(f'<p class="{P}-refs">{j["source"]}</p>')
    return f'<div class="drawer-src" id="{did}" data-title="About: {html.escape(j.get("title") or j["label"])}" hidden><div class="{P}-dx">{"".join(det)}</div></div>'


def aigp_does(s):
    """What AIGP does in the target: the step's own `aigp` text, else the target, else a non-today `behind`."""
    if s.get("aigp"):
        return s["aigp"]
    if s.get("target"):
        return target_only(s["target"])
    return "" if s.get("blbl") == "Today" else target_only(s["behind"])


def step(P, jid, sid, s, lanes, i, hand_in, nxt=None, hand_out=None):
    """Layer 2 (selection panel, 60 words or fewer) and layer 3 (Step details drawer source). Target only (v4 rule)."""
    name, colr = lanes[s["lane"]]
    cid = f"{P}-d-{jid}-{sid}"
    xid = f"{cid}-x"
    tags = (f'<span class="{P}-bound">Bound by the bundles</span>' if s.get("bound") else "") + (f'<span class="{P}-vo">{html.escape(s["vo"])}</span>' if s.get("vo") else "")
    ed = aigp_does(s)
    o = [f'<article class="{P}-panel" id="{cid}" style="--lc:{colr}" aria-labelledby="{P}-h-{jid}-{sid}"{" hidden" if i else ""}>',
         f'<div class="{P}-ph3"><h3 id="{P}-h-{jid}-{sid}"><span class="n" aria-hidden="true">{i + 1}</span>{html.escape(s["title"])}</h3>{tags}</div>',
         f'<p><b class="k">{html.escape(name)} does</b>{fmt(first(s["action"]))}</p>']
    if ed:
        o.append(f'<p><b class="k">AIGP does</b>{fmt(first(ed))}</p>')
    if s.get("aws"):
        o.append(f'<p><b class="k">AWS</b>{fmt(s["aws"])}</p>')
    if s.get("agent"):
        an, conn, _ = AGENTS[s["agent"][0]]
        o.append(f'<p class="{P}-agent"><b class="k">Agent</b>{an}, via {html.escape(conn)}: {fmt(first(s["agent"][1]))}</p>')
    bar = [f'<button type="button" class="{P}-btn" data-drawer="{xid}" aria-haspopup="dialog">Step details</button>']
    if hand_out and not nxt:
        bar.append(f'<span class="{P}-hout">⇢ {"Hands on to " + html.escape(hand_out[0]) if hand_out[0] else "Hands on"}</span>')
    bar.append(f'<button type="button" class="{P}-btn go" data-stage="{i + 1}">Next: {html.escape(nxt["title"])} →</button>' if nxt
               else f'<span class="{P}-refs">End of this journey.</span>')
    o.append(f'<div class="{P}-nextbar">{"".join(bar)}</div>')
    o.append(drawer(P, s, xid, name, hand_in, hand_out))
    o.append("</article>")
    return "\n".join(o)


def drawer(P, s, xid, name, hand_in, hand_out):
    """Step details: How it works (persona, AIGP, AWS, agent, hand-offs) and Infra. Status is in Gaps (v4 rule)."""
    panes = []
    ev = f'<p><b>{html.escape(name)}</b> · {PLANES[s["plane"]][0]}{"" if s["plane"] == "out" else " plane"}</p>'
    ev += f'<p><span class="k">{html.escape(name)} does</span>{fmt(s["action"])}</p>'
    if s.get("pv"):  # v21: the value for the selected Demo/Production profile (CSS on html[data-profile])
        pv = s["pv"]
        ev += ('<p><span class="k">In this profile</span>' + (tfmt(pv["same"]) if "same" in pv else "".join(
            f'<span data-p="{p}" data-pl="{lab}">{tfmt(pv[p])}</span>' for p, lab in PROFILES)) + "</p>")
    ed = aigp_does(s)
    if ed:
        ev += f'<p><span class="k">AIGP does</span>{fmt(ed)}</p>'
    if s.get("aws"):
        ev += f'<p><span class="k">AWS</span>{fmt(s["aws"])}</p>'
    if s.get("bound"):
        ev += f'<p>{fmt(BOUND)}</p>'
    if s.get("agent"):
        an, conn, never = AGENTS[s["agent"][0]]
        ev += (f'<p class="agent"><span class="k">AIGP agent · a proposal you Apply</span><b>{an}</b> (connects to {html.escape(conn)}): {fmt(s["agent"][1])} '
               f'It does not {html.escape(never)}. It reviews, suggests and drafts, and never applies; it is read only, scoped to your persona and spoke. '
               '<span data-p="demo" data-pl="Demo">It runs in the Console backend (Strands Agents SDK in the Console API Lambda), with your persona and scope in its prompt and a read-only IAM role.</span>'
               '<span data-p="production" data-pl="Production">It runs on AgentCore Runtime; every model and tool call goes through the Gateway.</span></p>')
    ev += (f'<p class="agent"><span class="k">Assistant</span><b>{html.escape(name)} Assistant</b>: {html.escape(ASSISTANT)}</p>')
    for lab, t in hand_in:
        if target_only(t):
            ev += f'<p><span class="k">{html.escape(lab)}</span>{tfmt(t)}</p>'
    if hand_out and target_only(hand_out[1]):
        ev += f'<p><span class="k">{"Hand-off to " + html.escape(hand_out[0]) if hand_out[0] else "Hands on"}</span>{tfmt(hand_out[1])}</p>'
    if s.get("hook"):
        h = s["hook"]
        ev += (f'<p><b>{html.escape(h["title"])}:</b> {tfmt(h["text"])}</p>'
               + (f'<p><button type="button" class="{P}-ax" data-open-tab="{h["tab"]}">{html.escape(h["btn"])} →</button></p>' if h.get("tab") else ""))
    foot = "".join(f'<button type="button" class="{P}-ax" data-ax-lane="{l}"' + (f' data-ax-step="{st}"' if st and l not in ("control", "build", "exec") else "")
                   + f'>See it in the architecture: {html.escape(lab)}</button>' for l, st, lab in s.get("ax", []))  # noqa: E741
    if foot:
        ev += f'<div class="{P}-foot">{foot}</div>'
    panes.append(("ev", "How it works", ev))
    place = PLANES[s["plane"]][2]
    if s.get("infra") or place:
        rows = "".join(
            f'<tr><td><span class="{P}-tier {t}">{TIERS[t]}</span></td><td>{tfmt(r)}</td><td>'
            + (f'<span>{tfmt(d)}</span>' if d == pr else f'<span data-p="demo" data-pl="Demo">{tfmt(d)}</span><span data-p="production" data-pl="Production">{tfmt(pr)}</span>')
            + "</td></tr>" for t, r, d, pr in s.get("infra", []))
        tbl = f'<table class="{P}-it"><thead><tr><th>Tier</th><th>Resource</th><th>Retain / Delete and settings (this profile)</th></tr></thead><tbody>{rows}</tbody></table>' if rows else ""
        panes.append(("in", "Infra", (f'<p><span class="k">Placement</span>{fmt(place)}</p>' if place else "") + tbl))
    o = [f'<div class="drawer-src" id="{xid}" data-title="Step details: {html.escape(s["title"])}" hidden><div class="{P}-dx">',
         f'<div class="subtabs" role="tablist" aria-label="{html.escape(s["title"])} details">'
         + "".join(f'<button type="button" role="tab" id="{xid}-t{k}" aria-controls="{xid}-{k}" aria-selected="{"true" if n == 0 else "false"}" tabindex="{0 if n == 0 else -1}">{lab}</button>'
                   for n, (k, lab, _) in enumerate(panes)) + "</div>"]
    for n, (k, lab, body) in enumerate(panes):
        o.append(f'<div class="{P}-cp" role="tabpanel" id="{xid}-{k}" aria-labelledby="{xid}-t{k}"{" hidden" if n else ""}><h4 class="{P}-cph">{lab}</h4>{body}</div>')
    o.append("</div></div>")
    return "\n".join(o)


def dump(path, text):
    open(path, "w", encoding="utf-8").write(text)
    print("wrote", path, len(text), "bytes")


__all__ = ["render", "dump", "merge", "json", "target_only", "export_status", "ST", "status_text"]
