"""Deterministic, authorization-aware narrowing of Gateway tool exposure."""

from __future__ import annotations

import warnings
from collections.abc import Callable, Collection, Iterable

from pydantic import Field

from agentic_harness.control_plane.gateway.errors import GatewayAuthorizationError, GatewayError
from agentic_harness.control_plane.gateway.targets.api.definition import ApiGatewayTargetDefinition
from agentic_harness.control_plane.gateway.targets.mcp.definition import (
    McpTargetDefinition,
    ToolMetadata,
    ToolScopePolicy,
    ToolTagMatchMode,
)
from agentic_harness.shared.contracts import ImmutableSchema

type ToolTargetDefinition = McpTargetDefinition | ApiGatewayTargetDefinition
type ToolAuthorizationPredicate = Callable[[ToolMetadata], bool]


class ToolScopeLimitError(GatewayError):
    """A scoped selection exceeded its configured hard exposure limit."""


class ToolScopeWarning(UserWarning):
    """A scoped selection exceeded its configured warning exposure limit."""


class ToolSelectionEvidence(ImmutableSchema):
    """Bounded, content-free evidence for one deterministic selection."""

    target_ref: str = Field(min_length=1, max_length=256)
    outcome: str = Field(pattern=r"^(selected|hard_limit_rejected)$")
    candidate_count: int = Field(ge=0)
    declared_count: int = Field(ge=0)
    tag_matched_count: int = Field(ge=0)
    authorization_checked_count: int = Field(ge=0)
    authorization_denied_count: int = Field(ge=0)
    authorization_error_count: int = Field(ge=0)
    authorized_count: int = Field(ge=0)
    selected_count: int = Field(ge=0)
    warning_limit: int = Field(ge=1)
    hard_limit: int = Field(ge=1)
    warning_exceeded: bool = False


type ToolSelectionEvidenceHook = Callable[[ToolSelectionEvidence], None]


def select_task_scoped_tools(
    definition: ToolTargetDefinition,
    candidate_names: Iterable[str],
    *,
    task_tags: Collection[str] = (),
    capability_tags: Collection[str] = (),
    authorize: ToolAuthorizationPredicate,
    policy: ToolScopePolicy | None = None,
    evidence_hook: ToolSelectionEvidenceHook | None = None,
) -> tuple[str, ...]:
    """Narrow target-advertised tools without ever adding a candidate.

    ``candidate_names`` must be the tools advertised by the target after native
    AgentCore target filtering. MCP ``tool_names`` and optional metadata provide
    an additional declaration boundary. Requested task and capability tags are
    matched independently, then every surviving tool is passed to the injected
    authorization predicate. Predicate failures deny only that tool.
    """

    resolved_policy = policy or definition.tool_scope or ToolScopePolicy()
    candidates = tuple(
        sorted({candidate.strip() for candidate in candidate_names if candidate.strip()})
    )
    metadata = tuple(definition.tool_metadata)
    metadata_by_name = {item.name: item for item in metadata}
    declared = tuple(
        candidate
        for candidate in candidates
        if _is_target_declared(definition, candidate, metadata)
    )
    requested_task_tags = _canonical_tags(task_tags)
    requested_capability_tags = _canonical_tags(capability_tags)
    tag_matched: list[tuple[str, ToolMetadata]] = []
    for candidate in declared:
        item = _metadata_for_candidate(
            candidate,
            metadata_by_name,
            target_name=definition.name,
        )
        if item is None:
            item = ToolMetadata(name=candidate)
        if not _matches_tags(item.task_tags, requested_task_tags, resolved_policy.task_match):
            continue
        if not _matches_tags(
            item.capability_tags,
            requested_capability_tags,
            resolved_policy.capability_match,
        ):
            continue
        tag_matched.append((candidate, item))

    selected: list[str] = []
    denied_count = 0
    error_count = 0
    for candidate, item in tag_matched:
        try:
            allowed = authorize(item)
        except Exception:  # noqa: BLE001 - authorization predicates fail closed
            error_count += 1
            continue
        if allowed is not True:
            denied_count += 1
            continue
        selected.append(candidate)

    warning_exceeded = len(selected) > resolved_policy.warning_limit
    hard_limit_exceeded = len(selected) > resolved_policy.hard_limit
    evidence = ToolSelectionEvidence(
        target_ref=definition.ref,
        outcome="hard_limit_rejected" if hard_limit_exceeded else "selected",
        candidate_count=len(candidates),
        declared_count=len(declared),
        tag_matched_count=len(tag_matched),
        authorization_checked_count=len(tag_matched),
        authorization_denied_count=denied_count,
        authorization_error_count=error_count,
        authorized_count=len(selected),
        selected_count=0 if hard_limit_exceeded else len(selected),
        warning_limit=resolved_policy.warning_limit,
        hard_limit=resolved_policy.hard_limit,
        warning_exceeded=warning_exceeded,
    )
    _emit_evidence(evidence_hook, evidence)
    if hard_limit_exceeded:
        raise ToolScopeLimitError(
            "scoped tool selection exceeded the configured hard exposure limit"
        )
    if warning_exceeded and resolved_policy.emit_runtime_warning:
        warnings.warn(
            "scoped tool selection exceeded the configured warning exposure limit",
            ToolScopeWarning,
            stacklevel=2,
        )
    return tuple(selected)


