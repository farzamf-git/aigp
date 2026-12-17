"""Fail-closed enforcement for least-privilege context contracts."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Mapping
from typing import Any

from agentic_harness.shared.contracts.context.contracts import ContextContract, TokenEstimator
from agentic_harness.shared.contracts.context.findings import ContextFinding, finding_identifiers

logger = logging.getLogger(__name__)
type PiiScanner = Callable[[Any], bool]


class ContextLeakageError(Exception):
    """Raised when a scoped context violates its declared contract."""


class ContextFirewall:
    """Validate scoped contexts against per-component contracts."""

    def __init__(
        self,
        contracts: Mapping[str, ContextContract] | Mapping[str, Iterable[str]],
        *,
        fail_closed: bool = True,
        pii_scanner: PiiScanner | None = None,
        token_estimator: TokenEstimator | None = None,
        component_label: str = "component",
    ) -> None:
        self._contracts: dict[str, ContextContract] = {}
        for name, value in contracts.items():
            self._contracts[name] = (
                value if isinstance(value, ContextContract) else ContextContract(name, value)
            )
        self._fail_closed = fail_closed
        self._pii_scanner = pii_scanner
        self._token_estimator = token_estimator
        self._component_label = component_label

    def contract(self, component: str) -> ContextContract:
        """Return the contract for ``component`` or raise ``KeyError``."""

        try:
            return self._contracts[component]
        except KeyError as exc:
            raise KeyError(f"Unknown {self._component_label} contract: {component!r}") from exc

    def validate(
        self,
        component: str,
        context: Mapping[str, Any],
        *,
        strict: bool | None = None,
    ) -> list[str]:
        """Validate and return compatibility identifiers when advisory."""

        contract = self.contract(component)
        if strict is None:
            strict = self._fail_closed
        findings = contract.findings(context, token_estimator=self._token_estimator)
        return self._enforce_findings(component, findings, strict=strict)

    def validate_findings(
        self,
        component: str,
        context: Mapping[str, Any],
        *,
        strict: bool | None = None,
    ) -> list[ContextFinding]:
        """Validate and return structured content-free findings."""

        contract = self.contract(component)
        if strict is None:
            strict = self._fail_closed
        findings = contract.findings(context, token_estimator=self._token_estimator)
        self._enforce_findings(component, findings, strict=strict)
        return findings

    def _enforce_findings(
        self,
        component: str,
        findings: list[ContextFinding],
        *,
        strict: bool,
    ) -> list[str]:
        violations = finding_identifiers(findings)
        if not violations:
            return []
        log_fn = logger.error if strict else logger.warning
        log_fn(
            "context firewall violation",
            extra={
                "event": "context_firewall_violation",
                self._component_label: component,
                "violations": violations,
                "findings": [finding.as_log_fields() for finding in findings],
                "strict": strict,
                "action": "raise" if strict else "allow",
            },
        )
        if strict:
            raise ContextLeakageError(
                f"Context for {self._component_label} {component!r} "
                f"violates its context contract at: {violations}"
            )
        return violations

    def assert_no_pii(self, context: Mapping[str, Any]) -> list[str]:
        """Return top-level keys whose values match the injected scanner."""

        if self._pii_scanner is None:
            raise RuntimeError("assert_no_pii requires a pii_scanner injected into ContextFirewall")
        return sorted(key for key, value in context.items() if self._pii_scanner(value))


__all__ = ["ContextFirewall", "ContextLeakageError", "PiiScanner"]
