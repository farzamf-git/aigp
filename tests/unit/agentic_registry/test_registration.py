"""Registration ownership, admission, and GA projection tests."""

from __future__ import annotations

import botocore.session
import pytest
from botocore.exceptions import ClientError
from botocore.validate import validate_parameters

from agentic_harness.control_plane.registry import (
    AgentManifest,
    AgentSkill,
    HarnessProductionProfile,
    McpServerManifest,
    RegistryAdmission,
    RegistryAdmissionError,
    RegistryPublicationService,
)
from agentic_harness.control_plane.registry.integrations import prompt_reference_validator
from agentic_harness.control_plane.registry.providers.aws.control import (
    AgentRegistryControlPlane,
)
from agentic_harness.control_plane.registry.registration.compat import RegistryRecordSpec
from agentic_harness.control_plane.registry.registration.descriptors import (
    aws_create_record_params,
    aws_update_record_params,
)
from agentic_harness.shared.prompts import PromptReferenceCatalog, PromptReferenceSpec
from agentic_harness_testing.aws_shapes import shaped


def _validate(operation: str, params: dict) -> None:
    shape = (
        botocore.session.Session()
        .get_service_model("agent-registry-control")
        .operation_model(operation)
        .input_shape
    )
    validate_parameters(params, shape)


@pytest.mark.parametrize(
    "manifest",
    [
        RegistryRecordSpec(
            name="agent",
            descriptor_type="A2A",
            a2a_arn="arn:aws:bedrock-agentcore:region:account:runtime/agent",
        ).to_manifest(),
        RegistryRecordSpec(
            name="example.tools/mcp",  # server.json 2025-12-11 needs a namespaced name
            descriptor_type="MCP",
            mcp_tools=["lookup"],
        ).to_manifest(),
        RegistryRecordSpec(
            name="custom",
            descriptor_type="CUSTOM",
            custom_payload={"kind": "gateway"},
        ).to_manifest(),
    ],
)
def test_create_and_update_projections_validate_against_installed_ga_sdk(manifest):
    _validate("CreateRegistryRecord", aws_create_record_params("registry", manifest))
    _validate(
        "UpdateRegistryRecord",
        aws_update_record_params("registry", "record", manifest),
    )


def test_requirements_become_custom_metadata_on_create_and_update():
    from agentic_harness.control_plane.registry import RegistrationRequirements
    from agentic_harness.control_plane.registry.registration.manifests import RiskTier

    manifest = McpServerManifest(
        name="probe.search-docs",
        description="docs",
        server_name="use-case.probe/probe.search-docs",
        tools=({"name": "search_docs", "description": "d", "inputSchema": {"type": "object"}},),
        requirements=RegistrationRequirements(
            owner_ref="team-probe",
            owner_contact="probe@example.com",
            use_case_ref="use-case:probe",
            risk_tier=RiskTier.LOW,
            data_classification="synthetic",
            keywords=("docs", "onboarding"),
            artifact_digest="sha256:" + "a" * 64,
            source_revision="abc123",
            publisher="team-probe",
        ),
    )
    created = aws_create_record_params("registry", manifest)
    updated = aws_update_record_params("registry", "record", manifest)
    _validate("CreateRegistryRecord", created)
    _validate("UpdateRegistryRecord", updated)
    assert (
        created["customMetadata"]
        == updated["customMetadata"]["optionalValue"]
        == {
            "owner": "team-probe",
            "owner_contact": "probe@example.com",
            "use_case": "use-case:probe",
            "risk_tier": "low",
            "data_classification": "synthetic",
            "keywords": "docs,onboarding",
            "artifact_digest": "sha256:" + "a" * 64,
            "source_revision": "abc123",
            "publisher": "team-probe",
        }
    )


def test_production_admission_rejects_missing_cross_harness_requirements():
    manifest = AgentManifest(
        name="agent",
        description="agent",
        endpoint="https://example.com/agent/invocations",
        runtime_arn="arn:runtime",
        skills=(
            AgentSkill(
                skill_id="work",
                name="work",
                description="Do governed work",
            ),
        ),
    )

    with pytest.raises(RegistryAdmissionError) as error:
        RegistryAdmission(HarnessProductionProfile).require(manifest)

    fields = {violation.field for violation in error.value.report.violations}
    assert {
        "owner_ref",
        "environment",
        "data_classification",
        "identity",
        "contracts",
        "telemetry",
        "audit",
        "health_ref",
    } <= fields


def test_mcp_manifest_rejects_untyped_tool_input():
    with pytest.raises(ValueError, match="object inputSchema"):
        McpServerManifest(
            name="tools",
            description="tools",
            server_name="example/tools",
            tools=(
                {
                    "name": "lookup",
                    "description": "lookup",
                    "inputSchema": {"type": "string"},
                },
            ),
        )


def test_publication_validates_complete_batch_before_mutating_provider():
    class _Control:
        calls: list[str] = []

        def publish(self, registry_id, manifest, *, submit=True):
            self.calls.append(manifest.name)
            return manifest.name

        def update_status(self, *args, **kwargs):
            raise AssertionError("not used")

    valid = RegistryRecordSpec(
        name="valid",
        descriptor_type="CUSTOM",
    ).to_manifest()
    invalid = AgentManifest(
        name="invalid",
        description="invalid",
        endpoint="https://example.com/invalid/invocations",
        runtime_arn="arn:invalid",
        skills=(
            AgentSkill(
                skill_id="work",
                name="work",
                description="work",
            ),
        ),
    )
    control = _Control()
    publisher = RegistryPublicationService(
        control,
        RegistryAdmission(HarnessProductionProfile),
    )

    with pytest.raises(RegistryAdmissionError):
        publisher.publish_all("registry", (valid, invalid))

    assert control.calls == []


