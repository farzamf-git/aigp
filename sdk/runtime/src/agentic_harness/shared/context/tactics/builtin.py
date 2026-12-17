"""Deterministic built-in compilation tactics."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from agentic_harness.shared.context.contracts import (
    ContextDestination,
    ContextFragment,
    ContextTacticSpec,
)
from agentic_harness.shared.context.tactics.base import ContextTacticResult


def _clone(
    fragment: ContextFragment, *, content: Any, priority: int | None = None
) -> ContextFragment:
    values = fragment.model_dump()
    values["content"] = content
    if priority is not None:
        values["priority"] = priority
    return ContextFragment.model_validate(values)


class DeduplicateSupersessionTactic:
    """Remove exact duplicates and fragments superseded by newer facts."""

    name = "deduplicate_supersession"
    deterministic = True
    lossy = False

    def apply(self, fragments, destination, spec) -> ContextTacticResult:
        superseded = {item for fragment in fragments for item in fragment.supersedes}
        retained: list[ContextFragment] = []
        seen: set[tuple[str, str]] = set()
        for fragment in sorted(fragments, key=lambda item: item.occurred_at, reverse=True):
            key = (fragment.slot, fragment.digest)
            if fragment.fragment_id in superseded or key in seen:
                continue
            seen.add(key)
            retained.append(fragment)
        retained.reverse()
        return ContextTacticResult(
            fragments=tuple(retained),
            dropped=len(fragments) - len(retained),
        )


class StructuredProjectionTactic:
    """Project mappings to destination-owned field allowlists."""

    name = "structured_projection"
    deterministic = True
    lossy = True

    def apply(self, fragments, destination, spec) -> ContextTacticResult:
        projected: list[ContextFragment] = []
        transformed = 0
        for fragment in fragments:
            allowed = destination.allowed_fields.get(fragment.slot)
            if not allowed or not isinstance(fragment.content, dict):
                projected.append(fragment)
                continue
            content = {key: fragment.content[key] for key in allowed if key in fragment.content}
            transformed += content != fragment.content
            projected.append(_clone(fragment, content=content))
        return ContextTacticResult(fragments=tuple(projected), transformed=transformed)


class DeterministicCompactionTactic:
    """Normalize whitespace and optionally bound individual strings."""

    name = "deterministic_compaction"
    deterministic = True
    lossy = True

    def apply(self, fragments, destination, spec) -> ContextTacticResult:
        max_chars = int(spec.options.get("max_string_chars", 8_000))

        def compact(value: Any) -> Any:
            if isinstance(value, str):
                normalized = re.sub(r"\s+", " ", value).strip()
                return normalized[:max_chars]
            if isinstance(value, dict):
                return {key: compact(item) for key, item in value.items()}
            if isinstance(value, (list, tuple)):
                return [compact(item) for item in value]
            return value

        output: list[ContextFragment] = []
        transformed = 0
        for fragment in fragments:
            content = compact(fragment.content)
            transformed += content != fragment.content
            output.append(_clone(fragment, content=content))
        return ContextTacticResult(fragments=tuple(output), transformed=transformed)


class RollingWindowTactic:
    """Keep the newest bounded fragment window per slot."""

    name = "rolling_window"
    deterministic = True
    lossy = True

    def apply(self, fragments, destination, spec) -> ContextTacticResult:
        window = max(1, int(spec.options.get("max_fragments_per_slot", 8)))
        by_slot: dict[str, list[ContextFragment]] = {}
        for fragment in fragments:
            by_slot.setdefault(fragment.slot, []).append(fragment)
        retained = {
            fragment.fragment_id
            for items in by_slot.values()
            for fragment in sorted(items, key=lambda item: item.occurred_at)[-window:]
        }
        output = tuple(fragment for fragment in fragments if fragment.fragment_id in retained)
        return ContextTacticResult(fragments=output, dropped=len(fragments) - len(output))


class RelevanceRankingTactic:
    """Rank fragments with deterministic lexical overlap."""

    name = "relevance_ranking"
    deterministic = True
    lossy = False

    def apply(self, fragments, destination, spec) -> ContextTacticResult:
        query = str(spec.options.get("query", ""))
        terms = {term for term in re.findall(r"[a-z0-9]+", query.lower()) if len(term) > 2}

        def score(fragment: ContextFragment) -> tuple[int, int, float, str]:
            serialized = json.dumps(fragment.content, default=str, sort_keys=True).lower()
            overlap = sum(term in serialized for term in terms)
            return (
                overlap,
                fragment.priority,
                fragment.occurred_at.timestamp(),
                fragment.fragment_id,
            )

        output = tuple(sorted(fragments, key=score, reverse=True))
        return ContextTacticResult(fragments=output)


class ReferenceOffloadingTactic:
    """Replace oversized content with an authorized opaque reference."""

    name = "reference_offloading"
    deterministic = True
    lossy = True

    def apply(self, fragments, destination, spec) -> ContextTacticResult:
        threshold = max(1, int(spec.options.get("threshold_tokens", 2_000)))
        output: list[ContextFragment] = []
        transformed = 0
        for fragment in fragments:
            if fragment.estimated_tokens <= threshold:
                output.append(fragment)
                continue
            if fragment.content_reference is None:
                output.append(fragment)
                continue
            content = {
                "content_ref": fragment.content_reference.value,
                "source_kind": fragment.source.kind.value,
                "digest": fragment.digest,
            }
            output.append(_clone(fragment, content=content))
            transformed += 1
        return ContextTacticResult(fragments=tuple(output), transformed=transformed)


class PositionAwareRenderingTactic:
    """Place high-authority facts first and recent context last."""

    name = "position_aware_rendering"
    deterministic = True
    lossy = False

    def apply(self, fragments, destination, spec) -> ContextTacticResult:
        authority = {"system": 3, "developer": 2, "user": 1, "data": 0}
        output = tuple(
            sorted(
                fragments,
                key=lambda item: (
                    -authority[item.instruction_authority.value],
                    -item.priority,
                    item.occurred_at,
                    item.fragment_id,
                ),
            )
        )
        return ContextTacticResult(fragments=output)


class CallableContextTactic:
    """Adapt a consumer-supplied summarizer, compressor, or reranker."""

    def __init__(
        self,
        name: str,
        transform: Callable[
            [tuple[ContextFragment, ...], ContextDestination, ContextTacticSpec],
            ContextTacticResult,
        ],
        *,
        deterministic: bool = False,
        lossy: bool = True,
    ) -> None:
        self.name = name
        self.deterministic = deterministic
        self.lossy = lossy
        self._transform = transform

    def apply(self, fragments, destination, spec) -> ContextTacticResult:
        return self._transform(fragments, destination, spec)


def builtin_tactics() -> tuple[object, ...]:
    """Return the provider-free default tactic set."""

    return (
        DeduplicateSupersessionTactic(),
        StructuredProjectionTactic(),
        DeterministicCompactionTactic(),
        RollingWindowTactic(),
        RelevanceRankingTactic(),
        ReferenceOffloadingTactic(),
        PositionAwareRenderingTactic(),
    )


__all__ = [
    "CallableContextTactic",
    "DeduplicateSupersessionTactic",
    "DeterministicCompactionTactic",
    "PositionAwareRenderingTactic",
    "ReferenceOffloadingTactic",
    "RelevanceRankingTactic",
    "RollingWindowTactic",
    "StructuredProjectionTactic",
    "builtin_tactics",
]
