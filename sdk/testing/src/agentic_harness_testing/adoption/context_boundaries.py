"""Static certification that context-sensitive calls carry boundary proof."""

from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ContextBoundaryCallRule:
    """One family of calls that must carry an explicit proof keyword."""

    kind: str
    call_names: frozenset[str]
    proof_keyword: str = "context_boundary"


@dataclass(frozen=True, slots=True)
class ContextBoundaryCallViolation:
    """One context-sensitive call that omitted its proof."""

    path: str
    line: int
    callable_name: str
    call_name: str
    kind: str
    proof_keyword: str

    def render(self) -> str:
        """Return a stable CI/review representation."""

        return (
            f"{self.path}:{self.line}: {self.callable_name} calls {self.call_name} "
            f"without {self.proof_keyword}= ({self.kind})"
        )


class ContextBoundaryCallError(ValueError):
    """A consumer can reach dynamic context without an explicit boundary proof."""


def validate_context_boundary_calls(
    source_roots: Iterable[str | Path],
    rules: Iterable[ContextBoundaryCallRule],
    *,
    repository_root: str | Path | None = None,
    excluded_path_prefixes: Iterable[str] = (),
) -> tuple[ContextBoundaryCallViolation, ...]:
    """Require configured calls to pass an explicit context-boundary proof."""

    root = Path(repository_root).resolve() if repository_root is not None else None
    prefixes = tuple(str(value).rstrip("/") + "/" for value in excluded_path_prefixes)
    configured = tuple(rules)
    violations: list[ContextBoundaryCallViolation] = []
    for source_root in sorted(Path(value).resolve() for value in source_roots):
        if not source_root.is_dir():
            raise ContextBoundaryCallError(
                f"context-boundary source root does not exist: {source_root}"
            )
        for path in sorted(source_root.rglob("*.py")):
            display = str(path.relative_to(root)) if root and path.is_relative_to(root) else str(path)
            if any(display.startswith(prefix) for prefix in prefixes):
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            visitor = _BoundaryVisitor(display, configured)
            visitor.visit(tree)
            violations.extend(visitor.violations)
    if violations:
        detail = "\n".join(
            item.render()
            for item in sorted(
                violations,
                key=lambda item: (item.path, item.line, item.kind, item.call_name),
            )
        )
        raise ContextBoundaryCallError(
            "context-sensitive calls bypass explicit compilation proof:\n" + detail
        )
    return ()


class _BoundaryVisitor(ast.NodeVisitor):
    def __init__(self, path: str, rules: tuple[ContextBoundaryCallRule, ...]) -> None:
        self.path = path
        self.rules = rules
        self.callable_stack: list[str] = []
        self.violations: list[ContextBoundaryCallViolation] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_callable(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_callable(node)

    def _visit_callable(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self.callable_stack.append(node.name)
        self.generic_visit(node)
        self.callable_stack.pop()

    def visit_Call(self, node: ast.Call) -> None:
        call_name = _terminal_call_name(node.func)
        for rule in self.rules:
            if call_name not in rule.call_names:
                continue
            if not any(keyword.arg == rule.proof_keyword for keyword in node.keywords):
                self.violations.append(
                    ContextBoundaryCallViolation(
                        path=self.path,
                        line=node.lineno,
                        callable_name=".".join(self.callable_stack) or "<module>",
                        call_name=call_name,
                        kind=rule.kind,
                        proof_keyword=rule.proof_keyword,
                    )
                )
        self.generic_visit(node)


def _terminal_call_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


__all__ = [
    "ContextBoundaryCallError",
    "ContextBoundaryCallRule",
    "ContextBoundaryCallViolation",
    "validate_context_boundary_calls",
]
