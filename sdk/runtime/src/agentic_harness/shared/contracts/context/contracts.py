"""Least-privilege context contracts and domain-neutral validation."""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any

from pydantic import BaseModel

from agentic_harness.shared.contracts.context.findings import (
    ContextFinding,
    ContextFindingCode,
    finding_identifiers,
)

type TokenEstimator = Callable[[str], int]


class ContextContract:
    """A named context allowlist with optional nested and size constraints."""

    __slots__ = (
        "name",
        "allowed_keys",
        "allowed_paths",
        "max_serialized_bytes",
        "max_estimated_tokens",
    )

    def __init__(
        self,
        name: str,
        allowed_keys: Iterable[str],
        *,
        allowed_paths: Iterable[str] | None = None,
        max_serialized_bytes: int | None = None,
        max_estimated_tokens: int | None = None,
    ) -> None:
        if not name or not name.strip():
            raise ValueError("context contract name must not be blank")
        self.name = name
        self.allowed_keys = frozenset(_validate_segment(key, "allowed key") for key in allowed_keys)
        self.allowed_paths = frozenset(_validate_path(path) for path in (allowed_paths or ()))
        for path in self.allowed_paths:
            root = path.split(".", 1)[0]
            if root not in self.allowed_keys:
                raise ValueError(
                    f"nested allowed path root {root!r} is not an allowed top-level key"
                )
        self.max_serialized_bytes = _validate_positive_limit(
            max_serialized_bytes,
            "max_serialized_bytes",
        )
        self.max_estimated_tokens = _validate_positive_limit(
            max_estimated_tokens,
            "max_estimated_tokens",
        )

    def violations(self, context: Mapping[str, Any]) -> list[str]:
        """Return compatibility identifiers for all validation findings."""

        return finding_identifiers(self.findings(context))

    def findings(
        self,
        context: Mapping[str, Any],
        *,
        token_estimator: TokenEstimator | None = None,
    ) -> list[ContextFinding]:
        """Return sorted, content-free findings for ``context``."""

        findings: list[ContextFinding] = [
            ContextFinding(
                code=ContextFindingCode.TOP_LEVEL_PATH_NOT_ALLOWED,
                location=key,
            )
            for key in sorted(context)
            if key not in self.allowed_keys
        ]
        nested_patterns = _patterns_by_root(self.allowed_paths)
        for root, patterns in sorted(nested_patterns.items()):
            if root not in context:
                continue
            for segments, location in _leaf_paths(context[root], prefix=(root,)):
                if not any(_path_matches(pattern, segments) for pattern in patterns):
                    findings.append(
                        ContextFinding(
                            code=ContextFindingCode.NESTED_PATH_NOT_ALLOWED,
                            location=location,
                        )
                    )
        if self.max_serialized_bytes is not None or self.max_estimated_tokens is not None:
            try:
                serialized = _serialize_context(context)
            except (TypeError, ValueError):
                findings.append(
                    ContextFinding(
                        code=ContextFindingCode.CONTEXT_NOT_SERIALIZABLE,
                        location="context",
                    )
                )
            else:
                serialized_bytes = len(serialized.encode("utf-8"))
                if (
                    self.max_serialized_bytes is not None
                    and serialized_bytes > self.max_serialized_bytes
                ):
                    findings.append(
                        ContextFinding(
                            code=ContextFindingCode.SERIALIZED_BYTES_EXCEEDED,
                            location="serialized_bytes",
                            observed=serialized_bytes,
                            limit=self.max_serialized_bytes,
                        )
                    )
                if self.max_estimated_tokens is not None:
                    estimator = token_estimator or _default_token_estimator
                    estimated_tokens = estimator(serialized)
                    if estimated_tokens < 0:
                        raise ValueError("token estimator must return a non-negative count")
                    if estimated_tokens > self.max_estimated_tokens:
                        findings.append(
                            ContextFinding(
                                code=ContextFindingCode.ESTIMATED_TOKENS_EXCEEDED,
                                location="estimated_tokens",
                                observed=estimated_tokens,
                                limit=self.max_estimated_tokens,
                            )
                        )
        return sorted(findings, key=lambda item: (item.location, item.code.value))


def _validate_positive_limit(value: int | None, name: str) -> int | None:
    if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
        raise ValueError(f"{name} must be a positive integer")
    return value


def _validate_segment(value: str, label: str) -> str:
    if not isinstance(value, str) or not value or not value.strip():
        raise ValueError(f"{label} must be a non-blank string")
    if "." in value or value in {"*", "**"}:
        raise ValueError(f"{label} must be one top-level segment")
    return value


def _validate_path(path: str) -> str:
    if not isinstance(path, str) or not path or not path.strip():
        raise ValueError("allowed path must be a non-blank string")
    segments = path.split(".")
    if any(not segment for segment in segments):
        raise ValueError(f"allowed path {path!r} contains an empty segment")
    if "**" in segments:
        raise ValueError("allowed paths support '*' but not recursive '**' wildcards")
    return path


def _patterns_by_root(paths: Iterable[str]) -> dict[str, tuple[tuple[str, ...], ...]]:
    grouped: dict[str, list[tuple[str, ...]]] = {}
    for path in paths:
        segments = tuple(path.split("."))
        grouped.setdefault(segments[0], []).append(segments)
    return {root: tuple(patterns) for root, patterns in grouped.items()}


def _leaf_paths(
    value: Any,
    *,
    prefix: tuple[str, ...],
) -> Iterable[tuple[tuple[str, ...], str]]:
    if isinstance(value, Mapping):
        for key in sorted(value, key=str):
            segment = str(key)
            yield from _leaf_paths(value[key], prefix=(*prefix, segment))
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _leaf_paths(item, prefix=(*prefix, str(index)))
        return
    yield prefix, _display_path(prefix)


def _display_path(segments: tuple[str, ...]) -> str:
    rendered = segments[0]
    for segment in segments[1:]:
        rendered += f"[{segment}]" if segment.isdigit() else f".{segment}"
    return rendered


def _path_matches(pattern: tuple[str, ...], candidate: tuple[str, ...]) -> bool:
    if len(pattern) > len(candidate):
        return False
    return all(
        expected == "*" or expected == actual
        for expected, actual in zip(pattern, candidate, strict=False)
    )


def _json_default(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return asdict(value)
    raise TypeError(f"unsupported context value type: {type(value).__name__}")


def _serialize_context(context: Mapping[str, Any]) -> str:
    return json.dumps(
        context,
        default=_json_default,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )


def _default_token_estimator(serialized: str) -> int:
    return math.ceil(len(serialized) / 4)


__all__ = ["ContextContract", "TokenEstimator"]
