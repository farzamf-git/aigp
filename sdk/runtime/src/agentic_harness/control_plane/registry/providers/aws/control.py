"""GA AWS Agent Registry control-plane provider."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping
from typing import Any

from agentic_harness.control_plane.registry.registration.descriptors import (
    aws_create_record_params,
    aws_update_record_params,
)
from agentic_harness.control_plane.registry.registration.manifests import RegistrationManifest

ClientFactory = Callable[[str, str], Any]


class RegistryProviderError(RuntimeError):
    """Normalized AWS provider failure."""

    def __init__(self, message: str, *, code: str = "") -> None:
        self.code = code
        super().__init__(message)


class RegistryUnavailableError(RegistryProviderError):
    """The GA Agent Registry API is unavailable or unauthorized."""


def _default_client_factory(service: str, region: str):
    import boto3
    from botocore.config import Config

    return boto3.client(
        service,
        region_name=region,
        config=Config(
            retries={"total_max_attempts": 5, "mode": "adaptive"},
            connect_timeout=5,
            read_timeout=30,
        ),
    )


def _error_code(error: Exception) -> str:
    response = getattr(error, "response", {})
    return str(response.get("Error", {}).get("Code", ""))


def _record_id(item: dict[str, Any]) -> str | None:
    value = item.get("recordId")
    if value:
        return str(value)
    arn = item.get("recordArn")
    return str(arn).rsplit("/", 1)[-1] if arn else None


def _registry_id(item: dict[str, Any]) -> str | None:
    value = item.get("registryId")
    if value:
        return str(value)
    arn = item.get("registryArn")
    return str(arn).rsplit("/", 1)[-1] if arn else None


def _resource_arn(item: dict[str, Any]) -> str | None:
    value = item.get("recordArn") or item.get("registryArn")
    return str(value) if value else None


def _has_operation(client: Any, operation_name: str) -> bool:
    """Return whether the injected SDK client exposes one modeled operation."""

    try:
        return operation_name in client.meta.service_model.operation_names
    except Exception:
        return hasattr(client, operation_name[0].lower() + operation_name[1:])


STAGE_TAG = "aigp:stage"
_REGISTRY_ARN = re.compile(r"^arn:aws[a-z-]*:agent-registry:[a-z0-9-]+:[0-9]{12}:registry/[A-Za-z0-9]{12,16}$")


def stage_registries(arns: str, tags: Callable[[str], Mapping[str, str]]) -> dict[str, str]:
    """``AgentRegistryControlPlane.stage_registries`` with the tag reader injected (hermetic tests)."""

    registries: dict[str, str] = {}
    for arn in filter(None, (item.strip() for item in arns.split(","))):
        stage = tags(arn).get(STAGE_TAG) if _REGISTRY_ARN.fullmatch(arn) else None
        if not stage or stage in registries:
            raise ValueError(f"{arn} must be an Agent Registry ARN with its own {STAGE_TAG} tag, one per stage")
        registries[stage] = arn.rsplit("/", 1)[-1]
    return registries


class AgentRegistryControlPlane:
    """Publish and curate Registry records through ``agent-registry-control``."""

    def __init__(
        self,
        region: str,
        *,
        client_factory: ClientFactory | None = None,
    ) -> None:
        self._region = region
        self._client_factory = client_factory or _default_client_factory
        self._client: Any | None = None

    def client(self):
        """Return the lazily constructed reusable control-plane client."""

        if self._client is None:
            self._client = self._client_factory("agent-registry-control", self._region)
        return self._client

    def ensure_registry(
        self,
        name: str,
        *,
        description: str,
        auto_approve: bool = False,
        kms_key_arn: str | None = None,
        tags: dict[str, str] | None = None,
        jwt_authorizer: dict[str, Any] | None = None,
        organization_auto_detection: bool = False,
    ) -> str:
        """Create or reuse one GA Registry."""

        existing = self.find_registry_id(name)
        if existing:
            self.wait_registry_ready(existing)
            return existing
        if not _has_operation(self.client(), "CreateRegistry"):
            raise RegistryUnavailableError(
                "GA Agent Registry CreateRegistry operation is unavailable",
                code="UnknownOperation",
            )
        params: dict[str, Any] = {
            "name": name,
            "description": description,
            "discoveryConfiguration": {
                "authorizerType": "CUSTOM_JWT" if jwt_authorizer else "AWS_IAM",
            },
        }
        if jwt_authorizer:
            params["discoveryConfiguration"]["authorizerConfiguration"] = {
                "customJWTAuthorizer": dict(jwt_authorizer)
            }
        if auto_approve:
            params["approvalConfiguration"] = {"autoApprovalRules": ["APPROVE_ALL"]}
        if kms_key_arn:
            params["encryptionConfiguration"] = {"kmsKeyArn": kms_key_arn}
        if tags:
            params["tags"] = dict(tags)
        if organization_auto_detection:
            params["autoDetectionConfiguration"] = {
                "scope": "ORGANIZATION",
                "enabled": True,
            }
        try:
            response = self.client().create_registry(**params)
        except Exception as error:  # provider boundary normalizes SDK exceptions.
            code = _error_code(error)
            if code in {
                "AccessDeniedException",
                "UnauthorizedException",
                "UnrecognizedClientException",
                "InvalidActionException",
            }:
                raise RegistryUnavailableError(
                    f"Agent Registry is unavailable for {name}",
                    code=code,
                ) from error
            if code == "ConflictException":
                resolved = self.find_registry_id(name)
                if resolved:
                    self.wait_registry_ready(resolved)
                    return resolved
            raise RegistryProviderError(
                f"could not create registry {name}: {error}",
                code=code,
            ) from error
        registry_id = _registry_id(response)
        if not registry_id:
            raise RegistryProviderError("CreateRegistry returned no registry id")
        self.wait_registry_ready(registry_id)
        return registry_id

    def find_registry_id(self, name: str) -> str | None:
        """Resolve a READY or transitional registry by exact name."""

        matches = [item for item in self.list_registries() if item.get("name") == name]
        ready = [
            item
            for item in matches
            if str(item.get("status", "READY")).upper() in {"READY", "ACTIVE"}
        ]
        transitional = [
            item
            for item in matches
            if str(item.get("status", "")).upper() in {"CREATING", "UPDATING"}
        ]
        selected = ready[0] if ready else transitional[0] if transitional else None
        return _registry_id(selected) if selected else None

    def list_registries(self) -> list[dict[str, Any]]:
        """List registries through the SDK paginator."""

        client = self.client()
        if getattr(client, "can_paginate", lambda _name: False)("list_registries"):
            pages = client.get_paginator("list_registries").paginate()
        else:
            pages = (client.list_registries(),)
        result: list[dict[str, Any]] = []
        for page in pages:
            result.extend(page.get("items") or page.get("registries") or ())
        return result

    def wait_registry_ready(
        self,
        registry_id: str,
        *,
        timeout_seconds: float = 120,
        interval_seconds: float = 5,
    ) -> None:
        """Wait for asynchronous registry creation to settle."""

        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            response = self.client().get_registry(registryId=registry_id)
            status = str(
                response.get("status") or (response.get("registry") or {}).get("status") or ""
            ).upper()
            if status in {"READY", "ACTIVE", "AVAILABLE"}:
                return
            if status and status not in {"CREATING", "UPDATING"}:
                raise RegistryProviderError(
                    f"registry {registry_id} entered terminal status {status}"
                )
            time.sleep(interval_seconds)
        raise RegistryProviderError(
            f"registry {registry_id} did not become ready within {timeout_seconds:.0f}s"
        )

    def publish(
        self,
        registry_id: str,
        manifest: RegistrationManifest,
        *,
        submit: bool = True,
    ) -> str:
        """Converge one already-admitted record using GA revisions."""

        existing = self.find_record(registry_id, manifest.name)
        if existing:
            record_id = _record_id(existing)
            if not record_id:
                raise RegistryProviderError(f"record {manifest.name} has no record id")
            self.update_record(registry_id, record_id, manifest)
            if manifest.tags:
                record = self.get_record(registry_id, record_id)
                self.tag_resource(
                    _resource_arn(record)
                    or _resource_arn(record.get("registryRecord") or {})
                    or _resource_arn(existing),
                    manifest.tags,
                )
        else:
            if not _has_operation(self.client(), "CreateRegistryRecord"):
                raise RegistryUnavailableError(
                    "GA Agent Registry CreateRegistryRecord operation is unavailable",
                    code="UnknownOperation",
                )
            response = None
            for attempt in range(6):
                try:
                    response = self.client().create_registry_record(
                        **aws_create_record_params(registry_id, manifest)
                    )
                    break
                except Exception as error:
                    code = _error_code(error)
                    registry_not_ready = code == "ConflictException" and (
                        "CREATING" in str(error).upper() or "NOT IN READY" in str(error).upper()
                    )
                    if registry_not_ready and attempt < 5:
                        time.sleep(5)
                        continue
                    raise RegistryProviderError(
                        f"could not publish record {manifest.name}: {error}",
                        code=code,
                    ) from error
            if response is None:
                raise RegistryProviderError(f"record {manifest.name} was not created")
            record_id = _record_id(response)
            if not record_id:
                raise RegistryProviderError(
                    f"CreateRegistryRecord returned no id for {manifest.name}"
                )
        self.wait_record_mutable(registry_id, record_id)
        if submit:
            self.submit_for_approval(registry_id, record_id)
        return record_id

    def update_record(
        self,
        registry_id: str,
        record_id: str,
        manifest: RegistrationManifest,
        *,
        trigger_synchronization: bool = False,
    ) -> None:
        """Create a new record revision from the typed manifest."""

        params = aws_update_record_params(
            registry_id,
            record_id,
            manifest,
            trigger_synchronization=trigger_synchronization,
        )
        try:
            self.client().update_registry_record(**params)
        except Exception as error:
            raise RegistryProviderError(
                f"could not update record {manifest.name}: {error}",
                code=_error_code(error),
            ) from error

    def trigger_synchronization(
        self,
        registry_id: str,
        record_id: str,
        manifest: RegistrationManifest,
    ) -> None:
        """Update a URL-backed record and request provider synchronization."""

        self.update_record(
            registry_id,
            record_id,
            manifest,
            trigger_synchronization=True,
        )

    def list_records(
        self,
        registry_id: str,
        *,
        filters: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """List control-plane records through the SDK paginator."""

        client = self.client()
        params: dict[str, Any] = {"registryId": registry_id}
        if filters:
            params["filters"] = filters
        if getattr(client, "can_paginate", lambda _name: False)("list_registry_records"):
            pages = client.get_paginator("list_registry_records").paginate(**params)
        else:
            pages = (client.list_registry_records(**params),)
        result: list[dict[str, Any]] = []
        for page in pages:
            result.extend(
                page.get("registryRecords") or page.get("items") or page.get("records") or ()
            )
        return result

    def find_record(self, registry_id: str, name: str) -> dict[str, Any] | None:
        """Find one record by exact name."""

        records = self.list_records(
            registry_id,
            filters=[{"name": "name", "values": [name]}],
        )
        return next((record for record in records if record.get("name") == name), None)

    def get_record(self, registry_id: str, record_id: str) -> dict[str, Any]:
        """Return one control-plane record."""

        return self.client().get_registry_record(
            registryId=registry_id,
            recordId=record_id,
        )

    def wait_record_mutable(
        self,
        registry_id: str,
        record_id: str,
        *,
        timeout_seconds: float = 120,
        interval_seconds: float = 5,
    ) -> None:
        """Wait until a record leaves asynchronous create/update states."""

        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            response = self.get_record(registry_id, record_id)
            status = str(
                response.get("status") or (response.get("registryRecord") or {}).get("status") or ""
            ).upper()
            if status not in {"CREATING", "UPDATING"}:
                return
            time.sleep(interval_seconds)
        raise RegistryProviderError(
            f"record {record_id} did not become mutable within {timeout_seconds:.0f}s"
        )

    def submit_for_approval(
        self,
        registry_id: str,
        record_id: str,
        *,
        timeout_seconds: float = 120,
        interval_seconds: float = 5,
    ) -> None:
        """Converge one settled draft revision into the approval lifecycle.

        Agent Registry revisions are asynchronous. A record can become
        temporarily non-mutable between the final read and the submit call, and
        the service reports that race as ``ConflictException``. Re-read before
        every attempt so an already accepted submission is idempotent, and
        bound retries so persistent lifecycle failures remain visible.
        """

        deadline = time.monotonic() + timeout_seconds
        while True:
            current = self.get_record(registry_id, record_id)
            status = str(
                current.get("status") or (current.get("registryRecord") or {}).get("status") or ""
            ).upper()
            if status in {"APPROVED", "PENDING_APPROVAL"}:
                return
            if status in {"CREATING", "UPDATING"}:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise RegistryProviderError(
                        f"record {record_id} did not settle before approval submission"
                    )
                self.wait_record_mutable(
                    registry_id,
                    record_id,
                    timeout_seconds=remaining,
                    interval_seconds=interval_seconds,
                )
                continue
            try:
                self.client().submit_registry_record_for_approval(
                    registryId=registry_id,
                    recordId=record_id,
                )
                return
            except Exception as error:
                code = _error_code(error)
                if code == "ConflictException" and time.monotonic() < deadline:
                    time.sleep(interval_seconds)
                    continue
                raise RegistryProviderError(
                    f"could not submit record {record_id}: {error}",
                    code=code,
                ) from error

    def update_status(
        self,
        registry_id: str,
        record_id: str,
        *,
        status: str,
        reason: str,
    ) -> None:
        """Approve, reject, or deprecate a record."""

        self.client().update_registry_record_status(
            registryId=registry_id,
            recordId=record_id,
            status=status,
            statusReason=reason,
        )

    def tag_resource(self, resource_arn: str | None, tags: dict[str, str]) -> None:
        """Converge additive tags when the provider exposes a resource ARN."""

        if not resource_arn or not tags or not _has_operation(self.client(), "TagResource"):
            return
        self.client().tag_resource(resourceArn=resource_arn, tags=dict(tags))

    def list_tags(self, resource_arn: str) -> dict[str, str]:
        """Return the tags of one registry or record (``ListTagsForResource``)."""

        return dict(self.client().list_tags_for_resource(resourceArn=resource_arn).get("tags") or {})

    def stage_registries(self, arns: str) -> dict[str, str]:
        """Comma-separated stage registry ARNs as stage -> registry id, the stage from each registry's
        ``aigp:stage`` tag (agent-registry.yaml, its one owner). A malformed ARN, a missing tag or a repeated stage
        fails; the Console approval and the hook-up gate both read the stage registries this way."""

        return stage_registries(arns, self.list_tags)

    def delete_record(self, registry_id: str, record_id: str) -> None:
        """Delete one record."""

        self.client().delete_registry_record(
            registryId=registry_id,
            recordId=record_id,
        )

    def delete_registry(self, registry_id: str) -> None:
        """Delete all records and then the Registry."""

        for record in self.list_records(registry_id):
            record_id = _record_id(record)
            if record_id:
                self.delete_record(registry_id, record_id)
        deadline = time.monotonic() + 120
        while True:
            try:
                self.client().delete_registry(registryId=registry_id)
                return
            except Exception as error:
                if _error_code(error) == "ConflictException" and time.monotonic() < deadline:
                    time.sleep(5)
                    continue
                raise RegistryProviderError(
                    f"could not delete registry {registry_id}: {error}",
                    code=_error_code(error),
                ) from error


__all__ = [
    "STAGE_TAG",
    "AgentRegistryControlPlane",
    "RegistryProviderError",
    "RegistryUnavailableError",
    "stage_registries",
]
