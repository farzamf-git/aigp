"""Select the local gate steps and tests that a change can affect (tools/ci-impact.toml).

Standard library only, like tools/local_ci.py. The selection fails closed: a
path without a rule, a shared input, or a change that every module's tests use
selects the full gate. Module dependencies are derived from the sources, never listed.
"""

from __future__ import annotations

import ast
import fnmatch
import gzip
import json
import re
import subprocess
import tomllib
import xml.etree.ElementTree as ElementTree
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

MAP_FILE = "tools/ci-impact.toml"
# Seconds per test file, recorded from the gate's JUnit reports (refresh_durations).
DURATIONS_FILE = "tools/ci-test-durations.json"
# The latest passing gate's durations on this machine; preferred to the committed ones.
DURATIONS_CACHE = "build/ci-test-durations.json"
# What each test file reached when run alone at one commit (tools/ci_trace.py build).
TRACE_MAP = "build/ci-impact-map.json.gz"
TRACE_SCHEMA = "1"
MODULE_REASON = "tests use changed module(s) "
TEST_STEP = "affected-tests"
# A dotted name in a string, e.g. importlib targets or "package.module:function" hooks.
DOTTED = re.compile(r"[A-Za-z_]\w*(?:\.\w+)*(?::\w+)?")
# Repository path strings in Python sources, e.g. "apps/console/infra/templates".
# shortcut: paths built from separate segments (ROOT / "blueprints" / "release") are not seen;
# such reads are only covered by the always-run checks, the docs rule and the daily full gate.
PATH_STRING = re.compile(r"(?:\.github|apps|blueprints|docs|infra|sdk|tests|tools)/[\w./*{}-]*")
DOC_STRING = re.compile(r".*\.(?:md|html|drawio|png|svg)")
LINT_SCOPE = ("sdk/", "blueprints/", "tests/", "apps/", "scripts/")
LINT_TOOLS = (
    "tools/local_ci.py",
    "tools/check_cfn.py",
    "tools/release.py",
    "tools/ci_impact.py",
    "tools/ci_trace.py",
)


def _git(root: Path, *args: str) -> list[str]:
    output = subprocess.check_output(("git", *args, "-z"), cwd=root, stderr=subprocess.PIPE)
    return [item.decode() for item in output.split(b"\0") if item]


def changed_files(root: Path, ref: str) -> tuple[str, list[str]]:
    """Committed changes since the merge base with `ref`, plus uncommitted and untracked files."""
    base = subprocess.check_output(
        ("git", "merge-base", ref, "HEAD"), cwd=root, text=True, stderr=subprocess.PIPE
    ).strip()
    files = {
        *_git(root, "diff", "--name-only", "--no-renames", base, "HEAD"),
        *_git(root, "diff", "--name-only", "--no-renames", "HEAD"),
        *_git(root, "ls-files", "--others", "--exclude-standard"),
    }
    return base, sorted(files)


def _matches(path: str, patterns: Iterable[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) for pattern in patterns)


def _test_patterns(module: dict) -> list[str]:
    return [test if test.endswith(".py") else f"{test}/*" for test in module.get("tests", ())]


@dataclass(frozen=True)
class ImpactMap:
    full_gate: tuple[str, ...]
    docs: tuple[str, ...]
    docs_steps: tuple[str, ...]
    code_steps: tuple[str, ...]
    always: tuple[str, ...]
    modules: dict[str, dict]

    @classmethod
    def load(cls, root: Path) -> ImpactMap:
        data = tomllib.loads((root / MAP_FILE).read_text(encoding="utf-8"))
        if data.get("schema_version") != "1":
            raise ValueError(f"{MAP_FILE}: unsupported schema_version")
        modules = data["modules"]
        unknown = set(data["code"]["always"]) - modules.keys()
        if unknown:
            raise ValueError(f"{MAP_FILE}: unknown always-run modules {sorted(unknown)}")
        return cls(
            tuple(data["full_gate"]),
            tuple(data["docs"]["paths"]),
            tuple(data["docs"]["steps"]),
            tuple(data["code"]["steps"]),
            tuple(data["code"]["always"]),
            modules,
        )

    def classify(self, path: str) -> str | set[str] | None:
        """'full', 'docs', the owning module names, or None when no rule matches."""
        if _matches(path, self.full_gate):
            return "full"
        if _matches(path, self.docs):
            return "docs"
        best, owners = 0, set()
        for name, module in self.modules.items():
            for pattern in (*module.get("paths", ()), *_test_patterns(module)):
                if fnmatch.fnmatchcase(path, pattern):
                    if len(pattern) > best:
                        best, owners = len(pattern), {name}
                    elif len(pattern) == best:
                        owners.add(name)
        return owners or None

    def is_test_file(self, module: str, path: str) -> bool:
        return _matches(path, _test_patterns(self.modules[module]))

    def import_owner(self, dotted: str) -> str | None:
        dotted = dotted.partition(":")[0]
        best, owner = 0, None
        for name, module in self.modules.items():
            for prefix in module.get("imports", ()):
                if (dotted == prefix or dotted.startswith(prefix + ".")) and len(prefix) > best:
                    best, owner = len(prefix), name
        return owner


