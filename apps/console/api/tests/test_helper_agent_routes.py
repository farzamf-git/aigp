"""T7.10: each helper agent without a route of its own answers through its plane's Console route (fake runner)."""
import pytest
from fastapi.testclient import TestClient

from aigp_console_api import aigp_agents
from aigp_console_api.main import create_app

# (route, agent, persona the np check signs in with, the read action roles.json grants that persona)
ROUTES = [
    ("/v1/control/drafts/contradiction-check", "contradiction_check", "control", "control:read"),
    ("/v1/control/policy-drafting", "policy_drafting", "control", "control:read"),
    ("/v1/control/releases/evidence-review", "evidence_review", "control", "control:read"),
    ("/v1/control/releases/deployment-plan", "deployment_planning", "execute", "execute:read"),
    ("/v1/observer/triage", "observability_triage", "health", "fleet:read"),
]
BODY = {"scope_ref": "application:reference", "question": "What should I check?"}


def headers(action):
    return {"X-AIGP-Subject": "actor:test", "X-AIGP-Actions": action, "X-AIGP-Scopes": "*"}


@pytest.fixture
def runs(monkeypatch):
    calls = []

    def fake(agent_id, *, persona, scope, message, tables_state):
        calls.append((agent_id, persona, scope.application_ref, message))
        if persona not in aigp_agents.load_agent(agent_id).personas:
            raise aigp_agents.AgentRefused(f"Agent {agent_id} does not serve persona {persona!r}")
        if message == "broken":
            raise aigp_agents.InvalidProposal("The agent answer is not a valid proposal")
        return aigp_agents.Proposal(agent_id=agent_id, persona=persona, status="proposed", summary="advice")

    monkeypatch.setattr(aigp_agents, "run", fake)
    return calls


@pytest.mark.parametrize(("path", "agent", "persona", "action"), ROUTES)
def test_each_route_runs_its_agent_with_the_persona_read_authority_and_passes_errors_through(
        runs, path, agent, persona, action):
    http = TestClient(create_app())
    assert persona in aigp_agents.load_agent(agent).personas
    response = http.post(path, json={**BODY, "persona": persona}, headers=headers(action))
    assert response.status_code == 200, response.text
    assert response.json()["agent_id"] == agent and response.json()["proposed_configuration"] == {}
    assert runs == [(agent, persona, "application:reference", "What should I check?")]
    other = "build:read" if action != "build:read" else "fleet:read"
    assert http.post(path, json={**BODY, "persona": persona}, headers=headers(other)).status_code == 403
    assert len(runs) == 1  # no read authority: the agent is never called
    refused = http.post(path, json={**BODY, "persona": "build"}, headers=headers("build:read"))
    assert refused.status_code == 403 and "does not serve persona" in refused.text
    broken = http.post(path, json={**BODY, "persona": persona, "question": "broken"}, headers=headers(action))
    assert broken.status_code == 502 and "not a valid proposal" in broken.text
