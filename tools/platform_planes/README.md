# Platform planes page generator

Builds `docs/platform-planes.html`, the interactive companion to `docs/platform-planes.md`.

```bash
AWS_ICONS_DIR=/path/to/aws-icons/package tools/platform_planes/make.sh
```

- `build.py` assembles the shell and inserts one fragment per view: 5 sections (Overview, Personas, How it works, Gaps, Decide) with a sub-nav, one Demo/Production switch, the Terms drawer (glossary) and the Key. It owns the router (old tab ids, `#gap-N`, `#capflow-N`, `data-ax-lane` still work), `AIGP.persona` (+ sub-journey), `AIGP.drawer` and print. `SECTIONS` maps each sub-tab to its panel id (`tab-<old id>`) and fragment files; the API is documented at the top of its `JS`. Design: `source/IA-PLAN.md`.
- `tabs/overview.py` writes the Overview view and the Personas picker, and holds the persona data the persona header uses.
- `arch2.py` writes the Architecture tab (By plane and On AWS views, lanes, steps, service pop-ups). `arch.py` writes its reference tables.
- `tabs/<id>.py` writes `tabs/<id>.html` for every other tab. `tabs/_pp.py` parses the gap table from `docs/platform-planes.md` and the work packages, waves, lanes, open decisions and gap coverage from `docs/ROADMAP.md` (the work-package source), and asserts the stated totals. `tests/unit/test_platform_planes_freshness.py` (plan X-3) checks that the page is linked from `README.md`, `blueprints/docs/README.md`, `blueprints/docs/ARCHITECTURE.md` and `docs/architecture-source-map.md`; that its `aigp-source-digest` meta tag equals `source_digest.py`'s SHA-256 of `source/*.md` and `tabs/*.py` (so edit a source, then rerun `make.sh`); that plan section 20 lists gaps 1 to 67; and that every work package in plan section 19 exists. The old `docs/platform-planes-implementation.md` is deleted (v30); `docs/ROADMAP.md` replaces it.
- `source/original.html` is the 30 October page. The shell CSS and icons still come from it.
- `source/*.md`: the plane model the owner approved (`PLANES-MODEL.md`), the service-to-plane map (`SERVICE-MAP.md`), the design and fact-check briefs, and the code inventory the facts come from.

Facts come from the markdown docs and the code. Change them there or in the tab data, then rerun `make.sh`. The AWS icons are not stored in this repo; point `AWS_ICONS_DIR` at the unzipped AWS Architecture Icons package.

After building, `make.sh` runs `check_page.cjs` (Playwright) when it is installed. It checks every section, sub-tab and persona lens at 3 widths (overflow, console errors, the IA-PLAN section 4 word and height budgets), the old tab names and deep links, and the persona, profile and drawer behaviour. `SHOTS=dir` also saves screenshots.
