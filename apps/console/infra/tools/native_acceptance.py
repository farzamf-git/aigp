"""Owned native acceptance for two generic AIGP application workspaces.

Preparation, provisioning, immutable upload, hosted validation and cleanup are
separate commands. Console hosting is deliberately outside this tool.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import time
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse

import boto3
import httpx

from agentic_harness.shared.aws import RetryMode, sdk_config
from agentic_harness_delivery.deployment.provisioning.cloudformation_review import (
    describe_complete_change_set,
)
from aigp_console_api.authorization_configuration import (
    load_authorization_artifact,
    validate_authorization_config,
)
from aigp_console_api.onboarding_contracts import canonical_bytes, content_digest
from aigp_console_api.providers.aws.cognito import pre_token_attributes
from aigp_console_api.providers.aws.platform_onboarding import validate_configuration

ROOT = Path(__file__).resolve().parents[4]
ENVIRONMENT = "environment:validation"
ORGANISATION = "organisation:aigp-validation"
DOMAIN = "security-domain:aigp-console"
READ_ACTIONS = (
    "onboarding:read", "registry:read", "fleet:read", "observability:read",
    "health:read", "temporal:read", "releases:read",
)
ADMIN_ACTIONS = (*READ_ACTIONS, "control:read", "onboarding:allocate",
                 "onboarding:plan", "onboarding:approve", "onboarding:apply",
                 "onboarding:artifact:read", "registry:register")
MARKER = "aigp-native-acceptance"


def private_write(path, value, *, create=False):
    path = Path(path)
    if path.is_symlink() or path.parent.is_symlink():
        raise ValueError("Private artifact paths must not be symlinks")
    raw = value if isinstance(value, bytes) else canonical_bytes(value)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | (os.O_EXCL if create else os.O_TRUNC), 0o600)
    os.fchmod(descriptor, 0o600)
    try:
        stream = os.fdopen(descriptor, "wb")
    except BaseException:
        os.close(descriptor)
        raise
    with stream:
        stream.write(raw)
    return path


def private_read(path):
    path = Path(path)
    if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
        raise ValueError("Native acceptance requires private regular 0600 artifacts")
    return json.loads(path.read_bytes())


def coordinates(letter):
    if letter not in {"a", "b"}:
        raise ValueError("Only the two declared validation applications are supported")
    return {"application_ref": f"application:validation-{letter}", "environment": ENVIRONMENT,
            "scope_ref": f"application-environment:validation-{letter}"}


def validation_template(run):
    if re.fullmatch(r"[a-f0-9]{12}", run) is None:
        raise ValueError("Validation run must be its exact generated identifier")
    resources = {}
    logs = []
    code = (
        "import os\n"
        "def handler(event, context):\n"
        "    return {'schema_version': 'aigp.validation.v1',\n"
        "            'application_ref': os.environ['AIGP_APPLICATION'],\n"
        "            'environment': os.environ['AIGP_ENVIRONMENT'],\n"
        "            'request_kind': 'controlled-synthetic', 'ok': True}\n"
    )
    for letter in ("a", "b"):
        suffix = letter.upper()
        bound = coordinates(letter)
        resources[f"Logs{suffix}"] = {
            "Type": "AWS::Logs::LogGroup", "DeletionPolicy": "Delete", "UpdateReplacePolicy": "Delete",
            "Properties": {"LogGroupName": {"Fn::Sub": f"/aws/lambda/${{AWS::StackName}}-{letter}"},
                           "RetentionInDays": 3,
                           "Tags": [{"Key": "aigp:validation_run", "Value": run}]} }
        logs.append({"Fn::GetAtt": [f"Logs{suffix}", "Arn"]})
        resources[f"Function{suffix}"] = {
            "Type": "AWS::Lambda::Function", "DependsOn": f"Logs{suffix}",
            "Properties": {
                "FunctionName": {"Fn::Sub": f"${{AWS::StackName}}-{letter}"},
                "Description": f"Owned {MARKER} {run}; controlled synthetic traffic only.",
                "Runtime": "python3.13", "Architectures": ["arm64"], "Handler": "index.handler",
                "Role": {"Fn::GetAtt": ["LoggingRole", "Arn"]}, "MemorySize": 128, "Timeout": 3,
                "Code": {"ZipFile": code}, "TracingConfig": {"Mode": "PassThrough"},
                "Environment": {"Variables": {"AIGP_APPLICATION": bound["application_ref"],
                                              "AIGP_ENVIRONMENT": ENVIRONMENT}},
                "Tags": [
                    {"Key": "aigp:purpose", "Value": MARKER},
                    {"Key": "aigp:validation_run", "Value": run},
                    *({"Key": f"aigp:{key}", "Value": value} for key, value in bound.items()),
                ],
            },
        }
        resources[f"Version{suffix}"] = {
            "Type": "AWS::Lambda::Version",
            "Properties": {"FunctionName": {"Ref": f"Function{suffix}"},
                           "Description": f"Immutable owned validation {run}; synthetic only."}}
    resources["LoggingRole"] = {
        "Type": "AWS::IAM::Role",
        "Properties": {
            "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [{
                "Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"},
                "Action": "sts:AssumeRole"}]},
            "Policies": [{"PolicyName": "OwnedValidationLogs", "PolicyDocument": {
                "Version": "2012-10-17", "Statement": [{
                    "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                    "Resource": logs}]}}],
            "Tags": [{"Key": "aigp:purpose", "Value": MARKER}, {"Key": "aigp:validation_run", "Value": run}],
        },
    }
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "Disposable isolated AIGP native acceptance: two generic qualified functions; no public ingress.",
        "Resources": resources,
        "Outputs": {f"QualifiedFunction{letter.upper()}": {
            "Description": "Exact immutable native validation function version.",
            "Value": {"Ref": f"Version{letter.upper()}"}} for letter in ("a", "b")},
    }


def prepare(directory, *, account, region, pool, client, bucket, outputs, source_revision, url):
    if (re.fullmatch(r"[0-9]{12}", account) is None or re.fullmatch(r"[a-f0-9]{40}", source_revision) is None
            or pool.split("_", 1)[0] != "us-east-1" or urlparse(url).scheme != "https"
            or urlparse(url).path not in {"", "/"}):
        raise ValueError("Use exact reviewed account, source, IdP region and HTTPS Console origin")
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    os.chmod(directory, 0o700)
    run = secrets.token_hex(6)
    setting = {
        "schema_version": "aigp.native-acceptance.preparation.v1",
        "run": run, "account": account, "region": region, "pool": pool, "client": client,
        "issuer": f"https://cognito-idp.us-east-1.amazonaws.com/{pool}", "tenant": pool,
        "bucket": bucket, "outputs": str(Path(outputs).resolve()), "source_revision": source_revision,
        "url": url.rstrip("/"), "stack": f"aigp-native-validation-{run}",
        "coverage": "Preparation only; no cloud mutation or application admission.",
    }
    private_write(directory / "settings.json", setting, create=True)
    private_write(directory / "validation-template.json", validation_template(run), create=True)
    private_write(directory / "resources.json", {"run": run, "groups": [], "users": [], "stack_id": None}, create=True)
    return setting


class NativeAcceptance:
    def __init__(self, directory, *, session=None):
        self.directory = Path(directory)
        if self.directory.is_symlink() or self.directory.stat().st_mode & 0o077:
            raise ValueError("Validation directory must be private")
        self.settings = private_read(self.directory / "settings.json")
        self.resources = private_read(self.directory / "resources.json")
        if self.settings["run"] != self.resources["run"]:
            raise ValueError("Validation ownership receipts disagree")
        self.session = session or boto3.Session(region_name=self.settings["region"])
        config = sdk_config(connect_timeout=5, read_timeout=15, mode=RetryMode.STANDARD, total_max_attempts=2)
        self.sts = self.session.client("sts", config=config)
        self.identity = self.sts.get_caller_identity()
        if self.identity["Account"] != self.settings["account"]:
            raise ValueError("Current AWS account differs from the reviewed acceptance account")
        self.cfn = self.session.client("cloudformation", config=config)
        self.s3 = self.session.client("s3", config=config)
        self.lambda_client = self.session.client("lambda", config=config)
        self.cognito = self.session.client("cognito-idp", region_name="us-east-1", config=config)

    def persist(self):
        private_write(self.directory / "resources.json", self.resources)

    def provision_stack(self):
        if self.resources["stack_id"]:
            raise ValueError("A prepared validation stack already exists; use its ownership receipt")
        template = private_read(self.directory / "validation-template.json")
        if template != validation_template(self.settings["run"]):
            raise ValueError("Validation template differs from its reviewed generated resources")
        body = canonical_bytes(template).decode()
        self.cfn.validate_template(TemplateBody=body)
        result = self.cfn.create_change_set(
            StackName=self.settings["stack"], ChangeSetName=f"native-{self.settings['run']}",
            ChangeSetType="CREATE", TemplateBody=body, Capabilities=["CAPABILITY_IAM"],
            Tags=[{"Key": "aigp:purpose", "Value": MARKER},
                  {"Key": "aigp:validation_run", "Value": self.settings["run"]}],
            ClientToken=f"native-{self.settings['run']}")
        self.resources.update(stack_id=result["StackId"], change_set_arn=result["Id"])
        self.persist()
        self.cfn.get_waiter("change_set_create_complete").wait(
            ChangeSetName=result["Id"], WaiterConfig={"Delay": 3, "MaxAttempts": 100})
        changes = describe_complete_change_set(self.cfn, ChangeSetName=result["Id"])["Changes"]
        if (not changes
                or {row["ResourceChange"]["LogicalResourceId"] for row in changes} != set(template["Resources"])
                or any(row["ResourceChange"]["Action"] != "Add" for row in changes)):
            raise ValueError("Native validation plan must create only its seven declared owned resources")
        events = self.cfn.describe_events(ChangeSetName=result["Id"]).get("OperationEvents", [])
        if any(row.get("EventType") == "VALIDATION_ERROR" and row.get("ValidationFailureMode") == "FAIL"
               for row in events):
            raise ValueError("Native validation CloudFormation pre-deployment validation failed")
        receipt = {
            "stack_id": result["StackId"], "change_set_arn": result["Id"],
            "account": self.settings["account"], "region": self.settings["region"],
            "principal_arn": self.identity["Arn"], "template_sha256": hashlib.sha256(body.encode()).hexdigest(),
            "effects_sha256": content_digest(changes), "validated_at": datetime.now(UTC).isoformat(),
            "expires_at": (datetime.now(UTC)+timedelta(minutes=30)).isoformat(),
            "changes": changes, "validation_events": events,
        }
        private_write(self.directory / "stack-plan.json", receipt, create=True)
        # The user authorized this isolated acceptance stack. Recheck its
        # concrete reviewed plan immediately before the native mutation.
        current = describe_complete_change_set(self.cfn, ChangeSetName=result["Id"])
        if (current["StackId"] != receipt["stack_id"] or current["ExecutionStatus"] != "AVAILABLE"
                or content_digest(current["Changes"]) != receipt["effects_sha256"]):
            raise ValueError("Native acceptance change set changed before execution")
        self.cfn.execute_change_set(ChangeSetName=result["Id"])
        self.cfn.get_waiter("stack_create_complete").wait(
            StackName=result["StackId"], WaiterConfig={"Delay": 5, "MaxAttempts": 180})
        stack = self.owned_stack()
        outputs = {row["OutputKey"]: row["OutputValue"] for row in stack["Outputs"]}
        bindings = []
        for letter in ("a", "b"):
            arn = outputs[f"QualifiedFunction{letter.upper()}"]
            configuration = self.lambda_client.get_function_configuration(FunctionName=arn)
            tags = self.lambda_client.list_tags(Resource=arn.rsplit(":", 1)[0])["Tags"]
            bound = coordinates(letter)
            if (configuration["Version"] != arn.rsplit(":", 1)[1]
                    or configuration["State"] != "Active"
                    or tags.get("aigp:validation_run") != self.settings["run"]
                    or any(tags.get(f"aigp:{key}") != value for key, value in bound.items())):
                raise ValueError("New validation runtime does not match its exact owned version/tags")
            binding_digest = content_digest({
                "coordinates": bound, "qualified_function_arn": arn,
                "code_sha256": configuration["CodeSha256"], "run": self.settings["run"]})
            bindings.append({
                **bound, "binding_ref": f"runtime-observation:validation-{letter}",
                "qualified_function_arn": arn, "code_sha256": configuration["CodeSha256"],
                "configuration_digest": binding_digest, "owner_ref": f"owner:validation-{letter}",
                "freshness_seconds": 300, "metric_window_seconds": 3600,
            })
        self.resources["runtime_bindings"] = bindings
        self.persist()
        return bindings

    def owned_stack(self):
        stack = self.cfn.describe_stacks(StackName=self.resources["stack_id"])["Stacks"][0]
        tags = {row["Key"]: row["Value"] for row in stack.get("Tags", [])}
        expected_arn = f"arn:aws:cloudformation:{self.settings['region']}:{self.settings['account']}:stack/"
        if (not stack["StackId"].startswith(expected_arn)
                or stack["StackId"] != self.resources["stack_id"]
                or stack["StackName"] != self.settings["stack"]
                or tags.get("aigp:purpose") != MARKER
                or tags.get("aigp:validation_run") != self.settings["run"]):
            raise ValueError("Cleanup or read refused: native stack ownership changed")
        return stack

    def current_authorization(self):
        outputs = json.loads(Path(self.settings["outputs"]).read_bytes())
        fields = ("Bucket", "Key", "Version", "Sha256")
        return load_authorization_artifact(
            self.s3, *(outputs["ConsoleAuthorizationArtifact"+key] for key in fields),
            trusted_bucket=self.settings["bucket"])

    def provision_identities(self):
        if self.resources["groups"] or self.resources["users"]:
            raise ValueError("Validation identity journal is nonempty; do not recreate identities")
        existing = self.current_authorization()
        roles, scopes = dict(existing["role_actions"]), dict(existing["group_scopes"])
        credentials, actors = {}, {}
        try:
            # "approver" is a second administrator: separation of duties refuses the preparer as approver.
            for role in ("admin", "approver", "a", "b"):
                group = f"aigp-console-native-{self.settings['run']}-{role}"
                if group in roles or group in scopes:
                    raise ValueError("Validation group collides with an existing authorization mapping")
                description = f"{MARKER}:{self.settings['run']}:{role}"
                self.cognito.create_group(UserPoolId=self.settings["pool"], GroupName=group, Description=description)
                self.resources["groups"].append({"name": group, "description": description})
                self.persist()
                username = f"aigp-validation-{self.settings['run']}-{role}@example.invalid"
                password = "Aa9!" + secrets.token_urlsafe(32)
                marker = f"{MARKER}:{self.settings['run']}:{role}"
                created = self.cognito.admin_create_user(
                    UserPoolId=self.settings["pool"], Username=username,
                    MessageAction="SUPPRESS", ForceAliasCreation=False, TemporaryPassword=password,
                    UserAttributes=[{"Name": "email", "Value": username},
                                    {"Name": "email_verified", "Value": "true"},
                                    {"Name": "name", "Value": marker}, *pre_token_attributes()])["User"]
                actual = created["Username"]
                subject = next(row["Value"] for row in created["Attributes"] if row["Name"] == "sub")
                owned = {"username": actual, "subject": subject, "marker": marker, "role": role, "group": group}
                self.resources["users"].append(owned)
                self.persist()
                self.cognito.admin_set_user_password(UserPoolId=self.settings["pool"], Username=actual,
                                                     Password=password, Permanent=True)
                self.cognito.admin_add_user_to_group(UserPoolId=self.settings["pool"], Username=actual,
                                                    GroupName=group)
                current = self.cognito.admin_get_user(UserPoolId=self.settings["pool"], Username=actual)
                groups = self.cognito.admin_list_groups_for_user(UserPoolId=self.settings["pool"], Username=actual)["Groups"]
                if current["UserStatus"] != "CONFIRMED" or {row["GroupName"] for row in groups} != {group}:
                    raise ValueError("Ephemeral validation identity does not have its exact current group")
                roles[group] = list(ADMIN_ACTIONS if role in {"admin", "approver"} else READ_ACTIONS)
                scopes[group] = ([ORGANISATION, *(coordinates(letter)["scope_ref"] for letter in ("a", "b"))]
                                 if role in {"admin", "approver"} else [coordinates(role)["scope_ref"]])
                key = hashlib.sha256(f"{self.settings['issuer']}|{self.settings['tenant']}|{subject}".encode()).hexdigest()
                actors[key] = actual
                # An email-only pool can return a generated canonical Username.
                # Browser sign-in uses the declared email; native current
                # authority and cleanup retain the canonical provider locator.
                credentials[role] = {"username": username, "password": password}
            # Existing owner locators are private and add no action or scope.
            candidates = {}
            for group, actions in existing["role_actions"].items():
                if "governance:manage" not in actions:
                    continue
                paginator = self.cognito.get_paginator("list_users_in_group")
                for page in paginator.paginate(UserPoolId=self.settings["pool"], GroupName=group,
                                               PaginationConfig={"MaxItems": 100}):
                    for user in page.get("Users", []):
                        candidates[user["Username"]] = user
            for username in candidates:
                user = self.cognito.admin_get_user(UserPoolId=self.settings["pool"], Username=username)
                groups = self.cognito.admin_list_groups_for_user(UserPoolId=self.settings["pool"], Username=username)
                if groups.get("NextToken"):
                    raise ValueError("Existing owner lookup exceeds its approved bound")
                actions = {action for group in groups.get("Groups", [])
                           for action in existing["role_actions"].get(group["GroupName"], ())}
                if not {"governance:manage", "build:nominate", "execute:promote"}.issubset(actions):
                    continue
                subject = next(row["Value"] for row in user["UserAttributes"] if row["Name"] == "sub")
                key = hashlib.sha256(f"{self.settings['issuer']}|{self.settings['tenant']}|{subject}".encode()).hexdigest()
                actors[key] = username
            authorization = validate_authorization_config({
                "schema_version": "aigp.console.authorization.v1", "role_actions": roles, "group_scopes": scopes})
            private_write(self.directory / "identity-parameters.json", {
                "RoleActionMappingsJson": canonical_bytes(authorization["role_actions"]).decode(),
                "GroupScopeMappingsJson": canonical_bytes(authorization["group_scopes"]).decode()})
            private_write(self.directory / "identities.json", credentials)
            private_write(self.directory / "actor-usernames.json", actors)
            return authorization, actors
        except BaseException:
            self.cleanup_identities()
            raise

    def prepare_configuration(self):
        actors = private_read(self.directory / "actor-usernames.json")
        bindings = self.resources.get("runtime_bindings", [])
        if len(bindings) != 2:
            raise ValueError("Native acceptance requires two independently verified runtime bindings")
        baseline = content_digest({"purpose": MARKER, "version": 1,
                                   "services": ["registry", "identity", "gateway-contract", "finops-contract"]})
        profiles = []
        for letter in ("a", "b"):
            bound = coordinates(letter)
            runtime = next(value for value in bindings if value["scope_ref"] == bound["scope_ref"])
            services = [{
                "service_ref": f"service:shared-{capability}", "owner": capability,
                "display_name": f"Shared {capability.replace('_', ' ')} binding",
                "configuration_digest": baseline, "policy_ref": f"policy:validation-{capability}",
            } for capability in ("registry", "contracts", "gateway", "policies", "finops", "observability")]
            services.append({
                "service_ref": "service:shared-identity", "owner": "identity",
                "display_name": "Existing enterprise Cognito identity binding",
                "configuration_digest": baseline, "policy_ref": "policy:validation-identity",
                "provider": "aws-cognito",
                "location_ref": f"arn:aws:cognito-idp:us-east-1:{self.settings['account']}:userpool/{self.settings['pool']}"})
            services.append({
                "service_ref": f"service:runtime-validation-{letter}", "owner": "orchestration",
                "display_name": f"Generic validation runtime {letter.upper()}",
                "provider_binding_ref": runtime["binding_ref"],
                "configuration_digest": runtime["configuration_digest"],
                "policy_ref": "policy:validation-runtime", "provider": "aws-lambda",
                "location_ref": runtime["qualified_function_arn"]})
            profiles.append({
                "allocation_policy": {
                    "policy_ref": f"policy:validation-{letter}", "organisation_ref": ORGANISATION,
                    **bound, "security_domain_ref": DOMAIN,
                    "permitted_owner_refs": [f"owner:validation-{letter}"],
                    "permitted_repository_refs": [f"repository:validation-{letter}"],
                    "permitted_data_classification_refs": ["classification:synthetic"],
                    "platform_baseline_ref": "control:aigp-native-validation@1",
                    "platform_baseline_version": 1, "platform_baseline_digest": baseline,
                    "source_policy_ref": "source-policy:approved-native-validation",
                },
                "source_revision": self.settings["source_revision"], "sdk_release_ref": "sdk:aigp-python@0.3.0",
                "services": services,
            })
        configuration = validate_configuration({
            "schema_version": "aigp.platform-registration.v1", "profiles": profiles,
            "actor_usernames": actors, "lambda_runtime_bindings": bindings})
        path = private_write(self.directory / "onboarding-configuration.json", canonical_bytes(configuration))
        return path

    def upload_configuration(self, source_revision):
        if re.fullmatch(r"[a-f0-9]{40}", source_revision) is None:
            raise ValueError("Configuration requires the final frozen 40-character source revision")
        raw = private_read(self.directory / "onboarding-configuration.json")
        raw["profiles"] = [dict(profile, source_revision=source_revision) for profile in raw["profiles"]]
        configuration = validate_configuration(raw)
        data = canonical_bytes(configuration)
        digest = hashlib.sha256(data).hexdigest()
        key = f"approved-platform/onboarding/{digest}.json"
        if self.s3.get_bucket_versioning(Bucket=self.settings["bucket"]).get("Status") != "Enabled":
            raise ValueError("Approved configuration bucket must be versioned")
        public = self.s3.get_public_access_block(Bucket=self.settings["bucket"])["PublicAccessBlockConfiguration"]
        if not all(public.get(field) is True for field in
                   ("BlockPublicAcls", "BlockPublicPolicy", "IgnorePublicAcls", "RestrictPublicBuckets")):
            raise ValueError("Approved configuration bucket must block all public access")
        self.s3.get_bucket_encryption(Bucket=self.settings["bucket"])
        response = self.s3.put_object(
            Bucket=self.settings["bucket"], Key=key, Body=data, IfNoneMatch="*",
            ExpectedBucketOwner=self.settings["account"], ServerSideEncryption="AES256",
            ContentType="application/json", ChecksumSHA256=base64.b64encode(bytes.fromhex(digest)).decode(),
            Tagging=urlencode({"aigp:validation_run": self.settings["run"], "aigp:purpose": MARKER}))
        version = response.get("VersionId")
        if not version or version == "null":
            raise ValueError("Created configuration did not obtain an immutable native version")
        read = self.s3.get_object(Bucket=self.settings["bucket"], Key=key, VersionId=version,
                                  ExpectedBucketOwner=self.settings["account"])
        try:
            content = read["Body"].read(len(data)+1)
        finally:
            read["Body"].close()
        if read.get("VersionId") != version or content != data:
            raise ValueError("Created immutable configuration failed exact version/byte readback")
        private_write(self.directory / "onboarding-configuration.json", data)
        refs = {
            "OnboardingFactory": "aigp_console_api.providers.aws.platform_onboarding:configure",
            "OnboardingConfigurationBucket": self.settings["bucket"], "OnboardingConfigurationKey": key,
            "OnboardingConfigurationVersion": version, "OnboardingConfigurationSha256": digest,
            "RuntimeObservationLambdaArns": ",".join(sorted({arn for binding in self.resources["runtime_bindings"]
                for arn in (binding["qualified_function_arn"], binding["qualified_function_arn"].rsplit(":", 1)[0])})),
        }
        private_write(self.directory / "platform-parameters.json", refs)
        self.resources["configuration"] = {"bucket": self.settings["bucket"], "key": key,
                                            "version": version, "sha256": digest}
        self.persist()
        return refs

    def synthetic_calls(self):
        """Bounded synchronous probes; never a governed application acceptance."""
        results = []
        self.owned_stack()
        for binding in self.resources["runtime_bindings"]:
            arn = binding["qualified_function_arn"]
            tags = self.lambda_client.list_tags(Resource=arn.rsplit(":", 1)[0])["Tags"]
            if tags.get("aigp:validation_run") != self.settings["run"]:
                raise ValueError("Synthetic invocation refused after native ownership changed")
            for _ in range(3):
                response = self.lambda_client.invoke(FunctionName=arn, InvocationType="RequestResponse",
                                                     Payload=b'{"request_kind":"controlled-synthetic"}')
                try:
                    value = json.loads(response["Payload"].read(4097))
                finally:
                    response["Payload"].close()
                if response.get("FunctionError") or value != {
                    "schema_version": "aigp.validation.v1", "application_ref": binding["application_ref"],
                    "environment": ENVIRONMENT, "request_kind": "controlled-synthetic", "ok": True,
                }:
                    raise ValueError("Controlled native invocation did not return its exact safe output")
            results.append({"application_ref": binding["application_ref"], "qualified_function_arn": arn,
                            "invocations": 3, "coverage": "controlled-synthetic-not-governed-business-traffic"})
        private_write(self.directory / "synthetic-traffic.json", results)
        return results

    def cleanup_identities(self):
        deleted = []
        for user in self.resources["users"]:
            try:
                current = self.cognito.admin_get_user(UserPoolId=self.settings["pool"], Username=user["username"])
            except self.cognito.exceptions.UserNotFoundException:
                continue
            attributes = {row["Name"]: row["Value"] for row in current["UserAttributes"]}
            if (current["Username"] != user["username"] or attributes.get("sub") != user["subject"]
                    or attributes.get("name") != user["marker"]
                    or not user["marker"].startswith(f"{MARKER}:{self.settings['run']}:")):
                raise ValueError("Identity cleanup refused because immutable ownership changed")
            self.cognito.admin_delete_user(UserPoolId=self.settings["pool"], Username=user["username"])
            deleted.append(user["role"])
        for group in self.resources["groups"]:
            try:
                current = self.cognito.get_group(UserPoolId=self.settings["pool"], GroupName=group["name"])["Group"]
            except self.cognito.exceptions.ResourceNotFoundException:
                continue
            if (current.get("Description") != group["description"]
                    or not group["description"].startswith(f"{MARKER}:{self.settings['run']}:")):
                raise ValueError("Group cleanup refused because owned marker changed")
            members = self.cognito.list_users_in_group(UserPoolId=self.settings["pool"], GroupName=group["name"], Limit=1)
            if members.get("Users") or members.get("NextToken"):
                raise ValueError("Group cleanup refused because a foreign identity now consumes the group")
            self.cognito.delete_group(UserPoolId=self.settings["pool"], GroupName=group["name"])
        private_write(self.directory / "identity-cleanup.json", {
            "run": self.settings["run"], "deleted_validation_roles": deleted,
            "existing_users_modified": False, "existing_groups_deleted": False,
            "native_stack_retained": bool(self.resources.get("stack_id"))})
        for name in ("identities.json", "tokens.json"):
            path = self.directory / name
            if path.exists():
                path.unlink()
        return deleted

    def delete_stack(self):
        self.owned_stack()
        self.cfn.delete_stack(StackName=self.resources["stack_id"])
        self.cfn.get_waiter("stack_delete_complete").wait(
            StackName=self.resources["stack_id"], WaiterConfig={"Delay": 5, "MaxAttempts": 180})
        private_write(self.directory / "stack-cleanup.json", {
            "run": self.settings["run"], "stack_id": self.resources["stack_id"], "state": "deleted"})


def browser_tokens(directory):
    """Actual hosted OAuth sign-in; tokens and passwords never enter evidence."""
    directory = Path(directory)
    setting = private_read(directory / "settings.json")
    source = """
