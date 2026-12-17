import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from aigp_console_api.auth import resolve_principal
from aigp_console_api.main import api_gateway_base_path, create_app
from aigp_console_api.openapi import render_openapi

HEADERS = {
    "X-AIGP-Subject": "operator:test",
    "X-AIGP-Actions": "*",
    "X-AIGP-Scopes": "*",
}


def control_manifest() -> dict[str, object]:
    return {
        "profile_id": "control:test",
        "version": 1,
        "scope_ref": "application:test",
        "identity_profile_ref": "identity:strict@1",
        "policy_profile_refs": ["policy:baseline@1"],
        "contract_profile_refs": ["contracts:strict@1"],
        "guardrail_profile_refs": ["guardrails:standard@1"],
        "context_profile_ref": "context:bounded@1",
        "rate_limit_profile_refs": ["rate:default@1"],
        "finops_profile_ref": "finops:default@1",
        "hitl_profile_ref": "hitl:default@1",
        "observability_profile_ref": "observability:e2e@1",
        "health_profile_ref": "health:production@1",
        "ci_profile_ref": "ci:release@1",
        "cd_profile_ref": "cd:production@1",
        "deployment_profile_ref": "deployment:private@1",
        "mode": "enforce",
    }


def system_manifest(*, control_ref: str, digest: str) -> dict[str, object]:
    return {
        "system_ref": "system:test",
        "version": 1,
        "application_ref": "application:test",
        "environment": "test",
        "control_profile_ref": control_ref,
        "control_profile_digest": digest,
        "agents": [
            {
                "agent_ref": "agent:supervisor",
                "registry_manifest_ref": "registry:supervisor@1",
                "prompt_bundle_ref": "prompt:supervisor@1",
                "context_profile_ref": "context:bounded@1",
                "inference_requirement_ref": "inference:balanced@1",
                "input_contract_ref": "contract:request@1",
                "output_contract_ref": "contract:decision@1",
                "runtime_requirement_ref": "runtime:agentcore@1",
                "identity_requirement_ref": "identity:workload@1",
            }
        ],
        "edges": [],
        "entry_boundaries": ["boundary:api"],
        "output_contract_refs": ["contract:decision@1"],
        "evaluation_profile_refs": ["evaluation:release@1"],
        "runtime_requirements": ["runtime:agentcore@1"],
    }


def test_control_build_and_execute_flow() -> None:
    client = TestClient(create_app())
    created = client.post("/v1/control/drafts", json=control_manifest(), headers=HEADERS)
    assert created.status_code == 201
    draft = created.json()

    simulation = client.post(
        f"/v1/control/drafts/{draft['draft_ref']}/simulate",
        headers=HEADERS,
    )
    assert simulation.json()["outcome"] == "passed"

    activation = client.post(
        f"/v1/control/drafts/{draft['draft_ref']}/activate",
        json={
            "expected_digest": draft["effective_digest"],
        },
        headers=HEADERS,
    )
    assert activation.status_code == 200
    active = activation.json()

    system = client.post(
        "/v1/build/systems",
        json=system_manifest(
            control_ref=active["profile_ref"],
            digest=active["digest"],
        ),
        headers=HEADERS,
    )
    assert system.status_code == 201

    validation = client.post("/v1/build/systems/system:test/validate", headers=HEADERS)
    assert validation.json()["valid"] is True

    # No synthetic pass: the local Console runs no evaluations, so the candidate is submitted for the Controller's
    # evidence review (T7.9), never certified; it cannot be promoted.
    submitted = client.post(
        "/v1/build/systems/system:test/ci-runs",
        json={"source_provider_ref": "repository"},
        headers={**HEADERS, "Idempotency-Key": "ci-0"},
    )
    assert submitted.status_code == 200
    assert submitted.json()["candidate"]["state"] == "submitted"
    assert submitted.json()["job"]["terminal_outcome"] == "submitted"
    not_promoted = client.post(
        "/v1/execute/promotions",
        json={"candidate_ref": submitted.json()["candidate"]["candidate_ref"], "environment": "production"},
        headers={**HEADERS, "Idempotency-Key": "promotion-0"},
    )
    assert not_promoted.status_code >= 400

    # A composition-only system (no evaluation required) gets an unsigned local candidate.
    composition_only = {**system_manifest(control_ref=active["profile_ref"], digest=active["digest"]),
                        "evaluation_profile_refs": []}
    assert client.post("/v1/build/systems", json=composition_only, headers=HEADERS).status_code == 201
    ci = client.post(
        "/v1/build/systems/system:test/ci-runs",
        json={"source_provider_ref": "repository"},
        headers={**HEADERS, "Idempotency-Key": "ci-1"},
    )
    assert ci.status_code == 200
    candidate = ci.json()["candidate"]
    assert candidate["signature_ref"] == "signature:local-development:unsigned"
    assert candidate["state"] == "certified"

    promotion = client.post(
        "/v1/execute/promotions",
        json={"candidate_ref": candidate["candidate_ref"], "environment": "production"},
        headers={**HEADERS, "Idempotency-Key": "promotion-1"},
    )
    assert promotion.status_code == 200
    assert promotion.json()["state"] == "succeeded"

    impact = client.post(
        f"/v1/control/drafts/{draft['draft_ref']}/impact",
        headers=HEADERS,
    )
    assert impact.status_code == 200
    assert impact.json()["affected_system_refs"] == ["system:test"]

    rollback = client.post(
        f"/v1/control/profiles/{active['profile_ref']}/rollback",
        json={
            "scope_ref": "application:test",
        },
        headers=HEADERS,
    )
    assert rollback.status_code == 200
    events = client.get(
        "/v1/control/events?scope_ref=application:test",
        headers=HEADERS,
    ).json()
    assert [event["action"] for event in events] == ["activated", "rolled_back"]


