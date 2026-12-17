#!/usr/bin/env bash
# Rebuild docs/platform-planes.html from the tab generators.
# Needs Python 3.11+ and the AWS Architecture Icons package (set AWS_ICONS_DIR).
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p build
python3 arch.py build/arch.html
python3 arch2.py build/arch2.html
for t in overview capabilities journeys onboard request console agents editions blueprints score optional gaps roadmap plan hero glossary; do
  python3 "tabs/$t.py" >/dev/null
done
python3 build.py source/original.html ../../docs/platform-planes.md build/arch2.html ../../docs/platform-planes.html
if command -v node >/dev/null && [ -d "$(npm root -g)/playwright" ]; then NODE_PATH="$(npm root -g)" node check_page.cjs; else echo "skip browser check: Playwright not installed"; fi
