"""Immutable deployment-contract inputs and deterministic validation reports."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from typing import Any

_ACTION_PATTERN = re.compile(r"^[A-Za-z0-9*?_-]+:[A-Za-z0-9*?_-]+$")
_REFERENCE_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:[._/-][a-z0-9]+)*$")


def _require_text(value: str, *, field_name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{field_name} must not be empty")
    return normalized


def _canonical_digest(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _normalize_actions(
    actions: tuple[str, ...],
    *,
    allow_wildcards: bool,
    require_nonempty: bool,
) -> tuple[str, ...]:
    normalized: set[str] = set()
    for action in actions:
        candidate = _require_text(action, field_name="IAM action")
        if candidate != "*" and not _ACTION_PATTERN.fullmatch(candidate):
            raise ValueError(f"invalid IAM action {candidate!r}")
        if not allow_wildcards and ("*" in candidate or "?" in candidate):
            raise ValueError(f"required IAM action must be concrete: {candidate!r}")
        normalized.add(candidate)
    if require_nonempty and not normalized:
        raise ValueError("at least one IAM action is required")
    return tuple(sorted(normalized, key=str.casefold))


def _normalize_reference_key(value: str, *, field_name: str) -> str:
    normalized = _require_text(value, field_name=field_name)
    if not _REFERENCE_KEY_PATTERN.fullmatch(normalized):
        raise ValueError(f"{field_name} must be a lowercase dotted or path-like key")
    return normalized


@dataclass(frozen=True, slots=True)
class OperationRequirement:
    """One provider operation and its exact required IAM actions."""

    owner: str
    provider: str
    service: str
    operation: str
    iam_actions: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "owner", _require_text(self.owner, field_name="owner"))
        object.__setattr__(self, "provider", _require_text(self.provider, field_name="provider"))
        object.__setattr__(self, "service", _require_text(self.service, field_name="service"))
        object.__setattr__(
            self,
            "operation",
            _require_text(self.operation, field_name="operation"),
        )
        object.__setattr__(
            self,
            "iam_actions",
            _normalize_actions(
                self.iam_actions,
                allow_wildcards=False,
                require_nonempty=True,
            ),
        )

    @property
    def requirement_id(self) -> str:
        """Return the stable identity of this operation requirement."""

        return ":".join((self.owner, self.provider, self.service, self.operation))


@dataclass(frozen=True, slots=True)
class OperationInventory:
    """Explicit operation inventory from which IAM requirements are derived."""

    requirements: tuple[OperationRequirement, ...]

    def __post_init__(self) -> None:
        ordered = tuple(sorted(self.requirements, key=lambda item: item.requirement_id))
        identifiers = tuple(item.requirement_id for item in ordered)
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("operation inventory contains duplicate requirements")
        object.__setattr__(self, "requirements", ordered)

    @property
    def required_actions(self) -> tuple[str, ...]:
        """Return all concrete actions required by the inventory."""

        return tuple(
            sorted(
                {action for item in self.requirements for action in item.iam_actions},
                key=str.casefold,
            )
        )

    @property
    def digest(self) -> str:
        """Return a deterministic content digest."""

        return _canonical_digest(asdict(self))


@dataclass(frozen=True, slots=True)
class IAMActionSet:
    """Supplied IAM actions or wildcard patterns used for coverage validation."""

    actions: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "actions",
            _normalize_actions(
                self.actions,
                allow_wildcards=True,
                require_nonempty=False,
            ),
        )

    @property
    def digest(self) -> str:
        """Return a deterministic content digest."""

        return _canonical_digest(asdict(self))


@dataclass(frozen=True, slots=True)
class ReferenceProducer:
    """A component that produces one infrastructure reference."""

    owner: str
    key: str
    dependencies: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "owner", _require_text(self.owner, field_name="owner"))
        object.__setattr__(
            self,
            "key",
            _normalize_reference_key(self.key, field_name="producer key"),
        )
        dependencies = tuple(
            sorted(
                {
                    _normalize_reference_key(value, field_name="producer dependency")
                    for value in self.dependencies
                }
            )
        )
        object.__setattr__(self, "dependencies", dependencies)


@dataclass(frozen=True, slots=True)
class ReferenceConsumer:
    """A component consuming an infrastructure reference."""

    owner: str
    key: str
    required: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "owner", _require_text(self.owner, field_name="owner"))
        object.__setattr__(
            self,
            "key",
            _normalize_reference_key(self.key, field_name="consumer key"),
        )


@dataclass(frozen=True, slots=True)
class InfrastructureReferenceGraph:
    """Declared infrastructure-reference producers and consumers."""

    producers: tuple[ReferenceProducer, ...]
    consumers: tuple[ReferenceConsumer, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "producers",
            tuple(sorted(self.producers, key=lambda item: (item.key, item.owner))),
        )
        object.__setattr__(
            self,
            "consumers",
            tuple(sorted(self.consumers, key=lambda item: (item.key, item.owner, item.required))),
        )

    @property
    def digest(self) -> str:
        """Return a deterministic content digest."""

        return _canonical_digest(asdict(self))


@dataclass(frozen=True, order=True, slots=True)
class ValidationIssue:
    """One deterministic, safe deployment-contract validation issue."""

    code: str
    subject: str
    message: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "code", _require_text(self.code, field_name="issue code"))
        object.__setattr__(
            self,
            "subject",
            _require_text(self.subject, field_name="issue subject"),
        )
        object.__setattr__(
            self,
            "message",
            _require_text(self.message, field_name="issue message"),
        )


@dataclass(frozen=True, slots=True)
class IAMCoverageReport:
    """Deterministic evidence that an IAM action set covers an operation inventory."""

    inventory_digest: str
    action_set_digest: str
    required_actions: tuple[str, ...]
    supplied_actions: tuple[str, ...]
    missing_actions: tuple[str, ...]
    issues: tuple[ValidationIssue, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "required_actions", tuple(sorted(set(self.required_actions))))
        object.__setattr__(self, "supplied_actions", tuple(sorted(set(self.supplied_actions))))
        object.__setattr__(self, "missing_actions", tuple(sorted(set(self.missing_actions))))
        object.__setattr__(self, "issues", tuple(sorted(set(self.issues))))

    @property
    def passed(self) -> bool:
        """Return whether every requested action is covered."""

        return not self.issues

    @property
    def digest(self) -> str:
        """Return a deterministic digest of inputs and findings."""

        return _canonical_digest(asdict(self))


@dataclass(frozen=True, slots=True)
class ReferenceGraphReport:
    """Deterministic evidence for infrastructure-reference graph integrity."""

    graph_digest: str
    producer_order: tuple[str, ...]
    issues: tuple[ValidationIssue, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "producer_order", tuple(self.producer_order))
        object.__setattr__(self, "issues", tuple(sorted(set(self.issues))))

    @property
    def passed(self) -> bool:
        """Return whether reference ownership and dependencies are valid."""

        return not self.issues

    @property
    def digest(self) -> str:
        """Return a deterministic digest of inputs and findings."""

        return _canonical_digest(asdict(self))
