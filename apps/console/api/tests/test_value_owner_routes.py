"""T9.10: one read route serves value-owners.yaml; every signed-in Console persona may read it."""
from fastapi.testclient import TestClient

from aigp_console_api.main import create_app


def test_any_signed_in_persona_reads_the_owner_rows(monkeypatch):
    client = TestClient(create_app())
    headers = {"X-AIGP-Subject": "viewer:test", "X-AIGP-Actions": "fleet:read", "X-AIGP-Scopes": "*"}
    rows = {row["id"]: row for row in client.get("/v1/value-owners", headers=headers).json()}
    assert rows["budget-caps"] == {"id": "budget-caps", "plane": "Control", "what": rows["budget-caps"]["what"],
                                   "module": "apps/console/infra/config/np-hub-v*.json aws_budgets_backstop.monthly_limit_usd"}
    assert rows["probe-runtime-name"]["plane"] == "Build" and rows["hub"]["module"] is None
    monkeypatch.setenv("AIGP_CONSOLE_AUTH_MODE", "oidc")  # hosted: no signed-in principal, no rows
    assert TestClient(create_app()).get("/v1/value-owners", headers=headers).status_code == 401
