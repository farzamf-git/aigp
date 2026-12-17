"""Read-only snapshot and drift test for the shared us-west-2 identity (plan WP X-11, D0).

The pool (the live-state register's `shared_identity.pool`, which `live_state.py refresh` finds by its
hosted UI domain) and its parts are unmanaged since the stack
`aigp-console-shared` was deleted. This tool only reads them (Describe, List, Get).

- `capture` reads the full snapshot. It holds user data and code, so `snapshot`
  writes it only to a directory outside the repository (the evidence bucket copy is an owner step), and writes the
  digests to the environment's committed baseline, `[live_runner] identity_snapshot` of its data file.
- `digests` turns it into the committed form: one SHA-256 per item, no attribute values.
- `drift` compares two digest sets in two tiers: blocking (pool, MFA, domain, UI,
  resource servers, `console-*` groups, claims Lambda, its role) and report-only
  (users, memberships, other demos' clients and groups).
- `full_field_update` builds an `UpdateUserPool` request from the full
  `DescribeUserPool` output; omitted fields reset to defaults, so a partial request is refused.
- `protected` / `exclude_protected` apply the do-not-delete list to a teardown plan.
"""
from __future__ import annotations

import argparse
import base64
import fnmatch
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
DO_NOT_DELETE = ROOT / "apps/console/infra/config/shared-identity-do-not-delete.json"
CLAIMS_FUNCTION = "aigp-console-shared-claims"
# Fields that change without any configuration change, or that must never be stored.
VOLATILE = {
    "pool": {"CreationDate", "LastModifiedDate", "EstimatedNumberOfUsers"},
    "client": {"CreationDate", "LastModifiedDate", "ClientSecret"},
    # RuntimeVersionConfig: the claims function runs with UpdateRuntimeOn=Auto, so AWS moves its runtime version ARN
    # without any AIGP or owner write (np 13 Nov: blocking drift with no Lambda config event in CloudTrail).
    "lambda": {"LastModified", "RevisionId", "State", "StateReason", "StateReasonCode",
               "LastUpdateStatus", "LastUpdateStatusReason", "LastUpdateStatusReasonCode", "RuntimeVersionConfig"},
    "group": {"CreationDate", "LastModifiedDate"},
    "ui": {"CreationDate", "LastModifiedDate", "ImageUrl"},
}
# Field names removed from the committed form (values are only ever digested).
REDACTED_FIELDS = sorted({
    "ClientSecret", "Username", "Attributes", "email", "phone_number", "UserCreateDate",
    "UserLastModifiedDate", "Code.Location", "Environment.Variables", "ZipFile",
})
# Every UpdateUserPool field that DescribeUserPool returns under the same name.
UPDATABLE_POOL_FIELDS = (
    "Policies", "DeletionProtection", "LambdaConfig", "AutoVerifiedAttributes",
    "SmsVerificationMessage", "EmailVerificationMessage", "EmailVerificationSubject",
    "VerificationMessageTemplate", "SmsAuthenticationMessage", "UserAttributeUpdateSettings",
    "MfaConfiguration", "DeviceConfiguration", "EmailConfiguration", "SmsConfiguration",
    "UserPoolTags", "AdminCreateUserConfig", "UserPoolAddOns", "AccountRecoverySetting",
    "Name", "UserPoolTier",
)


def _iso(value):
    # boto3 returns datetimes; ISO form keeps digests equal to the committed MCP capture.
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def _sha(value) -> str:
    return "sha256:" + hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=_iso).encode()).hexdigest()


def _strip(value: dict, kind: str) -> dict:
    return {key: item for key, item in value.items() if key not in VOLATILE[kind]}


def _all(client, operation, key, **kwargs):
    return client.get_paginator(operation).paginate(**kwargs).build_full_result()[key]


