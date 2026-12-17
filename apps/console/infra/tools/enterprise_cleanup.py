"""Preview enterprise candidate retention without changing Console or AWS state.

This inspection helper uses the same dependency planner as the Console API. It
has no apply mode: reviewed archival goes through the authenticated Console
endpoint so its role, scope, version, and audit checks remain authoritative.
"""
from __future__ import annotations

import argparse
import json
import tomllib
from collections import Counter
from pathlib import Path

import boto3

from aigp_console_api.contracts import utc_now
from aigp_console_api.enterprise import retention_preview
from aigp_console_api.providers.aws.state import dynamo_console_state


def preview(account: str, region: str, outputs_path: Path, applications: list[str]):
    session = boto3.Session(region_name=region)
    identity = session.client("sts").get_caller_identity()
    if identity["Account"] != account:
        raise ValueError("Wrong AWS account for retention inspection")
    outputs = json.loads(outputs_path.read_text())
    table_name = outputs["ConsoleStateTableName"]
    state = dynamo_console_state(
        table_name=table_name, region_name=region, session=session
    )
    selected = set(applications)
    for reference in selected:
        scope = state.scopes.get(reference)
        if scope is None or scope.scope_type != "application":
            raise ValueError("Each application must be an existing application scope")
    result = retention_preview(state, selected)
    counts = Counter(item.disposition for item in result.items)
    return {
        "dry_run": True,
        "account": account,
        "region": region,
        "table": table_name,
        "observed_at": utc_now().isoformat(),
        "application_refs": sorted(selected),
        "counts": dict(sorted(counts.items())),
        "preview": result.model_dump(mode="json"),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--region", default=tomllib.loads(  # np.toml owns the Region
        (Path(__file__).resolve().parents[1] / "config/np.toml").read_text(encoding="utf-8"))["region"])
    parser.add_argument("--outputs", type=Path, required=True)
    parser.add_argument("--application", action="append", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            preview(args.account, args.region, args.outputs, args.application),
            indent=2,
        )
    )
