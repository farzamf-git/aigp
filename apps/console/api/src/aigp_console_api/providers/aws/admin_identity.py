"""Cognito and Parameter Store adapters for the Admin routes (plan WP CON-3).

One existing pool, from the verified issuer alone (F4.1). No pool, client or group is created, updated
or deleted here; group names are checked by the route's prefix guard before these calls.
"""
from __future__ import annotations

import json
import os
import re

from botocore.exceptions import ClientError

from aigp_console_api.admin_routes import GroupNotFound
from aigp_console_api.providers.aws.cognito import (
    pre_token_attributes,
    require_pre_token_attributes,
)

_ISSUER = re.compile(r"https://cognito-idp\.([a-z0-9-]+)\.amazonaws\.com/([a-z0-9-]+_[A-Za-z0-9]+)")
_PARAMETER = re.compile(r"/aigp/[a-z0-9-]+/console/settings")
_PAGES = 2  # at most 120 groups or users per read; the screen says when a list is incomplete


def _code(error: ClientError) -> str:
    return error.response.get("Error", {}).get("Code", "")


def _user(item: dict) -> dict:
    attributes = {row["Name"]: row["Value"] for row in item.get("Attributes", item.get("UserAttributes", []))}
    return {"username": item["Username"], "email": attributes.get("email"), "sub": attributes.get("sub"),
            "status": item.get("UserStatus", "not-reported"), "enabled": item.get("Enabled", False)}


class CognitoIdentityAdmin:
    """IdentityAdmin over the Console's Cognito user pool."""
    def __init__(self, *, client, region: str, user_pool_id: str) -> None:
        self._client, self._region, self._pool = client, region, user_pool_id

    def _pages(self, call, key: str, **kwargs) -> tuple[list[dict], bool]:
        items, token = [], None
        for _ in range(_PAGES):
            response = call(UserPoolId=self._pool, **kwargs, **({"NextToken": token} if token else {}))
            items.extend(response.get(key, []))
            token = response.get("NextToken")
            if not token:
                break
        return items, token is None

    def pool(self) -> dict[str, str]:
        """Return the pool ID and Region."""
        return {"pool_id": self._pool, "region": self._region}

    def list_groups(self) -> tuple[list[str], bool]:
        """Return the group names and whether the bounded listing was complete."""
        groups, complete = self._pages(self._client.list_groups, "Groups", Limit=60)
        return [group["GroupName"] for group in groups], complete

    def list_users(self, group: str) -> tuple[list[dict], bool]:
        """Return a group's users and whether the bounded listing was complete."""
        users, complete = self._pages(self._client.list_users_in_group, "Users", GroupName=group, Limit=60)
        return [_user(item) for item in users], complete

    def get_user(self, username: str) -> dict | None:
        """Return a user, or None when the username is empty or unknown."""
        if not username:
            return None
        try:
            return _user(self._client.admin_get_user(UserPoolId=self._pool, Username=username))
        except ClientError as error:
            if _code(error) == "UserNotFoundException":
                return None
            raise

    def user_groups(self, username: str) -> list[str]:
        """Return a user's groups; refuse when the listing is incomplete."""
        groups, complete = self._pages(self._client.admin_list_groups_for_user, "Groups", Username=username, Limit=60)
        if not complete:
            raise PermissionError("The user's groups exceed the bounded lookup; nothing is changed.")
        return [group["GroupName"] for group in groups]

    def create_user(self, username: str, email: str, *, resend: bool) -> dict:
        # F4.9: AdminCreateUser sends the invitation; RESEND re-sends it to a user still in FORCE_CHANGE_PASSWORD.
        """Create a user with a verified email, or resend the invitation."""
        attributes = [{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}]
        if not resend:  # the pre-token tenant is immutable: set it at creation, scopes come from groups
            attributes += pre_token_attributes()
            require_pre_token_attributes(attributes)
        response = self._client.admin_create_user(
            UserPoolId=self._pool, Username=username, DesiredDeliveryMediums=["EMAIL"],
            UserAttributes=attributes, **({"MessageAction": "RESEND"} if resend else {}))
        return _user(response["User"])

    def _membership(self, call, username: str, group: str) -> None:
        try:
            call(UserPoolId=self._pool, Username=username, GroupName=group)
        except ClientError as error:
            if _code(error) == "ResourceNotFoundException":
                raise GroupNotFound(group) from error
            raise

    def add_to_group(self, username: str, group: str) -> None:
        """Add a user to a group."""
        self._membership(self._client.admin_add_user_to_group, username, group)

    def remove_from_group(self, username: str, group: str) -> None:
        """Remove a user from a group."""
        self._membership(self._client.admin_remove_user_from_group, username, group)

    def sign_out(self, username: str) -> None:
        """Sign the user out of every session."""
        self._client.admin_user_global_sign_out(UserPoolId=self._pool, Username=username)