def test_approval_submission_retries_concurrent_update_and_converges(monkeypatch):
    @shaped("agent-registry-control")
    class _Client:
        submit_attempts = 0

        def get_registry_record(self, **_kwargs):
            return {"registryRecord": {"status": "DRAFT"}}

        def submit_registry_record_for_approval(self, **_kwargs):
            self.submit_attempts += 1
            if self.submit_attempts == 1:
                raise ClientError(
                    {
                        "Error": {
                            "Code": "ConflictException",
                            "Message": "Concurrent update detected. Please retry.",
                        }
                    },
                    "SubmitRegistryRecordForApproval",
                )

    client = _Client()
    provider = AgentRegistryControlPlane(
        "us-west-2",
        client_factory=lambda _service, _region: client,
    )
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    provider.submit_for_approval(
        "registry",
        "record",
        timeout_seconds=1,
        interval_seconds=0,
    )

    assert client.submit_attempts == 2


def test_approval_submission_treats_concurrent_acceptance_as_success(monkeypatch):
    @shaped("agent-registry-control")
    class _Client:
        submit_attempts = 0
        reads = 0

        def get_registry_record(self, **_kwargs):
            self.reads += 1
            status = "DRAFT" if self.reads == 1 else "PENDING_APPROVAL"
            return {"registryRecord": {"status": status}}

        def submit_registry_record_for_approval(self, **_kwargs):
            self.submit_attempts += 1
            raise ClientError(
                {
                    "Error": {
                        "Code": "ConflictException",
                        "Message": "Concurrent update detected. Please retry.",
                    }
                },
                "SubmitRegistryRecordForApproval",
            )

    client = _Client()
    provider = AgentRegistryControlPlane(
        "us-west-2",
        client_factory=lambda _service, _region: client,
    )
    monkeypatch.setattr("time.sleep", lambda _seconds: None)

    provider.submit_for_approval(
        "registry",
        "record",
        timeout_seconds=1,
        interval_seconds=0,
    )

    assert client.submit_attempts == 1
    assert client.reads == 2


def test_prompt_reference_admission_checks_existence_activation_and_target():
    catalog = PromptReferenceCatalog(
        (
            PromptReferenceSpec(
                reference="prompt@v1",
                artifact_names=("quality",),
                compatible_targets=("model-a",),
            ),
        ),
        artifact_resolver=lambda name, version: object(),
    )
    validator = prompt_reference_validator(catalog)
    valid = RegistryRecordSpec(
        name="custom",
        descriptor_type="CUSTOM",
    ).to_manifest()
    assert validator(valid) == ()

    from agentic_harness.control_plane.registry import ModelTargetManifest

    target = ModelTargetManifest(
        name="model-b",
        description="model",
        model_id="model",
        gateway_target_ref="gateway://model",
        contract_ref="contract://model",
        prompt_ref="prompt@v1",
    )
    assert validator(target) == (("prompt_reference_incompatible", "prompt_ref"),)


def test_prompt_reference_admission_reports_unavailable_artifact():
    catalog = PromptReferenceCatalog(
        (
            PromptReferenceSpec(
                reference="prompt@v1",
                artifact_names=("missing",),
                compatible_targets=("model",),
            ),
        ),
        artifact_resolver=lambda name, version: (_ for _ in ()).throw(KeyError(name)),
    )
    from agentic_harness.control_plane.registry import ModelTargetManifest

    target = ModelTargetManifest(
        name="model",
        description="model",
        model_id="model",
        gateway_target_ref="gateway://model",
        contract_ref="contract://model",
        prompt_ref="prompt@v1",
    )
    assert prompt_reference_validator(catalog)(target) == (
        ("prompt_artifact_unavailable", "prompt_ref"),
    )


def test_mcp_server_json_meets_the_2025_12_11_schema_rules():
    """np 16 Nov: CreateRegistryRecord refused `probe.SearchDocsTarget` (no namespace) under server.json 2025-12-11:
    `name` matches ^[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+$ (3-200), `description` is 1-100 characters."""
    import json as _json
    import re

    import pytest as _pytest
    from pydantic import ValidationError

    from agentic_harness.control_plane.registry.registration.descriptors import aws_descriptors

    tool = {"name": "search_docs", "description": "d", "inputSchema": {"type": "object"}}
    manifest = McpServerManifest(name="probe.SearchDocsTarget", description="x" * 300,
                                 server_name="use-case.probe/probe.SearchDocsTarget", tools=(tool,))
    server = _json.loads(aws_descriptors(manifest)["mcpServer"]["data"])
    assert re.fullmatch(r"[a-zA-Z0-9.-]+/[a-zA-Z0-9._-]+", server["name"]) and 3 <= len(server["name"]) <= 200
    assert 1 <= len(server["description"]) <= 100 and server["version"]
    with _pytest.raises(ValidationError):
        McpServerManifest(name="probe.SearchDocsTarget", description="d", server_name="probe.SearchDocsTarget",
                          tools=(tool,))
