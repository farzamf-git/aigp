"""Deployment-approved Temporal connections and scoped inventory.

The private versioned artifact is chosen by the platform deployment. Public
requests cannot supply native addresses, credentials, namespaces or bindings.
Configuring inventory does not establish worker health or application success.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re

from pydantic import Field, model_validator

from aigp_console_api.temporal_connections import (
    ApprovedTemporalConnectionProfile,
    ApprovedTemporalReadProvider,
)
from aigp_console_api.temporal_contracts import (
    TemporalModel,
    TemporalNamespaceBinding,
    TemporalQueueBinding,
    TemporalServiceBinding,
)

PREFIX = "AIGP_CONSOLE_TEMPORAL_CONFIGURATION_"
MAX_BYTES = 262_144


class ApprovedTemporalConfiguration(TemporalModel):
    schema_version: str = Field(pattern=r"^aigp\.temporal\.platform-configuration\.v1$")
    profiles: tuple[ApprovedTemporalConnectionProfile, ...] = Field(min_length=1, max_length=32)
    services: tuple[TemporalServiceBinding, ...] = Field(min_length=1, max_length=64)
    namespaces: tuple[TemporalNamespaceBinding, ...] = Field(min_length=1, max_length=64)
    queues: tuple[TemporalQueueBinding, ...] = Field(default=(), max_length=128)

    @model_validator(mode="after")
    def closed_binding_graph(self):
        profiles = {item.connection_profile_ref: item for item in self.profiles}
        services = {item.service_binding_ref: item for item in self.services}
        namespaces = {item.namespace_binding_ref: item for item in self.namespaces}
        queues = {item.queue_binding_ref: item for item in self.queues}
        if any(len(mapping) != len(rows) for mapping, rows in (
            (profiles, self.profiles), (services, self.services),
            (namespaces, self.namespaces), (queues, self.queues),
        )):
            raise ValueError("Temporal configuration references must be unique")
        used_profiles = set()
        used_namespaces = set()
        used_queues = set()
        for service in self.services:
            profile = profiles.get(service.connection_profile_ref)
            if profile is None or len(service.namespace_binding_refs) != 1:
                raise ValueError("Each configured connection requires one exact allocated namespace")
            used_profiles.add(service.connection_profile_ref)
            for ref in service.namespace_binding_refs:
                namespace = namespaces.get(ref)
                if namespace is None or (
                    namespace.service_binding_ref,
                    namespace.platform_application_ref,
                    namespace.environment,
                    namespace.namespace_name,
                ) != (
                    service.service_binding_ref,
                    service.platform_application_ref,
                    service.environment,
                    profile.namespace_name,
                ):
                    raise ValueError("Temporal namespace differs from its approved service")
                if ref in used_namespaces:
                    raise ValueError("A namespace binding cannot have multiple services")
                used_namespaces.add(ref)
                for queue_ref in namespace.queue_binding_refs:
                    queue = queues.get(queue_ref)
                    if queue is None or (
                        queue.namespace_binding_ref,
                        queue.service_binding_ref,
                        queue.platform_application_ref,
                        queue.environment,
                    ) != (
                        ref, service.service_binding_ref,
                        service.platform_application_ref, service.environment,
                    ):
                        raise ValueError("Temporal queue differs from its approved allocation")
                    if not set(queue.workflow_types).issubset(profile.allowed_workflow_types):
                        raise ValueError("Queue workflow types exceed the approved connection")
                    if queue_ref in used_queues:
                        raise ValueError("A queue binding cannot have multiple namespaces")
                    used_queues.add(queue_ref)
        if (used_profiles != set(profiles) or used_namespaces != set(namespaces)
                or used_queues != set(queues)):
            raise ValueError("Unreferenced Temporal configuration entries are not permitted")
        return self


def _invalid(code):
    return RuntimeError(f"Approved Temporal configuration is invalid ({code}).")


def _unique(pairs):
    output = {}
    for name, value in pairs:
        if name in output:
            raise _invalid("duplicate_key")
        output[name] = value
    return output


def load_configuration(*, environ=None, client=None):
    """Read exact private bytes; reject partial references and mutable fallback."""
    env = os.environ if environ is None else environ
    fields = [env.get(PREFIX + field, "") for field in ("BUCKET", "KEY", "VERSION", "SHA256")]
    compact = env.get(PREFIX.rstrip("_"))
    if compact is not None:
        if not isinstance(compact, str) or any(PREFIX + name in env
                                               for name in ("BUCKET", "KEY", "VERSION", "SHA256")):
            raise _invalid("ambiguous_reference")
        fields = compact.split("\n")
        if len(fields) != 4:
            raise _invalid("incomplete_reference")
    if not all(isinstance(value, str) and value for value in fields):
        raise _invalid("incomplete_reference")
    bucket, key, version, digest = fields
    if bucket != env.get("AIGP_CONSOLE_MANIFEST_BUCKET"):
        raise _invalid("bucket_mismatch")
    if re.fullmatch(r"[a-f0-9]{64}", digest) is None:
        raise _invalid("digest_reference")
    if key != f"approved-platform/temporal/{digest}.json":
        raise _invalid("key_mismatch")
    if version == "null" or len(version) > 1024 or any(ord(x) <= 32 or ord(x) == 127 for x in version):
        raise _invalid("version_reference")
    if client is None:
        import boto3

        from agentic_harness.shared.aws import sdk_config
        client = boto3.client("s3", region_name=env.get("AWS_REGION"), config=sdk_config(connect_timeout=3, read_timeout=5, max_attempts=1))
    try:
        response = client.get_object(Bucket=bucket, Key=key, VersionId=version)
    except Exception:
        raise _invalid("artifact_unavailable") from None
    body = response.get("Body")
    try:
        size = response.get("ContentLength")
        if response.get("VersionId") != version:
            raise _invalid("version_mismatch")
        if type(size) is not int or not 0 < size <= MAX_BYTES or body is None:
            raise _invalid("artifact_size")
        raw = body.read(MAX_BYTES + 1)
        if not isinstance(raw, bytes) or len(raw) != size:
            raise _invalid("artifact_size")
    except RuntimeError:
        raise
    except Exception:
        raise _invalid("artifact_unavailable") from None
    finally:
        if body is not None and callable(getattr(body, "close", None)):
            try:
                body.close()
            except Exception:
                pass
    if not hmac.compare_digest(hashlib.sha256(raw).hexdigest(), digest):
        raise _invalid("digest_mismatch")
    try:
        document = json.loads(
            raw, object_pairs_hook=_unique,
            parse_constant=lambda _: (_ for _ in ()).throw(_invalid("nonfinite_json")),
        )
        return ApprovedTemporalConfiguration.model_validate(document)
    except RuntimeError:
        raise
    except (ValueError, RecursionError):
        raise _invalid("artifact_schema") from None


def configure(service):
    """Trusted factory: install read ports; mutation authority stays separate."""
    config = load_configuration()
    # Validate every allocated scope before the first additive inventory write.
    for binding in config.services:
        service.scope_resolver(binding.platform_application_ref, binding.environment)
    for profile in config.profiles:
        if profile.connection_profile_ref in service.providers:
            raise _invalid("provider_already_registered")
    for binding in config.services:
        service.register(binding, "service", binding.service_binding_ref)
    for binding in config.namespaces:
        service.register(binding, "namespace", binding.namespace_binding_ref)
    for binding in config.queues:
        service.register(binding, "queue", binding.queue_binding_ref)
    service.providers.update({
        profile.connection_profile_ref: ApprovedTemporalReadProvider(profile)
        for profile in config.profiles
    })