def _is_target_declared(
    definition: ToolTargetDefinition,
    candidate: str,
    metadata: tuple[ToolMetadata, ...],
) -> bool:
    if isinstance(definition, McpTargetDefinition) and definition.tool_names:
        return any(
            _names_match(candidate, name, target_name=definition.name)
            for name in definition.tool_names
        )
    if metadata:
        return any(
            _names_match(candidate, item.name, target_name=definition.name) for item in metadata
        )
    return True


def _metadata_for_candidate(
    candidate: str,
    metadata_by_name: dict[str, ToolMetadata],
    *,
    target_name: str,
) -> ToolMetadata | None:
    exact = metadata_by_name.get(candidate)
    if exact is not None:
        return exact
    matches = [
        item
        for name, item in metadata_by_name.items()
        if _names_match(candidate, name, target_name=target_name)
    ]
    return matches[0] if len(matches) == 1 else None


def _names_match(candidate: str, declared: str, *, target_name: str) -> bool:
    if candidate == declared:
        return True
    declared_parts = declared.split("___")
    candidate_parts = candidate.split("___")
    if len(declared_parts) == 1:
        return candidate_parts[-1] == declared and all(
            namespace == target_name for namespace in candidate_parts[:-1]
        )
    if len(declared_parts) == 2:
        target, tool = declared_parts
        return (
            len(candidate_parts) >= 2
            and candidate_parts[-1] == tool
            and all(namespace == target for namespace in candidate_parts[:-1])
        )
    return candidate.endswith(f"___{declared}")


def _canonical_tags(tags: Collection[str]) -> frozenset[str]:
    return frozenset(tag.strip().lower() for tag in tags if tag.strip())


def _matches_tags(
    declared: tuple[str, ...],
    requested: frozenset[str],
    mode: ToolTagMatchMode,
) -> bool:
    if not requested:
        return True
    declared_set = frozenset(declared)
    if mode is ToolTagMatchMode.ALL:
        return requested.issubset(declared_set)
    return bool(requested.intersection(declared_set))


def _emit_evidence(
    hook: ToolSelectionEvidenceHook | None,
    evidence: ToolSelectionEvidence,
) -> None:
    if hook is None:
        return
    try:
        hook(evidence)
    except Exception:  # noqa: BLE001 - telemetry must not affect authorization
        return


def require_tool_authorizer(
    authorize: ToolAuthorizationPredicate | None,
) -> ToolAuthorizationPredicate:
    """Fail closed when task scoping is requested without an authorizer."""

    if authorize is None:
        raise GatewayAuthorizationError(
            "task-scoped tool selection requires an authorization predicate"
        )
    return authorize


__all__ = [
    "ToolAuthorizationPredicate",
    "ToolScopeLimitError",
    "ToolScopeWarning",
    "ToolSelectionEvidence",
    "ToolSelectionEvidenceHook",
    "require_tool_authorizer",
    "select_task_scoped_tools",
]
