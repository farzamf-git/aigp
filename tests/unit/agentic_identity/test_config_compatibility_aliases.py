"""Compatibility exports must use Identity's canonical auth configuration."""

from agentic_harness.shared.config import BaseCognitoAuthConfig as ConfigCognito
from agentic_harness.shared.identity import BaseCognitoAuthConfig as IdentityCognito


def test_cognito_configuration_has_one_canonical_class() -> None:
    assert ConfigCognito is IdentityCognito
