"""Build Review and IAM Review routes (plan WP BLD-4).

The deterministic review (``build_review.py``) is the only result that counts. An agent, when asked,
explains it and drafts fixes; a draft that leaves the Control catalog or names a hub-denied or wildcard
action is refused. Nothing here writes Console state or the Build repository.
"""
from __future__ import annotations

import json
import logging
import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field

from agentic_harness.shared.config.compiled import MAX_ARTIFACT_BYTES
from agentic_harness.shared.contracts import ImmutableSchema
from aigp_console_api import build_review as checks
from aigp_console_api import aigp_agents
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.control_bundles import EditionValueUnset, ObjectPin, hub_edition_value

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
_REF = Field(min_length=1, max_length=512)
READ_ACTION = {"build": "build:read", "execute": "execute:read"}


# Review a candidate against the hub (and optional spoke) control catalogs.
class BuildReviewRequest(ImmutableSchema):
    candidate_ref: str = _REF
    hub_scope_ref: str = _REF
    spoke_scope_ref: str | None = Field(default=None, min_length=1, max_length=512)
    uses: checks.CatalogUses = checks.CatalogUses()
    iam_report: checks.IamAnalysisReport | None = None
    agent: Literal["build_review", "iam_review"] | None = None
    persona: Literal["build", "execute"] = "build"


# The build review, its digest and whether every rule passed.
class BuildReviewResponse(ImmutableSchema):
    review: checks.BuildReview
    review_digest: str
    passed: bool
    proposal: aigp_agents.Proposal | None = None


class S3PinnedReader:
    """Read the exact object version a bundle head pins."""

    def __init__(self, *, bucket: str, client) -> None:
        self._bucket, self._client = bucket, client

    def read(self, pin: ObjectPin) -> bytes:
        """Read the pinned object version, at most one byte over the artifact limit."""
        response = self._client.get_object(Bucket=self._bucket, Key=pin.key, VersionId=pin.version_id)
        return response["Body"].read(MAX_ARTIFACT_BYTES + 1)  # the pin's digest check refuses anything longer


def reader_from_environment(environ=None) -> checks.ObjectReader | None:
    """No bucket (local state) means no catalog: every catalog rule is then unknown, never passed."""
    environ = os.environ if environ is None else environ
    bucket = environ.get("AIGP_CONTROL_BUNDLE_BUCKET")
    if not bucket:
        return None
    import boto3

    from agentic_harness.shared.aws import sdk_config

    client = boto3.client("s3", region_name=environ.get("AWS_REGION"),
                          config=sdk_config(connect_timeout=3, read_timeout=5, max_attempts=2))
    return S3PinnedReader(bucket=bucket, client=client)


class RegistrySearchRequest(ImmutableSchema):
    """DR40: ask the Registry Search agent to find approved records in one stage's Agent Registry."""

    persona: Literal["build", "execute"]
    scope_ref: str = _REF  # the scope the caller searches for (authorized like every read)
    question: str = Field(min_length=1, max_length=2000)


class HelperAgentRequest(ImmutableSchema):
    """T7.10: ask one advisory helper agent about one scope; the answer proposes and never gates or writes."""

    persona: str = Field(min_length=1, max_length=64)  # the agent's own personas decide (AgentRefused: 403)
    scope_ref: str = _REF
    question: str = Field(min_length=1, max_length=2000)


# The helper-agent answer type, re-exported so routes reach the agents only through this adapter (G13 boundary test).
Proposal = aigp_agents.Proposal

# The read authority each helper-agent persona needs (roles.json grants it; the agent never writes).
PERSONA_ACTION = {"control": "control:read", "build": "build:read", "execute": "execute:read",
                  "releases": "releases:read", "health": "fleet:read", "traces": "fleet:read",
                  "hitl": "fleet:read", "dashboard": "fleet:read"}


def run_helper_agent(agent_id: str, request: HelperAgentRequest, principal: ConsolePrincipal, *, state,
                     authorize_scope) -> aigp_agents.Proposal:
    """Run one helper agent as the registry search route does: same runner, read authority, unmasked errors."""
    action = PERSONA_ACTION.get(request.persona)
    if action is None:
        raise HTTPException(403, f"Agent {agent_id} does not serve persona {request.persona!r}")
    principal.require(action)
    authorize_scope(principal, action, request.scope_ref)
    try:
        return aigp_agents.run(agent_id, persona=request.persona, message=request.question, tables_state=state,
                               scope=aigp_agents.Scope(application_ref=request.scope_ref))
    except aigp_agents.AgentRefused as error:
        raise HTTPException(403, str(error)) from error
    except aigp_agents.InvalidProposal as error:
        raise HTTPException(502, str(error)) from error


