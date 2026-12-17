// Check docs/platform-planes.html in a real browser (IA-PLAN §4, §7, §8).
// Usage: NODE_PATH=$(npm root -g) node tools/platform_planes/check_page.cjs [page.html]   SHOTS=dir also saves screenshots.
// Checks at 1440/820/390: every section × sub-tab and persona × lens opens with no console errors and no horizontal
// overflow; the §4 word and height budgets (1440 and 390); old tab names and deep links; persona, profile and drawer.
const path = require('path');
const { chromium } = require('playwright');
const file = 'file://' + path.resolve(process.argv[2] || path.join(__dirname, '../../docs/platform-planes.html'));
const shots = process.env.SHOTS;
const fail = [];
const ok = (cond, msg) => { if (!cond) fail.push(msg); };
// route -> [words max, height max at 1440, height max at 390]
const B = {
  overview: [220, 800, 1700], personas: [150, 600, 1400], 'personas/loop': [250, 850, 1800],
  journey: [250, 800, 1700], console: [450, 1200, 1700], capabilities: [250, 800, 1700],
  'how/architecture': [250, 850, 1800], 'how/request': [250, 850, 1700], 'how/onboarding': [250, 800, 1700],
  'how/flows': [220, 800, 1700], 'how/agents': [250, 800, 1700], 'decide/plan': [500, 930, 2700], 'how/blueprints': [350, 1000, 2200], 'how/editions': [620, 1150, 2250], 'how/reference': [150, 600, 1400], 'gaps/scoreboard': [220, 800, 1500],
  'gaps/list': [320, 900, 2000], 'gaps/options': [200, 700, 1500], 'gaps/targets': [200, 700, 1500],
  'decide/decision': [200, 750, 1500], 'decide/roadmap': [250, 800, 1500],
};
const LEGACY = { arch: 'tab-arch', capabilities: 'tab-capabilities', journeys: 'tab-personas', request: 'tab-request',
  onboard: 'tab-onboard', console: 'tab-console', score: 'tab-score', optional: 'tab-optional', gaps: 'tab-gaps',
  roadmap: 'tab-roadmap', hero: 'tab-hero' };
