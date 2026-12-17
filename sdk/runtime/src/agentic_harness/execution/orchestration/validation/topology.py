"""Fail-fast graph and production metadata validation."""

from __future__ import annotations

from dataclasses import dataclass

from agentic_harness.execution.orchestration.definitions import (
    JoinMode,
    OrchestrationPlan,
    VerificationIndependence,
)


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str
    step_id: str | None = None


class GraphValidationError(ValueError):
    """Raised when a graph cannot be executed under the selected profile."""

    def __init__(self, issues: tuple[ValidationIssue, ...]) -> None:
        self.issues = issues
        detail = "; ".join(
            f"{issue.code}{f'[{issue.step_id}]' if issue.step_id else ''}: {issue.message}"
            for issue in issues
        )
        super().__init__(detail)


class GraphValidator:
    """Validate topology and, optionally, production control declarations."""

    def __init__(self, *, production: bool = False) -> None:
        self._production = production

    def validate(self, plan: OrchestrationPlan) -> None:
        issues = self.inspect(plan)
        if issues:
            raise GraphValidationError(issues)

    def inspect(self, plan: OrchestrationPlan) -> tuple[ValidationIssue, ...]:
        graph = plan.graph
        dependencies = graph.effective_dependencies()
        issues: list[ValidationIssue] = []

        cycle = _find_cycle(dependencies)
        if cycle:
            issues.append(
                ValidationIssue(
                    "cyclic-dependencies",
                    "dependency cycles are not executable; model repetition with LoopPolicy",
                    cycle[0],
                )
            )

        terminal = graph.terminal_step
        if self._production and terminal is None:
            issues.append(
                ValidationIssue(
                    "missing-terminal",
                    "production graphs require one explicit terminal verification step",
                )
            )

        if terminal is not None and not cycle:
            descendants = _nodes_reaching(terminal.id, dependencies)
            for step in graph.steps:
                if step.id not in descendants and not step.optional:
                    issues.append(
                        ValidationIssue(
                            "no-terminal-path",
                            f"required step does not lead to terminal {terminal.id!r}",
                            step.id,
                        )
                    )

        if self._production:
            if plan.version == "legacy":
                issues.append(
                    ValidationIssue(
                        "unversioned-plan",
                        "production execution requires an explicit immutable graph version",
                    )
                )
            if not plan.schema_version.startswith("2."):
                issues.append(
                    ValidationIssue(
                        "graph-schema-version",
                        "production execution requires the governed graph v2 contract",
                    )
                )
            for step in graph.steps:
                issues.extend(self._production_step_issues(step, plan))

        for step in graph.steps:
            if step.join.mode is not JoinMode.ALL and not step.depends_on:
                issues.append(
                    ValidationIssue(
                        "join-without-dependencies",
                        f"{step.join.mode.value} join requires declared dependencies",
                        step.id,
                    )
                )
            if (
                step.dynamic_expansion is not None
                and plan.allowed_targets
                and not step.dynamic_expansion.allowed_target_refs.issubset(
                    plan.allowed_targets
                )
            ):
                issues.append(
                    ValidationIssue(
                        "dynamic-target",
                        "dynamic expansion contains targets outside the plan allowlist",
                        step.id,
                    )
                )

        return tuple(issues)

    @staticmethod
    def _production_step_issues(step, plan: OrchestrationPlan) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        required = {
            "operation": step.operation,
            "input-contract": step.input_contract_ref,
            "output-contract": step.output_contract_ref,
            "authorization-action": step.authorization_action,
            "role-contract": step.role_ref,
            "condition-contract": step.condition_ref,
        }
        for code, value in required.items():
            if not value:
                issues.append(ValidationIssue(code, f"production step requires {code}", step.id))
        if not step.context_fields:
            issues.append(
                ValidationIssue(
                    "context-contract",
                    "production step requires an explicit context-field whitelist",
                    step.id,
                )
            )
        if not step.terminal:
            if not step.target_ref:
                issues.append(
                    ValidationIssue(
                        "target",
                        "non-terminal production step requires a registry target reference",
                        step.id,
                    )
                )
            elif plan.allowed_targets and step.target_ref not in plan.allowed_targets:
                issues.append(
                    ValidationIssue(
                        "unknown-target",
                        f"target {step.target_ref!r} is outside the plan allowlist",
                        step.id,
                    )
                )
        if step.terminal and not step.verification_required:
            issues.append(
                ValidationIssue(
                    "terminal-verification",
                    "terminal step must explicitly require independent verification",
                    step.id,
                )
            )
        if step.terminal and step.acceptance is None:
            issues.append(
                ValidationIssue(
                    "acceptance-contract",
                    "terminal step requires machine-readable acceptance criteria",
                    step.id,
                )
            )
        if step.terminal and step.verification is None:
            issues.append(
                ValidationIssue(
                    "checker-contract",
                    "terminal step requires an independent maker-checker policy",
                    step.id,
                )
            )
        elif step.terminal and step.verification is not None:
            required_independence = {
                VerificationIndependence.IDENTITY,
                VerificationIndependence.AUTHORITY,
            }
            if not required_independence.issubset(step.verification.independence):
                issues.append(
                    ValidationIssue(
                        "checker-independence",
                        "production checker requires independent identity and authority",
                        step.id,
                    )
                )
            if step.role_ref != step.verification.checker_role_ref:
                issues.append(
                    ValidationIssue(
                        "checker-role",
                        "terminal role must match VerificationPolicy.checker_role_ref",
                        step.id,
                    )
                )
        return issues


def _find_cycle(dependencies: dict[str, tuple[str, ...]]) -> tuple[str, ...]:
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(node: str, path: tuple[str, ...]) -> tuple[str, ...]:
        if node in visiting:
            return (*path, node)
        if node in visited:
            return ()
        visiting.add(node)
        for dependency in dependencies[node]:
            cycle = visit(dependency, (*path, node))
            if cycle:
                return cycle
        visiting.remove(node)
        visited.add(node)
        return ()

    for node in dependencies:
        cycle = visit(node, ())
        if cycle:
            return cycle
    return ()


def _nodes_reaching(
    terminal_id: str,
    dependencies: dict[str, tuple[str, ...]],
) -> set[str]:
    """Return terminal and every transitive prerequisite of it."""

    result: set[str] = set()
    pending = [terminal_id]
    while pending:
        node = pending.pop()
        if node in result:
            continue
        result.add(node)
        pending.extend(dependencies[node])
    return result
