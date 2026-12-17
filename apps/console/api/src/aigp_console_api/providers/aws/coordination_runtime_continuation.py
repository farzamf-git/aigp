"""Owned immutable continuation of a verified historical maintenance receipt.

This deployment configuration never substitutes for a current owner signature,
native read set, record fence or CAS. It changes no historical record.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Annotated, Literal

from pydantic import Field, model_validator

from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.onboarding_contracts import Digest, content_digest
from aigp_console_api.providers.aws.approved_adapters import ApprovedApplicationAdapter

Ref = Annotated[str, Field(min_length=1, max_length=512)]
QualifiedVerifier = Annotated[str, Field(
    pattern=r"^arn:aws(?:-[^:]+)?:lambda:[a-z0-9-]+:[0-9]{12}:function:[A-Za-z0-9_-]+:[1-9][0-9]*$",
)]


class ApprovedCoordinationRuntimeContinuation(ImmutableSchema):
    """A root-deployed whole predecessor→target mapping, outside the adapter.

    The target's whole digest includes its actual qualified verifier pointer.
    Keeping this mapping outside that adapter avoids a self-referential digest.
    Runtime artifact digests are deployment provenance pins; the deployment
    owner must independently verify their actual installation before admission.
    """

    schema_version: Literal["aigp.approved-coordination-runtime-continuation.v1"] = (
        "aigp.approved-coordination-runtime-continuation.v1")
    continuation_ref: Ref
    scope_ref: Ref
    adapter_ref: Ref
    policy_ref: Ref
    previous_approved_adapter: ApprovedApplicationAdapter
    previous_approved_adapter_digest: Digest
    current_approved_adapter_digest: Digest
    private_package_artifact_digest: Digest
    private_installation_tree_digest: Digest
    native_read_verifier_function_arn: QualifiedVerifier
    runtime_artifact_digests: dict[Literal["api", "worker", "verifier"], Digest]
    private_layer_artifact_digest: Digest

    @model_validator(mode="after")
    def exact_predecessor(self):
        previous = self.previous_approved_adapter
        if (
            self.previous_approved_adapter_digest != content_digest(previous)
            or self.current_approved_adapter_digest == self.previous_approved_adapter_digest
            or (self.scope_ref, self.adapter_ref) != (previous.scope_ref, previous.adapter_ref)
            or len(tuple(p for p in previous.coordination_policies
                         if p.policy_ref == self.policy_ref)) != 1
            or set(self.runtime_artifact_digests) != {"api", "worker", "verifier"}
        ):
            raise ValueError("Runtime continuation requires its exact whole owned predecessor and target")
        return self

    @classmethod
    def for_target(cls, previous, current, *, policy_ref, continuation_ref,
                   runtime_artifact_digests, private_layer_artifact_digest):
        """Pure deployment builder: derive whole digests, never trust a flag.

        The deployment owner supplies independently checked typed target bytes
        and actual artifact digests. This function neither selects a version nor
        proves a native installation.
        """
        if not isinstance(previous, ApprovedApplicationAdapter) \
                or not isinstance(current, ApprovedApplicationAdapter):
            raise ValueError("Runtime continuation requires exact typed predecessor and target")
        value = cls(
            continuation_ref=continuation_ref, scope_ref=previous.scope_ref,
            adapter_ref=previous.adapter_ref, policy_ref=policy_ref,
            previous_approved_adapter=previous,
            previous_approved_adapter_digest=content_digest(previous),
            current_approved_adapter_digest=content_digest(current),
            private_package_artifact_digest=current.installation.package_artifact_digest,
            private_installation_tree_digest=current.installation.tree_digest,
            native_read_verifier_function_arn=(
                None if current.coordination_read_verifier is None
                else current.coordination_read_verifier.function_arn),
            runtime_artifact_digests=runtime_artifact_digests,
            private_layer_artifact_digest=private_layer_artifact_digest,
        )
        value.maintenance_configuration_digest(current, policy_ref)
        return value

    def maintenance_configuration_digest(self, current, policy_ref):
        """Return only the verified old receipt digest after whole target proof."""
        previous = self.previous_approved_adapter
        if (
            not isinstance(current, ApprovedApplicationAdapter)
            or (current.scope_ref, current.adapter_ref, policy_ref)
            != (self.scope_ref, self.adapter_ref, self.policy_ref)
            or content_digest(current) != self.current_approved_adapter_digest
            or current.installation.package_artifact_digest != self.private_package_artifact_digest
            or current.installation.tree_digest != self.private_installation_tree_digest
            or current.coordination_read_verifier is None
            or previous.coordination_read_verifier is None
            or current.coordination_read_verifier.function_arn != self.native_read_verifier_function_arn
        ):
            raise ValueError("Runtime continuation differs from its actual whole current approved adapter")
        old = previous.model_dump(mode="json")
        actual = current.model_dump(mode="json")
        try:
            before_window = old["configuration"]["consumer_config"]["native_acceptance"]["freshness_seconds"]
            after_window = actual["configuration"]["consumer_config"]["native_acceptance"]["freshness_seconds"]
        except (KeyError, TypeError) as error:
            raise ValueError("Runtime continuation requires the original native freshness field") from error
        if type(before_window) is not int or before_window != 300 \
                or type(after_window) is not int or after_window != 1200:
            raise ValueError("Runtime continuation permits only native freshness 300→1200")
        before_arn = previous.coordination_read_verifier.function_arn
        after_arn = current.coordination_read_verifier.function_arn
        before_prefix, before_version = before_arn.rsplit(":", 1)
        after_prefix, after_version = after_arn.rsplit(":", 1)
        if (before_prefix != after_prefix or not before_version.isdigit()
                or int(after_version) <= int(before_version)):
            raise ValueError("Runtime continuation requires the same owned verifier's new actual numeric version")
        reverted = deepcopy(actual)
        reverted["configuration"]["consumer_config"]["native_acceptance"]["freshness_seconds"] = before_window
        for field in ("configuration_digest",):
            reverted[field] = old[field]
        for field in ("package_artifact_digest", "tree_digest"):
            reverted["installation"][field] = old["installation"][field]
        reverted["coordination_read_verifier"]["function_arn"] = before_arn
        if content_digest(reverted) != content_digest(old):
            raise ValueError("Runtime continuation includes an unapproved configuration or authority delta")
        return self.previous_approved_adapter_digest

    def signed_schema_package_digest(self, current, policy_ref):
        """Select the original signed schema package, never attest private code.

        Whole reverse equality above proves Source fields, signature authority,
        scope and policy remain unchanged. The deployment-owned record separately
        binds the actual private installation. Its original signature continues
        to cover only the original package digest.
        """
        self.maintenance_configuration_digest(current, policy_ref)
        return self.previous_approved_adapter.installation.package_artifact_digest