def live_state():
    """The sibling live-state register module (repository code, loaded by file name)."""
    spec = importlib.util.spec_from_file_location("aigp_console_live_state", Path(__file__).with_name("live_state.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


def shared_pool_id(environment: str = "np") -> str:
    """The shared pool, from the live-state register (never a literal or a config copy); missing or stale fails."""
    module = live_state()
    return module.Register.for_environment(environment).require(module.SHARED_POOL_ID)


def capture(cognito, lambda_, iam, http_get, pool_id=None, function_name=CLAIMS_FUNCTION) -> dict:
    pool_id = pool_id or shared_pool_id()
    """Read every part of the shared identity. Read-only calls only."""
    pool = cognito.describe_user_pool(UserPoolId=pool_id)["UserPool"]
    domain_name = pool.get("Domain")
    clients = [cognito.describe_user_pool_client(UserPoolId=pool_id, ClientId=item["ClientId"])["UserPoolClient"]
               for item in _all(cognito, "list_user_pool_clients", "UserPoolClients", UserPoolId=pool_id)]
    groups = _all(cognito, "list_groups", "Groups", UserPoolId=pool_id)
    function = lambda_.get_function(FunctionName=function_name)
    try:
        policy = json.loads(lambda_.get_policy(FunctionName=function_name)["Policy"])
    except lambda_.exceptions.ResourceNotFoundException:
        policy = None
    role_name = function["Configuration"]["Role"].rsplit("/", 1)[-1]
    inline = {name: iam.get_role_policy(RoleName=role_name, PolicyName=name)["PolicyDocument"]
              for name in _all(iam, "list_role_policies", "PolicyNames", RoleName=role_name)}
    return {
        "pool": pool,
        "mfa": {key: value for key, value in cognito.get_user_pool_mfa_config(UserPoolId=pool_id).items()
                if key != "ResponseMetadata"},
        "ui": cognito.get_ui_customization(UserPoolId=pool_id).get("UICustomization", {}),
        "domain": cognito.describe_user_pool_domain(Domain=domain_name)["DomainDescription"] if domain_name else None,
        "resource_servers": _all(cognito, "list_resource_servers", "ResourceServers", UserPoolId=pool_id, MaxResults=50),
        "clients": clients,
        "groups": groups,
        "memberships": {group["GroupName"]: [user["Username"] for user in _all(
            cognito, "list_users_in_group", "Users", UserPoolId=pool_id, GroupName=group["GroupName"])]
            for group in groups},
        "users": _all(cognito, "list_users", "Users", UserPoolId=pool_id),
        "lambda": {"configuration": function["Configuration"], "code_s3_key": function["Code"].get("Location", "").split("?")[0],
                   "code_zip_b64": base64.b64encode(http_get(function["Code"]["Location"])).decode(),
                   "policy": policy},
        "role": {"name": role_name, "role": iam.get_role(RoleName=role_name)["Role"], "inline": inline,
                 "attached": _all(iam, "list_attached_role_policies", "AttachedPolicies", RoleName=role_name)},
    }


def digests(full: dict) -> dict:
    """Committed form: per-item digests and counts only. No attribute values, emails or secrets."""
    function = full["lambda"]["configuration"]
    lam_config = {key: value for key, value in _strip(function, "lambda").items()
                  if key not in {"CodeSha256", "Environment"}}
    env = function.get("Environment", {}).get("Variables", {})
    role = full["role"]
    items = {
        "blocking": {
            "pool": _sha(_strip(full["pool"], "pool")),
            "pool.LambdaConfig": _sha(full["pool"].get("LambdaConfig")),
            "pool.DeletionProtection": full["pool"].get("DeletionProtection"),
            "mfa": _sha(full["mfa"]),
            "ui": _sha(_strip(full["ui"], "ui")),
            "domain": _sha(full["domain"]),
            **{f"resource_server:{item['Identifier']}": _sha(item) for item in full["resource_servers"]},
            **{f"group:{item['GroupName']}": _sha(_strip(item, "group"))
               for item in full["groups"] if item["GroupName"].startswith("console-")},
            "lambda.CodeSha256": function["CodeSha256"],
            "lambda.configuration": _sha(lam_config),
            "lambda.environment": _sha(env),
            "lambda.policy": _sha(full["lambda"]["policy"]),
            "role": _sha({key: role["role"].get(key) for key in
                          ("AssumeRolePolicyDocument", "PermissionsBoundary", "MaxSessionDuration", "Path")}),
            "role.policies": _sha({"inline": role["inline"], "attached": role["attached"]}),
        },
        "report_only": {
            "users": _sha(sorted((user["Username"], user.get("UserStatus"), user.get("Enabled"))
                                 for user in full["users"])),
            **{f"memberships:{name}": _sha(sorted(users)) for name, users in full["memberships"].items()},
            **{f"client:{item['ClientId']}": _sha(_strip(item, "client")) for item in full["clients"]},
            **{f"group:{item['GroupName']}": _sha(_strip(item, "group"))
               for item in full["groups"] if not item["GroupName"].startswith("console-")},
        },
    }
    return {
        "pool_id": full["pool"]["Id"],
        "counts": {"users": len(full["users"]), "clients": len(full["clients"]), "groups": len(full["groups"]),
                   "resource_servers": len(full["resource_servers"])},
        "redacted_fields": REDACTED_FIELDS,
        "full_snapshot_digest": _sha(full),
        **items,
    }


def drift(committed: dict, current: dict) -> dict:
    """Keys that were added, removed or changed, per tier. Blocking drift stops the batch."""
    def changed(tier):
        old, new = committed[tier], current[tier]
        return sorted(key for key in old.keys() | new.keys() if old.get(key) != new.get(key))
    if committed["pool_id"] != current["pool_id"]:
        return {"blocking": ["pool_id"], "report_only": []}
    return {"blocking": changed("blocking"), "report_only": changed("report_only")}


def check_drift(committed: dict, current: dict) -> dict:
    result = drift(committed, current)
    if result["blocking"]:
        raise RuntimeError(f"Blocking drift on the shared identity: {result['blocking']}; "
                           "refreshing the committed snapshot is an owner action")
    return result


def full_field_update(pool: dict, changes: dict) -> dict:
    """UpdateUserPool request = full DescribeUserPool fields + the intended changes."""
    unknown = set(changes) - set(UPDATABLE_POOL_FIELDS)
    if unknown:
        raise ValueError(f"Not an UpdateUserPool field: {sorted(unknown)}")
    request = {"UserPoolId": pool["Id"],
               **{key: pool[key] for key in UPDATABLE_POOL_FIELDS if key in pool}, **changes}
    if "Name" in request:  # Describe calls it Name; UpdateUserPool calls it PoolName.
        request["PoolName"] = request.pop("Name")
    refuse_partial(pool, request)
    return request


def refuse_partial(pool: dict, request: dict) -> None:
    sent = {"Name" if key == "PoolName" else key for key in request}
    missing = sorted(key for key in UPDATABLE_POOL_FIELDS if key in pool and key not in sent)
    if missing:
        raise ValueError(f"Partial UpdateUserPool refused; omitted fields reset to defaults: {missing}")


def read_back_diff(before: dict, after: dict, intended: set[str]) -> None:
    """After an update: only the intended fields may differ."""
    keys = (before.keys() | after.keys()) - VOLATILE["pool"] - intended
    unexpected = sorted(key for key in keys if before.get(key) != after.get(key))
    if unexpected:
        raise RuntimeError(f"Read-back diff shows unintended changes: {unexpected}")


def load_do_not_delete(path: Path = DO_NOT_DELETE, pool_id: str | None = None) -> list[dict]:
    """The committed items with {pool_id} resolved; the pool ID comes from the register unless given."""
    return live_state().resolve_do_not_delete(json.loads(path.read_text())["items"], pool_id or shared_pool_id())


def protected(identifier: str, items: list[dict] | None = None) -> bool:
    for item in items if items is not None else load_do_not_delete():
        if fnmatch.fnmatchcase(identifier, item["match"]) and not any(
                fnmatch.fnmatchcase(identifier, pattern) for pattern in item.get("except", [])):
            return True
    return False


def exclude_protected(identifiers, items: list[dict] | None = None) -> list[str]:
    items = items if items is not None else load_do_not_delete()
    return [identifier for identifier in identifiers if not protected(identifier, items)]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["snapshot", "drift"])
    parser.add_argument("--environment", required=True, help="Environment data file (its region and live-state register)")
    parser.add_argument("--region", help="Default: the environment's region")
    parser.add_argument("--account", required=True, help="Asserted against the caller identity")
    parser.add_argument("--pool-id", help="The shared pool (default: drift, the live-state register's, and reports "
                        "pool_id if it differs; snapshot, the pool the environment's ExternalLoginOrigin domain names)")
    parser.add_argument("--full-output", type=Path, help="snapshot: new directory outside the repository")
    args = parser.parse_args(argv)
    environment = live_state().environment_config(args.environment)
    args.region = args.region or environment["region"]
    # The environment's committed digests ([live_runner] identity_snapshot): snapshot writes them, drift reads them.
    committed = live_state().identity_snapshot(environment)
    if args.command == "snapshot":
        if args.full_output is None:
            parser.error("snapshot needs --full-output")
        out = args.full_output.resolve()
        if out.is_relative_to(ROOT) and not out.is_relative_to(ROOT / "build"):
            parser.error("The full snapshot holds user data; write it outside the repository or under build/")

    import urllib.request

    import boto3

    from agentic_harness.shared.aws import sdk_config
    session = boto3.Session(region_name=args.region)
    config = sdk_config(connect_timeout=5, read_timeout=15, max_attempts=3)
    if session.client("sts", config=config).get_caller_identity()["Account"] != args.account:
        raise SystemExit("Wrong AWS account for the shared identity snapshot")
    cognito = session.client("cognito-idp", config=config)
    if args.pool_id:
        pool_id = args.pool_id
    elif args.command == "drift":
        pool_id = shared_pool_id(args.environment)
    else:  # a new environment's first baseline: the register cannot hold the pool before this snapshot exists
        domain = live_state().pool_domain(environment)
        pool_id = (cognito.describe_user_pool_domain(Domain=domain).get("DomainDescription") or {}).get("UserPoolId")
        if not pool_id:
            raise SystemExit(f"No Cognito user pool has the domain {domain} ([identity] ExternalLoginOrigin)")
    full = capture(cognito, session.client("lambda", config=config), session.client("iam", config=config),
                   lambda url: urllib.request.urlopen(url, timeout=30).read(),  # noqa: S310 - presigned HTTPS URL
                   pool_id=pool_id)
    current = digests(full)
    if args.command == "drift":
        print(json.dumps(check_drift(json.loads(committed.read_text()), current), indent=2))
        return
    out.mkdir(parents=True, exist_ok=False)
    (out / "shared-identity-full.json").write_text(json.dumps(full, indent=2, default=_iso) + "\n")
    committed.write_text(json.dumps(current, indent=2) + "\n")
    print(json.dumps(current, indent=2))
    print(f"wrote {committed}; commit it", file=sys.stderr)


if __name__ == "__main__":
    main()
