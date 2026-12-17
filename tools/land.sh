#!/bin/bash
# Land one PR: per-PR lock, refuse a non-main base or a HOLD title, fresh clone from a warm reference clone,
# rebase on main, gate (TESTS also runs tools/land-cross-lane-tests.txt), merge only if main did not move (else retry).
#   bash tools/land.sh <PR> <branch>   land; TESTS="<pytest args>" runs only those tests (plus ruff on
#                                      changed Python), a docs-only PR runs the doc tests, else the gate
#   bash tools/land.sh map             build the ci-impact map at origin/main once (about 8 min);
#                                      every landing copies it, and each merge starts it in the background
# A missing or stale map is ignored by tools/ci_impact.py (module selection, nothing dropped).
# Paths default under /tmp; LAND_HOME moves them. No GitHub Actions: this runs on the owner's machine.
set -euo pipefail
URL=https://github.com/farzamf-git/aigp.git
KIT_URL=https://github.com/example-org/onboarding-agent.git
H=${LAND_HOME:-/tmp}; REF=$H/land-cache; KIT_REF=$H/onboarding-agent; MAPD=$H/land-map
SELF=$(cd "$(dirname "$0")" && pwd)/$(basename "$0")
[ $# -ge 1 ] || { echo "usage: land.sh <PR> <branch> | land.sh map"; exit 2; }

lock() {  # one run per name; flock where present (Linux), else a live-pid check (macOS)
  exec 9>"$1"
  if command -v flock >/dev/null; then flock -n 9 || { echo "$2 BUSY another run holds $1"; exit 1; }
  elif [ -e "$1.pid" ] && kill -0 "$(cat "$1.pid")" 2>/dev/null; then echo "$2 BUSY another run holds $1"; exit 1; fi
  echo $$ > "$1.pid"; trap 'rm -f "'"$1"'.pid"' EXIT
}
kit() {  # the sibling kit (np.toml local_path ../onboarding-agent) at its record's pin, so kit tests run, not skip.
  # No AWS here: the pin is the register snapshot's record (live_state.snapshot_kit_commit reads the same key).
  local pin; pin=$(python3 - "$1" <<'PY' || true
import json, sys, tomllib
root = sys.argv[1]
config = tomllib.load(open(f"{root}/apps/console/infra/config/np.toml", "rb"))
(case,) = [item["id"] for item in config["use_cases"] if item["kit"].get("local_path") == "../onboarding-agent"]
print(json.load(open(f"{root}/apps/console/api/tests/fixtures/np-register-snapshot.json"))["use_cases"][case]["kit_commit"])
PY
)
  rm -rf "$1/../onboarding-agent"
  git clone -q --reference "$KIT_REF" "$KIT_URL" "$1/../onboarding-agent" \
    && git -C "$1/../onboarding-agent" checkout -q "$pin" || { echo "FAIL kit checkout at pinned commit ${pin:-none} (kit cache $KIT_REF): stopped, nothing pushed or merged"; exit 1; }
}

if [ "$1" = map ]; then lock "$MAPD.lock" map; else lock "$H/land-$1.lock" "$1"; fi  # before any network
if [ "$1" != map ]; then  # PR #291 merged into an already-landed feature branch, so its fix never reached main
  META=$(gh pr view "$1" --json baseRefName,title -q '.baseRefName + " " + .title') || { echo "$1 REFUSED cannot read the PR base and title"; exit 1; }
  BASE=${META%% *}; TITLE=${META#* }
  [ "$BASE" = main ] || { echo "$1 REFUSED base branch is '$BASE', not main: retarget it with gh pr edit $1 --base main, then land again"; exit 1; }
  if [[ "$TITLE" =~ (^|[^[:alnum:]])HOLD([^[:alnum:]]|$) ]]; then
    echo "$1 REFUSED title has HOLD ('$TITLE'): remove HOLD from the title once the owner lifts it, then land again"; exit 1
  fi
fi
# Warm reference clones: objects only, so a clone takes seconds. The kit one is not fetched (it may have no remote).
# A cache with no readable HEAD (found with no HEAD or config) is re-cloned, not trusted.
heal() { git --git-dir="$1/.git" rev-parse -q --verify HEAD >/dev/null 2>&1 || { rm -rf "$1"; git clone -q "$2" "$1"; }; }
heal "$REF" "$URL"; git -C "$REF" fetch -q origin
heal "$KIT_REF" "$KIT_URL"

if [ "$1" = map ]; then
  D=$MAPD/agentic-harness; mkdir -p "$MAPD"
  [ -d "$D/.git" ] || git clone -q --reference "$REF" "$URL" "$D"
  cd "$D" && git fetch -q origin && git checkout -q --detach origin/main && git clean -qfdx -e .venv -e build
  HEAD_SHA=$(git rev-parse HEAD)
  [ "$(python3 -c 'import gzip,json,sys;print(json.load(gzip.open(sys.argv[1]))["commit"])' build/ci-impact-map.json.gz 2>/dev/null)" = "$HEAD_SHA" ] \
    && { echo "map current at ${HEAD_SHA:0:12}"; exit 0; }
  kit "$D"; uv sync -q --all-packages --all-extras --frozen
  uv run --no-sync python tools/ci_trace.py build --jobs 4 > "$MAPD/build.log" 2>&1 || { echo "map FAIL"; tail -20 "$MAPD/build.log"; exit 1; }
  echo "map built at ${HEAD_SHA:0:12}"; exit 0
fi

PR=$1; BR=${2:?branch}; P=$H/land-$PR; D=$P/agentic-harness; LOG=$H/gate-$PR.log
rm -rf "$P" && mkdir -p "$P" && git clone -q --reference "$REF" "$URL" "$D" && cd "$D"
git checkout -q "$BR"
# ci_impact.py uses the map only when its commit is an ancestor of HEAD, so a lagging map is safe.
[ -f "$MAPD/agentic-harness/build/ci-impact-map.json.gz" ] && mkdir -p build && cp "$MAPD/agentic-harness/build/ci-impact-map.json.gz" build/
# Minimal merge queue: rebase on the latest main, test, and merge only if main did not move meanwhile.
TRIES=3
for TRY in $(seq "$TRIES"); do
git fetch -q origin && TESTED=$(git rev-parse origin/main)
git rebase -q "$TESTED" || { echo "$PR CONFLICT"; git diff --name-only --diff-filter=U; git rebase --abort; exit 1; }
kit "$D"
CHANGED=$(git diff --name-only origin/main...HEAD)
: > "$LOG"
if [ -n "${TESTS:-}" ]; then
  CROSS=$(sed -e '/^#/d' -e '/^$/d' tools/land-cross-lane-tests.txt)  # tests other lanes break: always run
  uv sync -q --all-packages --all-extras --frozen >> "$LOG" 2>&1
  PY=$(echo "$CHANGED" | grep '\.py$' | while read -r f; do [ -e "$f" ] && echo "$f"; done || true)
  { [ -z "$PY" ] || uv run --no-sync ruff check $PY; } >> "$LOG" 2>&1 && uv run --no-sync pytest -q $TESTS $CROSS >> "$LOG" 2>&1 \
    || { echo "$PR FAIL targeted tests"; tail -30 "$LOG"; exit 1; }
elif ! echo "$CHANGED" | grep -vE '^docs/|\.md$' >/dev/null; then
  uv sync -q >> "$LOG" 2>&1 && uv run --no-sync pytest -q tests/unit/test_platform_planes_freshness.py tests/architecture/test_finding_markers.py >> "$LOG" 2>&1 \
    || { echo "$PR FAIL doc tests"; tail -20 "$LOG"; exit 1; }
else
  uv sync -q --all-packages --all-extras --frozen >> "$LOG" 2>&1
  # Decided once, before the gate: prepare when uv.lock changed or this clone has no web dependencies.
  PREP=""; { echo "$CHANGED" | grep '^uv.lock$' >/dev/null || [ ! -f apps/console/web/node_modules/.bin/playwright ]; } && PREP=--prepare-dependencies
  uv run --no-sync python tools/local_ci.py $PREP --jobs 4 $([ -z "${FULL:-}" ] && echo --changed-since origin/main) --output build/gate >> "$LOG" 2>&1 \
    || { echo "$PR FAIL gate"; tail -30 "$LOG"; exit 1; }
fi
git fetch -q origin
[ "$(git rev-parse origin/main)" = "$TESTED" ] && break
[ "$TRY" -lt "$TRIES" ] || { echo "$PR FAIL main moved after each of $TRIES test runs: nothing pushed or merged, land again"; exit 1; }
echo "$PR main moved during the test run: rebasing and testing again ($TRY of $TRIES)"
done
git push -q --force-with-lease origin "$BR" && for i in 1 2 3; do gh pr merge "$PR" --merge >/dev/null 2>&1 && break; sleep 10; done
echo "$PR $(gh pr view "$PR" --json state -q .state) $(gh pr view "$PR" --json title -q .title)"
# Main moved: refresh the map off the PR path; a second landing meanwhile reuses the older (still ancestor) map.
nohup bash "$SELF" map 9>&- > "$H/land-map.log" 2>&1 &  # 9>&-: the map run must not hold this PR's lock