def build_review_router(state, authorize_scope, reader: checks.ObjectReader | None = None) -> APIRouter:
    """Routes that review a release candidate against its control catalogs."""
    router = APIRouter(tags=["Build review"])
    reader = reader if reader is not None else reader_from_environment()

    def catalog(scope_ref: str | None):
        if scope_ref is None or reader is None:
            return None
        try:
            return checks.catalog_from_head(state.control_bundle_heads.get(scope_ref), reader)
        except ValueError as error:
            raise HTTPException(409, f"The Control catalog for {scope_ref} failed verification: {error}") from error

    @router.post("/v1/build/reviews", response_model=BuildReviewResponse)
    def review(request: BuildReviewRequest, principal: Principal) -> BuildReviewResponse:
        action = READ_ACTION[request.persona]
        principal.require(action)
        candidate = state.candidates.get(request.candidate_ref)
        if candidate is None:
            raise HTTPException(404, "Candidate not found.")
        system = state.candidate_systems.get(candidate.candidate_ref) or state.systems.get(candidate.system_ref)
        if system is None:
            raise HTTPException(404, "Candidate system not found.")
        authorize_scope(principal, action, system.application_ref)
        hub, spoke = catalog(request.hub_scope_ref), catalog(request.spoke_scope_ref)
        try:
            iam_analysis = hub_edition_value("IamAnalysis")  # T10.4: the verified hub head's edition, no env copy
        except EditionValueUnset as error:
            raise HTTPException(409, str(error)) from error
        result = checks.review_candidate(candidate, hub=hub, spoke=spoke, uses=request.uses,
                                         iam_report=request.iam_report, iam_analysis=iam_analysis)
        proposal = None
        if request.agent is not None:
            message = json.dumps({"review": result.model_dump(mode="json"), "iam_report": request.iam_report.model_dump(
                mode="json") if request.iam_report else None, "catalog": {
                "model_ids": [item.model_id for item in hub.models] if hub else [],
                "tool_ids": [item.tool_id for item in hub.tools] if hub else [],
                "mcp_server_ids": [item.server_id for item in (*(hub.mcp_servers if hub else ()),
                                                               *(spoke.mcp_servers if spoke else ()))]}})
            try:
                proposal = aigp_agents.run(
                    request.agent, persona=request.persona, message=message, tables_state=state,
                    scope=aigp_agents.Scope(application_ref=system.application_ref))
            except aigp_agents.AgentRefused as error:
                raise HTTPException(403, str(error)) from error
            except aigp_agents.InvalidProposal as error:
                raise HTTPException(502, str(error)) from error
            refused = checks.proposal_outside_catalog(dict(proposal.proposed_configuration), hub=hub, spoke=spoke,
                                                      report=request.iam_report)
            if refused:
                raise HTTPException(422, {"message": "The agent proposal is outside the Control catalog.",
                                          "reasons": refused[:20]})
        return BuildReviewResponse(review=result, review_digest=result.digest, passed=result.passed, proposal=proposal)

    @router.post("/v1/registry/search", response_model=aigp_agents.Proposal)
    def search_registry(request: RegistrySearchRequest, principal: Principal) -> aigp_agents.Proposal:
        action = READ_ACTION[request.persona]
        principal.require(action)
        authorize_scope(principal, action, request.scope_ref)
        try:
            return aigp_agents.run("registry_search", persona=request.persona, message=request.question,
                                   tables_state=state, scope=aigp_agents.Scope(application_ref=request.scope_ref))
        except aigp_agents.RegistrySearchUnavailable as error:
            logging.getLogger(__name__).warning("Agent Registry search failed: %s", error)
            raise HTTPException(503, f"The Agent Registry search failed: {error}") from error
        except aigp_agents.AgentRefused as error:
            raise HTTPException(403, str(error)) from error
        except aigp_agents.InvalidProposal as error:
            raise HTTPException(502, str(error)) from error

    return router


__all__ = ["BuildReviewRequest", "BuildReviewResponse", "HelperAgentRequest", "Proposal", "build_review_router",
           "reader_from_environment", "run_helper_agent"]
