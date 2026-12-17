"""Portable onboarding API client with an explicitly authenticated transport.

Payload business schemas remain owned by the platform API and existing SDK
models. This module supplies only wire envelopes, scope-safe paths, pagination
and operation handles; it never imports a Console or application implementation.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol
from urllib.parse import quote, urlencode

from pydantic import Field, field_validator

from agentic_harness.shared.config.canonical import canonical_bytes, parse_finite_json
from agentic_harness.shared.contracts import ImmutableSchema

MAX_REQUEST_BYTES = 512 * 1024
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class OnboardingHttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str]


class AuthenticatedOnboardingTransport(Protocol):
    def request(self, *, method: str, path: str, headers: Mapping[str, str], body: bytes | None) -> OnboardingHttpResponse:
        """Apply host-owned current credentials/TLS policy to a relative API request.

        Implementations must not automatically replay mutations with a new
        idempotency key or log their credential headers/payloads.
        """


class OnboardingApiError(RuntimeError):
    def __init__(self, status: int, code: str, retriable: bool):
        self.status, self.code, self.retriable = status, code, retriable
        super().__init__(f"Onboarding API request failed ({status}, {code})")


def _segment(value):
    if not isinstance(value, str) or not value or len(value) > 1024 or any(
        ord(char) < 32 or ord(char) == 127 or char in "/\\%?#" for char in value
    ):
        raise ValueError("Onboarding references must be single canonical URL segments")
    return quote(value, safe="")


class OnboardingScope(ImmutableSchema):
    application_ref: str = Field(pattern=r"^application:[A-Za-z0-9_.:-]+$", max_length=512)
    environment: str = Field(pattern=r"^environment:[A-Za-z0-9_.:-]+$", max_length=512)

    @field_validator("application_ref", "environment")
    @classmethod
    def canonical_segment(cls, value):
        _segment(value)
        return value

    @property
    def path(self):
        return f"/v1/onboarding/applications/{_segment(self.application_ref)}/environments/{_segment(self.environment)}"


@dataclass(frozen=True)
class OnboardingPage[ItemT]:
    items: tuple[ItemT, ...]
    next_cursor: str | None


@dataclass(frozen=True)
class OnboardingOperationHandle:
    scope: OnboardingScope
    operation_ref: str
    revision: int
    state: str

    def __post_init__(self):
        _segment(self.operation_ref)
        if isinstance(self.revision, bool) or not isinstance(self.revision, int) or self.revision < 1:
            raise ValueError("Operation handle requires its current positive revision")
        if self.state not in {"queued", "running", "waiting_provider", "reconciliation_required", "succeeded", "failed", "cancelled"}:
            raise ValueError("Operation handle state is unsupported")


class OnboardingMutation(StrEnum):
    CREATE_DRAFT = "create_draft"
    UPDATE_DRAFT = "update_draft"
    VALIDATE_DRAFT = "validate_draft"
    CREATE_PLAN = "create_plan"
    APPROVE_PLAN = "approve_plan"
    APPLY_PLAN = "apply_plan"
    RECONCILE_OPERATION = "reconcile_operation"
    CREATE_ACTIVATION_PLAN = "create_activation_plan"
    CREATE_RETIREMENT_PLAN = "create_retirement_plan"
    CREATE_CONTRACT_DRAFT = "create_contract_draft"
    UPDATE_CONTRACT_DRAFT = "update_contract_draft"
    VALIDATE_CONTRACT = "validate_contract"
    CREATE_CONFIGURATION_DRAFT = "create_configuration_draft"
    UPDATE_CONFIGURATION_DRAFT = "update_configuration_draft"
    COMPILE_CONFIGURATION = "compile_configuration"
    IMPORT_SOURCE_INVENTORY = "import_source_inventory"


_ROUTES = {
    OnboardingMutation.CREATE_DRAFT: ("POST", "/drafts", False),
    OnboardingMutation.UPDATE_DRAFT: ("PATCH", "/drafts/{ref}", True),
    OnboardingMutation.VALIDATE_DRAFT: ("POST", "/drafts/{ref}/validate", True),
    OnboardingMutation.CREATE_PLAN: ("POST", "/plans", False),
    OnboardingMutation.APPROVE_PLAN: ("POST", "/plans/{ref}/approval", True),
    OnboardingMutation.APPLY_PLAN: ("POST", "/plans/{ref}/apply", True),
    OnboardingMutation.RECONCILE_OPERATION: ("POST", "/operations/{ref}/reconcile", True),
    OnboardingMutation.CREATE_ACTIVATION_PLAN: ("POST", "/activation-plans", False),
    OnboardingMutation.CREATE_RETIREMENT_PLAN: ("POST", "/retirement-plans", False),
    OnboardingMutation.CREATE_CONTRACT_DRAFT: ("POST", "/contract-drafts", False),
    OnboardingMutation.UPDATE_CONTRACT_DRAFT: ("PUT", "/contract-drafts/{ref}", True),
    OnboardingMutation.VALIDATE_CONTRACT: ("POST", "/contract-drafts/{ref}/validate", True),
    OnboardingMutation.CREATE_CONFIGURATION_DRAFT: ("POST", "/configuration-drafts", False),
    OnboardingMutation.UPDATE_CONFIGURATION_DRAFT: ("PUT", "/configuration-drafts/{ref}", True),
    OnboardingMutation.COMPILE_CONFIGURATION: ("POST", "/configuration-drafts/{ref}/compile", True),
    OnboardingMutation.IMPORT_SOURCE_INVENTORY: ("POST", "/source-model-inventories", False),
}
_READ_RESOURCES = frozenset({"drafts", "plans", "operations", "contract-drafts", "contract-versions", "source-model-inventories",
                             "configuration-drafts", "configuration-compilations"})
_PAGE_RESOURCES = frozenset({"drafts", "contract-drafts", "configuration-drafts", "source-model-inventories"})


def _wire_value(value):
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else copy.deepcopy(value)


def _envelope(payload, expected_revision, subject_ref):
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
        raise ValueError("Mutation requires an explicit nonnegative revision")
    if subject_ref is not None:
        _segment(subject_ref)
    values = _wire_value(payload)
    if not isinstance(values, dict):
        raise ValueError("Mutation payload must be a typed model or JSON object")
    encoded = canonical_bytes({"schema_version": "aigp.onboarding.v1", "expected_revision": expected_revision,
                               "subject_ref": subject_ref, "payload": values})
    if len(encoded) > MAX_REQUEST_BYTES:
        raise ValueError("Onboarding mutation exceeds the approved request byte limit")
    # Verify the encoder also rejected overflow, invalid Unicode and excessive depth.
    parse_finite_json(encoded, maximum_bytes=MAX_REQUEST_BYTES)
    return encoded


class OnboardingClient:
    def __init__(self, transport: AuthenticatedOnboardingTransport):
        self.transport = transport

    def _request(self, method, path, *, body=None, key=None):
        headers = {"Accept": "application/json"}
        if body is not None:
            if not isinstance(key, str) or not 1 <= len(key) <= 128 or any(not 32 <= ord(char) <= 126 for char in key):
                raise ValueError("Every mutation requires a stable Idempotency-Key")
            headers.update({"Content-Type": "application/json", "Idempotency-Key": key})
        response = self.transport.request(method=method, path=path, body=body, headers=headers)
        if not 200 <= response.status < 300:
            code, retriable = "request_failed", response.status in {429, 502, 503, 504}
            try:
                details = parse_finite_json(response.body, maximum_bytes=MAX_RESPONSE_BYTES).get("detail", {})
                candidate = details.get("code") if isinstance(details, dict) else None
                if isinstance(candidate, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", candidate):
                    code = candidate
            except (ValueError, AttributeError):
                pass
            raise OnboardingApiError(response.status, code, retriable)
        result = parse_finite_json(response.body, maximum_bytes=MAX_RESPONSE_BYTES)
        if not isinstance(result, dict):
            raise ValueError("Onboarding object response is malformed")
        return result

    def allocation_policies(self):
        return self._page("/v1/onboarding/allocation-policies")

    def allocate(self, payload, *, idempotency_key: str):
        return self._request("POST", "/v1/onboarding/applications",
                             body=_envelope(payload, 0, None), key=idempotency_key)

    def scope(self, *, application_ref: str, environment: str):
        return ScopedOnboardingClient(self, OnboardingScope(application_ref=application_ref, environment=environment))

    def applications(self, *, scope_ref: str, limit=25, cursor=None):
        _segment(scope_ref)
        return self._page("/v1/onboarding/applications", scope_ref=scope_ref, limit=limit, cursor=cursor)

    def platform_services(self, *, scope_ref: str, limit=25, cursor=None):
        _segment(scope_ref)
        return self._page("/v1/platform/services", scope_ref=scope_ref, limit=limit, cursor=cursor)

    def _page(self, path, **query):
        if "limit" in query and (isinstance(query["limit"], bool) or not isinstance(query["limit"], int) or not 1 <= query["limit"] <= 100):
            raise ValueError("Page size must be between 1 and 100")
        cursor = query.get("cursor")
        if cursor is not None and (not isinstance(cursor, str) or len(cursor) > 8192):
            raise ValueError("Opaque cursor exceeds the supported size")
        params = {name: value for name, value in query.items() if value is not None}
        result = self._request("GET", path + ("?" + urlencode(params) if params else ""))
        if not isinstance(result, dict) or set(result) != {"items", "next_cursor"} or not isinstance(result["items"], list):
            raise ValueError("Onboarding page response is malformed")
        if result["next_cursor"] is not None and (
            not isinstance(result["next_cursor"], str) or len(result["next_cursor"]) > 8192
        ):
            raise ValueError("Onboarding page cursor is malformed")
        if len(result["items"]) > query.get("limit", 100):
            raise ValueError("Onboarding page exceeds the requested item limit")
        return OnboardingPage(tuple(result["items"]), result["next_cursor"])


class ScopedOnboardingClient:
    def __init__(self, client, scope):
        self.client, self.scope = client, scope

    def summary(self):
        return self.client._request("GET", self.scope.path)

    def authoring_choices(self):
        return self.client._request("GET", self.scope.path + "/configuration/authoring-choices")

    def schema_inventory(self):
        return self.client._request("GET", self.scope.path + "/schema-inventory")

    def read(self, resource: str, ref: str):
        if resource not in _READ_RESOURCES:
            raise ValueError("Onboarding resource is unsupported")
        return self.client._request("GET", self.scope.path + f"/{resource}/{_segment(ref)}")

    def page(self, resource: str, *, limit=25, cursor=None):
        if resource not in _PAGE_RESOURCES:
            raise ValueError("Onboarding page resource is unsupported")
        return self.client._page(self.scope.path + f"/{resource}", limit=limit, cursor=cursor)

    def operation_events(self, operation_ref: str, *, limit=25, cursor=None):
        return self.client._page(self.scope.path + f"/operations/{_segment(operation_ref)}/events", limit=limit, cursor=cursor)

    def mutate(self, command: OnboardingMutation, payload, *, idempotency_key: str,
               expected_revision: int, ref: str | None = None, subject_ref: str | None = None):
        method, path, needs_ref = _ROUTES[OnboardingMutation(command)]
        if needs_ref != (ref is not None):
            raise ValueError("Mutation path subject is missing or unexpected")
        if ref is not None:
            path = path.format(ref=_segment(ref))
            if command in {OnboardingMutation.APPROVE_PLAN, OnboardingMutation.APPLY_PLAN}:
                if subject_ref is None:
                    raise ValueError("Plan decisions require the exact reviewed plan status subject_ref")
                _segment(subject_ref)
            elif subject_ref is None:
                subject_ref = ref
            elif subject_ref != ref:
                raise ValueError("Mutation envelope subject differs from the request path")
        elif expected_revision != 0 or subject_ref is not None:
            raise ValueError("Create mutations require revision 0 and no subject_ref")
        return self.client._request(method, self.scope.path + path,
                                    body=_envelope(payload, expected_revision, subject_ref), key=idempotency_key)

    def operation_handle(self, result) -> OnboardingOperationHandle:
        operation = result.get("operation", result)
        return OnboardingOperationHandle(self.scope, operation["ref"], operation["revision"], operation["state"])
