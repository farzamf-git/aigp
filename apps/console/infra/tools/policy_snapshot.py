"""Read-only snapshot of the np condition-bearing policies the deploy preflight's simulations must match.

``refresh`` reads, as the live-check role and with read-only calls only, the permissions boundary (the bootstrap
stack's ``BoundaryArn`` output in the live-state register) and the key policy, tags and aliases of every Enabled AIGP
key the register maps to a kms-access-matrix row, and writes ``apps/console/infra/config/np-policy-snapshot.json``.
Keys are named by their matrix row, never by ID: the register owns the live IDs.

The hermetic context-completeness test (apps/console/api/tests/test_np_batch_1_rehearsal.py) reads the committed file:
every Condition key of these policies must be supplied by the preflight's request builders wherever it applies.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

from agentic_harness.shared.aws import sdk_config

CLIENT_CONFIG = sdk_config(connect_timeout=5, read_timeout=30, max_attempts=3)
ROOT = Path(__file__).resolve().parents[4]
SNAPSHOT = ROOT / "apps/console/infra/config/{environment}-policy-snapshot.json"
REFRESH = "uv run --no-sync python apps/console/infra/tools/policy_snapshot.py refresh --environment {environment}"


def _live_state():
    spec = importlib.util.spec_from_file_location("aigp_console_live_state", Path(__file__).with_name("live_state.py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # pydantic resolves annotations through sys.modules
    spec.loader.exec_module(module)
    return module


def _pages(client, operation: str, key: str, **request) -> list:
    return [item for page in client.get_paginator(operation).paginate(**request) for item in page[key]]


def snapshot(session, state, config: dict) -> dict:
    """The committed form: the boundary document and each mapped Enabled AIGP key's policy, tags and aliases."""
    iam, kms = session.client("iam", config=CLIENT_CONFIG), session.client("kms", config=CLIENT_CONFIG)
    boundary_arn = state.stacks[config["stacks"]["bootstrap"]].outputs["BoundaryArn"]
    version = iam.get_policy(PolicyArn=boundary_arn)["Policy"]["DefaultVersionId"]
    document = iam.get_policy_version(PolicyArn=boundary_arn, VersionId=version)["PolicyVersion"]["Document"]
    keys = {}
    for key in sorted(state.kms_keys.values(), key=lambda item: item.matrix_row):
        if key.owner != "aigp" or key.key_state != "Enabled" or key.matrix_row in {"unmapped"} \
                or key.matrix_row.startswith("external:"):
            continue
        keys[key.matrix_row] = {
            "aliases": sorted(item["AliasName"] for item in _pages(kms, "list_aliases", "Aliases", KeyId=key.arn)),
            "tags": {tag["TagKey"]: tag["TagValue"] for tag in _pages(kms, "list_resource_tags", "Tags", KeyId=key.arn)},
            "policy": json.loads(kms.get_key_policy(KeyId=key.arn, PolicyName="default")["Policy"])}
    return {"environment": state.environment, "refresh": REFRESH.format(environment=state.environment),
            "boundary": {"stack_output": f"{config['stacks']['bootstrap']}.BoundaryArn", "version": version,
                         "document": document},
            "keys": keys}


def main(argv=None, *, session_factory=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("refresh").add_argument("--environment", required=True)
    args = parser.parse_args(argv)
    live_state = _live_state()
    config = live_state.environment_config(args.environment)
    if session_factory is None:
        import boto3
        session_factory = boto3.Session
    session = session_factory(region_name=config["region"])
    role = config["live_runner"]["live_check_role"]
    arn = session.client("sts", config=CLIENT_CONFIG).get_caller_identity()["Arn"]
    if f":assumed-role/{role}/" not in arn:
        print(f"STOP: refresh runs only as {role}, not {arn}", file=sys.stderr)
        return 1
    # Read-only from here (Get/List/Describe); registered after the caller check, as live_state.py refresh does, so
    # the credential provider's own AssumeRole is not refused.
    session.events.register("before-call", live_state._refuse_writes)
    state = live_state.Register.for_environment(args.environment).load()
    path = Path(str(SNAPSHOT).format(environment=args.environment))
    path.write_text(json.dumps(snapshot(session, state, config), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({"path": str(path.relative_to(ROOT)), "keys": sorted(json.loads(path.read_text())["keys"])}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
