"""Deterministic Build Review (plan WP BLD-4): per-rule met, missing or unknown; never an agent result.

The review checks one candidate against the hub CI and CD baseline, the hub and spoke Control catalogs
(gap 43, CTL-3 data) and the IAM analysis report Build's CI attaches. Unknown never passes. The IAM
disposition (v13, v21, v23): ``ValidatePolicy`` errors, the permissions boundary and
``CheckAccessNotGranted`` against the hub's denied actions block in both profiles; only the advisory
findings (unused, external, new access) follow the ``iam_analysis`` profile value. This module does not
import the agents (G13); the agents only explain its results.
"""
from __future__ import annotations

import hashlib
from enum import StrEnum
from typing import Literal, Protocol

from pydantic import Field, model_validator

from agentic_harness.core.control_catalog import CatalogLevel, CiGate, ControlCatalog
from agentic_harness.shared.config.canonical import content_digest
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.contracts import ReleaseCandidate
from aigp_console_api.control_bundles import ControlBundleHead, ObjectPin

_REF = Field(min_length=1, max_length=512)
IAM_ANALYSIS_VALUES = frozenset({"block", "report"})


# Whether a rule is met, missing or cannot be told.
class RuleStatus(StrEnum):
    MET = "met"
    MISSING = "missing"
    UNKNOWN = "unknown"


# One rule's outcome with its source and reason.
class RuleResult(ImmutableSchema):
    rule_id: str = Field(min_length=1, max_length=256)
    source: Literal["hub", "spoke", "iam"]
    status: RuleStatus
    blocking: bool = True
    reason: str = Field(default="", max_length=1024)

    @model_validator(mode="after")
    def _check(self) -> RuleResult:
        if self.status is not RuleStatus.MET and not self.reason:
            raise ValueError("a rule that is not met needs a reason")
        return self


# The IAM Access Analyzer checks a review runs.
class IamCheck(StrEnum):
    VALIDATE_POLICY = "validate_policy"
    PERMISSIONS_BOUNDARY = "permissions_boundary"
    ACCESS_NOT_GRANTED = "check_access_not_granted"
    NO_NEW_ACCESS = "check_no_new_access"
    UNUSED_ACCESS = "unused_access"
    EXTERNAL_ACCESS = "external_access"


# Always blocking, in both profiles (v23). ValidatePolicy blocks on ERROR findings only.
REQUIRED_IAM_CHECKS = (IamCheck.VALIDATE_POLICY, IamCheck.PERMISSIONS_BOUNDARY, IamCheck.ACCESS_NOT_GRANTED)
ADVISORY_IAM_CHECKS = frozenset({IamCheck.NO_NEW_ACCESS, IamCheck.UNUSED_ACCESS, IamCheck.EXTERNAL_ACCESS})


# One IAM Access Analyzer finding on a candidate resource.
class IamFinding(ImmutableSchema):
    check: IamCheck
    resource_ref: str = _REF
    finding_type: str = Field(default="ERROR", max_length=64)  # ValidatePolicy: ERROR, SECURITY_WARNING, ...
    issue_code: str = Field(default="", max_length=256)
    actions: tuple[str, ...] = Field(default=(), max_length=100)


class IamAnalysisReport(ImmutableSchema):
    """The Access Analyzer results Build's CI attaches (BLD-1 produces it; BLD-4 only reads it)."""

    # Custom policy checks are charged per call, so they run on kits and plans only (BLD-1).
    subject_kind: Literal["kit", "plan"]
    subject_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    checks_run: tuple[IamCheck, ...] = Field(min_length=1)
    denied_actions: tuple[str, ...] = Field(default=(), max_length=500)  # the hub list CheckAccessNotGranted used
    findings: tuple[IamFinding, ...] = Field(default=(), max_length=200)

    @model_validator(mode="after")
    def _check(self) -> IamAnalysisReport:
        if len(set(self.checks_run)) != len(self.checks_run):
            raise ValueError("checks_run entries must be unique")
        if any(item.check not in self.checks_run for item in self.findings):
            raise ValueError("a finding names a check that did not run")
        if IamCheck.ACCESS_NOT_GRANTED in self.checks_run and not self.denied_actions:
            raise ValueError("CheckAccessNotGranted needs the hub's denied actions")
        return self


class CatalogUses(ImmutableSchema):
    """What the candidate declares it calls; each must be an approved catalog entry."""

    model_ids: tuple[str, ...] = Field(default=(), max_length=20)
    tool_ids: tuple[str, ...] = Field(default=(), max_length=50)
    mcp_server_ids: tuple[str, ...] = Field(default=(), max_length=50)