(async () => {
  const b = await chromium.launch();
  const vis = p => p.evaluate(() => (document.querySelector('.subpanel:not([hidden])') || {}).id);
  for (const w of [1440, 820, 390]) {
    const p = await b.newPage({ viewport: { width: w, height: 900 } });
    const errs = [];
    p.on('pageerror', e => errs.push(String(e)));
    p.on('console', m => { if (m.type() === 'error') errs.push(m.text()); });
    await p.goto(file);
    const routes = await p.evaluate(() => {
      const R = JSON.parse(document.getElementById('aigp-routes').textContent), out = [];
      for (const [s, subs] of Object.entries(R.secs)) {
        if (s === 'personas') {
          out.push('personas');
          for (const per of R.personas) for (const l of per === 'loop' ? [''] : Object.keys(R.lenses)) out.push('personas/' + per + (l ? '/' + l : ''));
        } else for (const sub of subs) out.push(s + (sub ? '/' + sub : ''));
      }
      return out;
    });
    for (const r of routes) {
      await p.evaluate(r => AIGP.go(r), r);
      await p.waitForTimeout(60);
      const m = await p.evaluate(() => {
        const s = document.querySelector('.section:not([hidden])');
        return { words: s.innerText.split(/\s+/).filter(Boolean).length, h: Math.round(s.getBoundingClientRect().height),
          over: document.documentElement.scrollWidth - document.documentElement.clientWidth };
      });
      ok(m.over <= 2, `${w}px ${r}: horizontal overflow ${m.over}px`);
      const k = B[r] || B[r.split('/')[2]];
      if (k && w !== 820) {
        if (w === 1440) ok(m.words <= k[0], `${r}: ${m.words} words > ${k[0]}`);
        const hm = w === 1440 ? k[1] : k[2];
        ok(m.h <= hm, `${w}px ${r}: height ${m.h} > ${hm}`);
      }
      if (shots && w !== 820) await p.screenshot({ path: path.join(shots, `${r.replace(/\//g, '-')}-${w}.png`), fullPage: true });
    }
    ok(errs.length === 0, `${w}px console errors: ${errs.slice(0, 3).join(' | ')}`);
    await p.close();
  }
  const p = await b.newPage({ viewport: { width: 1440, height: 900 } });
  const at = async h => { await p.goto('about:blank'); await p.goto(file + h); await p.waitForTimeout(250); };
  for (const [old, panel] of Object.entries(LEGACY)) { await at('#' + old); ok(await vis(p) === panel, `#${old} should open ${panel}, got ${await vis(p)}`); }
  await at('#glossary'); ok(await p.evaluate(() => !document.getElementById('aigp-drawer').hidden), '#glossary should open the Terms drawer');
  await at('#gap-12'); ok(await vis(p) === 'tab-gaps', '#gap-12 should open Gaps › All 67 gaps');
  ok(await p.evaluate(() => !document.getElementById('aigp-drawer').hidden), '#gap-12 should open its drawer');
  ok(await p.evaluate(() => document.querySelectorAll('#tab-gaps tr.gp-row').length) === 67, 'Gaps list should have 67 gaps');
  // #gap-N deep links (1 and 2 are in the top 10; 67, 33 and 60 are beyond it): one load each, no retry.
  for (const n of [60, 1, 33, 2, 67]) {
    await at('#gap-' + n);
    const g = await p.evaluate(n => { const r = document.getElementById('gap-' + n), d = document.getElementById('aigp-drawer');
      return !r.hidden && r.classList.contains('gp-hit') && !d.hidden && d.contains(document.getElementById('gap-' + n + '-d')); }, n);
    ok(g, `#gap-${n} should show, highlight and open its row's drawer`);
  }
  await at('#gaps/status'); ok(await vis(p) === 'tab-gaps', 'old #gaps/status should open the Gaps list');
  await at('#build'); ok(await vis(p) === 'tab-capabilities', '#build should open the Capabilities lens');
  ok(await p.evaluate(() => AIGP.persona.get()) === 'builder', '#build should select persona builder');
  await at('#capflow-3'); ok(await p.evaluate(() => AIGP.persona.get()) === 'executor', '#capflow-3 should select persona executor');
  await at('#how/request'); await p.click('#rq-root [data-mode="seq"]'); await p.waitForTimeout(150);
  const rqh = await p.evaluate(() => Math.round(document.querySelector('.section:not([hidden])').getBoundingClientRect().height));
  ok(rqh <= 850, `1440px how/request Sequential: height ${rqh} > 850`);
  await at('#overview');
  await p.evaluate(() => { const a = document.createElement('a'); a.href = '#'; a.dataset.axLane = 'governed'; a.id = 'axl'; a.textContent = 'x'; document.querySelector('#tab-overview').appendChild(a); });
  await p.click('#axl'); await p.waitForTimeout(200); ok(await vis(p) === 'tab-arch', 'data-ax-lane should open Architecture');
  await at('#personas/controller/journey');
  const ev = await p.evaluate(() => { const got = []; document.addEventListener('aigp:persona', e => got.push(e.detail.persona)); AIGP.persona.set('executor'); return got; });
  ok(ev[0] === 'executor' && /personas\/executor/.test(await p.evaluate(() => location.hash)), 'persona set should fire aigp:persona and update the hash');
  ok(await p.evaluate(() => document.querySelector('#pt-executor').getAttribute('aria-selected')) === 'true', 'persona sub-tab should sync');
  await p.click('#pp-head .ph-sj:not(.aigp-off) [data-sj="sp"]');
  ok(await p.evaluate(() => AIGP.persona.sub()) === 'sp' && /\/sp$/.test(await p.evaluate(() => location.hash)), 'sub-journey switch should sync');
  await p.evaluate(() => AIGP.profile.set('production'));
  ok(await p.evaluate(() => document.documentElement.dataset.profile + document.querySelector('.prof [data-profile=production]').getAttribute('aria-pressed')) === 'productiontrue', 'profile switch should sync');
  await at('#overview');
  await p.click('[data-drawer="ov-planes"]'); await p.waitForTimeout(100);
  ok(await p.evaluate(() => !document.getElementById('aigp-drawer').hidden && document.getElementById('aigp-drawer').contains(document.getElementById('ov-planes'))), 'drawer should open with its source');
  await p.keyboard.press('Escape'); await p.waitForTimeout(100);
  ok(await p.evaluate(() => document.getElementById('aigp-drawer').hidden && document.activeElement.dataset.drawer === 'ov-planes'
    && document.getElementById('ov-planes').closest('#tab-overview') !== null), 'Esc should close the drawer, restore the node and return focus');
  // Plan and roadmap pop-ups: ONE click opens the drawer with the plain-first structure, in order (owner ask, v16).
  const PH = ['What it is', "Why it's needed", 'What it develops', 'Blueprints', 'AWS services'];
  const pop = async (name, sel) => {
    await p.locator(sel).filter({ visible: true }).first().click(); await p.waitForTimeout(120);
    const r = await p.evaluate(PH => { const d = document.getElementById('aigp-drawer'); if (d.hidden) return 'no drawer';
      const labs = [...d.querySelectorAll('.pp-pfl,.pp-pfdl dt')].map(x => x.textContent.trim().toLowerCase());
      const ix = PH.map(h => labs.findIndex(l => l.startsWith(h.toLowerCase())));
      return ix.every((v, i) => v >= 0 && (!i || v > ix[i - 1])) ? '' : 'headings ' + JSON.stringify(ix); }, PH);
    ok(!r, `${name}: one click should open its pop-up with ${PH.join(' / ')} in order (${r})`);
  };
  await at('#decide/plan');
  for (const w of ['X-1', 'CTL-1', 'EXE-4']) {
    await pop('plan ' + w, `#tab-plan .pl-scroll .pl-wp[data-wp="${w}"]`);
    if (w === 'X-1') ok(await p.evaluate(() => document.querySelector('#tab-plan .pl-scroll .pl-wp[data-wp="X-1"]').classList.contains('pl-on')),
      'plan X-1: the click should also light its dependencies');
    await p.keyboard.press('Escape'); await p.waitForTimeout(80);
  }
  await pop('plan wave D1 header', '#tab-plan .pl-wh >> nth=1'); await p.keyboard.press('Escape');
  await p.click('#tab-plan [data-drawer="pl-later"]'); await p.waitForTimeout(100);
  await pop('plan Later item', '#aigp-drawer .pp-ltb'); await p.keyboard.press('Escape');
  await at('#decide/roadmap'); await pop('roadmap By step chip', '#tab-roadmap .rm-chip'); await p.keyboard.press('Escape');
  await b.close();
  if (fail.length) { console.error('FAIL (' + fail.length + ')\n- ' + fail.join('\n- ')); process.exit(1); }
  console.log('ok: all views at 3 widths, budgets, legacy and deep links, persona, profile, drawer');
})();
