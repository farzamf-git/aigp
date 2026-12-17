"""Pure validators for reusable deployment contracts."""

from __future__ import annotations

import re
from collections import Counter
from fnmatch import fnmatchcase
from heapq import heapify, heappop, heappush

from agentic_harness_testing.deployment_contracts.models import (
    IAMActionSet,
    IAMCoverageReport,
    InfrastructureReferenceGraph,
    OperationInventory,
    ReferenceGraphReport,
    ValidationIssue,
)

_SECRET_TOKENS = frozenset(
    {
        "accesskey",
        "apikey",
        "credential",
        "credentials",
        "password",
        "privatekey",
        "secret",
        "secretkey",
        "token",
    }
)


def action_is_covered(requested_action: str, supplied_pattern: str) -> bool:
    """Return whether an IAM action pattern covers a concrete requested action."""

    return fnmatchcase(requested_action.casefold(), supplied_pattern.casefold())


def validate_iam_coverage(
    inventory: OperationInventory,
    supplied: IAMActionSet,
) -> IAMCoverageReport:
    """Validate IAM coverage derived from an explicit operation inventory."""

    missing = tuple(
        action
        for action in inventory.required_actions
        if not any(action_is_covered(action, pattern) for pattern in supplied.actions)
    )
    issues = tuple(
        ValidationIssue(
            code="iam.action_not_covered",
            subject=action,
            message=f"required IAM action {action!r} is not covered by the supplied action set",
        )
        for action in missing
    )
    return IAMCoverageReport(
        inventory_digest=inventory.digest,
        action_set_digest=supplied.digest,
        required_actions=inventory.required_actions,
        supplied_actions=supplied.actions,
        missing_actions=missing,
        issues=issues,
    )


def _is_secret_like(key: str) -> bool:
    tokens = tuple(filter(None, re.split(r"[^a-z0-9]+", key.casefold())))
    joined = "".join(tokens)
    return any(token in _SECRET_TOKENS for token in tokens) or any(
        marker in joined for marker in _SECRET_TOKENS
    )


def _producer_order(
    dependencies: dict[str, tuple[str, ...]],
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    dependants: dict[str, list[str]] = {key: [] for key in dependencies}
    indegree = {key: 0 for key in dependencies}
    for key, required in dependencies.items():
        known = tuple(value for value in required if value in dependencies)
        indegree[key] = len(known)
        for dependency in known:
            dependants[dependency].append(key)

    ready = [key for key, count in indegree.items() if count == 0]
    heapify(ready)
    ordered: list[str] = []
    while ready:
        key = heappop(ready)
        ordered.append(key)
        for dependant in sorted(dependants[key]):
            indegree[dependant] -= 1
            if indegree[dependant] == 0:
                heappush(ready, dependant)
    cyclic = tuple(sorted(key for key, count in indegree.items() if count > 0))
    return tuple(ordered), cyclic


def validate_reference_graph(graph: InfrastructureReferenceGraph) -> ReferenceGraphReport:
    """Validate reference ownership, required consumers, secrecy, and dependency order."""

    issues: list[ValidationIssue] = []
    producer_counts = Counter(producer.key for producer in graph.producers)
    duplicate_keys = {key for key, count in producer_counts.items() if count > 1}
    for key in sorted(duplicate_keys):
        owners = sorted(producer.owner for producer in graph.producers if producer.key == key)
        issues.append(
            ValidationIssue(
                code="reference.duplicate_producer",
                subject=key,
                message=f"reference {key!r} has multiple producers: {owners}",
            )
        )

    keys = set(producer_counts)
    for key in sorted(
        {item.key for item in (*graph.producers, *graph.consumers) if _is_secret_like(item.key)}
    ):
        issues.append(
            ValidationIssue(
                code="reference.secret_like_key",
                subject=key,
                message=f"reference key {key!r} appears to contain secret material",
            )
        )

    for consumer in graph.consumers:
        if consumer.required and consumer.key not in keys:
            issues.append(
                ValidationIssue(
                    code="reference.unknown_required_consumer",
                    subject=f"{consumer.owner}:{consumer.key}",
                    message=(
                        f"required consumer {consumer.owner!r} references unknown key "
                        f"{consumer.key!r}"
                    ),
                )
            )

    unambiguous = {
        producer.key: producer for producer in graph.producers if producer.key not in duplicate_keys
    }
    for producer in unambiguous.values():
        for dependency in producer.dependencies:
            if dependency not in keys:
                issues.append(
                    ValidationIssue(
                        code="reference.unknown_producer_dependency",
                        subject=f"{producer.key}:{dependency}",
                        message=(
                            f"producer {producer.key!r} depends on unknown reference {dependency!r}"
                        ),
                    )
                )

    dependencies = {
        key: tuple(dependency for dependency in producer.dependencies if dependency in unambiguous)
        for key, producer in unambiguous.items()
    }
    order, cyclic = _producer_order(dependencies)
    if cyclic:
        issues.append(
            ValidationIssue(
                code="reference.producer_dependency_cycle",
                subject=",".join(cyclic),
                message=f"producer dependency cycle detected among: {list(cyclic)}",
            )
        )

    return ReferenceGraphReport(
        graph_digest=graph.digest,
        producer_order=order,
        issues=tuple(issues),
    )