# Every rule result for one candidate, bound to the bundle digests it used.
class BuildReview(ImmutableSchema):
    candidate_ref: str = _REF
    hub_bundle_digest: str | None = None
    spoke_bundle_digest: str | None = None
    iam_analysis: Literal["block", "report"]
    results: tuple[RuleResult, ...] = Field(min_length=1)

    @property
    def passed(self) -> bool:
        """Only every blocking rule met passes; unknown never passes."""
        return all(item.status is RuleStatus.MET for item in self.results if item.blocking)

    @property
    def digest(self) -> str:
        """Content digest of the review."""
        return content_digest(self)


def iam_analysis_value(value: object) -> Literal["block", "report"]:
    """The edition's IamAnalysis as read from the verified hub head (T10.4, no env copy); missing or unknown blocks."""
    return value if value in IAM_ANALYSIS_VALUES else "block"


def _gate_results(candidate: ReleaseCandidate, hub: ControlCatalog | None) -> list[RuleResult]:
    if hub is None or hub.ci_cd is None:
        return [RuleResult(rule_id="hub:catalog", source="hub", status=RuleStatus.UNKNOWN,
                           reason="The hub Control catalog with its CI and CD baseline is not available.")]
    results = []
    for gate in hub.ci_cd.ci_required_gates:
        # A CI outcome names its hub gate by value; evaluations are the candidate's evaluation outcomes.
        outcomes = [item for item in candidate.gate_outcomes
                    if (item.kind == "evaluation" if gate is CiGate.EVALUATIONS else item.check_ref == gate.value)]
        states = {item.state for item in outcomes}
        if not outcomes or "unknown" in states:
            status, reason = RuleStatus.UNKNOWN, f"No conclusive {gate.value} outcome on the candidate."
        elif "failed" in states:
            status, reason = RuleStatus.MISSING, f"The {gate.value} gate failed."
        else:
            status, reason = RuleStatus.MET, ""
        results.append(RuleResult(rule_id=f"hub:gate:{gate.value}", source="hub", status=status, reason=reason))
    return results


def _catalog_results(uses: CatalogUses, hub: ControlCatalog | None, spoke: ControlCatalog | None,
                     use_case_ref: str) -> list[RuleResult]:
    named = [("model", ref) for ref in uses.model_ids] + [("tool", ref) for ref in uses.tool_ids] + \
        [("mcp", ref) for ref in uses.mcp_server_ids]
    if not named:
        return []
    if hub is None:
        return [RuleResult(rule_id=f"hub:catalog:{kind}:{ref}", source="hub", status=RuleStatus.UNKNOWN,
                           reason="The hub Control catalog is not available.") for kind, ref in named]
    models = {item.model_id for item in hub.models}
    tools = {item.tool_id for item in hub.tools}
    servers = {item.server_id: item for catalog in (hub, spoke) if catalog for item in catalog.mcp_servers}
    results = []
    for kind, ref in named:
        server = servers.get(ref) if kind == "mcp" else None
        known = ref in (models if kind == "model" else tools) if kind != "mcp" else server is not None
        allowed = server is None or not server.allowed_use_case_refs or use_case_ref in server.allowed_use_case_refs
        source = "spoke" if server is not None and server.level is CatalogLevel.SPOKE else "hub"
        status = RuleStatus.MET if known and allowed else RuleStatus.MISSING
        reason = "" if status is RuleStatus.MET else (
            f"{ref} is not an approved {kind} in the Control catalog." if not known
            else f"{ref} is not allowed for {use_case_ref}.")
        results.append(RuleResult(rule_id=f"{source}:catalog:{kind}:{ref}", source=source, status=status, reason=reason))
    return results


def iam_results(report: IamAnalysisReport | None, iam_analysis: str) -> list[RuleResult]:
    """Rule results from the IAM analysis report; UNKNOWN for every check when there is none."""
    if report is None:
        return [RuleResult(rule_id=f"iam:{check.value}", source="iam", status=RuleStatus.UNKNOWN,
                           reason="No IAM analysis report is attached.") for check in REQUIRED_IAM_CHECKS]
    results = []
    for check in (*REQUIRED_IAM_CHECKS, *sorted(ADVISORY_IAM_CHECKS & set(report.checks_run))):
        advisory = check in ADVISORY_IAM_CHECKS
        findings = [item for item in report.findings if item.check is check
                    and (check is not IamCheck.VALIDATE_POLICY or item.finding_type == "ERROR")]
        if check not in report.checks_run:
            status, reason = RuleStatus.UNKNOWN, f"{check.value} did not run on the {report.subject_kind}."
        elif findings:
            status = RuleStatus.MISSING
            reason = f"{len(findings)} {check.value} finding(s): " + ", ".join(
                sorted({item.issue_code or item.resource_ref for item in findings}))[:900]
        else:
            status, reason = RuleStatus.MET, ""
        results.append(RuleResult(rule_id=f"iam:{check.value}", source="iam", status=status, reason=reason,
                                  blocking=not advisory or iam_analysis == "block"))
    return results


