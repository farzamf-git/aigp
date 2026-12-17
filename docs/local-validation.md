# Local validation

GitHub Actions workflows are removed. Validation runs on an existing machine,
with no automatically registered runner, paid build service, or cloud resource.
The previous workflow remains available in Git history.

**Demo mode:** when [production/hardening.toml](../production/hardening.toml)
says `mode = "demo"`, the gate skips the steps and tests that profile lists:
release receipts, package builds, the Go verifier, browser e2e and
production-only tests. Run `production/switch.sh production` for the full gate
described below, or set `AIGP_FULL_TESTS=1` for one run. See
[production hardening](production-hardening.md).

From a clean committed checkout, run:

```sh
python3 tools/local_ci.py --output /absolute/path/to/new/validation-evidence
```

The standard-library runner uses installed `uv`, Node/npm, Go and Gitleaks
8.30.1 or newer. Install Gitleaks from its official distribution; the runner
does not install or download scanners. The `check-cfn` step
(`tools/check_cfn.py`) also needs `cfn-guard` 3.x on the path; it runs
cfn-lint (from `uv.lock`), each template's own guard file and
`apps/console/infra/guard/common.guard` on every Console template. The Python
workspace must already be synchronized from `uv.lock`, web dependencies must
already match `package-lock.json`, and the required browser and build caches
must be present. The previous hosted toolchain used Python 3.12, uv 0.12.3,
Node 24 and the Go version declared in the verifier's `go.mod`; the report
records actual local tool versions.

Default execution uses offline uv and Go caches, with one explicit exception:
the `sdk-tests` step permits public Python dependency resolution because its
mandatory packaging test creates a fresh dedicated resolver cache, warms that
cache, and then runs the separate **explicit offline consumer installation
proof**. That proof is preserved unchanged. The exception sets `UV_OFFLINE=0`
for that step only; Go remains offline and all cloud credentials and hosted
targets remain blocked. Other validation steps keep `UV_OFFLINE=1`. The plan
and per-step report record this public dependency bootstrap permission.

Missing tools, dependencies, cache entries or browsers fail visibly. A
read-only `uv sync --check` verifies
the prepared workspace, and `npm ls --all` rejects invalid dependency trees.
Installed web package versions must also match the committed npm lock exactly.
It never automatically synchronizes a
workspace, installs web dependencies, changes lock files, publishes a package,
updates a public API baseline, or calls deployment tools.

To explicitly prepare frozen dependencies and caches first, when no other
validation process is running:

```sh
python3 tools/local_ci.py --prepare-dependencies \
  --output /absolute/path/to/new/prepared-validation-evidence
```

Preparation runs frozen uv synchronization, `npm ci`, local Playwright Chromium
installation, Go module download and a package build to warm build caches.
It requires the tools to be installed already. Linux browser operating-system
dependencies require an explicit administrator installation separately.
Local Playwright uses installed Chrome when `CI` is unset; a trusted Linux
runner with bundled Chromium should explicitly set `CI=true`.

## Checks and evidence

The gate preserves every check from the former hosted workflow:

1. Frozen lock freshness and released-source receipt immutability.
2. Repository lint, including the concrete local validator.
3. The complete configured SDK tests.
4. Console API tests and **every** architecture test, including boundaries,
   hygiene and application neutrality.
5. All publishable packages built without workspace source overrides, into
   the evidence directory.
6. Go detached-signature verifier tests.
7. Web TypeScript/production build and unit tests.
8. Both desktop and narrow controlled Playwright projects.

It also scans current repository files and history reachable through all local
refs for credentials. The scanner retains upstream detectors, uses narrowly
reviewed exceptions and prints locations rather than matched values. Fetch the
refs intended for publication before the release check; unfetched remote refs
and external attachments are outside this local scan's scope. See
[security and disclosure](../SECURITY.md).

Independent checks run with bounded parallelism (`--jobs 1` through `4`,
default `3`). Both browser projects share one Playwright invocation and one
API/web server pair. Ports 8088 and 5274 must be free; the runner fails without
stopping someone else's servers. A local invocation lock also prevents two
validators from sharing the workspace. Inspect its recorded PID before
manually removing a lock left by an interrupted machine.

