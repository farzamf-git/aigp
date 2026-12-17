"""Static public-API snapshots for intentional compatibility management."""

from __future__ import annotations

import ast
import json
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentic_harness_testing.publication.versioning import load_release_version


@dataclass(frozen=True, slots=True)
class ApiCompatibility:
    """Difference between the checked-in baseline and current explicit exports."""

    added: tuple[str, ...]
    removed: tuple[str, ...]

    @property
    def compatible(self) -> bool:
        """Additions are compatible; removals require an intentional major release."""

        return not self.removed

    @property
    def fresh(self) -> bool:
        """The checked-in baseline exactly describes the current public surface."""

        return not self.added and not self.removed


def _module_name(source_root: Path, path: Path) -> str:
    relative = path.relative_to(source_root)
    parts = list(relative.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def _value(node: ast.AST, values: dict[str, Any]) -> Any:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        result: list[str] = []
        for item in node.elts:
            if isinstance(item, ast.Starred):
                result.extend(_value(item.value, values))
            else:
                result.append(_value(item, values))
        return result
    if isinstance(node, ast.Dict):
        return {
            _value(key, values): _value(value, values)
            for key, value in zip(node.keys, node.values, strict=True)
            if key is not None
        }
    if isinstance(node, ast.Name):
        if node.id not in values:
            return [f"@{node.id}"]
        value = values[node.id]
        return list(value) if isinstance(value, dict) else value
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "sorted"
        and len(node.args) == 1
    ):
        return sorted(_value(node.args[0], values))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return [*_value(node.left, values), *_value(node.right, values)]
    raise RuntimeError(
        f"unsupported public API expression: {ast.dump(node, include_attributes=False)}"
    )


def _exports(path: Path) -> tuple[str, ...] | None:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    values: dict[str, Any] = {}
    exports: tuple[str, ...] | None = None
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom):
            for alias in statement.names:
                if alias.name == "__all__":
                    name = alias.asname or alias.name
                    values[name] = [f"@{statement.module or ''}.__all__"]
                    if name == "__all__":
                        exports = tuple(values[name])
        if isinstance(statement, ast.Assign):
            names = [target.id for target in statement.targets if isinstance(target, ast.Name)]
            for name in names:
                try:
                    values[name] = _value(statement.value, values)
                except RuntimeError:
                    continue
                if name == "__all__":
                    exports = tuple(sorted(set(values[name])))
        elif isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name):
            try:
                values[statement.target.id] = _value(statement.value, values)
            except RuntimeError:
                continue
            if statement.target.id == "__all__":
                exports = tuple(sorted(set(values[statement.target.id])))
    return exports


def build_public_api_snapshot(repository_root: Path) -> dict[str, object]:
    """Build a deterministic snapshot of every explicit ``__all__`` contract."""

    topology = tomllib.loads(
        (repository_root / "blueprints/release/package-topology.toml").read_text(encoding="utf-8")
    )
    modules: dict[str, list[str]] = {}
    for definition in topology["distributions"].values():
        project = repository_root / str(definition["project_path"])
        source_root = project / "src"
        package_root = source_root / str(definition["import_name"])
        for path in sorted(package_root.rglob("*.py")):
            exports = _exports(path)
            if exports is not None:
                modules[_module_name(source_root, path)] = list(exports)
    return {
        "schema_version": "1",
        "release_version": load_release_version(repository_root).value,
        "policy": "explicit-__all__",
        "modules": modules,
    }


def _flatten(snapshot: dict[str, object]) -> set[str]:
    modules = snapshot.get("modules")
    if not isinstance(modules, dict):
        raise RuntimeError("public API snapshot is missing modules")
    return {
        f"{module}:{symbol}"
        for module, symbols in modules.items()
        if isinstance(symbols, list)
        for symbol in symbols
    }


def check_public_api_snapshot(repository_root: Path) -> ApiCompatibility:
    """Require a fresh baseline and report additions/removals precisely."""

    topology = tomllib.loads(
        (repository_root / "blueprints/release/package-topology.toml").read_text(encoding="utf-8")
    )
    baseline_path = repository_root / str(topology["public_api_snapshot"])
    if not baseline_path.is_file():
        raise RuntimeError("AIGP public API baseline does not exist")
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    current = build_public_api_snapshot(repository_root)
    if baseline.get("schema_version") != "1":
        raise RuntimeError("unsupported AIGP public API snapshot schema")
    old = _flatten(baseline)
    new = _flatten(current)
    result = ApiCompatibility(
        added=tuple(sorted(new - old)),
        removed=tuple(sorted(old - new)),
    )
    if not result.fresh:
        detail = []
        if result.removed:
            detail.append(f"removed={list(result.removed[:20])}")
        if result.added:
            detail.append(f"added={list(result.added[:20])}")
        raise RuntimeError(
            "AIGP public API baseline is stale; review compatibility and regenerate: "
            + "; ".join(detail)
        )
    return result


def write_public_api_snapshot(repository_root: Path) -> Path:
    """Write the reviewed API baseline for the current release."""

    topology = tomllib.loads(
        (repository_root / "blueprints/release/package-topology.toml").read_text(encoding="utf-8")
    )
    path = repository_root / str(topology["public_api_snapshot"])
    path.write_text(
        json.dumps(build_public_api_snapshot(repository_root), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


__all__ = [
    "ApiCompatibility",
    "build_public_api_snapshot",
    "check_public_api_snapshot",
    "write_public_api_snapshot",
]
