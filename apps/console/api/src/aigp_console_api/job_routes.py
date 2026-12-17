"""Console job list, detail, event and stream routes."""

from __future__ import annotations

import json
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from fastapi.responses import StreamingResponse

from aigp_console_api import (
    enterprise,
)
from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.contracts import (
    ConsoleEvent,
    ConsoleJob,
)

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


def job_router(state, access) -> APIRouter:
    authorize_job = access.authorize_job
    router = APIRouter()

    @router.get("/v1/jobs", response_model=list[ConsoleJob])
    def list_jobs(principal: Principal):
        snapshot = enterprise._read_snapshot(state, (
            "jobs", "scopes", "deployment_reviews", "systems", "idempotency", "nominations",
        ))
        decisions = {}
        result = []
        for job in snapshot.jobs.values():
            try:
                authorize_job(principal, job, snapshot=snapshot, decision_cache=decisions)
            except HTTPException as error:
                if error.status_code != 403:
                    raise
            else:
                result.append(job)
        return sorted(result, key=lambda job: job.updated_at, reverse=True)

    @router.get("/v1/jobs/{job_ref}", response_model=ConsoleJob)
    def get_job(job_ref: str, principal: Principal) -> ConsoleJob:
        job = state.jobs.get(job_ref)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
        authorize_job(principal, job)
        return job

    @router.get("/v1/jobs/{job_ref}/events", response_model=list[ConsoleEvent])
    def get_job_events(
        job_ref: str,
        principal: Principal,
        after_sequence: int = Query(default=0, ge=0),
    ) -> list[ConsoleEvent]:
        job = state.jobs.get(job_ref)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
        authorize_job(principal, job)
        return [
            event
            for event in state.job_events.get(job_ref, [])
            if event.sequence > after_sequence
        ]

    @router.get("/v1/jobs/{job_ref}/stream", response_class=StreamingResponse,
             responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}},
                              "description": "Finite SSE replay. Each data line is a ConsoleEvent; id is its sequence. Reconnect with Last-Event-ID."}})
    def stream_job(
        job_ref: str,
        principal: Principal,
        last_event_id_header: Annotated[str | None, Header(alias="Last-Event-ID", description="Last consumed non-negative event sequence.")] = None,
    ) -> StreamingResponse:
        if job_ref not in state.jobs:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
        job = state.jobs[job_ref]
        authorize_job(principal, job)

        raw_last_event_id = last_event_id_header or "0"
        try:
            last_event_id = int(raw_last_event_id)
            if last_event_id < 0:
                raise ValueError("negative sequence")
        except ValueError as error:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Last-Event-ID must be a non-negative integer",
            ) from error

        def generate():
            for event in state.job_events.get(job_ref, []):
                if event.sequence <= last_event_id:
                    continue
                yield f"id: {event.sequence}\nevent: {event.event_type}\ndata: "
                yield json.dumps(event.model_dump(mode="json"))
                yield "\n\n"

        return StreamingResponse(generate(), media_type="text/event-stream")

    return router