const fs = require('node:fs');
const {chromium} = require(process.env.AIGP_NATIVE_PLAYWRIGHT);
(async () => {
 const users = JSON.parse(fs.readFileSync(process.env.AIGP_NATIVE_IDENTITIES, 'utf8'));
 const browser = await chromium.launch({channel:'chrome', headless:true});
 const tokens = {};
 try {
  for (const [role, user] of Object.entries(users)) {
   const context = await browser.newContext();
   try {
    const page = await context.newPage();
    await page.goto(process.env.AIGP_NATIVE_URL);
    await page.getByRole('button', {name:'Sign in',exact:true}).click();
    await page.locator('input[name="username"]:visible').fill(user.username);
    await page.locator('input[name="password"]:visible').fill(user.password);
    await page.locator('input[name="signInSubmitButton"]:visible,button[type="submit"]:visible').first().click();
    await page.getByRole('button', {name:/^Authorized scope/}).waitFor({timeout:60000});
    tokens[role] = await page.evaluate(() => {
      const key = Object.keys(sessionStorage).find(key=>key.startsWith('oidc.user:'));
      if (!key) throw new Error('Native OAuth session absent');
      return JSON.parse(sessionStorage.getItem(key)).access_token;
    });
   } finally { await context.close(); }
  }
  fs.writeFileSync(process.env.AIGP_NATIVE_TOKENS, JSON.stringify(tokens), {mode:0o600,flag:'wx'});
 } finally { await browser.close(); }
})().catch(()=>{process.stderr.write('Hosted native sign-in failed; credentials were not logged.\\n');process.exitCode=1;});
"""
    environment = {**os.environ,
        "AIGP_NATIVE_PLAYWRIGHT": str(ROOT / "apps/console/web/node_modules/@playwright/test"),
        "AIGP_NATIVE_IDENTITIES": str(directory / "identities.json"),
        "AIGP_NATIVE_TOKENS": str(directory / "tokens.json"), "AIGP_NATIVE_URL": setting["url"]}
    result = subprocess.run(["node", "-e", source], env=environment, capture_output=True, timeout=300)
    if result.returncode:
        raise ValueError("Hosted native sign-in failed; private identity/session details were not reflected")
    return private_read(directory / "tokens.json")


class HostedAcceptance:
    def __init__(self, settings, tokens, *, client=None):
        self.settings, self.tokens = settings, tokens
        self.client = client or httpx.Client(base_url=settings["url"], timeout=30, follow_redirects=False)
        self.exchanges = []

    def request(self, role, path, *, method="GET", payload=None, expected=200, key=None):
        response = self.client.request(method, path, headers={
            "Authorization": f"Bearer {self.tokens[role]}", "Content-Type": "application/json",
            **({"Idempotency-Key": key} if key else {})}, json=payload)
        # Response bodies must not be reflected into errors or public evidence.
        self.exchanges.append({"role": role, "method": method, "path": path, "status": response.status_code})
        if response.status_code not in ({expected} if isinstance(expected, int) else set(expected)):
            raise ValueError(f"Native acceptance endpoint failed: {method} {path} returned {response.status_code}")
        return response.json() if response.content else None

    @staticmethod
    def command(payload, status=None):
        return {"schema_version": "aigp.onboarding.v1", "expected_revision": status["revision"] if status else 0,
                **({"subject_ref": status["ref"]} if status else {}), "payload": payload}

    @staticmethod
    def prefix(bound):
        return f"/v1/onboarding/applications/{quote(bound['application_ref'], safe='')}/environments/{quote(ENVIRONMENT, safe='')}"

    def validate(self, configuration, *, sleep=time.sleep):
        results = []
        denied_role_names = []
        for profile in configuration["profiles"]:
            policy = profile["allocation_policy"]
            letter = policy["application_ref"].rsplit("-", 1)[1]
            bound = coordinates(letter)
            foreign = coordinates("b" if letter == "a" else "a")
            prefix = self.prefix(bound)
            allocation = self.request("admin", "/v1/onboarding/applications", method="POST", expected=201,
                key=f"native-{self.settings['run']}-allocate-{letter}", payload=self.command({
                    "organisation_ref": ORGANISATION, "display_name": f"Validation application {letter.upper()}",
                    "use_case_ref": f"use-case:validation-{letter}", "owner_ref": f"owner:validation-{letter}",
                    "security_domain_ref": DOMAIN, "data_classification_ref": "classification:synthetic",
                    "source_repository_ref": f"repository:validation-{letter}", "environment_refs": [ENVIRONMENT],
                    "allocation_policy_refs": [policy["policy_ref"]],
                }))
            if allocation["application_ref"] != bound["application_ref"]:
                raise ValueError("Live allocation changed its approved fixed application identity")
            subject = self.request("admin", prefix+"/registration-inputs", method="POST", expected=201,
                key=f"native-{self.settings['run']}-input-{letter}", payload=self.command({
                    "service_refs": [service["service_ref"] for service in profile["services"]]}))
            planned = self.request("admin", prefix+"/plans", method="POST", expected=201,
                key=f"native-{self.settings['run']}-plan-{letter}",
                payload=self.command({"purpose": "bootstrap", "subject": subject["subject"]}))
            plan, status = planned["plan"], planned["status"]
            if (plan["purpose"] != "bootstrap" or not plan["effects"]
                    or any(effect["action"] != "registry:register" for effect in plan["effects"])):
                raise ValueError("Registration preview escaped the approved metadata-only transaction")
            plan_path = prefix+"/plans/"+quote(plan["ref"], safe="")
            approved = self.request("approver", plan_path+"/approval", method="POST",
                key=f"native-{self.settings['run']}-approve-{letter}", payload=self.command({
                    "plan_digest": plan["plan_digest"], "decision": "approve",
                    "reason_code": "reviewed-native-acceptance-metadata"}, status))
            operation = self.request("admin", plan_path+"/apply", method="POST", expected=202,
                key=f"native-{self.settings['run']}-apply-{letter}", payload=self.command({
                    "plan_digest": plan["plan_digest"], "approval_ref": approved["status"]["approval_ref"]},
                    approved["status"]))
            operation_path = prefix+"/operations/"+quote(operation["ref"], safe="")
            for _ in range(40):
                outcome = self.request("admin", operation_path)
                state = outcome["operation"]["state"]
                if state in {"succeeded", "failed", "cancelled", "reconciliation_required"}:
                    break
                sleep(3)
            if state != "succeeded" or any(effect["state"] != "verified" or not effect["verification_refs"]
                                           for effect in outcome["effects"]):
                raise ValueError("Native registration did not produce independent owner verification")
            entries = self.request(letter, prefix+"/registered-services?limit=100")
            summary = self.request(letter, prefix)
            if (len(entries["items"]) != len(profile["services"]) or entries["next_cursor"] is not None
                    or any((entry["scope_ref"], entry["application_ref"], entry["environment"]) != (
                        bound["scope_ref"], bound["application_ref"], ENVIRONMENT) for entry in entries["items"])
                    or summary["admission"]["state"] != "quarantined" or summary["ordinary_traffic_verified"] is not False):
                raise ValueError("Readback differs from exact registration or falsely claims admission")
            query = urlencode({"application_ref": bound["scope_ref"], "environment": ENVIRONMENT})
            view = self.request(letter, "/v1/operations/insights?"+query)
            if (view["access"]["status"] != "not-authorized"
                    or any(asset["application_ref"] != bound["scope_ref"] for asset in view["assets"]["items"])
                    or sum(view["assets"]["type_counts"].values()) != len(view["assets"]["items"])
                    or any(asset["observed_health"] != "unknown" for asset in view["assets"]["items"])
                    or len(view["runtime_infrastructure"]) != 1
                    or view["runtime_infrastructure"][0]["infrastructure_status"] != "ready"
                    or view["runtime_infrastructure"][0]["ordinary_traffic_verified"] is not False):
                raise ValueError("Scoped native inventory, access or readiness projection violated its evidence boundary")
            reflected = canonical_bytes(view).decode()
            if any(username in reflected for username in configuration["actor_usernames"].values()):
                raise ValueError("Private native actor locator entered a public insights payload")
            helper = self.request(letter, "/v1/assistant/proposals", method="POST",
                payload={"section": "dashboard", "application_ref": bound["scope_ref"],
                         "environment": ENVIRONMENT, "message": "Explain this application's registered bindings."})
            if helper["can_apply"] or helper["proposed_configuration"] != {}:
                raise ValueError("Monitoring helper unexpectedly acquired mutation authority")
            foreign_query = urlencode({"application_ref": foreign["scope_ref"], "environment": ENVIRONMENT})
            for path in (self.prefix(foreign), self.prefix(foreign)+"/registered-services",
                         "/v1/operations/insights?"+foreign_query,
                         "/v1/operations/dashboard?"+foreign_query,
                         "/v1/operations/insights?"+urlencode({
                             "application_ref": bound["application_ref"], "environment": ENVIRONMENT}),
                         "/v1/operations/insights?"+urlencode({
                             "application_ref": bound["scope_ref"], "environment": "environment:foreign"})):
                self.request(letter, path, expected=(403, 404))
            self.request(letter, prefix+"/registration-inputs", method="POST", expected=403,
                key=f"native-{self.settings['run']}-denied-mutation-{letter}",
                payload=self.command({"service_refs": [profile["services"][0]["service_ref"]]}))
            denied_role_names.append(letter)
            results.append({
                **bound, "operation_ref": operation["ref"], "effects_verified": len(outcome["effects"]),
                "service_entries": len(entries["items"]), "asset_count": len(view["assets"]["items"]),
                "admission": "quarantined", "infrastructure_status": "ready",
                "ordinary_traffic_verified": False, "observed_application_health": "unknown",
                "metric_status": view["runtime_infrastructure"][0]["metric_status"],
                "metric_points": sum(len(metric["values"]) for metric in view["runtime_infrastructure"][0]["metrics"]),
            })
        return {"schema_version": "aigp.native-acceptance.evidence.v1", "run": self.settings["run"],
                "applications": results, "cross_application_denial_roles": denied_role_names,
                "exchanges": self.exchanges, "coverage": "Live Cognito authorization, guarded catalogue writes/readback, "
                "and qualified Lambda infrastructure. Controlled synthetic native invocations are not governed "
                "ordinary business traffic, full application deployment or FinOps enforcement."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("prepare", "provision", "upload", "synthetic", "validate",
                                           "cleanup-identities", "delete-stack"))
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--account")
    parser.add_argument("--region", default=tomllib.loads(  # np.toml owns the Region
        (Path(__file__).resolve().parents[1] / "config/np.toml").read_text(encoding="utf-8"))["region"])
    parser.add_argument("--pool")
    parser.add_argument("--client")
    parser.add_argument("--bucket")
    parser.add_argument("--outputs", type=Path)
    parser.add_argument("--source-revision")
    parser.add_argument("--url")
    arguments = parser.parse_args()
    try:
        if arguments.command == "prepare":
            setting = prepare(arguments.directory, account=arguments.account, region=arguments.region,
                pool=arguments.pool, client=arguments.client, bucket=arguments.bucket, outputs=arguments.outputs,
                source_revision=arguments.source_revision, url=arguments.url)
            result = {"state": "prepared", "stack": setting["stack"]}
        else:
            native = NativeAcceptance(arguments.directory)
            if arguments.command == "provision":
                try:
                    native.provision_stack()
                    native.provision_identities()
                    path = native.prepare_configuration()
                except BaseException:
                    native.cleanup_identities()
                    raise
                result = {"state": "native-inputs-prepared", "configuration_path": str(path)}
            elif arguments.command == "upload":
                refs = native.upload_configuration(arguments.source_revision)
                result = {"state": "immutable-configuration-uploaded", "sha256": refs["OnboardingConfigurationSha256"]}
            elif arguments.command == "synthetic":
                native.synthetic_calls()
                result = {"state": "six-controlled-native-invocations"}
            elif arguments.command == "validate":
                try:
                    tokens = browser_tokens(arguments.directory)
                    validator = HostedAcceptance(native.settings, tokens)
                    evidence = validator.validate(private_read(arguments.directory/"onboarding-configuration.json"))
                    private_write(arguments.directory/"native-evidence.json", evidence)
                    result = {"state": "native-acceptance-passed", "applications": len(evidence["applications"])}
                finally:
                    native.cleanup_identities()
            elif arguments.command == "cleanup-identities":
                native.cleanup_identities()
                result = {"state": "owned-test-identities-deleted"}
            else:
                native.delete_stack()
                result = {"state": "owned-validation-stack-deleted"}
        print(json.dumps(result))
        return 0
    except Exception:
        # Native errors can echo private usernames, credentials or request
        # bodies. Error categories and sanitized per-endpoint statuses belong
        # in evidence; never print arbitrary native exception strings.
        print("Native acceptance failed. Review private owned receipts; no credentials were printed.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
