"""Contract tests for the one Cognito recipe (plan WP CON-1, F4.1)."""

import pytest

from agentic_harness.shared.identity.authentication.cognito import (
    claim_values,
    cognito_pool,
    csp_origins,
    gateway_group_claim,
    hosted_ui_origin,
    jwks_url,
)
from agentic_harness.shared.identity.errors import AuthenticationError

ISSUER = "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_EXAMPLE11"
OTHER_REGION = "https://cognito-idp.eu-central-1.amazonaws.com/eu-central-1_Abc123"


def test_pool_facts_come_from_the_issuer_alone():
    pool = cognito_pool(ISSUER, account_id="111122223333")
    assert pool == ("us-west-2", "us-west-2_EXAMPLE11", ISSUER,
                    "arn:aws:cognito-idp:us-west-2:111122223333:userpool/us-west-2_EXAMPLE11")
    assert cognito_pool(OTHER_REGION).region == "eu-central-1"
    assert cognito_pool(ISSUER).arn is None


@pytest.mark.parametrize("issuer", [
    "", "https://cognito-idp.us-west-2.amazonaws.com/eu-central-1_Abc123",  # pool from another Region
    "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_EXAMPLE11/", "http://cognito-idp.us-west-2.amazonaws.com/us-west-2_x",
    "https://cognito-idp.us-west-2.amazonaws.com.evil/us-west-2_x", "https://issuer.example/shared",
    "https://cognito-idp.us-west-2.amazonaws.com/us-west-2_", "https://cognito-idp.US-WEST-2.amazonaws.com/US-WEST-2_x",
])
def test_malformed_or_cross_region_issuer_is_refused(issuer):
    with pytest.raises(ValueError, match="exact Cognito issuer"):
        cognito_pool(issuer)


@pytest.mark.parametrize("account", ["", "1886", "18862029123x"])
def test_arn_requires_an_exact_account(account):
    with pytest.raises(ValueError, match="12-digit"):
        cognito_pool(ISSUER, account_id=account)


def test_jwks_hosted_ui_and_csp_origins_follow_the_pool_region():
    assert jwks_url(OTHER_REGION) == OTHER_REGION + "/.well-known/jwks.json"
    login = "https://aigp-shared.auth.eu-central-1.amazoncognito.com"
    assert hosted_ui_origin(OTHER_REGION, "aigp-shared") == login
    assert csp_origins(OTHER_REGION, "aigp-shared") == {
        "connect-src": ("https://cognito-idp.eu-central-1.amazonaws.com", login), "frame-src": (login,)}
    with pytest.raises(ValueError, match="domain prefix"):
        hosted_ui_origin(ISSUER, "evil.example/x")


@pytest.mark.parametrize(("value", "expected"), [
    ("openid aigp/console", ("openid", "aigp/console")), ("a,b", ("a", "b")),
    ('["a", "b"]', ("a", "b")), ("[a b]", ("a", "b")), (["a"], ("a",)), (None, ()),
])
def test_scope_claim_parsing(value, expected):
    assert claim_values(value) == expected


def test_gateway_group_claim_splits_unquoted_arrays_and_keeps_json_types():
    assert gateway_group_claim("[a b]") == ["a", "b"]
    assert gateway_group_claim('["a", 1]') == '["a", 1]'
    assert gateway_group_claim(["a"]) == ["a"]
    with pytest.raises(AuthenticationError):
        gateway_group_claim("[[a]]")
