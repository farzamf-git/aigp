"""Bedrock Guardrail resource lifecycle + ApplyGuardrail wrapper (bedrock_api plane).

This plane owns the Bedrock Guardrail as an AWS resource. It deploys the
guardrail's own CloudFormation template through an injected deployment adapter
(the consumer application supplies ``agentic_harness_delivery.deployment.CloudFormationDeployer``),
reads the resulting id/version back from the stack outputs, and wraps the
``ApplyGuardrail`` API for out-of-band content checks (text that never goes
through a Converse call — e.g. a tool response before it re-enters a prompt).

The guardrail *template* is supplied by the caller (an application ships the
``AWS::Bedrock::Guardrail`` + ``GuardrailVersion`` YAML that encodes its policy).
This plane owns the *mechanism* of standing it up and calling it.

boto3 is imported lazily; importing this module never touches AWS.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from agentic_harness.governance.guardrails.integrations.evidence import GuardrailEvidence
from agentic_harness.shared.config import AwsEnvironment, as_region
from agentic_harness.shared.contracts import SafeReference


@dataclass(frozen=True)
class GuardrailDeployResult:
    """The identifiers a deployed Bedrock Guardrail exposes."""

    guardrail_id: str | None
    guardrail_arn: str | None
    guardrail_version: str | None
    outputs: dict[str, str]


class BedrockGuardrailResource:
    """Deploy + tear down a Bedrock Guardrail via its CloudFormation template.

    Parameters
    ----------
    stack_name:
        The CloudFormation stack that owns the guardrail resource.
    deployer:
        A deployment adapter exposing ``deploy`` and a bound region. The
        consumer composition supplies ``agentic_harness_delivery.deployment.CloudFormationDeployer``.
    id_output / arn_output / version_output:
        The stack output keys to read the guardrail id / arn / version from.
    capabilities:
        Optional CloudFormation capabilities. A guardrail-only template does
        not require IAM capabilities.
    """

    def __init__(
        self,
        stack_name: str,
        deployer,
        *,
        id_output: str = "GuardrailId",
        arn_output: str = "GuardrailArn",
        version_output: str = "GuardrailVersion",
        capabilities: tuple[str, ...] = (),
    ) -> None:
        self._stack_name = stack_name
        self._deployer = deployer
        self._id_output = id_output
        self._arn_output = arn_output
        self._version_output = version_output
        self._capabilities = list(capabilities)

    def deploy(
        self,
        *,
        template_body: str | None = None,
        template_path: str | None = None,
        parameters: Mapping[str, str] | None = None,
    ) -> GuardrailDeployResult:
        """Create/update the guardrail stack; return its id/arn/version."""
        result = self._deployer.deploy(
            self._stack_name,
            template_body=template_body,
            template_path=template_path,
            parameters=parameters,
            capabilities=self._capabilities,
        )
        outputs = result.outputs
        return GuardrailDeployResult(
            guardrail_id=outputs.get(self._id_output),
            guardrail_arn=outputs.get(self._arn_output),
            guardrail_version=outputs.get(self._version_output),
            outputs=outputs,
        )

    def destroy(self, sweeper) -> list[str]:
        """Tear down the guardrail stack via a ``ResourceSweeper`` (guarded)."""
        return sweeper.sweep_cloudformation_stack(self._stack_name, self._deployer._region)


def apply_guardrail(
    guardrail_id: str,
    guardrail_version: str,
    *,
    region: str | AwsEnvironment,
    content: str,
    source: str = "OUTPUT",
    client_factory=None,
    evidence: GuardrailEvidence | None = None,
    evidence_references: tuple[SafeReference, ...] = (),
    output_scope: str = "FULL",
) -> dict[str, Any]:
    """Call the Bedrock ``ApplyGuardrail`` API on out-of-band ``content``.

    For text that does not flow through a Converse call — e.g. a tool response
    before it re-enters a prompt, or an output scan. ``region`` may be a region
    string or an :class:`AwsEnvironment`. Returns the raw API response; the caller
    inspects ``action`` / ``assessments``. ``source`` is ``"INPUT"`` or
    ``"OUTPUT"``. ``output_scope="FULL"`` makes classification data available
    for a payload-free telemetry adapter; callers must never log matched content.
    """
    if source not in {"INPUT", "OUTPUT"}:
        raise ValueError("source must be INPUT or OUTPUT")
    if output_scope not in {"INTERVENTIONS", "FULL"}:
        raise ValueError("output_scope must be INTERVENTIONS or FULL")
    if not guardrail_id or not guardrail_version:
        raise ValueError("ApplyGuardrail requires guardrail id and version")
    if not content:
        raise ValueError("ApplyGuardrail content must not be empty")
    region = as_region(region)
    if client_factory is not None:
        client = client_factory(region)
    else:
        import boto3

        client = boto3.client("bedrock-runtime", region_name=region)
    result = client.apply_guardrail(
        guardrailIdentifier=guardrail_id,
        guardrailVersion=guardrail_version,
        source=source,
        content=[{"text": {"text": content}}],
        outputScope=output_scope,
    )
    if evidence is not None:
        action = str(result.get("action") or "UNKNOWN")
        evidence.evaluated(
            guardrail="bedrock-apply",
            plane="bedrock_api",
            stage=source.lower(),
            action=action,
            reason_code=("guardrail_intervened" if action == "GUARDRAIL_INTERVENED" else None),
            finding_count=len(result.get("assessments") or []),
            references=evidence_references,
        )
    if guardrail_intervened(result) and evidence is not None:
        evidence.intervention(
            guardrail="bedrock-apply",
            plane="bedrock_api",
            stage=source.lower(),
            reason_code="guardrail_intervened",
            references=evidence_references,
        )
    return result


def guardrail_intervened(apply_result: Mapping[str, Any]) -> bool:
    """True when an ``ApplyGuardrail`` result blocked the content."""
    return bool(apply_result) and apply_result.get("action") == "GUARDRAIL_INTERVENED"
