"""``ConformanceReport`` v1: the result of checking a candidate against a control bundle.

Schema only. An unknown check stays unknown: the report is ``pass`` only when
every check passed or is not applicable.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from enum import StrEnum
from typing import Literal

from pydantic import Field, model_validator

from agentic_harness.shared.config.canonical import content_digest
from agentic_harness.shared.contracts import ImmutableSchema

CONFORMANCE_REPORT_SCHEMA = "aigp.conformance-report.v1"
_DIGEST = r"^sha256:[0-9a-f]{64}$"


class ConformanceStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class ConformanceCheck(ImmutableSchema):
    check_id: str = Field(min_length=1, max_length=256)
    status: ConformanceStatus
    reason: str = Field(default="", max_length=1024)
    evidence_ref: str | None = Field(default=None, min_length=1, max_length=1024)

    @model_validator(mode="after")
    def _check(self) -> ConformanceCheck:
        if self.status is not ConformanceStatus.PASS and not self.reason:
            raise ValueError("a check that did not pass needs a reason")
        return self


class ConformanceReport(ImmutableSchema):
    schema_version: Literal["aigp.conformance-report.v1"] = CONFORMANCE_REPORT_SCHEMA
    report_id: str = Field(min_length=1, max_length=256)
    subject_ref: str = Field(min_length=1, max_length=512)
    subject_digest: str = Field(pattern=_DIGEST)
    control_bundle_ref: str = Field(min_length=1, max_length=512)
    control_bundle_digest: str = Field(pattern=_DIGEST)
    checks: tuple[ConformanceCheck, ...] = Field(min_length=1)
    generated_at: datetime

    @model_validator(mode="after")
    def _check(self) -> ConformanceReport:
        if self.generated_at.utcoffset() != timedelta(0):
            raise ValueError("generated_at must be an aware UTC timestamp")
        if len({check.check_id for check in self.checks}) != len(self.checks):
            raise ValueError("check ids must be unique")
        return self

    @property
    def status(self) -> ConformanceStatus:
        statuses = {check.status for check in self.checks}
        for outcome in (ConformanceStatus.FAIL, ConformanceStatus.UNKNOWN):
            if outcome in statuses:
                return outcome
        return ConformanceStatus.PASS

    @property
    def digest(self) -> str:
        return content_digest(self)


__all__ = [
    "CONFORMANCE_REPORT_SCHEMA",
    "ConformanceCheck",
    "ConformanceReport",
    "ConformanceStatus",
]
