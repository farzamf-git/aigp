"""Fail-closed enforcement for explicitly supplied prompt policies."""

from __future__ import annotations

from agentic_harness.shared.prompts.governance.findings import PromptAnalysis


class PromptPolicyViolation(ValueError):
    """A content-free rejection raised by deterministic prompt governance."""

    def __init__(self, analysis: PromptAnalysis) -> None:
        self.analysis = analysis
        codes = ",".join(finding.code for finding in analysis.findings)
        if analysis.findings_truncated:
            codes = f"{codes},additional_findings_truncated"
        super().__init__(f"prompt quality policy rejected artifact: {codes}")


__all__ = ["PromptPolicyViolation"]