def review_candidate(candidate: ReleaseCandidate, *, hub: ControlCatalog | None, spoke: ControlCatalog | None = None,
                     uses: CatalogUses | None = None, iam_report: IamAnalysisReport | None = None,
                     iam_analysis: str | None = None) -> BuildReview:
    """Review a candidate against the hub and spoke catalogs and the IAM report."""
    mode = iam_analysis_value(iam_analysis)
    use_case_ref = candidate.build_setup_snapshot.use_case if candidate.build_setup_snapshot else candidate.system_ref
    results = [*_gate_results(candidate, hub), *_catalog_results(uses or CatalogUses(), hub, spoke, use_case_ref),
               *iam_results(iam_report, mode)]
    return BuildReview(candidate_ref=candidate.candidate_ref, iam_analysis=mode, results=tuple(results),
                       hub_bundle_digest=hub.bundle_digest if hub else None,
                       spoke_bundle_digest=spoke.bundle_digest if spoke else None)


def open_candidates(state) -> list[ReleaseCandidate]:
    """Candidates still on their way to a release (same rule as the Execute candidate list)."""
    return [item for item in state.candidates.values()
            if item.state == "certified" and item.candidate_ref not in state.archives]


def recheck_open_candidates(state, *, hub: ControlCatalog | None, spoke: ControlCatalog | None = None,
                            iam_reports: dict[str, IamAnalysisReport] | None = None) -> dict[str, BuildReview]:
    """On a hub or spoke bundle event (CTL-1 outbox), re-run the review on every open candidate. Read only."""
    from aigp_console_api.control_bundles import EditionValueUnset, hub_edition_value

    reports = iam_reports or {}
    try:
        mode = hub_edition_value("IamAnalysis")  # T10.4: the verified hub head's edition, no env copy
    except EditionValueUnset:
        mode = "block"  # read only: an unset edition re-checks as the strictest mode
    # shortcut: catalog uses are request input, so the re-check covers gates and IAM; store uses on the candidate to widen it.
    return {item.candidate_ref: review_candidate(item, hub=hub, spoke=spoke, iam_report=reports.get(item.candidate_ref),
                                                 iam_analysis=mode) for item in open_candidates(state)}


class ObjectReader(Protocol):
    """Reads pinned object versions."""
    def read(self, pin: ObjectPin) -> bytes:
        """Return the exact object version the head pins."""


def catalog_from_head(head: ControlBundleHead | None, reader: ObjectReader) -> ControlCatalog | None:
    """The catalog the authoritative head pins, checked by digest and bound to the head's bundle."""
    if head is None or head.catalog is None:
        return None
    content = reader.read(head.catalog)
    if hashlib.sha256(content).hexdigest() != head.catalog.sha256:
        raise ValueError("Control catalog bytes differ from the head's pin")
    catalog = ControlCatalog.model_validate_json(content)
    if catalog.bundle_digest != head.bundle_digest:
        raise ValueError("Control catalog is bound to another bundle")
    return catalog


def proposal_outside_catalog(proposed: dict[str, object], *, hub: ControlCatalog | None,
                             spoke: ControlCatalog | None, report: IamAnalysisReport | None) -> list[str]:
    """Reasons an agent's drafted configuration leaves the catalog or the hub's denied actions; empty if none."""
    allowed = {"model_ids": {item.model_id for item in hub.models} if hub else set(),
               "tool_ids": {item.tool_id for item in hub.tools} if hub else set(),
               "mcp_server_ids": {item.server_id for catalog in (hub, spoke) if catalog for item in catalog.mcp_servers}}
    denied = {item.lower() for item in report.denied_actions} if report else set()  # IAM actions ignore case
    reasons = []
    for key, value in proposed.items():
        items = value if isinstance(value, list) else [value]
        if key in allowed:
            reasons += [f"{key}: {item!r} is not in the Control catalog" for item in items if item not in allowed[key]]
        elif key == "actions":
            reasons += [f"actions: {item!r} is a wildcard or a hub-denied action" for item in items
                        if not isinstance(item, str) or "*" in item or item.lower() in denied or ":" not in item]
        else:
            reasons.append(f"{key} is not a configuration an AIGP review agent may draft")
    return reasons
