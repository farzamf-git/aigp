"""Review and reconcile tags on exact CloudFormation-owned assets.

Preview is read-only. Apply accepts a reviewed content digest, rechecks the
account, stack identity, physical inventory and existing tags, adds tags only,
and records each attempted change. AWS tagging APIs have no atomic compare-and-
swap: the stale check reduces races but does not provide an atomic tag lock.
No account-wide discovery, delete, secret retrieval or runtime invocation occurs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from collections import Counter
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

from agentic_harness.shared.aws import sdk_config

UNTAGGABLE_TYPES = {
    "AWS::CloudFront::CachePolicy",
    "AWS::CloudFront::Function",
    "AWS::CloudFront::OriginAccessControl",
    "AWS::CloudFront::ResponseHeadersPolicy",
    "AWS::Cognito::UserPoolClient",
    "AWS::Cognito::UserPoolDomain",
    "AWS::Cognito::UserPoolGroup",
    "AWS::Cognito::UserPoolResourceServer",
    "AWS::IAM::Policy",
    "AWS::KMS::Alias",
    "AWS::Lambda::Alias",
    "AWS::Lambda::Permission",
    "AWS::Logs::ResourcePolicy",
    "AWS::S3::BucketPolicy",
    "AWS::SQS::QueuePolicy",
}


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def write_private(path, value):
    with path.open("x") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")
    os.chmod(path, 0o600)


def tag_dict(value):
    if isinstance(value, dict):
        return value
    return {
        row.get("Key", row.get("key", row.get("TagKey"))): row.get(
            "Value", row.get("value", row.get("TagValue"))
        )
        for row in value
    }


def load_configuration(path):
    value = json.loads(path.read_text())
    if set(value) != {"account", "stacks"} or re.fullmatch(r"\d{12}", value["account"]) is None:
        raise ValueError("Use a closed configuration with the independently verified account")
    if not isinstance(value["stacks"], list) or not 1 <= len(value["stacks"]) <= 20:
        raise ValueError("Select one to twenty exact owned stacks")
    seen = set()
    for row in value["stacks"]:
        if set(row) != {"region", "stack_id", "tags"} or row["stack_id"] in seen:
            raise ValueError("Each selected stack needs a unique exact stack ARN, region and tags")
        seen.add(row["stack_id"])
        prefix = f"arn:aws:cloudformation:{row['region']}:{value['account']}:stack/"
        if not row["stack_id"].startswith(prefix) or row["stack_id"].count("/") != 2:
            raise ValueError("Selected stack identity does not bind the configured account/region")
        if not isinstance(row["tags"], dict) or not row["tags"] or len(row["tags"]) > 20:
            raise ValueError("Declare the small, reviewed ownership tag set")
        for key, val in row["tags"].items():
            if (
                not isinstance(key, str)
                or not 1 <= len(key) <= 128
                or key.lower().startswith("aws:")
                or not isinstance(val, str)
                or len(val) > 256
                or any(ord(c) < 32 or ord(c) == 127 for c in key + val)
            ):
                raise ValueError("Invalid ownership tag; reserved AWS tags cannot be changed")
    return value


class Inventory:
    def __init__(self, account, session=None):
        self.account = account
        self.session = session or boto3.Session()
        self.clients = {}
        if self.client("sts", "us-west-2").get_caller_identity()["Account"] != account:
            raise ValueError("Authenticated to a different AWS account")

    def client(self, service, region):
        key = (service, region)
        if key not in self.clients:
            self.clients[key] = self.session.client(
                service,
                region_name=region,
                config=sdk_config(connect_timeout=3, read_timeout=10, max_attempts=3),
            )
        return self.clients[key]

    def tag_target(self, row, region, inventory):
        """Only resource types with an explicit native tag read are supported."""
        resource_type, physical = row["ResourceType"], row["PhysicalResourceId"]
        prefix = "arn:aws:"
        if resource_type == "AWS::S3::Bucket":
            return "s3", f"{prefix}s3:::{physical}", {"Bucket": physical}
        if resource_type == "AWS::DynamoDB::Table":
            return "dynamodb", f"{prefix}dynamodb:{region}:{self.account}:table/{physical}", {}
        if resource_type == "AWS::KMS::Key":
            return "kms", f"{prefix}kms:{region}:{self.account}:key/{physical}", {"KeyId": physical}
        if resource_type == "AWS::Lambda::Function":
            return "lambda", f"{prefix}lambda:{region}:{self.account}:function:{physical}", {}
        if resource_type == "AWS::Lambda::EventSourceMapping":
            return (
                "lambda",
                f"{prefix}lambda:{region}:{self.account}:event-source-mapping:{physical}",
                {},
            )
        if resource_type == "AWS::IAM::Role":
            # GetRole supplies the actual ARN, including any role path.
            arn = self.client("iam", region).get_role(RoleName=physical)["Role"]["Arn"]
            return "iam-role", arn, {"RoleName": physical}
        if resource_type == "AWS::IAM::ManagedPolicy":
            return "iam-policy", physical, {"PolicyArn": physical}
        if resource_type == "AWS::IAM::OIDCProvider":
            return "iam-oidc", physical, {"OpenIDConnectProviderArn": physical}
        if resource_type == "AWS::SQS::Queue":
            arn = f"{prefix}sqs:{region}:{self.account}:{physical.rsplit('/', 1)[-1]}"
            return "sqs", arn, {"QueueUrl": physical}
        if resource_type == "AWS::Events::EventBus":
            return "events", f"{prefix}events:{region}:{self.account}:event-bus/{physical}", {}
        if resource_type == "AWS::Events::Rule":
            return (
                "events",
                f"{prefix}events:{region}:{self.account}:rule/{physical.replace('|', '/')}",
                {},
            )
        if resource_type == "AWS::ApiGatewayV2::Api":
            return "apigatewayv2", f"{prefix}apigateway:{region}::/apis/{physical}", {}
        if resource_type == "AWS::ApiGatewayV2::Stage":
            apis = [
                r["PhysicalResourceId"]
                for r in inventory
                if r["ResourceType"] == "AWS::ApiGatewayV2::Api"
            ]
            if len(apis) != 1:
                raise ValueError("A stage needs its unambiguous parent API; resolve explicitly")
            return (
                "apigatewayv2",
                f"{prefix}apigateway:{region}::/apis/{apis[0]}/stages/{physical}",
                {},
            )
        if resource_type == "AWS::CloudFront::Distribution":
            return "cloudfront", f"{prefix}cloudfront::{self.account}:distribution/{physical}", {}
        if resource_type == "AWS::Logs::LogGroup":
            return "logs", f"{prefix}logs:{region}:{self.account}:log-group:{physical}", {}
        if resource_type == "AWS::CloudWatch::Alarm":
            return "cloudwatch", f"{prefix}cloudwatch:{region}:{self.account}:alarm:{physical}", {}
        if resource_type == "AWS::SSM::Parameter":
            return (
                "ssm",
                f"{prefix}ssm:{region}:{self.account}:parameter/{physical.lstrip('/')}",
                {"ResourceType": "Parameter", "ResourceId": physical},
            )
        if resource_type.startswith("AWS::CodeArtifact::"):
            return "codeartifact", physical, {}
        if resource_type == "AWS::CloudTrail::Trail":
            arn = (
                physical
                if physical.startswith("arn:")
                else f"{prefix}cloudtrail:{region}:{self.account}:trail/{physical}"
            )
            return "cloudtrail", arn, {}
        if resource_type == "AWS::Cognito::UserPool":
            return (
                "cognito-idp",
                f"{prefix}cognito-idp:{region}:{self.account}:userpool/{physical}",
                {},
            )
        if resource_type == "AWS::SecretsManager::Secret":
            return "secretsmanager", physical, {}
        if resource_type in UNTAGGABLE_TYPES:
            return None
        raise ValueError(
            f"Tag coverage is not defined for {resource_type}; review the native owner first"
        )

    def read_tags(self, target, region):
        service, arn, identity = target
        client = self.client(
            service.split("-")[0] if service.startswith("iam-") else service, region
        )
        if service == "s3":
            try:
                return tag_dict(client.get_bucket_tagging(**identity)["TagSet"])
            except ClientError as error:
                if error.response["Error"]["Code"] == "NoSuchTagSet":
                    return {}
                raise
        if service == "dynamodb":
            rows = []
            request = {"ResourceArn": arn}
            while True:
                result = client.list_tags_of_resource(**request)
                rows.extend(result.get("Tags", []))
                if not result.get("NextToken"):
                    return tag_dict(rows)
                request["NextToken"] = result["NextToken"]
        if service == "kms":
            rows = []
            for page in client.get_paginator("list_resource_tags").paginate(**identity):
                rows.extend(page.get("Tags", []))
            return tag_dict(rows)
        if service == "lambda":
            return client.list_tags(Resource=arn).get("Tags", {})
        if service.startswith("iam-"):
            operation = {
                "iam-role": "list_role_tags",
                "iam-policy": "list_policy_tags",
                "iam-oidc": "list_open_id_connect_provider_tags",
            }[service]
            rows = []
            for page in client.get_paginator(operation).paginate(**identity):
                rows.extend(page.get("Tags", []))
            return tag_dict(rows)
        if service == "sqs":
            return client.list_queue_tags(**identity).get("Tags", {})
        if service == "events":
            return tag_dict(client.list_tags_for_resource(ResourceARN=arn).get("Tags", []))
        if service == "apigatewayv2":
            return client.get_tags(ResourceArn=arn).get("Tags", {})
        if service == "cloudfront":
            return tag_dict(client.list_tags_for_resource(Resource=arn)["Tags"].get("Items", []))
        if service == "logs":
            return client.list_tags_for_resource(resourceArn=arn).get("tags", {})
        if service == "cloudwatch":
            return tag_dict(client.list_tags_for_resource(ResourceARN=arn).get("Tags", []))
        if service == "ssm":
            return tag_dict(client.list_tags_for_resource(**identity).get("TagList", []))
        if service == "codeartifact":
            rows = []
            request = {"resourceArn": arn}
            while True:
                result = client.list_tags_for_resource(**request)
                rows.extend(result.get("tags", []))
                if not result.get("nextToken"):
                    return tag_dict(rows)
                request["nextToken"] = result["nextToken"]
        if service == "cloudtrail":
            rows = client.list_tags(ResourceIdList=[arn]).get("ResourceTagList", [])
            return tag_dict(rows[0].get("TagsList", []) if rows else [])
        if service == "cognito-idp":
            return client.list_tags_for_resource(ResourceArn=arn).get("Tags", {})
        if service == "secretsmanager":
            return tag_dict(client.describe_secret(SecretId=arn).get("Tags", []))
        raise ValueError("Unsupported native tag owner")

    def snapshot(self, configuration):
        stacks = []
        for selection in configuration["stacks"]:
            region, stack_id = selection["region"], selection["stack_id"]
            client = self.client("cloudformation", region)
            stack = client.describe_stacks(StackName=stack_id)["Stacks"][0]
            if stack["StackId"] != stack_id or stack["StackStatus"] not in {
                "CREATE_COMPLETE",
                "UPDATE_COMPLETE",
            }:
                raise ValueError("Exact selected stack is absent or changing")
            resources = [
                r
                for page in client.get_paginator("list_stack_resources").paginate(
                    StackName=stack_id
                )
                for r in page["StackResourceSummaries"]
            ]
            rows = []
            for source in resources:
                if (
                    not source.get("PhysicalResourceId")
                    or source["ResourceStatus"] == "DELETE_COMPLETE"
                ):
                    raise ValueError("Incomplete selected stack resource inventory")
                target = self.tag_target(source, region, resources)
                row = {
                    key: source[key]
                    for key in ("LogicalResourceId", "PhysicalResourceId", "ResourceType")
                }
                row["tagging_status"] = "supported" if target else "not-supported"
                if target:
                    row.update(arn=target[1], target=target, tags=self.read_tags(target, region))
                rows.append(row)
            stacks.append(
                {
                    "region": region,
                    "stack_id": stack_id,
                    "stack_name": stack["StackName"],
                    "stack_tags": tag_dict(stack.get("Tags", [])),
                    "desired_tags": selection["tags"],
                    "resources": rows,
                }
            )
        return {
            "schema_version": "aigp.asset-tags.review.v1",
            "account": self.account,
            "stacks": stacks,
        }

    def add_tags(self, target, region, tags):
        service, arn, identity = target
        client = self.client(
            service.split("-")[0] if service.startswith("iam-") else service, region
        )
        rows = [{"Key": key, "Value": val} for key, val in tags.items()]
        if service == "s3":
            # Patch via the tagging API preserves system and unrelated bucket
            # tags; PutBucketTagging would replace the complete mutable tag set.
            response = self.client("resourcegroupstaggingapi", region).tag_resources(
                ResourceARNList=[arn], Tags=tags
            )
            if response.get("FailedResourcesMap"):
                raise RuntimeError("Native S3 tag patch failed")
        elif service == "dynamodb":
            client.tag_resource(ResourceArn=arn, Tags=rows)
        elif service == "kms":
            client.tag_resource(
                **identity, Tags=[{"TagKey": r["Key"], "TagValue": r["Value"]} for r in rows]
            )
        elif service == "lambda":
            client.tag_resource(Resource=arn, Tags=tags)
        elif service == "iam-role":
            client.tag_role(**identity, Tags=rows)
        elif service == "iam-policy":
            client.tag_policy(**identity, Tags=rows)
        elif service == "iam-oidc":
            client.tag_open_id_connect_provider(**identity, Tags=rows)
        elif service == "sqs":
            client.tag_queue(**identity, Tags=tags)
        elif service == "events":
            client.tag_resource(ResourceARN=arn, Tags=rows)
        elif service == "apigatewayv2":
            client.tag_resource(ResourceArn=arn, Tags=tags)
        elif service == "cloudfront":
            client.tag_resource(Resource=arn, Tags={"Items": rows})
        elif service == "logs":
            client.tag_resource(resourceArn=arn, tags=tags)
        elif service == "cloudwatch":
            client.tag_resource(ResourceARN=arn, Tags=rows)
        elif service == "ssm":
            client.add_tags_to_resource(**identity, Tags=rows)
        elif service == "codeartifact":
            client.tag_resource(
                resourceArn=arn, tags=[{"key": r["Key"], "value": r["Value"]} for r in rows]
            )
        elif service == "cloudtrail":
            client.add_tags(ResourceId=arn, TagsList=rows)
        elif service == "cognito-idp":
            client.tag_resource(ResourceArn=arn, Tags=tags)
        elif service == "secretsmanager":
            client.tag_resource(SecretId=arn, Tags=rows)
        else:
            raise ValueError("Unsupported native tag owner")

    def apply(self, plan, configuration, output):
        current = self.snapshot(configuration)
        if digest(current) != digest(plan):
            raise ValueError("Inventory or tags changed; create a fresh review before applying")
        journal = []
        for stack in current["stacks"]:
            desired = stack["desired_tags"]
            for resource in stack["resources"]:
                if resource["tagging_status"] != "supported":
                    continue
                before = resource["tags"]
                if self.read_tags(resource["target"], stack["region"]) != before:
                    raise ValueError("Native tags changed during reconciliation")
                changes = {key: val for key, val in desired.items() if before.get(key) != val}
                if not changes:
                    continue
                record = {
                    "arn": resource["arn"],
                    "before": before,
                    "changes": changes,
                    "state": "attempted",
                }
                journal.append(record)
                # Create distinct files so a partial failure retains each intent.
                write_private(output / f"attempt-{len(journal):03}.json", record)
                self.add_tags(resource["target"], stack["region"], changes)
                for attempt in range(6):
                    after = self.read_tags(resource["target"], stack["region"])
                    if after == {**before, **changes}:
                        break
                    if attempt == 5:
                        raise RuntimeError(
                            "Native tag readback differs from the reviewed additive change"
                        )
                    time.sleep(2)
                record.update(state="verified", after=after)
                write_private(output / f"verified-{len(journal):03}.json", record)
        after = self.snapshot(configuration)
        write_private(output / "after.json", after)
        return {"mutated_resources": len(journal), "after_digest": digest(after)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--configuration", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--plan", type=Path)
    parser.add_argument("--expected-digest")
    args = parser.parse_args()
    if bool(args.plan) != bool(args.expected_digest):
        raise ValueError("Apply needs both the reviewed plan and its independently reviewed digest")
    configuration = load_configuration(args.configuration)
    inventory = Inventory(configuration["account"])
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    if args.plan:
        plan = json.loads(args.plan.read_text())
        if digest(plan) != args.expected_digest:
            raise ValueError("Reviewed plan digest mismatch")
        result = inventory.apply(plan, configuration, args.output)
    else:
        plan = inventory.snapshot(configuration)
        write_private(args.output / "plan.json", plan)
        counts = Counter(
            row["tagging_status"] for stack in plan["stacks"] for row in stack["resources"]
        )
        result = {
            "plan": str((args.output / "plan.json").resolve()),
            "digest": digest(plan),
            "coverage": dict(counts),
            "mutations": 0,
        }
    write_private(args.output / "result.json", result)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