Every step has a combined stdout/stderr log, command, working directory,
timestamps, exit status and prerequisite result in `report.json`. Browser
reports and failed traces live beneath the same evidence directory.
Per-step timeouts default to 30 minutes and can be changed with
`--step-timeout`; on macOS/Linux the timed-out process group is terminated.
Each test has a 10-minute limit (`AIGP_TEST_TIMEOUT_SECONDS`, enforced by the
root `conftest.py`). A step still running 60 seconds after pytest printed its
summary is hung: the runner writes its process tree and every Python thread
stack to the step log, kills it and fails with status `hung_after_summary`.
Every step and the report record `duration_seconds` (wall) and
`active_seconds` (monotonic). On macOS monotonic time stops while the host
sleeps, so a `host_suspended_seconds` field means the machine slept, not that a
test hung. The runner holds `caffeinate -i` against idle sleep; a closed lid on
battery still sleeps. `slowest_tests` lists the ten slowest test cases.
An interrupt or observed source change cancels only this validator's work.
No existing evidence directory is overwritten.

The result binds the exact clean Git commit and actual indexed source bytes.
Source is watched during execution and checked again afterward. Dirty source,
a changed commit or source inventory, failed prerequisites, command failures
and timeouts all produce a nonzero result. A plan preview is available with
`--plan`; it executes nothing and provides no passing validation claim.

Controlled checks do not inherit the operator's AWS credentials, credential
configuration or hosted Console targets. They use empty cloud configuration,
fake static keys and disabled instance-metadata credentials, so no profile,
SSO or `credential_process` (for example ada) is ever invoked. A test that
needs real AWS is a live check, not a gate test. This gate validates source,
packages and controlled journeys; native deployment and authenticated hosted
acceptance remain separate explicit operations.

## Affected-only mode (per merge)

```sh
uv run python tools/local_ci.py --changed-since origin/main --jobs 4 --output build/gate
```

`--changed-since <ref>` runs only the checks that the change can affect.
Without the flag, the runner runs the full gate described above.

The runner takes `git diff --name-only --no-renames` from the merge base of
`<ref>` and `HEAD`, plus uncommitted and untracked files. It maps each path
with [tools/ci-impact.toml](../tools/ci-impact.toml):

1. A shared input runs the **full gate**: `uv.lock`, any `pyproject.toml`,
   `conftest.py` files, the gate tools
   (`tools/local_ci.py`, `tools/ci_impact.py`, `tools/ci_trace.py`, the
   impact map, `tools/check_cfn.py`, `tools/release.py`), `scripts/`, `production/` and
   the release records in `blueprints/release/`. Regenerated baselines and
   snapshots (the public API baseline, OpenAPI, wire contracts, generated
   validators) and test fixtures are not shared inputs: they belong to their
   module, so a change runs that module's tests, the tests that name the file
   and the always-run consistency checks such as
   `tests/unit/test_public_api_baseline.py`.
2. A path that no rule matches also runs the full gate.
3. A change whose modules every module's tests use runs the full gate. The
   runner derives this from the imports; the map does not list it. Today
   this applies to `contracts`.
4. Documentation only (`*.md`, `docs/`, diagrams, images) runs `secret-scan`
   and the tests that read documentation. The runner finds those tests from
   the strings in the test files, for example `"README.md"` or a `docs/` path.
5. Other changes run `lock`, `secret-scan`, `lint` on the changed Python
   files, the steps of each changed module (for example `check-cfn` for
   templates, `web-build` and `web-units` for the web app) and the
   `affected-tests-<n>` pytest steps. These run the tests of the changed
   modules, the tests of every module that depends on them, and the
   repository-wide checks (`tests/unit/test_*.py`, `tests/architecture`).
   The selected test files are split into at most ten pytest runs of
   similar recorded duration, longest first, which share the `--jobs`
   workers. The durations come from
   [tools/ci-test-durations.json](../tools/ci-test-durations.json); a file
   without a record is estimated from its size. Every passing run writes
   `ci-test-durations.json` (the committed file, updated with the JUnit
   times of the tests it ran) to its output directory and to
   `build/ci-test-durations.json`, which the next run on the same clone
   prefers. Commit it after a full gate to rebalance the chunks.
