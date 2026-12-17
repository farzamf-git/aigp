"""Temporal-safe identity payload helpers.

Only opaque job/authority references enter workflow history. User tokens and
claims remain at ingress or in the server-side RunAuthority record.
"""

from __future__ import annotations

from collections.abc import Mapping

from agentic_harness.shared.identity.context import IdentityContext
from agentic_harness.shared.identity.delegation.propagation import (
    identity_from_payload,
    propagation_payload,
)


def temporal_identity_payload(identity: IdentityContext | None) -> dict | None:
    return propagation_payload(identity)


def identity_from_temporal_payload(
    payload: Mapping | None, *, base: IdentityContext | None = None
) -> IdentityContext | None:
    return identity_from_payload(payload, base=base)
