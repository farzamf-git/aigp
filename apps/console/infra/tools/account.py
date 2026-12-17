"""Create explicitly scoped Console accounts without sending unsolicited invitations."""
from __future__ import annotations

import argparse
import json
import os
import secrets
import tomllib
from pathlib import Path

import boto3

from aigp_console_api.providers.aws.cognito import (
    pre_token_attributes,
    require_pre_token_attributes,
)


def group_scopes(session, outputs):
    """Shared pool: the administrator-configured scopes per group (the live authorization artifact owns them)."""
    references = tuple(outputs.get("ConsoleAuthorizationArtifact" + name) for name in ("Bucket", "Key", "Version", "Sha256"))
    if any(references):
        from aigp_console_api.authorization_configuration import load_authorization_artifact
        return load_authorization_artifact(
            session.client("s3"), *references, trusted_bucket=outputs.get("ConsoleManifestBucketName"),
        )["group_scopes"]
    return json.loads(outputs["ConsoleGroupScopeMappingsJson"])


def create(account, region, outputs_path, username, group, scopes, credentials_path, email=None):
    """Create one Cognito user in the given group, refusing an existing credential file or the wrong account."""
    if credentials_path.exists():
        raise ValueError("Credential file already exists; choose a new private path")
    session = boto3.Session(region_name=region)
    if session.client("sts").get_caller_identity()["Account"] != account:
        raise ValueError("Wrong AWS account")
    outputs = json.loads(outputs_path.read_text())
    client = session.client("cognito-idp", region_name=outputs.get("ConsoleIdentityRegion", region))
    pool = outputs["ConsoleUserPoolId"]
    password = "Aigp!9" + secrets.token_urlsafe(30)
    group_name = outputs.get("ConsoleGroupPrefix", "console-") + group
    shared = outputs.get("ConsoleProvisioningMode") == "verified_groups"
    if shared:
        grants = group_scopes(session, outputs)
        if group_name not in grants or set(scopes) != set(grants[group_name]):
            raise ValueError("Shared-pool accounts require the group's exact administrator-configured scopes")
        email = email or username
        if "@" not in email:
            raise ValueError("An email username is required by the shared pool")
        attributes = pre_token_attributes()  # shared pool: scopes come from the group mapping
    else:
        attributes = pre_token_attributes(scopes)
    if email:
        attributes.extend([{"Name": "email", "Value": email}])
    require_pre_token_attributes(attributes)
    created = client.admin_create_user(UserPoolId=pool, Username=username, UserAttributes=attributes,
                                       TemporaryPassword=password, MessageAction="SUPPRESS")
    pool_username = created["User"]["Username"]
    client.admin_set_user_password(UserPoolId=pool, Username=username, Password=password, Permanent=True)
    client.admin_add_user_to_group(UserPoolId=pool, Username=username, GroupName=group_name)
    credentials_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(credentials_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as stream:
        json.dump({"username": username, "pool_username": pool_username, "password": password,
                   "console_url": outputs["ConsoleUrl"]}, stream, indent=2)
    print(json.dumps({"username": username, "group": group, "credential_file": str(credentials_path), "invitation_sent": False}))


CONFIG = Path(__file__).resolve().parents[1] / "config"


def groups() -> list[str]:
    """The Console groups roles.json defines (its one persona table), without the ``console-`` prefix."""
    roles = json.loads((CONFIG / "roles.json").read_text(encoding="utf-8"))["role_actions"]
    return sorted(name.removeprefix("console-") for name in roles)


def parse(argv=None) -> argparse.Namespace:
    """The command line; ``--group`` has no default, so no account lands in a group by accident."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--region", default=tomllib.loads(  # np.toml owns the Region
        (CONFIG / "np.toml").read_text(encoding="utf-8"))["region"])
    parser.add_argument("--outputs", type=Path, required=True)
    parser.add_argument("--username", required=True)
    parser.add_argument("--group", choices=groups(), required=True)
    parser.add_argument("--scope", action="append", required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--email")
    return parser.parse_args(argv)


if __name__ == "__main__":
    args = parse()
    create(args.account, args.region, args.outputs, args.username, args.group, args.scope, args.credentials, args.email)
