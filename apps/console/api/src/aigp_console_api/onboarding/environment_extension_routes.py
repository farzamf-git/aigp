"""Owner-authorized additive environment allocation through the normal API."""

from typing import Annotated

from fastapi import Depends, Header

from aigp_console_api.auth import ConsolePrincipal, resolve_principal
from aigp_console_api.onboarding.environment_extension_contracts import EnvironmentExtensionPayload
from aigp_console_api.onboarding_contracts import ApplicationRegistration, MutationEnvelope

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]
Key = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=128)]


def register_environment_extension_routes(app, service):
    @app.post("/v1/onboarding/applications/{application_ref}/environments",
              response_model=ApplicationRegistration, status_code=201)
    def extend_environments(application_ref: str, body: MutationEnvelope[EnvironmentExtensionPayload],
                            principal: Principal, idempotency_key: Key):
        return service.extend_environments(application_ref, principal, idempotency_key, body)