class ParameterStoreSettings:
    """One String parameter; every version carries its own audit record, so its history is the audit trail."""

    def __init__(self, *, client, name: str) -> None:
        if _PARAMETER.fullmatch(name) is None:
            raise ValueError("The settings parameter must be /aigp/<env>/console/settings")
        self._client, self._name = client, name

    def read(self) -> tuple[dict | None, int]:
        """Return the settings and their parameter version; (None, 0) when absent."""
        try:
            parameter = self._client.get_parameter(Name=self._name)["Parameter"]
        except ClientError as error:
            if _code(error) == "ParameterNotFound":
                return None, 0
            raise
        return json.loads(parameter["Value"]), int(parameter["Version"])

    def write(self, value: dict) -> int:
        """Overwrite the settings and return the new parameter version."""
        return int(self._client.put_parameter(Name=self._name, Value=json.dumps(value, sort_keys=True),
                                              Type="String", Overwrite=True)["Version"])

    def history(self) -> list[dict]:
        """Return the audit entries of the latest settings versions."""
        try:
            rows = self._client.get_parameter_history(Name=self._name, MaxResults=10).get("Parameters", [])
        except ClientError as error:
            if _code(error) == "ParameterNotFound":
                return []
            raise
        audits = [json.loads(row["Value"]).get("audit") for row in rows]
        return sorted((item for item in audits if item), key=lambda item: -item["version"])


def _client(service: str, region: str | None):
    import boto3

    from agentic_harness.shared.aws import sdk_config

    return boto3.client(service, region_name=region,
                        config=sdk_config(connect_timeout=2, read_timeout=5, max_attempts=0))


def identity_admin_from_environment(environ=None) -> CognitoIdentityAdmin | None:
    """Build the Cognito admin when the environment enables it, else None."""
    environ = os.environ if environ is None else environ
    if environ.get("AIGP_CONSOLE_ADMIN_IDENTITY_ENABLED") != "true":
        return None
    # shortcut: parses the issuer here until CON-1 PR 2's cognito_pool() merges; switch to it then.
    match = _ISSUER.fullmatch(environ.get("AIGP_CONSOLE_JWT_ISSUER", ""))
    if match is None or not match.group(2).startswith(match.group(1) + "_"):
        raise RuntimeError("Admin identity needs an exact Cognito issuer in AIGP_CONSOLE_JWT_ISSUER")
    return CognitoIdentityAdmin(client=_client("cognito-idp", match.group(1)), region=match.group(1),
                                user_pool_id=match.group(2))


def settings_from_environment(environ=None) -> ParameterStoreSettings | None:
    """Build the settings store when the environment names its parameter, else None."""
    environ = os.environ if environ is None else environ
    name = environ.get("AIGP_CONSOLE_SETTINGS_PARAMETER")
    if not name:
        return None
    return ParameterStoreSettings(client=_client("ssm", environ.get("AWS_REGION")), name=name)


__all__ = ["CognitoIdentityAdmin", "ParameterStoreSettings", "identity_admin_from_environment",
           "settings_from_environment"]
