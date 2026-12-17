"""Prepare/deploy only AIGP-owned clients and groups in an existing Cognito pool.

The pool, its schema, triggers, existing clients, users and memberships are never
updated. Pool-region infrastructure uses the same guarded hosting transaction.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from host import ROLES, ROOT, Hosting, canonical, load_planned_template, save

from agentic_harness.shared.identity.authentication.cognito import cognito_pool, hosted_ui_origin


def pool_snapshot(client, pool_id):
    pool = client.describe_user_pool(UserPoolId=pool_id)["UserPool"]
    configuration = json.loads(json.dumps(
        {key: value for key, value in pool.items()
         if key not in {"CreationDate", "LastModifiedDate", "EstimatedNumberOfUsers"}},
        default=str,
    ))
    configurations = {}
    for page in client.get_paginator("list_user_pool_clients").paginate(UserPoolId=pool_id, PaginationConfig={"PageSize": 60}):
        for item in page["UserPoolClients"]:
            value = client.describe_user_pool_client(UserPoolId=pool_id, ClientId=item["ClientId"])["UserPoolClient"]
            # Preserve only a digest; never persist confidential client secrets.
            configurations[item["ClientId"]] = hashlib.sha256(
                canonical(json.loads(json.dumps(value, default=str)))
            ).hexdigest()
    return {"pool": configuration, "clients": configurations}


def verify_snapshot(client, baseline):
    current = pool_snapshot(client, baseline["pool"]["Id"])
    if current["pool"] != baseline["pool"] or any(
        current["clients"].get(key) != value for key, value in baseline["clients"].items()
    ):
        raise ValueError("Existing pool or app-client configuration changed; reconcile before continuing")


def plan(host, pool_id, callback_origin, admin_group):
    manifest = host.check_bundle()
    client = host.session.client("cognito-idp")
    baseline = pool_snapshot(client, pool_id)
    pool = baseline["pool"]
    if pool["Arn"] != f"arn:aws:cognito-idp:{host.region}:{host.account}:userpool/{pool_id}" or not pool.get("Domain"):
        raise ValueError("Existing pool must belong to the declared account/region and have a login domain")
    groups = client.get_paginator("list_groups").paginate(UserPoolId=pool_id).build_full_result()["Groups"]
    if admin_group and not any(group["GroupName"] == admin_group for group in groups):
        raise ValueError("The explicitly mapped administrator group does not exist")
    template = load_planned_template(ROOT / "apps/console/infra/templates/shared-identity.yaml")
    receipt = host.create_plan(template, host.stack, [
        {"ParameterKey": "UserPoolId", "ParameterValue": pool_id},
        {"ParameterKey": "CallbackOrigin", "ParameterValue": callback_origin},
    ])
    receipt.update(bundle=manifest, baseline=baseline, admin_group=admin_group)
    save(host.bundle / "shared-identity-receipt.json", receipt)
    print(json.dumps({"receipt": str(host.bundle / "shared-identity-receipt.json"),
                      "effects": [item["ResourceChange"] for item in receipt["effects"]]}, indent=2))


def deploy(host):
    receipt = json.loads((host.bundle / "shared-identity-receipt.json").read_text())
    if host.check_bundle() != receipt["bundle"]:
        raise ValueError("Identity receipt does not bind this bundle")
    client = host.session.client("cognito-idp")
    verify_snapshot(client, receipt["baseline"])
    host.execute_plan(receipt)
    verify_snapshot(client, receipt["baseline"])
    pool = receipt["baseline"]["pool"]
    issuer = f"https://cognito-idp.{host.region}.amazonaws.com/{pool['Id']}"
    region = cognito_pool(issuer).region
    login = hosted_ui_origin(issuer, pool["Domain"])
    if pool.get("CustomDomain"):
        login = f"https://{pool['CustomDomain']}"
    scopes = ["application:reference", "environment:reference"]
    # The live console-* persona groups and their actions, from the one role table.
    roles = json.loads(ROLES.read_text())
    role_actions = roles["role_actions"]
    group_scopes = {group: scopes for group in role_actions}
    if receipt["admin_group"]:
        group_scopes[receipt["admin_group"]] = scopes
        role_actions[receipt["admin_group"]] = role_actions["console-admin"]
    pool_id = pool["Id"]
    configuration = {
        "UseExternalIdentity": "true", "ExternalUserPoolId": pool_id,
        "ExternalIdentityRegion": region, "ExternalLoginOrigin": login,
        "IssuerTenantId": pool_id, "IdentityProviderKind": "cognito",
        "JwtIssuer": issuer,
        "JwtAudience": host.outputs()["ClientId"],
        "ProviderTenantMappingsJson": json.dumps({f"cognito:{pool_id}": "security-domain:aigp-console"}),
        "RoleActionMappingsJson": json.dumps(role_actions),
        "GroupScopeMappingsJson": json.dumps(group_scopes),
        "ReviewerPoolsJson": json.dumps(roles["reviewer_pools"]),
        "ExternalGroupPrefix": "console-", "RequiredOAuthScope": "aigp/console",
        "OidcConnectSources": f"https://cognito-idp.{region}.amazonaws.com {login}",
    }
    save(host.bundle / "shared-identity-config.json", configuration)
    save(host.bundle / "shared-identity-verification.json", {
        "existing_pool_and_clients_unchanged": True, "pool_id": pool_id, "region": region,
        "client_id": configuration["JwtAudience"], "source_revision": receipt["bundle"]["source_revision"],
    })
    print(json.dumps({"identity_config": str(host.bundle / "shared-identity-config.json"),
                      "existing_pool_and_clients_unchanged": True}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["plan", "deploy"])
    parser.add_argument("--account", required=True)
    parser.add_argument("--region", required=True, help="Region of the existing Cognito pool")
    parser.add_argument("--stack", default="aigp-console-shared-identity")
    parser.add_argument("--bundle", type=Path, default=ROOT / "build/console")
    parser.add_argument("--user-pool-id")
    parser.add_argument("--callback-origin")
    parser.add_argument("--admin-group", default="", help="Explicit existing group granted Console administrator access")
    args = parser.parse_args()
    hosting = Hosting(args.account, args.region, args.stack, args.bundle.resolve())
    if args.operation == "plan":
        if not args.user_pool_id or not args.callback_origin:
            parser.error("plan requires --user-pool-id and --callback-origin")
        plan(hosting, args.user_pool_id, args.callback_origin, args.admin_group)
    else:
        deploy(hosting)
