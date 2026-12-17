"""Read the authoritative signed-bundle head and its content; author hub or spoke rules and a catalog with an
activation; check the ARNs the Universal controls tabs show (read only)."""

from __future__ import annotations

import logging
import os
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field

from agentic_harness.core.control_bundle import ControlBundle
from agentic_harness.core.control_catalog import ControlCatalog
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.catalog_validation import CatalogRefused
from aigp_console_api.contracts import ControlActivation
from aigp_console_api.control_bundles import ControlBundleHead

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
LOGGER = logging.getLogger(__name__)
MAX_ARNS = 20  # one screen's ARNs; each is at most one Describe/Get call
ARN_CHECK_PACE_SECONDS = 0.1  # at most 10 calls a second, under every read API's default rate
# The ARN types the Console role may read (AigpAgentsCatalogLookupsManagedPolicy, AgentRegistryRecords, KMS-4 keys),
# each through AwsCatalogLookups. Any other type has no grant and is "not-checked", never called.
CHECKED_TYPES = (
    ("bedrock", "foundation-model/"), ("bedrock", "inference-profile/"), ("bedrock", "application-inference-profile/"),
    ("lambda", "function:"), ("kms", "key/"), ("logs", "log-group:"), ("cloudtrail", "trail/"),
    ("cognito-idp", "userpool/"), ("agent-registry", "registry/"),
)


class BundleContent(ImmutableSchema):
    """The committed head and the signed bundle and catalog it pins, read back and checked against its pins."""
    head: ControlBundleHead
    bundle: ControlBundle
    catalog: ControlCatalog | None = None


# ARNs to check for existence.
class ArnCheckRequest(ImmutableSchema):
    arns: tuple[Annotated[str, Field(min_length=1, max_length=2048)], ...] = Field(min_length=1, max_length=MAX_ARNS)


# Whether an ARN exists, is missing or was not checked.
class ArnCheck(ImmutableSchema):
    arn: str
    status: Literal["exists", "missing", "not-checked"]
    region: str | None = None  # the ARN's Region; checked calls run only in the Console's own Region and account
    reason: str | None = None  # why it is not checked: the AWS error as returned, or the missing grant


def _aws_error(error: Exception) -> str | None:
    detail = getattr(error, "response", None)
    if not isinstance(detail, dict) or "Error" not in detail:
        return None
    return f"{detail['Error'].get('Code', '')}: {detail['Error'].get('Message', '')}"


def check_arn(arn: str, lookups, *, region: str, account: str) -> tuple[ArnCheck, bool]:
    """One ARN's existence and Region (and whether AWS was called). Unknown stays not-checked, never exists."""
    parts = arn.split(":", 5)
    if len(parts) != 6 or parts[0] != "arn":
        return ArnCheck(arn=arn, status="not-checked", reason="Not an ARN."), False
    _, _, service, arn_region, arn_account, resource = parts
    if not region or not account:
        return ArnCheck(arn=arn, status="not-checked", region=arn_region,
                        reason="The Console's Region or account is not configured."), False
    if arn_region != region or arn_account not in {account, ""}:
        return ArnCheck(arn=arn, status="not-checked", region=arn_region,
                        reason=f"Outside this Console's account and Region ({region}); not read."), False
    if not any(service == kind and resource.startswith(prefix) for kind, prefix in CHECKED_TYPES):
        return ArnCheck(arn=arn, status="not-checked", region=arn_region,
                        reason=f"The Console has no read grant for {service} {resource.split('/')[0].split(':')[0]}."), False
    try:
        found = lookups.describe(arn)
    except LookupError as error:  # no lookup for it, or a key outside the catalog keys (KMS-4): refused before AWS
        return ArnCheck(arn=arn, status="not-checked", region=arn_region, reason=str(error)), False
    except Exception as error:  # AccessDenied, throttling, anything else: the AWS error, unmasked
        aws = _aws_error(error)
        if aws is None:
            raise
        return ArnCheck(arn=arn, status="not-checked", region=arn_region, reason=aws), True
    return ArnCheck(arn=arn, status="missing" if found is None else "exists", region=arn_region), True