def test_build_does_not_expose_deploy_route() -> None:
    client = TestClient(create_app())
    paths = client.get("/openapi.json").json()["paths"]
    assert all("/deploy" not in path for path in paths if path.startswith("/v1/build"))


def test_ci_requires_idempotency_key() -> None:
    client = TestClient(create_app())
    response = client.post(
        "/v1/build/systems/missing/ci-runs",
        json={"source_provider_ref": "repository"},
        headers=HEADERS,
    )
    assert response.status_code == 400


def test_idempotent_ci_returns_the_original_candidate() -> None:
    client = TestClient(create_app())
    draft = client.post("/v1/control/drafts", json=control_manifest(), headers=HEADERS).json()
    activation = client.post(
        f"/v1/control/drafts/{draft['draft_ref']}/activate",
        json={
            "expected_digest": draft["effective_digest"],
        },
        headers=HEADERS,
    ).json()
    client.post(
        "/v1/build/systems",
        json=system_manifest(
            control_ref=activation["profile_ref"],
            digest=activation["digest"],
        ),
        headers=HEADERS,
    )
    request = {"source_provider_ref": "repository"}
    headers = {**HEADERS, "Idempotency-Key": "same-ci-request"}
    first = client.post(
        "/v1/build/systems/system:test/ci-runs",
        json=request,
        headers=headers,
    )
    second = client.post(
        "/v1/build/systems/system:test/ci-runs",
        json=request,
        headers=headers,
    )
    assert second.json() == first.json()


def test_hosted_mode_queues_work_without_manufacturing_a_candidate(monkeypatch) -> None:
    class Dispatcher:
        def dispatch(self, *, operation, detail):
            assert operation == "aigp.console.ci.requested"
            assert detail["system_digest"].startswith("sha256:")
            return "eventbridge:event-1"

    monkeypatch.setattr(
        "aigp_console_api.main.dispatcher_from_environment",
        lambda: Dispatcher(),
    )
    client = TestClient(create_app())
    draft = client.post("/v1/control/drafts", json=control_manifest(), headers=HEADERS).json()
    activation = client.post(
        f"/v1/control/drafts/{draft['draft_ref']}/activate",
        json={
            "expected_digest": draft["effective_digest"],
        },
        headers=HEADERS,
    ).json()
    client.post(
        "/v1/build/systems",
        json=system_manifest(
            control_ref=activation["profile_ref"],
            digest=activation["digest"],
        ),
        headers=HEADERS,
    )
    response = client.post(
        "/v1/build/systems/system:test/ci-runs",
        json={"source_provider_ref": "repository"},
        headers={**HEADERS, "Idempotency-Key": "hosted-ci"},
    )
    assert response.json()["job"]["state"] == "queued"
    assert response.json()["job"]["provider_request_ref"] == "eventbridge:event-1"
    assert response.json()["candidate"] is None


def test_openapi_snapshot_is_current() -> None:
    path = Path(__file__).resolve().parents[1] / "openapi.json"
    assert json.loads(path.read_text()) == json.loads(render_openapi())


def test_auth_mode_fails_closed_s4(monkeypatch) -> None:
    monkeypatch.delenv("AIGP_CONSOLE_AUTH_MODE")
    with pytest.raises(RuntimeError, match="not set"):
        create_app()  # a missing mode refuses to start; it is never header-trusted development
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "development")
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "aigp-console-api")
    with pytest.raises(RuntimeError, match="refused inside Lambda"):
        create_app()


