"""Platform observability view, findings and the Executor's telemetry views (plan WP OBS-1)."""
from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, Body, Depends, Header, HTTPException, Path, Query
from pydantic import AwareDatetime

from aigp_console_api import observability_plane as plane
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.build_review_routes import HelperAgentRequest, Proposal, run_helper_agent
from aigp_console_api.contracts import EvidenceProjection
from aigp_console_api.integrations.dispatch import dispatcher_from_environment
from aigp_console_api.observability_contracts import (
    ConversationView,
    Finding,
    FindingRequest,
    NativeLink,
    PlatformLogPage,
    PlatformView,
    TelemetryViewsApply,
    TelemetryViewsPlan,
    TelemetryViewsResult,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
MAX_WINDOW = timedelta(hours=24)  # one Logs Insights scan per page stays bounded
PENDING = frozenset({"open", "pending", "escalated"})
PROMPT_LOG_GROUP = r"^/aigp/platform/bedrock/[A-Za-z0-9_./-]{1,200}$"  # the IAM grant's resource, too
DATA_IDENTIFIER = r"^arn:aws:dataprotection::aws:data-identifier/[A-Za-z0-9_-]{1,128}$"


def observability_router(state, *, insights, authorized_applications, authorize_scope) -> APIRouter:
    """``insights(principal, application_ref)`` is the Console's per-application Enterprise insights read."""
    # Full paths, no prefix: route audits read included routes as written.
    router = APIRouter(tags=["Observer"])

    def view(principal, action, lob=None, use_case=None) -> PlatformView:
        principal.require(action)
        config = plane.ObserverConfig.from_environment()
        refs = authorized_applications(principal, action)
        scopes = [state.scopes[ref] for ref in refs if ref in state.scopes]

        def insight_for(ref):
            try:
                return insights(principal, ref)
            except HTTPException as error:
                if error.status_code != 403:
                    raise
                return None

        def pending(ref):
            return sum(1 for review in state.reviews.values() if review.scope_ref == ref and review.state in PENDING)

        return plane.platform_view(scopes, insight_for, state.application_ownership, pending, config,
                                   lob=lob, use_case=use_case)

    @router.get("/v1/observer/platform", response_model=PlatformView)
    def observer_platform(principal: Principal, lob: str | None = Query(default=None, max_length=256),
                          use_case: str | None = Query(default=None, max_length=512)):
        return view(principal, "fleet:read", lob, use_case)

    @router.get("/v1/observer/trace-link", response_model=NativeLink)
    def observer_trace_link(principal: Principal, trace: str = Query(min_length=1, max_length=256)):
        principal.require("fleet:read")
        config = plane.ObserverConfig.from_environment()
        if config.region is None:
            raise HTTPException(503, "No AWS Region is configured, so the X-Ray link is unavailable.")
        link = plane.trace_link(config, trace)
        if link is None:
            raise HTTPException(422, "Enter an X-Ray trace ID or a W3C traceparent.")
        return link

    @router.get("/v1/observer/session-link", response_model=NativeLink)
    def observer_session_link(principal: Principal, runtime: str = Query(min_length=1, max_length=256),
                              session_id: str = Query(min_length=1, max_length=128)):
        """The AgentCore Observability console view of one Runtime session; a link only, no AWS call."""
        principal.require("fleet:read")
        config = plane.ObserverConfig.from_environment()
        if config.region is None:
            raise HTTPException(503, "No AWS Region is configured, so the AgentCore session link is unavailable.")
        try:
            return plane.agentcore_session_link(config, runtime, session_id)
        except ValueError as error:
            raise HTTPException(422, str(error)) from error

    @router.get("/v1/observe/conversations/{session_id}", response_model=ConversationView)
    def observe_conversation(principal: Principal, session_id: str = Path(pattern=r"^[A-Za-z0-9-]{1,128}$"),
                             hours: int = Query(default=24, ge=1, le=168)):
        """DR16: every hop of one session (spans, Runtime, interceptor join lines, invocations) in time order."""
        principal.require("fleet:read")
        from aigp_console_api.providers.aws import conversations as provider

        reader = provider.conversations_from_environment()
        if reader is None:
            raise HTTPException(503, "The conversation view is not configured for this Console.")
        now = datetime.now(UTC)
        try:
            return reader.conversation(session_id, now - timedelta(hours=hours), now)
        except provider.ConversationQueryError as error:
            raise HTTPException(504, str(error)) from error

    @router.get("/v1/observe/platform/logs", response_model=PlatformLogPage)
    def observe_platform_logs(principal: Principal, start: AwareDatetime | None = Query(default=None),
                              end: AwareDatetime | None = Query(default=None),
                              use_case: str | None = Query(default=None, max_length=512),
                              limit: int = Query(default=20, ge=1, le=50),
                              cursor: str | None = Query(default=None, pattern=r"^[0-9]{1,4}$")):
        """Platform logs and traces across use cases (Gateway, Runtime, interceptor, invocation, aws/spans): the DR16
        two-step query over a time window, one page of traces, allowlisted fields. Read only."""
        principal.require("fleet:read")
        if use_case is not None and use_case not in authorized_applications(principal, "fleet:read"):
            raise HTTPException(403, "The use case is not in your fleet:read scope.")
        now = datetime.now(UTC)
        end = end or now
        start = start or end - timedelta(hours=1)
        if not start < end <= now + timedelta(minutes=5) or end - start > MAX_WINDOW:
            raise HTTPException(422, "The window needs start before end, end not in the future, at most 24 hours.")
        from aigp_console_api.providers.aws import conversations as provider

        reader = provider.conversations_from_environment()
        if reader is None:
            raise HTTPException(503, "The platform log view is not configured for this Console.")
        try:
            return reader.platform(start, end, use_case=use_case.split(":", 1)[-1] if use_case else None,
                                   offset=int(cursor or 0), limit=limit)
        except provider.ConversationQueryError as error:
            raise HTTPException(504, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        except ClientError as error:  # the AWS answer, unmasked (code and message)
            raise HTTPException(502, f"{error.response['Error'].get('Code')}: {error.response['Error'].get('Message')}") from error
        except BotoCoreError as error:
            raise HTTPException(502, str(error)) from error

    # T7.10: the Observability triage helper agent; it explains findings and never changes, revokes or resolves anything.
    @router.post("/v1/observer/triage", response_model=Proposal)
    def observability_triage(request: HelperAgentRequest, principal: Principal) -> Proposal:
        return run_helper_agent("observability_triage", request, principal, state=state,
                                authorize_scope=authorize_scope)

    @router.post("/v1/observer/findings", response_model=Finding, status_code=201)
    def raise_finding(request: FindingRequest, principal: Principal,
                      idempotency_key: Annotated[str | None, Header(min_length=1, max_length=512)] = None):
        principal.require("findings:raise")
        authorization = authorize_scope(principal, "findings:raise", request.application_ref)
        if not idempotency_key:
            raise HTTPException(400, "Idempotency-Key is required.")
        return plane.raise_finding(state, request, actor=principal.identity.subject_key,
            authorization=authorization, dispatcher=dispatcher_from_environment(), key=idempotency_key)

    @router.get("/v1/observer/findings", response_model=list[Finding])
    def list_findings(principal: Principal, application_ref: str | None = Query(default=None, max_length=512)):
        principal.require("fleet:read")
        allowed = authorized_applications(principal, "fleet:read")
        return sorted((finding for finding in state.findings.values() if finding.application_ref in allowed
                       and application_ref in (None, finding.application_ref)),
                      key=lambda finding: finding.raised_at, reverse=True)

    @router.get("/v1/execute/telemetry-views", response_model=TelemetryViewsPlan)
    def telemetry_views(principal: Principal):
        rows = view(principal, "execute:read").rows
        return plane.telemetry_views(rows, state.application_ownership, plane.ObserverConfig.from_environment())

    @router.post("/v1/execute/telemetry-views", response_model=TelemetryViewsResult)
    def create_telemetry_views(request: TelemetryViewsApply, principal: Principal):
        principal.require("execute:prepare")
        config = plane.ObserverConfig.from_environment()
        plan = plane.telemetry_views(view(principal, "execute:read").rows, state.application_ownership, config)
        if plan.digest != request.expected_digest:
            raise HTTPException(409, "The telemetry views changed. Review the plan again.")
        if os.getenv("AIGP_OBSERVER_DASHBOARDS") != "cloudwatch":
            raise HTTPException(503, "CloudWatch dashboards are not enabled for this Console.")
        from aigp_console_api.providers.aws import observability as provider

        writer = provider.dashboard_writer()
        for dashboard in plan.dashboards:
            writer.put(dashboard.name, dashboard.body)
        names = tuple(dashboard.name for dashboard in plan.dashboards)
        base = plane.console_base(config.region, config)
        return TelemetryViewsResult(digest=plan.digest, dashboards=names, links=tuple(
            NativeLink(kind="metrics", label=name, url=f"{base}#dashboards/dashboard/{name}") for name in names))

    @router.post("/v1/control/log-masking", response_model=EvidenceProjection)
    def mask_prompt_logs(principal: Principal,
                         log_group: Annotated[str, Body(pattern=PROMPT_LOG_GROUP)],
                         identifiers: Annotated[list[Annotated[str, Body(pattern=DATA_IDENTIFIER)]],
                                                Body(min_length=1, max_length=50)]):
        """T-obs-2, decision S5: mask a prompt log group with target-observability.yaml's identifiers, read the policy
        back and keep a receipt (before, after, approver). A read-back that differs is a 502 with no receipt."""
        principal.require("control:activate")
        from aigp_console_api.providers.aws import log_masking
        from aigp_console_api.work import commit_records

        wanted = log_masking.masking_policy(tuple(identifiers))
        before, after = log_masking.apply_masking(log_group, tuple(identifiers))
        if after != wanted:
            raise HTTPException(502, f"The read-back policy of {log_group} differs from the one put: {after}")
        now = datetime.now(UTC)
        receipt = EvidenceProjection(
            evidence_ref=f"log-masking:{log_group}:{now.strftime('%Y%m%dT%H%M%S%fZ')}", journey_ref="log-masking",
            category="log-masking", outcome="passed", producer="control:log-masking", observed_at=now,
            attributes={"log_group": log_group, "before": before, "after": after,
                        "approver": principal.identity.subject_key})
        commit_records(state, (("evidence", receipt.evidence_ref, receipt, None),))
        return receipt

    return router


__all__ = ["observability_router"]
