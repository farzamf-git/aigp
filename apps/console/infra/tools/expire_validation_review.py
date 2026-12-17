"""Inject expiry into one unapproved acceptance review and discard its owned preview.

Administrator-only test fixture, never an API route. The evidence explicitly says
expiry was injected rather than representing a naturally elapsed receipt.
"""
from __future__ import annotations

import argparse
import json
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import boto3


def expire(account, region, outputs_path, review_ref, actor):
    session = boto3.Session(region_name=region)
    if session.client("sts").get_caller_identity()["Account"] != account:
        raise ValueError("Wrong account for acceptance fixture")
    outputs = json.loads(outputs_path.read_text())
    table = session.resource("dynamodb").Table(outputs["ConsoleStateTableName"])
    key = {"pk": "deployment-reviews", "sk": review_ref}
    original = table.get_item(Key=key, ConsistentRead=True)["Item"]
    review = json.loads(original["document"])
    approved = table.get_item(Key={"pk": "approvals", "sk": review_ref}, ConsistentRead=True).get("Item")
    if review["state"] != "ready" or review["requested_by_ref"] != actor or approved:
        raise ValueError("Only this authenticated actor's unapproved ready review can be expired")
    preview = review["receipt"]["previews"][0]
    handle = preview["execution_ref"]
    prefix = f"arn:aws:cloudformation:{region}:{account}:changeSet/aigp-review-"
    if not handle.startswith(prefix):
        raise ValueError("Preview is outside acceptance ownership")
    cfn = session.client("cloudformation")
    prepared = cfn.describe_change_set(ChangeSetName=handle)
    expected_stack = outputs["ConsoleReferenceRoleArn"].split(":role/")[1].split("-ConsoleReferenceRole-")[0] + "-reference"
    if prepared["StackName"] != expected_stack or prepared["ExecutionStatus"] in {"EXECUTE_COMPLETE", "EXECUTE_IN_PROGRESS"}:
        raise ValueError("Preview has been executed or belongs to another workload")
    stamp = datetime.now(UTC)
    expiry = (stamp - timedelta(seconds=1)).isoformat()
    review["expires_at"] = expiry
    review["receipt"]["expires_at"] = expiry
    review["version"] += 1
    table.put_item(Item={**original, "document": json.dumps(review), "version": review["version"]},
                   ConditionExpression="#doc = :original",
                   ExpressionAttributeNames={"#doc": "document"},
                   ExpressionAttributeValues={":original": original["document"]})
    evidence_ref = f"evidence:acceptance-expiry:{uuid4()}"
    table.put_item(Item={"pk": "evidence", "sk": evidence_ref, "document": json.dumps({
        "evidence_ref": evidence_ref, "journey_ref": review["journey_ref"],
        "category": "Hosted acceptance expiry fixture", "outcome": "injected",
        "producer": "administrator-acceptance-fixture", "observed_at": stamp.isoformat(),
        "attributes": {"review_ref": review_ref, "injected_expiry": True},
    })})
    cfn.delete_change_set(ChangeSetName=handle)
    print(json.dumps({"expired_review": review_ref, "injected_expiry": True, "discarded_preview": True}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--account", required=True)
    parser.add_argument("--region", default=tomllib.loads(  # np.toml owns the Region
        (Path(__file__).resolve().parents[1] / "config/np.toml").read_text(encoding="utf-8"))["region"])
    parser.add_argument("--outputs", type=Path, required=True)
    parser.add_argument("--review", required=True)
    parser.add_argument("--actor", required=True)
    args = parser.parse_args()
    expire(args.account, args.region, args.outputs, args.review, args.actor)
