"""Spoke groups in the existing AIGP Cognito pool, behind the prefix guard (CTL-2, G6a).

Group calls only: ``CreateGroup``, ``GetGroup`` and ``DeleteGroup``. There is no
membership call here and the Console role has no membership permission (L3).
"""

from __future__ import annotations

import os
import re

from botocore.exceptions import ClientError

from aigp_console_api.identity_prefix_guard import assert_spoke_group
from aigp_console_api.spokes import GroupExists

_ISSUER = re.compile(r"https://cognito-idp\.([a-z0-9-]+)\.amazonaws\.com/([a-z0-9-]+_[A-Za-z0-9]+)")


class CognitoSpokeGroups:
    def __init__(self, *, client, user_pool_id: str) -> None:
        self._client, self._pool = client, user_pool_id

    def _code(self, error: ClientError) -> str:
        return error.response.get("Error", {}).get("Code", "")

    def create_group(self, name: str, *, description: str) -> None:
        name = assert_spoke_group(name)
        try:
            self._client.create_group(UserPoolId=self._pool, GroupName=name, Description=description)
        except ClientError as error:
            if self._code(error) == "GroupExistsException":
                raise GroupExists(name) from error
            raise

    def group_description(self, name: str) -> str | None:
        name = assert_spoke_group(name)
        try:
            group = self._client.get_group(UserPoolId=self._pool, GroupName=name)["Group"]
        except ClientError as error:
            if self._code(error) == "ResourceNotFoundException":
                return None
            raise
        return group.get("Description", "")

    def delete_group(self, name: str) -> None:
        name = assert_spoke_group(name)
        try:
            self._client.delete_group(UserPoolId=self._pool, GroupName=name)
        except ClientError as error:
            if self._code(error) != "ResourceNotFoundException":
                raise


def spoke_groups_from_environment(environ=None) -> CognitoSpokeGroups | None:
    """The pool and its Region come from the verified issuer alone (F4.1), never from ``AWS_REGION``."""
    environ = os.environ if environ is None else environ
    if environ.get("AIGP_CONSOLE_SPOKE_GROUPS_ENABLED") != "true":
        return None
    # shortcut: parses the issuer here until CON-1 PR 2's cognito_pool() merges; switch to it then.
    match = _ISSUER.fullmatch(environ.get("AIGP_CONSOLE_JWT_ISSUER", ""))
    if match is None or not match.group(2).startswith(match.group(1) + "_"):
        raise RuntimeError("Spoke groups need an exact Cognito issuer in AIGP_CONSOLE_JWT_ISSUER")
    import boto3

    from agentic_harness.shared.aws import sdk_config

    client = boto3.client("cognito-idp", region_name=match.group(1),
                          config=sdk_config(connect_timeout=2, read_timeout=5, max_attempts=0))
    return CognitoSpokeGroups(client=client, user_pool_id=match.group(2))


__all__ = ["CognitoSpokeGroups", "spoke_groups_from_environment"]