6. With a trace map (`build/ci-impact-map.json.gz`), the module-selected
   test files (not the repository-wide checks or the documentation tests)
   are narrowed further. `uv run python tools/ci_trace.py build` runs each
   test file the full gate runs alone, on a clean commit M, and records the
   functions it started, the files it opened or checked (`os.stat`), the
   directories it listed and whether it started a process. A test file then
   stays selected only if, at M, it started a function whose body changed
   since M, imported a file whose import-time code (anything outside
   function bodies, docstrings included) changed, opened a changed file, or,
   for an added or deleted file, checked it or a parent directory or listed
   the deepest directory that existed at M. The change is everything since
   M, not only the branch. Unparsable Python files keep their modules'
   tests; test files that started a process, failed or were not traced are
   kept. The map takes about 7 minutes with `--jobs 4`.
   No map, a map commit that is not an ancestor of `HEAD`, or a shared input
   changed since M leaves the module selection as it is. `selection.trace`
   in `report.json` records the map commit and the dropped files.
   `bash tools/land.sh map` builds the map once per `main` commit in its
   own clone (`$LAND_HOME/land-map`, default `/tmp`); every
   `bash tools/land.sh <PR> <branch>` copies it into its clone, and each
   merge starts the next build in the background, off the PR path.

The map does not list module dependencies. `tools/ci_impact.py` reads the
imports of the Python files of each module (also lazy imports named in
strings) and the repository paths named in the tests of each module. Then it
follows them transitively. `tests/unit/test_ci_impact.py` checks that every
tracked file matches exactly one rule, that every test the full gate runs
belongs to a module, that the modules agree with the capability catalog and
the uv workspace, and that the derived closure contains every real import.

The `selection` object in `report.json` records the mode, the ref, the merge
base, the changed files, the selected steps and tests with the reason for
each, the escalation reasons, `not_run` (the full-gate steps that did not run)
and the selected steps that the hardening profile skipped. Use `--plan` with
`--changed-since` to see the selection without running it.

`check-cfn` keeps the templates that passed in `build/check-cfn-cache.json`,
keyed by the template, its guard file, `common.guard`, `tools/check_cfn.py`,
`uv.lock` and the `cfn-guard` version, and checks only the others again
(`--no-cache` checks all).

Limits: the runner does not see a test that reads a file through a path built
from separate segments (`ROOT / "blueprints" / "release"`). The trace map
does not see a read made only through `os.stat` or by C code. An import of a
parent package `__init__` is not a dependency. The always-run repository
checks import every capability; the full gate catches the rest.

### When the full gate is required

- Per merge: `--changed-since origin/main` is sufficient.
- Run the **full gate** (no `--changed-since`) before any live batch step,
  before a release, before a wave of held PRs, and at least once a day while
  merges are active.

## Existing enterprise runners

The same command can later run on an already approved GitLab runner against
an exact clean commit. Preserve the evidence directory as a job artifact and
require the command's exit status. Install pinned tools and dependencies
before running parallel checks. Configure no publication or deployment
credential for this validation job.

This release does not register a GitLab runner, add a scheduled job, enable a
new paid service, or replace approval and native acceptance requirements.
Local checks consume the existing machine's time and resources; they avoid
GitHub Actions execution charges.

## Public export

`python3 tools/export_public.py --ref origin/main --kit-ref 5b8d3e0a --out <empty folder>` writes a
public copy of one commit. It reads the commit with `git archive`, never the working tree. `tools/public-export.toml`
holds the allowlist, the exclusions with their reasons, the forbidden suffixes and folders, and the
substitution table that turns environment literals (account, pool, domains, IDs, emails) into
placeholders. The export fails, and writes nothing, when an allowlisted file has a forbidden suffix
or a denied literal remains. It prints the source commit and the exported and excluded counts.
Its `[[rewrite_link]]` rule points every link to the private implementation plan at
`docs/ROADMAP.md`, and its `[kit]` table copies the onboarding-agent kit (`--kit-repo`, default
`../onboarding-agent`, at the commit `--kit-ref`, committed files only) into
`examples/onboarding-agent/` under the same rules. The final export uses kit commit `5b8d3e0a`.
Its `path_sources` point the kit's platform packages at the exported `sdk/` folders (editable
path sources in `pyproject.toml` and `uv.lock`), so the exported kit installs from the copy, and
`rehash` re-derives the sha256 digests the kit pins of its own files after the rename.
Its `[rename]` table applies the public name AIGP last, in every case form, to every exported path
and text file, kit included; the private repository keeps its own name. Base64 `data:` images are
left decodable, and the export fails if an old name is left anywhere or two paths rename to one.
Records whose signed or digested bytes the rename changes are excluded with their tests, and frozen
contract digests are re-derived as path-scoped substitutions. `[[allow]]` lets exact tokens (the
public repository `farzamf-git/aigp`, the CODEOWNERS handle) through the denied-literal scan.
The export is not proof that it is safe to publish: scan it (`gitleaks dir --redact=100`) and review it first.