def _module_name(path: str) -> str | None:
    """Dotted module of a file under a `src/` root, for resolving relative imports."""
    parts = Path(path).with_suffix("").parts
    if "src" not in parts:
        return None
    dotted = parts[parts.index("src") + 1 :]
    return ".".join(dotted[:-1] if dotted[-1] == "__init__" else dotted)


def _references(path: str, source: str) -> tuple[set[str], set[str], bool]:
    """Dotted names, repository path strings and whether documentation is named."""
    tree = ast.parse(source, filename=path)
    names: set[str] = set()
    paths: set[str] = set()
    names_docs = False
    package = _module_name(path)
    if package is not None and not path.endswith("__init__.py"):
        package = package.rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                base = node.module or ""
            elif package is None:
                continue
            else:
                parts = package.split(".")
                base = ".".join(parts[: len(parts) - node.level + 1] + [node.module or ""])
            names.add(base.strip("."))
            names.update(f"{base}.{alias.name}".strip(".") for alias in node.names)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
            if DOTTED.fullmatch(text):
                names.add(text)
            paths.update(match.rstrip("/.") for match in PATH_STRING.findall(text))
            names_docs = names_docs or bool(DOC_STRING.fullmatch(text.strip()))
    return names, paths, names_docs


@dataclass(frozen=True)
class Graph:
    source_edges: dict[str, set[str]]  # module -> modules its non-test files use
    test_edges: dict[str, set[str]]  # module -> modules its test files use
    doc_tests: frozenset[str]  # test files that read documentation


def build_graph(root: Path, impact: ImpactMap, tracked: list[str]) -> Graph:
    owners = {path: impact.classify(path) for path in tracked}
    by_prefix: dict[str, set[str]] = {}
    for path, owner in owners.items():
        if isinstance(owner, set):
            parts = path.split("/")
            for end in range(1, len(parts) + 1):
                by_prefix.setdefault("/".join(parts[:end]), set()).update(owner)
    source_edges = {name: set() for name in impact.modules}
    test_edges = {name: set() for name in impact.modules}
    doc_tests = set()
    for path, owner in owners.items():
        if not path.endswith(".py") or not isinstance(owner, set):
            continue
        names, path_strings, names_docs = _references(
            path, (root / path).read_text(encoding="utf-8")
        )
        used = {target for name in names if (target := impact.import_owner(name))}
        reads = set()  # modules owning repository paths the file names; counted for tests only
        for text in path_strings:
            if "*" in text or "{" in text:
                pattern = re.sub(r"\{[^}]*\}", "*", text)
                reads.update(
                    module
                    for candidate, found in owners.items()
                    if isinstance(found, set) and fnmatch.fnmatchcase(candidate, pattern)
                    for module in found
                )
            else:
                reads.update(by_prefix.get(text, ()))
                names_docs = names_docs or owners.get(text) == "docs"
        for module in owner:
            if impact.is_test_file(module, path):
                test_edges[module].update((used | reads) - {module})
                if names_docs and Path(path).name.startswith("test_"):
                    doc_tests.add(path)
            else:
                source_edges[module].update(used - {module})
    return Graph(source_edges, test_edges, frozenset(doc_tests))


def uses(graph: Graph, start: Iterable[str]) -> set[str]:
    """Modules reachable from `start` through source dependencies, including `start`."""
    seen, pending = set(), list(start)
    while pending:
        module = pending.pop()
        if module not in seen:
            seen.add(module)
            pending.extend(graph.source_edges[module])
    return seen


def tested_by(graph: Graph, module: str) -> set[str]:
    """Every module reached by `module`'s tests: the module, its test imports, and their closure."""
    return uses(graph, {module, *graph.test_edges[module]})