def test_hosted_auth_never_trusts_development_headers(monkeypatch) -> None:
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "oidc")
    client = TestClient(create_app())
    response = client.get("/v1/scopes", headers=HEADERS)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_hosted_auth_rejects_incomplete_verified_identity_without_500(
    monkeypatch,
) -> None:
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "oidc")
    monkeypatch.setenv("AIGP_CONSOLE_IDENTITY_PROVIDER", "cognito")
    monkeypatch.setenv("AIGP_CONSOLE_JWT_ISSUER", "https://issuer.example")
    monkeypatch.setenv(
        "AIGP_CONSOLE_PROVIDER_TENANT_MAPPINGS",
        '{"cognito:tenant-1":"security-domain:test"}',
    )
    request = Request(
        {
            "type": "http",
            "headers": [],
            "aws.event": {
                "requestContext": {
                    "authorizer": {
                        "jwt": {
                            "claims": {
                                "iss": "https://issuer.example",
                                "sub": "subject-1",
                                "token_use": "access",
                                "cognito:groups": "[console-admin]",
                            }
                        }
                    }
                }
            },
        }
    )

    with pytest.raises(HTTPException) as raised:
        await resolve_principal(request)

    assert raised.value.status_code == 401
    assert raised.value.detail["code"] == "identity_claims_invalid"


def test_openapi_does_not_advertise_development_identity_headers() -> None:
    parameters = [
        parameter
        for path in json.loads(render_openapi())["paths"].values()
        for operation in path.values()
        for parameter in operation.get("parameters", [])
    ]
    names = {str(parameter["name"]).lower() for parameter in parameters}
    assert names.isdisjoint({"x-aigp-subject", "x-aigp-actions", "x-aigp-scopes"})


def test_activation_cannot_rewrite_an_existing_profile_version() -> None:
    client = TestClient(create_app())
    manifest = control_manifest()
    created = client.post("/v1/control/drafts", json=manifest, headers=HEADERS).json()
    assert client.post(
        f"/v1/control/drafts/{created['draft_ref']}/activate",
        json={"expected_digest": created["effective_digest"]}, headers=HEADERS,
    ).status_code == 200
    # Adding an application restriction preserves the universal baseline while
    # still exercising the immutable version check at activation.
    changed = {**manifest, "policy_profile_refs": [*manifest["policy_profile_refs"], "policy:extra@1"]}
    duplicate = client.post("/v1/control/drafts", json=changed, headers=HEADERS).json()
    rejected = client.post(
        f"/v1/control/drafts/{duplicate['draft_ref']}/activate",
        json={"expected_digest": duplicate["effective_digest"]}, headers=HEADERS,
    )
    assert rejected.status_code == 409
    assert client.get("/v1/control/profiles", headers=HEADERS).json()[0]["observability_profile_ref"] == manifest["observability_profile_ref"]


def test_job_events_are_resumable_for_polling_and_sse() -> None:
    client = TestClient(create_app())
    draft = client.post("/v1/control/drafts", json=control_manifest(), headers=HEADERS).json()
    activation = client.post(
        f"/v1/control/drafts/{draft['draft_ref']}/activate",
        json={"expected_digest": draft["effective_digest"]},
        headers=HEADERS,
    ).json()
    client.post(
        "/v1/build/systems",
        json=system_manifest(
            control_ref=activation["profile_ref"],
            digest=activation["digest"],
        ),
        headers=HEADERS,
    )
    job = client.post(
        "/v1/build/systems/system:test/test",
        json={"mode": "local"},
        headers=HEADERS,
    ).json()

    events = client.get(
        f"/v1/jobs/{job['job_ref']}/events?after_sequence=0",
        headers=HEADERS,
    )
    assert events.status_code == 200
    assert [event["sequence"] for event in events.json()] == [1]
    assert (
        client.get(
            f"/v1/jobs/{job['job_ref']}/events?after_sequence=1",
            headers=HEADERS,
        ).json()
        == []
    )

    resumed = client.get(
        f"/v1/jobs/{job['job_ref']}/stream",
        headers={**HEADERS, "Last-Event-ID": "1"},
    )
    assert resumed.status_code == 200
    assert resumed.text == ""


def test_api_gateway_base_path_is_normalized(monkeypatch) -> None:
    monkeypatch.setenv("AIGP_CONSOLE_API_BASE_PATH", "live/")
    assert api_gateway_base_path() == "/live"
    monkeypatch.setenv("AIGP_CONSOLE_API_BASE_PATH", "/")
    assert api_gateway_base_path() == "/"