# Publish a catalog and rules on the head they were edited on.
class CatalogActivationRequest(ImmutableSchema):
    expected_digest: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")
    catalog: ControlCatalog | None = None  # None: a rules-only publish on the head's catalog, re-checked (T10.6)
    rules: ControlBundle | None = None  # rule fields only; the publisher sets the bundle's identity
    reason: str | None = Field(default=None, min_length=1, max_length=1024)  # the why in the publish receipt


def control_bundle_router(state, authorize_scope, control, publisher=None, *, pause=time.sleep) -> APIRouter:
    # Full paths, no prefix: route audits read included routes as written.
    """Routes that read, check and publish control bundles."""
    router = APIRouter(tags=["Control bundles"])

    @router.get("/v1/control/bundles/head", response_model=ControlBundleHead)
    def bundle_head(principal: Principal, scope_ref: str = Query(..., min_length=1, max_length=512)):
        authorize_scope(principal, "control:read", scope_ref)
        head = state.control_bundle_heads.get(scope_ref)
        if head is None:
            raise HTTPException(404, "This scope has no published control bundle.")
        return head

    @router.get("/v1/control/bundles/content", response_model=BundleContent)
    def bundle_content(principal: Principal, scope_ref: str = Query(..., min_length=1, max_length=512)):
        """The committed head's signed bundle and catalog, read by its pins with the outbox's reader (read_pair)."""
        authorize_scope(principal, "control:read", scope_ref)
        head = state.control_bundle_heads.get(scope_ref)
        if head is None:
            raise HTTPException(404, "This scope has no published control bundle.")
        if publisher is None:
            raise HTTPException(503, "This Console has no control-bundle bucket to read the bundle from.")
        try:
            bundle, catalog = publisher.read_pair(head)
        except RuntimeError as error:  # an object that differs from its head pin, or a bundle from its head
            raise HTTPException(502, f"The published bundle does not match its head: {error}") from error
        except Exception as error:
            aws = _aws_error(error)
            if aws is None:
                raise
            raise HTTPException(503, f"The bundle object could not be read: {aws}") from error
        return BundleContent(head=head, bundle=bundle, catalog=catalog)

    @router.post("/v1/control/arn-checks", response_model=tuple[ArnCheck, ...])
    def arn_checks(body: ArnCheckRequest, principal: Principal) -> tuple[ArnCheck, ...]:
        """Exists, missing or not-checked per ARN: Describe/Get calls only, in this account and Region, paced."""
        principal.require("control:read")
        lookups = getattr(publisher, "lookups", None)
        if lookups is None:
            raise HTTPException(503, "This Console has no read-only resource lookups.")
        region, account = os.environ.get("AWS_REGION", ""), os.environ.get("AIGP_CONSOLE_ACCOUNT_ID", "")
        results, called = [], False
        for arn in dict.fromkeys(body.arns):
            if called:
                pause(ARN_CHECK_PACE_SECONDS)
            result, called = check_arn(arn, lookups, region=region, account=account)
            results.append(result)
        LOGGER.info("control.arn_checks", extra={"count": len(results),
                                                 "statuses": [item.status for item in results]})
        return tuple(results)

    @router.post("/v1/control/drafts/{draft_ref}/catalog", response_model=ControlActivation)
    def activate_with_catalog(draft_ref: str, request: CatalogActivationRequest,
                              principal: Principal) -> ControlActivation:
        """Activate a draft and publish its catalog, only after ``assert_enforceable`` passes."""
        principal.require("control:activate")
        draft = control.effective(draft_ref)
        # One scope check: authorize_scope returns the decision (a hub grant covers its spoke, CTL-2).
        decision = authorize_scope(principal, "control:activate", draft.manifest.scope_ref)
        try:
            return control.activate(draft_ref, expected_digest=request.expected_digest,
                                    activated_by_ref=principal.identity.subject_key,
                                    authorization_decision_ref=decision,
                                    catalog=request.catalog, rules=request.rules, reason=request.reason)
        except CatalogRefused as error:
            raise HTTPException(422, {"message": "The catalog cannot be enforced.", "findings": [
                item.model_dump(mode="json") for item in error.findings]}) from error
        except LookupError as error:  # the catalog names a resource kind with no read-only lookup
            raise HTTPException(422, str(error)) from error

    return router


__all__ = ["ArnCheck", "ArnCheckRequest", "BundleContent", "CatalogActivationRequest", "check_arn", "control_bundle_router"]