def select(root: Path, ref: str) -> dict:
    """The affected-only plan for the change since `ref`; mode 'full' when it must escalate."""
    impact = ImpactMap.load(root)
    base, changed = changed_files(root, ref)
    selection: dict = {
        "mode": "affected",
        "ref": ref,
        "merge_base": base,
        "changed_files": changed,
        "escalations": [],
        "modules": [],
        "steps": {},
        "tests": {},
    }
    if not changed:
        selection["steps"] = {name: "always runs" for name in ("lock", "secret-scan")}
        return selection
    modules: set[str] = set()
    docs = []
    for path in changed:
        found = impact.classify(path)
        if found == "full":
            selection["escalations"].append(f"{path}: shared input in {MAP_FILE} full_gate")
        elif found == "docs":
            docs.append(path)
        elif found is None:
            selection["escalations"].append(f"{path}: no rule in {MAP_FILE}")
        else:
            modules |= found
    if selection["escalations"]:
        selection["mode"] = "full"
        return selection
    graph = build_graph(root, impact, _git(root, "ls-files"))
    tested = {name for name, module in impact.modules.items() if module.get("tests")}
    reached = {name for name in tested if tested_by(graph, name) & modules}
    if modules and reached | set(impact.always) >= tested:
        selection["mode"] = "full"
        selection["escalations"].append(
            "modules " + ", ".join(sorted(modules)) + ": every module's tests use them"
        )
        return selection
    selection["modules"] = sorted(modules)
    steps, tests = selection["steps"], selection["tests"]
    if docs:
        for name in impact.docs_steps:
            steps.setdefault(name, "documentation changed")
        for path in sorted(graph.doc_tests):
            tests[path] = "reads documentation"
    if modules:
        for name in impact.code_steps:
            steps[name] = "always runs for a code change"
        for name in sorted(modules):
            for step in impact.modules[name].get("steps", ()):
                steps.setdefault(step, f"module {name} changed")
        for name in sorted(impact.modules):
            reached = tested_by(graph, name) & modules
            if name in impact.always:
                reason = "always runs for a code change"
            elif reached:
                reason = MODULE_REASON + ", ".join(sorted(reached))
            else:
                continue
            for test in impact.modules[name].get("tests", ()):
                for path in _expand(root, test):
                    tests.setdefault(path, reason)
        selection["trace"] = narrow_by_trace(root, impact, graph, tests)
        lint = lint_files(root, changed)
        if lint:
            selection["lint_files"] = lint
        else:
            steps.pop("lint", None)
    for path in [path for path in tests if any(path.startswith(f"{other}/") for other in tests)]:
        del tests[path]  # already collected through its selected directory
    if tests:
        steps[TEST_STEP] = "selected tests below"
        if "lock" in steps:
            steps["python-environment"] = "prerequisite of the Python checks"
    return selection


def _expand(root: Path, test: str) -> list[str]:
    if "*" not in test:
        return [test] if (root / test).exists() else []
    return sorted(path.relative_to(root).as_posix() for path in root.glob(test) if path.is_file())


def _durations(path: Path) -> dict[str, float]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != "1":
        raise ValueError(f"{path}: unsupported schema_version")
    return {name: float(seconds) for name, seconds in data["seconds"].items()}


def load_durations(root: Path, cached: bool = False) -> dict[str, float]:
    """The committed durations; with `cached`, updated with the last passing gate's own."""
    recorded = _durations(root / DURATIONS_FILE)
    if cached and (root / DURATIONS_CACHE).is_file():
        recorded.update(_durations(root / DURATIONS_CACHE))
    return recorded


def refresh_durations(root: Path, reports: Iterable[Path]) -> dict:
    """The committed durations, updated with every test file the JUnit `reports` timed."""
    measured: dict[str, float] = {}
    for report in reports:
        for case in ElementTree.parse(report).iter("testcase"):
            name = case.get("file")  # junit_family=xunit1
            if name:
                measured[name] = measured.get(name, 0.0) + float(case.get("time") or 0)
    seconds = {**load_durations(root, cached=True), **measured}
    return {
        "schema_version": "1",
        "seconds": {
            name: round(value, 2)
            for name, value in sorted(seconds.items())
            if (root / name).is_file()  # deleted tests drop out
        },
    }


def _test_files(root: Path, tests: Iterable[str]) -> list[str]:
    """The test files pytest collects from `tests` (files and directories)."""
    return sorted(
        {
            found.relative_to(root).as_posix()
            for test in tests
            for found in ((root / test,) if test.endswith(".py") else (root / test).rglob("*.py"))
            if found.name.startswith("test_") or found.name.endswith("_test.py")
        }
    )


