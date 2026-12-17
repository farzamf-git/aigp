"""Optional Cognito profile contracts owned by the Identity capability."""

import pytest

from agentic_harness.shared.identity import (
    BaseAuthConfig,
    BaseCognitoAuthConfig,
    BaseOidcAuthConfig,
)


def test_cognito_is_optional_and_has_secure_inactive_defaults() -> None:
    profile = BaseCognitoAuthConfig()

    assert profile.enabled is False
    assert profile.deployment_managed is False
    assert profile.admin_create_user_only is True
    assert profile.authorization_code_pkce_required is True
    assert profile.prevent_user_existence_errors is True
    assert profile.refresh_token_rotation_enabled is True


def test_managed_cognito_requires_domain_and_callback() -> None:
    with pytest.raises(ValueError, match="domain_prefix"):
        BaseCognitoAuthConfig(enabled=True, deployment_managed=True)


def test_consumer_managed_cognito_requires_existing_pool_and_client() -> None:
    with pytest.raises(ValueError, match="user_pool_id"):
        BaseCognitoAuthConfig(enabled=True)


def test_cognito_access_token_profile_binds_client_instead_of_audience() -> None:
    profile = BaseOidcAuthConfig(
        enabled=True,
        provider="cognito",
        allowed_clients=["public-client"],
    )

    assert profile.require_audience is False
    assert profile.client_claim == "client_id"
    assert profile.roles_claim == "cognito:groups"


def test_cognito_profile_rejects_unbound_relying_party() -> None:
    with pytest.raises(ValueError, match="allowed_clients"):
        BaseAuthConfig(
            enabled=True,
            mode="oidc",
            jwt={"enabled": True, "provider": "cognito"},
        )
