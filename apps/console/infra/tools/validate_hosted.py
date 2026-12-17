"""Run mandatory hosted acceptance with temporary role/scope accounts, then remove them."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import boto3
import live_state
from account import create, group_scopes

from aigp_console_api.demo_mode import separation_of_duties_off

ROOT = Path(__file__).resolve().parents[4]
HOOKUP_REQUEST_ENV = "AIGP_CONSOLE_HOOKUP_REQUEST_FILE"


def hookup_request(register, config: dict) -> Path:
    """The request of the register's latest SUCCEEDED first-stage attempt of the demo use case (np.toml
    approved_configuration.use_case). Refuses when that request's kit commit (kit-source-revision,
    written beside it by use_case_kit.py hookup-request) is not the approved record's pin: an old kit's registry
    records are no longer pending, so release approval would answer 409."""
    record = register.use_case(config["kit"]["use_case"])
    attempt = register.latest_attempt(record.use_case_ref, live_state.cd_stages(config)[0])
    path = Path(attempt.request) if attempt.request else None
    if path is None or not path.is_file():
        raise ValueError(f"hookup_attempts.{attempt.hookup_ref}.request names no file ({attempt.request}); "
                         "run use_case_kit.py hookup-request, or set " + HOOKUP_REQUEST_ENV)
    pin = record.kit_commit
    revision = path.parent / "kit-source-revision"
    built = revision.read_text(encoding="utf-8").strip() if revision.is_file() else None
    if built != pin:
        raise ValueError(f"{path} (hookup_attempts.{attempt.hookup_ref}) holds kit {built or 'unknown'}, not the "
                         f"approved record's pin {pin}: prepare and run a dev hook-up of the pinned kit first")
    return path


def validate(account, region, outputs_path, owner, report, registry=None, specs=(), *, environment):
    """``registry``: live_runner.UserRegistry; on np each temporary user is a scripted user it records (F11.1)."""
    session = boto3.Session(region_name=region)
    if session.client("sts").get_caller_identity()["Account"] != account:
        raise ValueError("Wrong account for hosted validation")
    outputs = json.loads(outputs_path.read_text())
    shared = outputs.get("ConsoleProvisioningMode") == "verified_groups"
    created = []
    removed = []
    cleanup_errors = []
    with TemporaryDirectory(prefix="aigp-hosted-acceptance-") as directory:
        temporary = Path(directory)
        try:
            reference = ["application:reference", "environment:reference"]
            # A second Operator approves while separation of duties is on; off (demo), the Operator approves its own plan.
            approver = [] if separation_of_duties_off() else [("approver", "operator")]
            users = [(name, group, reference) for name, group in [
                ("admin", "admin"), ("identityadmin", "identity-admin"), ("superuser", "superuser"),
                ("builder", "builder"), ("operator", "operator"), *approver]]
            if not shared:
                users.append(("crossscope", "operator", ["application:acceptance-unassigned"]))
            else:
                # Shared pool: each group's scopes come from the live authorization artifact, never from this list.
                prefix = outputs.get("ConsoleGroupPrefix", "console-")
                grants = group_scopes(session, outputs)
                users = [(name, group, list(grants[prefix + group])) for name, group, _ in users]
                other = sorted(group for group, scopes in grants.items()
                               if group.startswith(prefix) and "application:reference" not in scopes)
                if other:
                    users.append(("crossscope", other[0].removeprefix(prefix), list(grants[other[0]])))
                else:
                    print("Skipping the cross-scope user: the authorization artifact has no group without "
                          "application:reference; add one (e.g. console-sandbox-operator: [application:sandbox]) to run it.")
            for name, group, scopes in users:
                username = f"{registry.prefix if registry else 'aigp-'}acceptance-{name}-{uuid4().hex[:12]}"
                if shared:
                    username += "@example.invalid"
                # Retain the name before provisioning, so partial setup is cleaned too.
                created.append(username)
                if registry:
                    registry.register(username, "hosted-acceptance")
                create(account, region, outputs_path, username, group, scopes, temporary / f"{name}.json")
            env = {**os.environ, "AIGP_CONSOLE_URL": outputs["ConsoleUrl"],
                   "AIGP_CONSOLE_CREDENTIALS_FILE": str(owner.resolve()),
                   "AIGP_CONSOLE_ADMIN_CREDENTIALS_FILE": str(temporary / "admin.json"),
                   "AIGP_CONSOLE_IDENTITY_ADMIN_CREDENTIALS_FILE": str(temporary / "identityadmin.json"),
                   "AIGP_CONSOLE_SUPERUSER_CREDENTIALS_FILE": str(temporary / "superuser.json"),
                   "AIGP_CONSOLE_BUILDER_CREDENTIALS_FILE": str(temporary / "builder.json"),
                   "AIGP_CONSOLE_OPERATOR_CREDENTIALS_FILE": str(temporary / "operator.json"),
                   "AIGP_CONSOLE_OUTPUTS_FILE": str(outputs_path.resolve()),
                   "AIGP_CONSOLE_TEST_ACCOUNT": account, "AIGP_CONSOLE_TEST_REGION": region,
                   "AIGP_CONSOLE_AUDIT_DIR": str(report.resolve().parent),
                   "AIGP_CONSOLE_PAYLOAD_DIRECTORY": str(report.resolve().parent / "live-payloads"),
                   "AIGP_CONSOLE_TEST_REPORT": str(report.resolve())}
            if not env.get(HOOKUP_REQUEST_ENV) and (not specs or any("journey" in spec for spec in specs)):
                env[HOOKUP_REQUEST_ENV] = str(hookup_request(live_state.Register.for_environment(environment),
                                                             live_state.environment_config(environment)))
            env.pop("AIGP_CONSOLE_CROSSSCOPE_CREDENTIALS_FILE", None)
            env.pop("AIGP_CONSOLE_APPROVER_CREDENTIALS_FILE", None)
            if approver:
                env["AIGP_CONSOLE_APPROVER_CREDENTIALS_FILE"] = str(temporary / "approver.json")
            if any(name == "crossscope" for name, _, _ in users):
                env["AIGP_CONSOLE_CROSSSCOPE_CREDENTIALS_FILE"] = str(temporary / "crossscope.json")
            subprocess.run(["npm", "run", "test:hosted", *(["--", *specs] if specs else [])], cwd=ROOT / "apps/console/web", env=env, check=True)
        finally:
            client = session.client("cognito-idp", region_name=outputs.get("ConsoleIdentityRegion", region))
            for username in created:
                try:
                    client.admin_delete_user(UserPoolId=outputs["ConsoleUserPoolId"], Username=username)
                    removed.append(username)
                except client.exceptions.UserNotFoundException:
                    removed.append(username)
                except Exception as error:
                    cleanup_errors.append({"username": username, "error": type(error).__name__})
                if registry and username in removed:
                    registry.forget(username)
            report.parent.mkdir(parents=True, exist_ok=True)
            (report.parent / "temporary-account-cleanup.json").write_text(json.dumps({
                "account": account, "pool": outputs["ConsoleUserPoolId"],
                "created_or_partially_provisioned": created, "removed_or_confirmed_absent": removed,
                "errors": cleanup_errors, "invitations_sent": False,
            }, indent=2) + "\n")
            if cleanup_errors:
                raise RuntimeError("Temporary account cleanup requires reconciliation; see its cleanup receipt.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--environment", required=True, help="Environment data file apps/console/infra/config/<name>.toml")
    parser.add_argument("--account", required=True)
    parser.add_argument("--region", help="Default: the environment's region")
    parser.add_argument("--outputs", type=Path, required=True)
    parser.add_argument("--owner-credentials", type=Path, required=True)
    parser.add_argument("--spec", action="append", default=[],
                        help="run only this hosted-e2e spec file (repeatable), e.g. hosted-e2e/journey.spec.ts")
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--user-registry", action="store_true",
                        help="np: record each temporary user in live_runner's UserRegistry (np.toml lease table)")
    args = parser.parse_args()
    import live_runner
    config = live_runner.load_config(args.environment)
    args.region = args.region or config["region"]
    registry = None
    if args.user_registry:
        settings = config["live_runner"]
        registry = live_runner.UserRegistry(boto3.Session(region_name=args.region).client("dynamodb", config=live_runner.CLIENT_CONFIG),
                                            settings["lease_table"], settings["scripted_user_prefix"], live_runner.SystemClock())
    validate(args.account, args.region, args.outputs, args.owner_credentials, args.report, registry, specs=args.spec,
             environment=args.environment)
