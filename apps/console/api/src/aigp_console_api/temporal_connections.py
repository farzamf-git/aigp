"""Approved host-only Temporal connection profiles.

The public operations API accepts binding references. Endpoints, certificate
material, namespace permissions and safe metadata mappings come from trusted
platform configuration, never a request or an adopter's desired manifest.
"""
from __future__ import annotations

import asyncio
import base64
import importlib
import inspect
import os
from typing import Annotated, Literal

from pydantic import Field, model_validator

from aigp_console_api.temporal_contracts import Ref, SafeCode, TemporalModel
from aigp_console_api.temporal_providers import NativeTemporalReadAdapter, TemporalSourceUnavailable


class SecretVersionReference(TemporalModel):
    secret_arn: Annotated[str, Field(pattern=r"^arn:[a-z0-9-]+:secretsmanager:[a-z0-9-]+:[0-9]{12}:secret:[^\s]+$")]
    version_id: Annotated[str, Field(min_length=32, max_length=64, pattern=r"^[A-Za-z0-9-]+$")]


class SafeMetadataProfile(TemporalModel):
    query_name: SafeCode
    state_field: SafeCode
    allowed_state_codes: tuple[SafeCode, ...] = Field(min_length=1, max_length=64)


class ApprovedTemporalConnectionProfile(TemporalModel):
    schema_id: Literal["aigp.temporal.approved-connection@v1"] = "aigp.temporal.approved-connection@v1"
    connection_profile_ref: Ref
    namespace_name: Ref
    address: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]*:[0-9]{1,5}$", max_length=256)]
    server_name: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9.-]*$", max_length=253)]
    region: Annotated[str, Field(pattern=r"^[a-z]{2}(?:-[a-z]+)+-[0-9]$")]
    server_ca: SecretVersionReference
    client_certificate: SecretVersionReference
    client_private_key: SecretVersionReference
    authorization_token: SecretVersionReference | None = None
    allowed_workflow_types: tuple[SafeCode, ...] = Field(min_length=1, max_length=64)
    metadata: SafeMetadataProfile | None = None
    approval_ref: Ref
    verification_ref: Ref
    timeout_seconds: Annotated[int, Field(strict=True, ge=1, le=30)] = 5

    @model_validator(mode="after")
    def same_account_region(self):
        sources = [self.server_ca, self.client_certificate, self.client_private_key, self.authorization_token]
        accounts = {source.secret_arn.split(":")[4] for source in sources if source}
        if len(accounts) != 1 or any(source.secret_arn.split(":")[3] != self.region for source in sources if source):
            raise ValueError("approved credentials must share the connection account and region")
        port = int(self.address.rsplit(":", 1)[1])
        if not 1 <= port <= 65535:
            raise ValueError("Temporal frontend port is invalid")
        return self


class PinnedSecretReader:
    def __init__(self, client):
        self.client = client

    def read(self, reference: SecretVersionReference) -> bytes:
        result = self.client.get_secret_value(SecretId=reference.secret_arn, VersionId=reference.version_id)
        if result.get("ARN") != reference.secret_arn or result.get("VersionId") != reference.version_id:
            raise TemporalSourceUnavailable("PINNED_CREDENTIAL_READBACK_MISMATCH")
        if "SecretString" in result:
            return result["SecretString"].encode("utf-8")
        value = result.get("SecretBinary")
        if isinstance(value, bytes):
            return value
        if isinstance(value, str):
            return base64.b64decode(value, validate=True)
        raise TemporalSourceUnavailable("PINNED_CREDENTIAL_NOT_RECORDED")


class ApprovedTemporalReadProvider:
    """A real mTLS client, recreated per request/event loop.

    This provider intentionally has no mutating interface. Worker routing needs
    the reviewed operation executor and its independent compute/poller verifier.
    Payload decoding is supplied by a trusted adopter adapter when required.
    """
    def __init__(self, profile: ApprovedTemporalConnectionProfile, *, secret_reader=None, client_connector=None, data_converter=None):
        self.profile = profile
        self.namespace_name = profile.namespace_name
        if secret_reader is None:
            import boto3

            from agentic_harness.shared.aws import sdk_config
            secret_reader = PinnedSecretReader(boto3.client(
                "secretsmanager", region_name=profile.region,
                config=sdk_config(connect_timeout=2, read_timeout=3, total_max_attempts=1),
            ))
        self.secrets = secret_reader
        self.connector = client_connector
        self.data_converter = data_converter

    async def _adapter(self):
        from temporalio.client import Client
        from temporalio.service import TLSConfig
        p = self.profile
        try:
            material = await asyncio.wait_for(asyncio.to_thread(lambda: (
                self.secrets.read(p.server_ca), self.secrets.read(p.client_certificate),
                self.secrets.read(p.client_private_key),
                self.secrets.read(p.authorization_token) if p.authorization_token else None,
            )), timeout=p.timeout_seconds)
            kwargs = {"namespace": p.namespace_name,
                      "tls": TLSConfig(server_root_ca_cert=material[0], domain=p.server_name,
                                       client_cert=material[1], client_private_key=material[2]),
                      "identity": "aigp-console-approved-read"}
            if material[3] is not None:
                token = material[3].decode("utf-8").strip()
                if not token or "\n" in token or "\r" in token:
                    raise ValueError("invalid Temporal authorization token")
                kwargs["rpc_metadata"] = {"authorization": "Bearer " + token}
            if self.data_converter is not None:
                kwargs["data_converter"] = self.data_converter
            client = await asyncio.wait_for((self.connector or Client.connect)(p.address, **kwargs), timeout=p.timeout_seconds)
        except TemporalSourceUnavailable:
            raise
        except Exception as error:
            raise TemporalSourceUnavailable("APPROVED_CONNECTION_UNAVAILABLE") from error
        metadata = p.metadata
        return NativeTemporalReadAdapter(client, namespace_name=p.namespace_name,
            timeout_seconds=p.timeout_seconds, allowed_workflow_types=frozenset(p.allowed_workflow_types),
            metadata_query_name=metadata.query_name if metadata else None,
            metadata_state_field=metadata.state_field if metadata else None,
            metadata_state_codes=frozenset(metadata.allowed_state_codes) if metadata else frozenset())

    async def describe(self, execution):
        return await (await self._adapter()).describe(execution)

    async def service(self):
        return await (await self._adapter()).service()

    async def history(self, execution, *, token, limit):
        return await (await self._adapter()).history(execution, token=token, limit=limit)

    async def metadata(self, execution):
        if self.profile.metadata is None:
            raise TemporalSourceUnavailable("METADATA_QUERY_PROFILE_NOT_CONNECTED")
        return await (await self._adapter()).metadata(execution)

    async def queue(self, binding, task_type, *, isolated=False):
        return await (await self._adapter()).queue(binding, task_type, isolated=isolated)


def configure_temporal_service(service):
    """Optional trusted deployment extension; caller code cannot select modules."""
    value = os.getenv("AIGP_CONSOLE_TEMPORAL_FACTORY")
    if not value:
        return
    module, separator, symbol = value.partition(":")
    if not separator or not module or not symbol:
        raise RuntimeError("AIGP_CONSOLE_TEMPORAL_FACTORY must name module:function")
    factory = getattr(importlib.import_module(module), symbol)
    result = factory(service)
    if inspect.isawaitable(result):
        raise RuntimeError("Temporal startup factory must configure synchronously")
