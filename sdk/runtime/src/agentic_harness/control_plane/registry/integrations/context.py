"""Context-source adapter owned by the Registry capability."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from agentic_harness.control_plane.registry.core import RegistryRecord
from agentic_harness.shared.context import (
    ContextFragment,
    ContextSourceKind,
    ContextSourceRef,
    ContextTrustLevel,
    InstructionAuthority,
)
from agentic_harness.shared.contracts import SafeReference

RegistryContextProjection = Callable[[RegistryRecord], Mapping[str, Any]]


def registry_records_to_context_fragments(
    records: Iterable[RegistryRecord],
    *,
    slot: str = "registry",
    source_id: str = "registry-discovery",
    source_reference: SafeReference | None = None,
    projection: RegistryContextProjection | None = None,
) -> tuple[ContextFragment, ...]:
    """Project governed discovery results into compiler input.

    Registry still decides what is discoverable; Routing still decides where to
    go. The default projection excludes provider addresses and arbitrary
    attributes. Consumers may inject a stricter typed projection.
    """

    projector = projection or _default_projection
    fragments: list[ContextFragment] = []
    for record in records:
        identity = f"{record.kind.value}:{record.name}:{record.version or ''}"
        fragment_id = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
        fragments.append(
            ContextFragment(
                fragment_id=f"registry-{fragment_id}",
                source=ContextSourceRef(
                    source_id=source_id,
                    kind=ContextSourceKind.REGISTRY,
                    version=record.version or "v1",
                    reference=source_reference,
                ),
                slot=slot,
                content=dict(projector(record)),
                trust=ContextTrustLevel.SYSTEM,
                instruction_authority=InstructionAuthority.DATA,
                priority=70,
                metadata={"record_kind": record.kind.value},
            )
        )
    return tuple(fragments)


def _default_projection(record: RegistryRecord) -> Mapping[str, Any]:
    return {
        "kind": record.kind.value,
        "name": record.name,
        "version": record.version,
        "description": record.description,
        "agentcore_backed": record.agentcore_backed,
    }


__all__ = ["RegistryContextProjection", "registry_records_to_context_fragments"]
