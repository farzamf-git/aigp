"""Public packaged IAM-manifest loading for independent consumers."""

from __future__ import annotations

from pathlib import Path

from agentic_harness_delivery.iam import (
    RoleSpec,
    audit_role_catalog,
    load_iam_manifest,
    load_packaged_iam_manifest,
)

ROOT = Path(__file__).resolve().parents[3]
REQUIREMENTS = ROOT / "blueprints" / "delivery" / "iam" / "manifests" / "harness-permissions.yaml"


def test_packaged_manifest_loads_reusable_requirements_without_application_logic() -> None:
    manifest = load_packaged_iam_manifest()

    assert manifest.requirements
    assert manifest.roles == ()
    assert manifest.role_sources == ()
    assert all(item.ref.startswith("harness.") for item in manifest.requirements)
    assert all(
        ("mort" + "gage") not in repr(item).lower()
        for item in manifest.requirements
    )


def test_packaged_manifest_composes_optional_consumer_extension(tmp_path: Path) -> None:
    extension = tmp_path / "application-extension.yaml"
    extension.write_text(
        """
version: "1"
roles:
  - id: example-runtime
    name: example-runtime-role
    provisioner: agentic_harness_delivery.iam
    definition_source: application.roles:runtime
    requirements:
      - harness.observability.emit
    application_actions:
      - example:ReadResource
    assumed_by: example.amazonaws.com
role_sources:
  - id: application-cloudformation
    provisioner: cloudformation
    paths:
      - infra/*.yaml
""".lstrip(),
        encoding="utf-8",
    )

    packaged = load_packaged_iam_manifest(extension)
    explicit = load_iam_manifest(REQUIREMENTS, extension)

    assert packaged == explicit
    assert packaged.roles[0].requirement_refs == ("harness.observability.emit",)
    assert packaged.role_sources[0].paths == ("infra/*.yaml",)


def test_consumer_manifest_can_audit_account_parameterized_trust(tmp_path: Path) -> None:
    extension = tmp_path / "application-extension.yaml"
    extension.write_text(
        """
version: "1"
roles:
  - id: lifecycle-operator
    name: example-lifecycle-operator
    provisioner: agentic_harness_delivery.iam
    definition_source: application.roles:lifecycle_operator
    assumed_by: arn:aws:iam::{account_id}:root
    requirements: []
    application_actions: []
""".lstrip(),
        encoding="utf-8",
    )
    manifest = load_packaged_iam_manifest(extension)

    assert audit_role_catalog(
        manifest,
        (
            RoleSpec(
                name="example-lifecycle-operator",
                assumed_by="arn:aws:iam::123456789012:root",
                description="Constrained lifecycle bridge",
            ),
        ),
    ) == ()

    findings = audit_role_catalog(
        manifest,
        (
            RoleSpec(
                name="example-lifecycle-operator",
                assumed_by="arn:aws:iam::210987654321:role/not-root",
                description="Wrong principal shape",
            ),
        ),
    )
    assert findings == (
        "trust-mismatch:example-lifecycle-operator:"
        "arn:aws:iam::{account_id}:root!="
        "arn:aws:iam::210987654321:role/not-root",
    )


def test_cloudformation_audit_sees_attached_policies_and_unused_grants(tmp_path: Path) -> None:
    from agentic_harness_delivery.iam import compiled_manifest_document

    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "app.yaml").write_text(
        """
Resources:
  Role:
    Type: AWS::IAM::Role
    Properties:
      Policies:
        - !If
          - Enabled
          - PolicyName: Logs
            PolicyDocument: {Statement: [{Effect: Allow, Action: logs:PutLogEvents, Resource: "*"}]}
          - !Ref AWS::NoValue
  Extra:
    Type: AWS::IAM::Policy
    Properties:
      Roles: [!Ref Role]
      PolicyDocument: {Statement: [{Effect: Allow, Action: [example:Write], Resource: "*"}]}
""".lstrip(),
        encoding="utf-8",
    )
    extension = tmp_path / "extension.yaml"
    extension.write_text(
        """
requirements:
  - ref: app.part.read
    harness: part
    description: Application-owned read.
    actions: [example:Read]
roles:
  - id: app.Role
    name: generated
    provisioner: cloudformation
    definition_source: infra/app.yaml#Resources.Role
    part: part
    personas: [viewer]
    requirements: [harness.observability.emit, app.part.read]
role_sources:
  - id: app
    provisioner: cloudformation
    paths: [infra/*.yaml]
""".lstrip(),
        encoding="utf-8",
    )
    manifest = load_iam_manifest(REQUIREMENTS, extension)
    document = compiled_manifest_document(manifest, (), source_root=tmp_path)

    assert manifest.roles[0].personas == ("viewer",)
    assert document["audit_findings"] == [
        "unowned-action:infra/app.yaml#Resources.Role:example:Write",
        "unused-requirement:infra/app.yaml#Resources.Role:app.part.read",
    ]
