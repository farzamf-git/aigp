"""Static certification of a consumer's imports from the public AIGP SDK."""

from __future__ import annotations

import ast
import importlib
import json
from collections.abc import Iterable
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

_HARNESS_PREFIXES = (
    "agentic_harness",
    "agentic_harness_delivery",
    "agentic_harness_testing",
)


@dataclass(frozen=True, slots=True)
class ConsumerImportViolation:
    """One import that bypasses or cannot resolve through the public SDK."""

    path: str
    line: int
    module: str
    symbol: str | None
    reason: str

    def render(self) -> str:
        """Return a stable review-friendly representation."""

        target = self.module if self.symbol is None else f"{self.module}:{self.symbol}"
        return f"{self.path}:{self.line}: {target} ({self.reason})"


class ConsumerImportBoundaryError(ValueError):
    """A consumer imports an internal or unavailable AIGP implementation seam."""


def validate_consumer_sdk_imports(
    source_roots: Iterable[str | Path],
    *,
    repository_root: str | Path | None = None,
    public_modules: Iterable[str] | None = None,
) -> tuple[ConsumerImportViolation, ...]:
    """Require imports to use modules in the reviewed public SDK baseline."""

    root = Path(repository_root).resolve() if repository_root is not None else None
    allowed_modules = frozenset(public_modules or public_sdk_module_allowlist())
    violations: list[ConsumerImportViolation] = []
    for source_root in sorted(Path(value).resolve() for value in source_roots):
        if not source_root.is_dir():
            raise ConsumerImportBoundaryError(
                f"consumer SDK source root does not exist: {source_root}"
            )
        for path in sorted(source_root.rglob("*.py")):
            display = str(path.relative_to(root)) if root and path.is_relative_to(root) else str(path)
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and _is_harness_module(node.module):
                    violations.extend(
                        _validate_from_import(display, node, allowed_modules=allowed_modules)
                    )
                elif isinstance(node, ast.Import):
                    violations.extend(
                        _validate_module_import(display, node, allowed_modules=allowed_modules)
                    )
    if violations:
        detail = "\n".join(item.render() for item in sorted(violations, key=_violation_key))
        raise ConsumerImportBoundaryError(
            "consumer imports bypass the explicit AIGP SDK surface:\n" + detail
        )
    return ()


def load_public_api_snapshot() -> dict[str, Any]:
    """Load the reviewed public SDK baseline shipped with the Testing package."""

    packaged = resources.files("agentic_harness_testing").joinpath(
        "_resources/public-api-v1.json"
    )
    if packaged.is_file():
        return json.loads(packaged.read_text(encoding="utf-8"))

    source_path = next(
        (
            parent / "blueprints" / "release" / "public-api-v1.json"
            for parent in Path(__file__).resolve().parents
            if (parent / "blueprints" / "release" / "public-api-v1.json").is_file()
        ),
        None,
    )
    if source_path is None:
        raise ConsumerImportBoundaryError(
            "reviewed AIGP public API baseline is not packaged or available from source"
        )
    return json.loads(source_path.read_text(encoding="utf-8"))


def public_sdk_module_allowlist(
    snapshot: dict[str, Any] | None = None,
) -> tuple[str, ...]:
    """Return the machine-readable set of modules applications may import."""

    document = snapshot or load_public_api_snapshot()
    if document.get("schema_version") != "1":
        raise ConsumerImportBoundaryError("unsupported AIGP public API snapshot schema")
    modules = document.get("modules")
    if not isinstance(modules, dict) or not modules:
        raise ConsumerImportBoundaryError("AIGP public API baseline has no modules")
    return tuple(sorted(str(module) for module in modules))


def _is_harness_module(module: str | None) -> bool:
    return bool(module) and any(
        module == prefix or module.startswith(prefix + ".") for prefix in _HARNESS_PREFIXES
    )


def _private_module(module: str) -> bool:
    return any(part.startswith("_") for part in module.split("."))


def _load_exports(module: str) -> tuple[set[str] | None, str | None]:
    try:
        loaded = importlib.import_module(module)
    except (ImportError, RuntimeError, ValueError) as error:
        return None, f"module unavailable: {type(error).__name__}"
    exports = getattr(loaded, "__all__", None)
    if not isinstance(exports, (list, tuple, set, frozenset)):
        return None, "module has no explicit __all__ contract"
    return {str(value) for value in exports}, None


def _validate_from_import(
    path: str,
    node: ast.ImportFrom,
    *,
    allowed_modules: frozenset[str],
) -> list[ConsumerImportViolation]:
    assert node.module is not None
    if _private_module(node.module):
        return [
            ConsumerImportViolation(
                path, node.lineno, node.module, None, "private module segment"
            )
        ]
    if node.module not in allowed_modules:
        return [
            ConsumerImportViolation(
                path,
                node.lineno,
                node.module,
                None,
                "module is absent from the reviewed public API baseline",
            )
        ]
    exports, error = _load_exports(node.module)
    if error is not None:
        return [ConsumerImportViolation(path, node.lineno, node.module, None, error)]
    assert exports is not None
    violations: list[ConsumerImportViolation] = []
    for alias in node.names:
        if alias.name == "*":
            violations.append(
                ConsumerImportViolation(
                    path, node.lineno, node.module, alias.name, "wildcard import"
                )
            )
        elif alias.name.startswith("_"):
            violations.append(
                ConsumerImportViolation(
                    path, node.lineno, node.module, alias.name, "private symbol"
                )
            )
        elif alias.name not in exports:
            violations.append(
                ConsumerImportViolation(
                    path, node.lineno, node.module, alias.name, "symbol is not exported"
                )
            )
    return violations


def _validate_module_import(
    path: str,
    node: ast.Import,
    *,
    allowed_modules: frozenset[str],
) -> list[ConsumerImportViolation]:
    violations: list[ConsumerImportViolation] = []
    for alias in node.names:
        if not _is_harness_module(alias.name):
            continue
        if _private_module(alias.name):
            violations.append(
                ConsumerImportViolation(
                    path, node.lineno, alias.name, None, "private module segment"
                )
            )
            continue
        if alias.name not in allowed_modules:
            violations.append(
                ConsumerImportViolation(
                    path,
                    node.lineno,
                    alias.name,
                    None,
                    "module is absent from the reviewed public API baseline",
                )
            )
            continue
        _, error = _load_exports(alias.name)
        if error is not None:
            violations.append(ConsumerImportViolation(path, node.lineno, alias.name, None, error))
    return violations


def _violation_key(value: ConsumerImportViolation) -> tuple[str, int, str, str]:
    return value.path, value.line, value.module, value.symbol or ""


__all__ = [
    "ConsumerImportBoundaryError",
    "ConsumerImportViolation",
    "load_public_api_snapshot",
    "public_sdk_module_allowlist",
    "validate_consumer_sdk_imports",
]
