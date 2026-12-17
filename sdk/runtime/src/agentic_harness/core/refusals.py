"""Catalogue of AIGP's own refusal codes.

Only refusals AIGP itself decides appear here. AWS error codes and messages
(JWT rejection, Cedar or Dogwood forbid, throttling, timeouts) pass through
unchanged with their request or correlation ID; AIGP never maps, renames or
wraps them (plan rules v17 and G17). The error table in
``docs/error-table.md`` lists both, with the AWS rows filled from live calls.
"""

from __future__ import annotations

from enum import StrEnum
from types import MappingProxyType

from pydantic import Field

from agentic_harness.shared.contracts import ImmutableSchema

ERROR_TABLE_DOC = "docs/error-table.md"


class RefusalCode(StrEnum):
    TARGET_DISABLED = "TARGET_DISABLED"
    CONTROL_BUNDLE_INVALID = "CONTROL_BUNDLE_INVALID"
    RESPONSE_WITHHELD = "RESPONSE_WITHHELD"
    SETTLEMENT_UNAVAILABLE = "SETTLEMENT_UNAVAILABLE"
    BINDING_QUARANTINED = "BINDING_QUARANTINED"
    EVIDENCE_MISSING = "EVIDENCE_MISSING"
    ADMISSION_DENIED = "ADMISSION_DENIED"
    REQUEST_REPLAY = "REQUEST_REPLAY"
    GUARDRAIL_BLOCKED = "GUARDRAIL_BLOCKED"
    CUSTOM_INTERCEPTOR_DENIED = "CUSTOM_INTERCEPTOR_DENIED"


class RefusalEntry(ImmutableSchema):
    code: RefusalCode
    reason: str = Field(min_length=1, max_length=200)
    docs_link: str = Field(pattern=r"^docs/error-table\.md#[a-z_]+$")


def _entry(code: RefusalCode, reason: str) -> RefusalEntry:
    return RefusalEntry(code=code, reason=reason, docs_link=f"{ERROR_TABLE_DOC}#{code.lower()}")


REFUSAL_CATALOGUE = MappingProxyType(
    {
        entry.code: entry
        for entry in (
            _entry(RefusalCode.TARGET_DISABLED, "The target is disabled or paused by Control."),
            _entry(
                RefusalCode.CONTROL_BUNDLE_INVALID,
                "The control bundle failed schema, digest or approval validation.",
            ),
            _entry(
                RefusalCode.RESPONSE_WITHHELD,
                "The call ran but AIGP cannot safely return its answer (settlement unproven or no cached result).",
            ),
            _entry(
                RefusalCode.SETTLEMENT_UNAVAILABLE,
                "AIGP could not settle the call's budget hold, so it refused the call.",
            ),
            _entry(
                RefusalCode.BINDING_QUARANTINED,
                "The client's binding is quarantined until read-back verifies it.",
            ),
            _entry(
                RefusalCode.EVIDENCE_MISSING,
                "Required evidence for this action is absent, so AIGP fails closed.",
            ),
            _entry(
                RefusalCode.ADMISSION_DENIED,
                "The request failed AIGP admission (identity, route or contract), so it was not sent.",
            ),
            _entry(
                RefusalCode.REQUEST_REPLAY,
                "The Gateway request ID or JSON-RPC id was reused for a different or finished request; AIGP never charges it twice.",
            ),
            _entry(
                RefusalCode.GUARDRAIL_BLOCKED,
                "The Bedrock Guardrail on this model route intervened on the input or output.",
            ),
            _entry(
                RefusalCode.CUSTOM_INTERCEPTOR_DENIED,
                "A registered custom interceptor denied, failed or timed out, so AIGP failed closed.",
            ),
        )
    }
)


__all__ = ["ERROR_TABLE_DOC", "REFUSAL_CATALOGUE", "RefusalCode", "RefusalEntry"]
