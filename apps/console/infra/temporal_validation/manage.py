"""Account-fenced owned validation planning; never alters a shared stack."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path

import boto3
from botocore.config import Config
from prepare import bundle

from agentic_harness_delivery.deployment.provisioning.cloudformation_review import (
    describe_complete_change_set,
)

ACCOUNT = os.environ.get("AIGP_VALIDATION_AWS_ACCOUNT")
REGION = os.environ.get("AIGP_VALIDATION_AWS_REGION")
ROOT = Path(__file__).resolve().parent
TEMPLATE = ROOT.parent / "templates" / "temporal-validation.yaml"
PURPOSE = "temporal-native-validation"


def save(path, value):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
    temporary.chmod(0o600)
    temporary.replace(path)


def checked_deployment():
    if (
        not isinstance(ACCOUNT, str) or re.fullmatch(r"\d{12}", ACCOUNT) is None
        or not isinstance(REGION, str) or re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", REGION) is None
    ):
        raise ValueError("Exact deployment account and region are required before native access")


def session():
    checked_deployment()
    result = boto3.Session(region_name=REGION)
    if result.client("sts").get_caller_identity()["Account"] != ACCOUNT:
        raise RuntimeError("Validation AWS account differs from the approved account")
    return result


def native_receipt(directory):
    checked_deployment()
    receipt = json.loads((directory / "native.json").read_text())
    if receipt.get("account") != ACCOUNT or receipt.get("region") != REGION:
        raise RuntimeError("Validation receipt differs from the selected deployment account/region")
    return receipt


def owned_stack(client, receipt):
    checked_deployment()
    if receipt.get("account") != ACCOUNT or receipt.get("region") != REGION:
        raise RuntimeError("Validation receipt differs from the selected deployment account/region")
    stack = client.describe_stacks(StackName=receipt["stack_name"])["Stacks"][0]
    if {item["Key"]: item["Value"] for item in stack.get("Tags", [])}.get(
        "aigp:validation-id"
    ) != receipt["validation_id"]:
        raise RuntimeError("Validation stack ownership differs")
    if not stack["StackId"].startswith(f"arn:aws:cloudformation:{REGION}:{ACCOUNT}:stack/"):
        raise RuntimeError("Validation stack account/region differs")
    return stack


def prepare_native(directory, bucket, vpc, subnet, ami):
    prepared = json.loads((directory / "prepared.json").read_text())
    path = directory / "native.json"
    if path.exists():
        raise RuntimeError("Native validation receipt already exists; no overwrite is allowed")
    clients = session()
    s3 = clients.client(
        "s3", endpoint_url=f"https://s3.{REGION}.amazonaws.com",
        config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
    )
    if s3.get_bucket_versioning(Bucket=bucket).get("Status") != "Enabled":
        raise RuntimeError("Validation artifact bucket must already have versioning enabled")
    ec2 = clients.client("ec2")
    observed = ec2.describe_subnets(SubnetIds=[subnet])["Subnets"][0]
    if observed["VpcId"] != vpc or not observed["MapPublicIpOnLaunch"]:
        raise RuntimeError("Validation subnet differs from the approved public subnet")
    if ec2.describe_images(ImageIds=[ami])["Images"][0]["Architecture"] != "x86_64":
        raise RuntimeError("Validation AMI differs from the pinned runtime architecture")
    validation_id = prepared["validation_id"]
    receipt = {"validation_id": validation_id, "stack_name": "aigp-temporal-validation-" + validation_id[:8],
               "account": ACCOUNT, "region": REGION, "bucket": bucket, "material_refs": {}}
    save(path, receipt)
    secrets = clients.client("secretsmanager")
    for source in sorted((directory / "material").iterdir()):
        result = secrets.create_secret(
            Name=f"aigp/validation/temporal/{validation_id}/{source.name}",
            ClientRequestToken=hashlib.sha256((validation_id + source.name).encode()).hexdigest(),
            SecretString=source.read_text(),
            Description="Short-lived isolated AIGP validation material; not an enterprise grant",
            Tags=[{"Key": "aigp:validation-id", "Value": validation_id},
                  {"Key": "aigp:purpose", "Value": PURPOSE}],
        )
        receipt["material_refs"][source.name] = {
            "secret_arn": result["ARN"], "version_id": result["VersionId"],
        }
        save(path, receipt)
    prepared = bundle(directory, receipt["material_refs"], region=REGION)
    result = s3.put_object(
        Bucket=bucket, Key=prepared["key"], Body=Path(prepared["bundle_file"]).read_bytes(),
        ContentType="application/gzip", ServerSideEncryption="AES256",
        Metadata={"aigp-validation-id": validation_id, "sha256": prepared["bundle_sha256"]},
    )
    if not result.get("VersionId") or result["VersionId"] == "null":
        raise RuntimeError("Validation bundle immutable version was not returned")
    receipt.update({"bundle_key": prepared["key"], "bundle_version": result["VersionId"],
                    "bundle_sha256": prepared["bundle_sha256"],
                    "template_sha256": hashlib.sha256(TEMPLATE.read_bytes()).hexdigest()})
    save(path, receipt)
    url = s3.generate_presigned_url(
        "get_object", Params={"Bucket": bucket, "Key": prepared["key"], "VersionId": result["VersionId"]},
        ExpiresIn=3600,
    )
    params = {
        "VpcId": vpc, "SubnetId": subnet, "AmiId": ami, "ValidationId": validation_id,
        "BundleUrl": url, "BundleSha256": prepared["bundle_sha256"], "ExposeIngress": "false",
        "OwnedSecretArns": ",".join(value["secret_arn"] for value in receipt["material_refs"].values()),
    }
    cfn = clients.client("cloudformation")
    cfn.validate_template(TemplateBody=TEMPLATE.read_text())
    created = cfn.create_change_set(
        StackName=receipt["stack_name"], ChangeSetName="closed-validation-initial",
        ChangeSetType="CREATE", TemplateBody=TEMPLATE.read_text(),
        Parameters=[{"ParameterKey": name, "ParameterValue": value} for name, value in params.items()],
        Capabilities=["CAPABILITY_IAM"],
        Tags=[{"Key": "aigp:validation-id", "Value": validation_id},
              {"Key": "aigp:purpose", "Value": PURPOSE}],
        Description="Isolated nonproduction validation; no ingress until real negative/readback probes pass",
    )
    receipt["change_set_id"] = created["Id"]
    save(path, receipt)
    return {name: receipt[name] for name in (
        "stack_name", "validation_id", "change_set_id", "bundle_sha256", "template_sha256",
    )}


def inspect_plan(directory):
    receipt = native_receipt(directory)
    result = describe_complete_change_set(session().client("cloudformation"), ChangeSetName=receipt["change_set_id"])
    if result["Status"] != "CREATE_COMPLETE" or result["ExecutionStatus"] != "AVAILABLE":
        raise RuntimeError("Validation change set is not available for execution")
    if result["StackName"] != receipt["stack_name"]:
        raise RuntimeError("Validation change set selected another stack")
    changes = [item["ResourceChange"] for item in result.get("Changes", [])]
    if not changes or any(item["Action"] != "Add" for item in changes):
        raise RuntimeError("Validation plan can only add owned resources")
    allowed = {
        "ValidationSecurityGroup", "ValidationRole", "ValidationInstanceProfile",
        "ValidationInstance", "ValidatedTlsIngress",
    }
    if any(item["LogicalResourceId"] not in allowed for item in changes):
        raise RuntimeError("Validation plan includes an unreviewed resource")
    return {"stack_name": receipt["stack_name"], "changes": changes,
            "bundle_sha256": receipt["bundle_sha256"]}


def apply(directory):
    inspect_plan(directory)
    receipt = native_receipt(directory)
    session().client("cloudformation").execute_change_set(ChangeSetName=receipt["change_set_id"])
    return {"stack_name": receipt["stack_name"], "status": "creation-dispatched"}


def readiness(directory):
    receipt = native_receipt(directory)
    clients = session()
    cfn = clients.client("cloudformation")
    stack = owned_stack(cfn, receipt)
    outputs = {row["OutputKey"]: row["OutputValue"] for row in stack.get("Outputs", [])}
    instance_id = outputs["InstanceId"]
    ssm = clients.client("ssm")
    command = ssm.send_command(
        InstanceIds=[instance_id], DocumentName="AWS-RunShellScript",
        Parameters={"commands": ["cat /var/lib/aigp-temporal-validation/readiness.json"]},
        TimeoutSeconds=30,
    )["Command"]["CommandId"]
    for _ in range(15):
        try:
            result = ssm.get_command_invocation(CommandId=command, InstanceId=instance_id)
        except ssm.exceptions.InvocationDoesNotExist:
            time.sleep(1)
            continue
        if result["Status"] == "Success":
            evidence = json.loads(result["StandardOutputContent"])
            if (evidence.get("validation_id") != receipt["validation_id"]
                    or evidence.get("negative_probes") != {
                        "anonymous_denied": True, "reader_write_denied": True, "cross_namespace_denied": True,
                    } or {row.get("namespace") for row in evidence.get("workflows", [])}
                    != {"aigp-validation-a", "aigp-validation-b"}):
                raise RuntimeError("Independent owned validation readiness is incomplete")
            save(directory / "native-readiness.json", evidence)
            return evidence
        if result["Status"] in {"Failed", "Cancelled", "TimedOut"}:
            raise RuntimeError("Owned validation readiness is unavailable")
        time.sleep(1)
    raise RuntimeError("Owned validation readiness has not returned")


def plan_ingress(directory):
    readiness(directory)
    receipt = native_receipt(directory)
    cfn = session().client("cloudformation")
    stack = owned_stack(cfn, receipt)
    result = cfn.create_change_set(
        StackName=receipt["stack_name"], ChangeSetName="validated-tls-ingress", ChangeSetType="UPDATE",
        UsePreviousTemplate=True, Capabilities=["CAPABILITY_IAM"],
        Parameters=[{"ParameterKey": row["ParameterKey"], **(
            {"ParameterValue": "true"} if row["ParameterKey"] == "ExposeIngress" else {"UsePreviousValue": True}
        )} for row in stack["Parameters"]],
        Tags=stack["Tags"],
    )
    receipt["change_set_id"] = result["Id"]
    save(directory / "native.json", receipt)
    return {"stack_name": receipt["stack_name"], "change_set_id": result["Id"],
            "coverage": "validated-public-mtls-only"}


def teardown_plan(directory):
    receipt = native_receipt(directory)
    clients = session()
    cfn, ec2 = clients.client("cloudformation"), clients.client("ec2")
    stack = owned_stack(cfn, receipt)
    outputs = {row["OutputKey"]: row["OutputValue"] for row in stack.get("Outputs", [])}
    instance, group = outputs["InstanceId"], outputs["SecurityGroupId"]
    native = ec2.describe_instances(InstanceIds=[instance])["Reservations"][0]["Instances"][0]
    if {row["Key"]: row["Value"] for row in native.get("Tags", [])}.get("aigp:validation-id") != receipt["validation_id"]:
        raise RuntimeError("Validation compute ownership changed")
    attachments = ec2.describe_network_interfaces(
        Filters=[{"Name": "group-id", "Values": [group]}])["NetworkInterfaces"]
    if any(row.get("Attachment", {}).get("InstanceId") != instance for row in attachments):
        raise RuntimeError("Validation security group has a foreign attachment")
    secrets = clients.client("secretsmanager")
    for row in receipt["material_refs"].values():
        observed = secrets.describe_secret(SecretId=row["secret_arn"])
        if {item["Key"]: item["Value"] for item in observed.get("Tags", [])}.get(
            "aigp:validation-id"
        ) != receipt["validation_id"]:
            raise RuntimeError("Validation credential ownership changed")
    return {"stack_name": stack["StackName"], "instance_id": instance,
            "owned_secret_arns": [row["secret_arn"] for row in receipt["material_refs"].values()],
            "coverage": "exact-owned-validation-resources-only"}


def teardown(directory):
    plan = teardown_plan(directory)
    session().client("cloudformation").delete_stack(StackName=plan["stack_name"])
    # Credentials stay available for independent final readback until the stack
    # is confirmed gone. Schedule their exact deletion in a separate owner step.
    return {"stack_name": plan["stack_name"], "status": "owned-stack-deletion-dispatched"}


def main():
    global ACCOUNT, REGION
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=(
        "prepare-native", "inspect-plan", "apply", "readiness", "plan-ingress", "teardown-plan", "teardown",
    ))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--account", default=ACCOUNT, help="Exact approved AWS account; no discovery fallback")
    parser.add_argument("--region", default=REGION, help="Exact approved AWS region")
    parser.add_argument("--bucket")
    parser.add_argument("--vpc")
    parser.add_argument("--subnet")
    parser.add_argument("--ami")
    args = parser.parse_args()
    ACCOUNT, REGION = args.account, args.region
    if (
        not isinstance(ACCOUNT, str) or re.fullmatch(r"\d{12}", ACCOUNT) is None
        or not isinstance(REGION, str) or re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d+", REGION) is None
    ):
        parser.error("exact --account and --region (or AIGP_VALIDATION_AWS_* configuration) are required")
    if args.action != "prepare-native":
        receipt = json.loads((args.directory / "native.json").read_text())
        if receipt.get("account") != ACCOUNT or receipt.get("region") != REGION:
            parser.error("saved receipt account/region differs from the selected deployment")
    if args.action == "prepare-native":
        if not all((args.bucket, args.vpc, args.subnet, args.ami)):
            parser.error("prepare-native requires exact bucket, VPC, subnet and AMI")
        result = prepare_native(args.directory, args.bucket, args.vpc, args.subnet, args.ami)
    else:
        result = {
            "inspect-plan": inspect_plan, "apply": apply, "readiness": readiness,
            "plan-ingress": plan_ingress, "teardown-plan": teardown_plan, "teardown": teardown,
        }[args.action](args.directory)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