def _units(path: str, source: str) -> tuple[str, dict[str, str]]:
    """What a Python file runs on import (function bodies cut, docstrings kept, since tools read
    them) and the full syntax of each function, keyed by its code object's `co_qualname`."""
    tree = ast.parse(source, filename=path)
    functions: dict[str, str] = {}

    def visit(node: ast.AST, prefix: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                name = prefix + child.name
                functions[name] = functions.get(name, "") + ast.dump(child)
                visit(child, f"{name}.<locals>.")
            elif isinstance(child, ast.ClassDef):
                visit(child, f"{prefix}{child.name}.")
            else:
                visit(child, prefix)

    visit(tree, "")
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            node.body = node.body[:1] if ast.get_docstring(node, clean=False) is not None else []
    return ast.dump(tree), functions


def changed_keys(path: str, old: str, new: str) -> set[str]:
    """Trace keys a test must have reached to see this edit of a Python file.

    The file read as text always counts. A change to what the file runs on import counts for
    every test that imported it; otherwise only the functions whose syntax changed count.
    Raises SyntaxError when either side does not parse.
    """
    old_import, old_functions = _units(path, old)
    new_import, new_functions = _units(path, new)
    if old_import != new_import:
        return {path, f"{path}::<module>"}
    return {path} | {
        f"{path}::{name}"
        for name in old_functions.keys() | new_functions.keys()
        if old_functions.get(name) != new_functions.get(name)
    }


def load_trace(root: Path) -> dict | None:
    path = root / TRACE_MAP
    if not path.is_file():
        return None
    with gzip.open(path, "rt", encoding="utf-8") as stream:
        trace = json.load(stream)
    if trace.get("schema_version") != TRACE_SCHEMA:
        raise ValueError(f"{TRACE_MAP}: unsupported schema_version; rebuild it")
    return trace


def _changes_since(root: Path, commit: str) -> list[tuple[str, str]]:
    """(status, path) from `commit` to the working tree, untracked files as added."""
    items = _git(root, "diff", "--name-status", "--no-renames", commit)
    changes = list(zip(items[::2], items[1::2], strict=True))
    changes += [("A", path) for path in _git(root, "ls-files", "--others", "--exclude-standard")]
    return changes


def _added_or_deleted(root: Path, commit: str, path: str) -> set[str]:
    """Keys of the tests that can see a file appear or go: those that opened, checked (`?`) or
    imported it, checked a parent directory that appears or goes with it, or listed the deepest
    directory that existed at `commit` (`dir/`)."""
    keys = {path, f"{path}?", f"{path}::<module>"}
    for parent in [*(parent.as_posix() for parent in Path(path).parents)][:-1]:
        existed = subprocess.run(
            ("git", "cat-file", "-e", f"{commit}:{parent}"), cwd=root, capture_output=True
        )
        if existed.returncode == 0 and (root / parent).is_dir():
            return keys | {f"{parent}/"}
        keys.add(f"{parent}?")
    return keys | {"/"}


def narrow_by_trace(root: Path, impact: ImpactMap, graph: Graph, tests: dict[str, str]) -> dict:
    """Drop the module-selected test files whose recorded run reached none of the change.

    Safe test selection against the trace map's commit M: a test that, run alone at M, neither
    started a changed function, imported a file whose import-time code changed, nor opened,
    checked (os.stat) or listed the directory of a changed, added or deleted file, behaves at
    HEAD as it did at M, where it passed. The change is everything since M, not only this branch.
    Unparsable Python files keep their modules' tests. Without a usable map, or for tests that
    started another process or were not traced, nothing is dropped. The always-run and
    documentation tests are never dropped.
    shortcut: reads made only by C code (not through open or os.stat) are not traced; the daily
    full gate covers them.
    """
    if not any(reason.startswith(MODULE_REASON) for reason in tests.values()):
        return {"used": False, "reason": "no module tests selected"}
    trace = load_trace(root)
    if trace is None:
        return {"used": False, "reason": f"no {TRACE_MAP}; run tools/ci_trace.py build"}
    commit = trace["commit"]
    ancestor = subprocess.run(
        ("git", "merge-base", "--is-ancestor", commit, "HEAD"), cwd=root, capture_output=True
    )
    if ancestor.returncode != 0:
        return {"used": False, "reason": f"map commit {commit[:12]} is not an ancestor of HEAD"}
    keys: set[str] = set()
    unmapped: list[str] = []
    changes = _changes_since(root, commit)
    for status, path in changes:
        found = impact.classify(path)
        if found == "full" or found is None:
            return {"used": False, "reason": f"{path} changed since the map commit {commit[:12]}"}
        if status in ("A", "D"):
            keys |= _added_or_deleted(root, commit, path)
        elif status != "M" or not (root / path).is_file():
            unmapped.append(path)
        elif not path.endswith(".py"):
            keys.add(path)
        else:
            try:
                old = subprocess.check_output(
                    ("git", "show", f"{commit}:{path}"), cwd=root, stderr=subprocess.PIPE
                ).decode()
                keys |= changed_keys(path, old, (root / path).read_text(encoding="utf-8"))
            except (SyntaxError, ValueError, subprocess.CalledProcessError):
                unmapped.append(path)
    unmapped_modules: set[str] = set()
    for path in unmapped:
        found = impact.classify(path)
        if isinstance(found, set):
            unmapped_modules |= found
    unmapped_docs = any(impact.classify(path) == "docs" for path in unmapped)
    index = {key: number for number, key in enumerate(trace["keys"])}
    wanted = {index[key] for key in keys if key in index}
    by_module: dict[str, bool] = {}

    def keep(path: str) -> bool:
        record = trace["tests"].get(path)
        owners = impact.classify(path)
        for owner in owners if isinstance(owners, set) else ():
            if owner not in by_module:
                by_module[owner] = bool(tested_by(graph, owner) & unmapped_modules)
            if by_module[owner]:
                return True
        return (
            record is None
            or record["spawned"]
            or (unmapped_docs and path in graph.doc_tests)
            or not wanted.isdisjoint(record["reached"])
        )

    dropped = []
    for entry, reason in list(tests.items()):
        if not reason.startswith(MODULE_REASON):
            continue
        files = _test_files(root, [entry])
        kept = [path for path in files if keep(path)]
        if len(kept) < len(files):
            del tests[entry]
            for path in kept:
                tests.setdefault(path, reason + " (trace)")
            dropped += sorted(set(files) - set(kept))
    return {
        "used": True,
        "commit": commit,
        "changed_since_map": len(changes),
        "unmapped": sorted(unmapped),
        "dropped": sorted(set(dropped) - set(tests)),
    }


def _top_level_tests(path: Path) -> list[str]:
    """The module-level test functions and Test classes pytest collects from one file."""
    return [
        node.name
        for node in ast.parse(path.read_text(encoding="utf-8")).body
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test"))
        or (isinstance(node, ast.ClassDef) and node.name.startswith("Test"))
    ]


def test_chunks(root: Path, tests: Iterable[str], count: int) -> list[list[str]]:
    """Split the selected test files into at most `count` pytest runs of similar recorded duration.

    Longest first: the gate starts the chunks in this order on its --jobs workers.
    """
    files = _test_files(root, tests)
    recorded = load_durations(root, cached=True)
    sizes = {name: (root / name).stat().st_size for name in files}
    known = [name for name in recorded if name in sizes]
    # A file without a record (a new test) is estimated from its size at the recorded rate.
    rate = sum(recorded[n] for n in known) / max(1, sum(sizes[n] for n in known)) if known else 1.0
    cost = {name: recorded.get(name, sizes[name] * rate) for name in files}
    # A file longer than a fair chunk would set the gate's wall time on its own: split it into
    # its top-level tests (pytest node ids) at an even share of its recorded time.
    fair = sum(cost.values()) / count
    for name in [name for name in files if cost[name] > fair]:
        nodes = _top_level_tests(root / name)
        if len(nodes) > 1:
            share = cost.pop(name) / len(nodes)
            cost.update({f"{name}::{node}": share for node in nodes})
    chunks: list[tuple[float, list[str]]] = [(0.0, []) for _ in range(count)]
    for name in sorted(cost, key=lambda name: (-cost[name], name)):
        index = min(range(count), key=lambda i: chunks[i][0])
        total, chunk = chunks[index]
        chunks[index] = (total + cost[name], [*chunk, name])
    return [sorted(chunk) for _, chunk in sorted(chunks, key=lambda item: -item[0]) if chunk]


def lint_files(root: Path, changed: list[str]) -> list[str]:
    return [
        path
        for path in changed
        if path.endswith(".py")
        and (path.startswith(LINT_SCOPE) or path in LINT_TOOLS)
        and (root / path).is_file()
    ]
