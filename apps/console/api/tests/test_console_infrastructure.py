"""Checks on the Console CloudFormation template (console.yaml): resources, wiring and hardening."""

import importlib.util
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[4]
TEMPLATE = ROOT / "apps" / "console" / "infra" / "templates" / "console.yaml"


class CloudFormationLoader(yaml.SafeLoader):
    """YAML loader that accepts CloudFormation intrinsic tags."""
    pass


def _construct_intrinsic(loader, _suffix, node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return loader.construct_mapping(node)


CloudFormationLoader.add_multi_constructor("!", _construct_intrinsic)


def _untagged(value):
    """What CloudFormationLoader reads (an intrinsic's value without its tag), for a parsed template."""
    if isinstance(value, dict):
        key = next(iter(value), "")
        if len(value) == 1 and (key in ("Ref", "Condition") or key.startswith("Fn::")):
            return _untagged(next(iter(value.values())))
        return {key: _untagged(item) for key, item in value.items()}
    return [_untagged(item) for item in value] if isinstance(value, list) else value


def _template() -> dict:
    """console.yaml as host.py plans it (the Console API role's policies rendered from the catalog, T3.1)."""
    from agentic_harness_delivery.iam.manifest.compiler import _load_cloudformation

    spec = importlib.util.spec_from_file_location("infra_iam_render", TEMPLATE.parents[1] / "tools/iam_render.py")
    render = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(render)
    return _untagged(render.rendered(TEMPLATE, load=_load_cloudformation))


def test_console_sign_in_tokens_cover_the_ordinary_workflow_window():
    from aigp_console_api.onboarding.workflow_windows import ORDINARY_WORKFLOW_WINDOW_SECONDS

    shared = yaml.load(
        (TEMPLATE.parent / "shared-identity.yaml").read_text(), Loader=CloudFormationLoader,
    )
    clients = [
        _template()["Resources"]["ConsoleUserPoolClient"],
        next(resource for resource in shared["Resources"].values()
             if resource["Type"] == "AWS::Cognito::UserPoolClient"),
    ]
    for client in clients:
        properties = client["Properties"]
        assert properties["AccessTokenValidity"] * 60 == ORDINARY_WORKFLOW_WINDOW_SECONDS
        assert properties["IdTokenValidity"] * 60 == ORDINARY_WORKFLOW_WINDOW_SECONDS
        assert properties["TokenValidityUnits"] == {
            "AccessToken": "minutes", "IdToken": "minutes", "RefreshToken": "days",
        }
        assert properties["AllowedOAuthFlows"] == ["code"]
        assert properties["GenerateSecret"] is False
        assert properties["RefreshTokenValidity"] == 1
        assert properties["EnableTokenRevocation"] is True


def test_financial_storage_never_rearms_legacy_expiry_while_observation_history_stays_separate():
    directory = TEMPLATE.parent
    binding_template = yaml.load(
        (directory / "application-service-binding.yaml").read_text(), Loader=CloudFormationLoader,
    )
    shared_template = yaml.load(
        (directory / "shared-services.yaml").read_text(), Loader=CloudFormationLoader,
    )
    binding, shared = binding_template["Resources"], shared_template["Resources"]
    for resource in (binding["BudgetLedger"], binding["GatewayCorrelation"], shared["RequestRouting"],
                     shared["SharedBudgetLedger"]):
        assert resource["Properties"]["TimeToLiveSpecification"] == {
            "AttributeName": "ttl", "Enabled": False,
        }
        assert resource["Properties"]["PointInTimeRecoverySpecification"]["PointInTimeRecoveryEnabled"] == "PointInTimeRecovery"
    # Binding tables follow the hardening parameters; the shared routing table is retained in every profile.
    assert binding_template["Parameters"]["DataDeletionPolicy"]["Default"] == "Retain"
    assert binding_template["Parameters"]["TableDeletionProtection"]["Default"] == "true"
    assert binding_template["Parameters"]["NamedDataDeletionPolicy"]["Default"] == "RetainExceptOnCreate"
    for name in ("BudgetLedger", "GatewayCorrelation", "ObservationProjection"):
        # Fixed table names: RetainExceptOnCreate in production (F23.4).
        assert binding[name]["DeletionPolicy"] == "NamedDataDeletionPolicy"
        assert binding[name]["UpdateReplacePolicy"] == "DataDeletionPolicy"
        assert binding[name]["Properties"]["DeletionProtectionEnabled"] == "TableDeletionProtection"
    for template in (binding_template, shared_template):
        assert template["Parameters"]["PointInTimeRecovery"]["Default"] == "true"
    for routing in (shared["RequestRouting"], shared["SharedBudgetLedger"]):
        # Fixed physical names use RetainExceptOnCreate so a failed create rolls back cleanly (F23.4).
        assert routing["DeletionPolicy"] == "RetainExceptOnCreate"
        assert routing["UpdateReplacePolicy"] == "Retain"
        assert routing["Properties"]["DeletionProtectionEnabled"] is True
    for resource in binding.values():
        if resource["Type"] != "AWS::DynamoDB::Table":
            assert resource["DeletionPolicy"] in {"Retain", "RetainExceptOnCreate"}
            assert resource["UpdateReplacePolicy"] == "Retain"
    assert binding["ObservationProjection"]["Properties"]["TimeToLiveSpecification"]["Enabled"] is True
    index = binding["GatewayCorrelation"]["Properties"]["GlobalSecondaryIndexes"][0]
    assert index["IndexName"] == "pending-expiry"
    assert index["KeySchema"] == [
        {"AttributeName": "status", "KeyType": "HASH"},
        {"AttributeName": "expires_at_epoch", "KeyType": "RANGE"},
    ]


def test_onboarding_transaction_checks_only_allow_present_worker_onboarding_keys() -> None:
    from fnmatch import fnmatchcase

    resources = _template()["Resources"]
    statements = resources["ConsoleWorkerRole"]["Properties"]["Policies"][0][
        "PolicyDocument"
    ]["Statement"]
    checks = next(item for item in statements if item.get("Sid") == "ScopedOnboardingChecks")
    assert checks["Effect"] == "Allow"
    assert checks["Action"] == "dynamodb:ConditionCheckItem"
    assert checks["Resource"] == "ConsoleStateTable.Arn"
    conditions = checks["Condition"]
    assert conditions == {
        "ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["ONBOARDING#*"]},
        "Null": {"dynamodb:LeadingKeys": "false"},
    }

    # IAM ForAllValues alone matches a missing context key. Null=false must
    # reject it, and every key in a multi-action transaction must be scoped.
    def allowed(leading_keys):
        patterns = conditions["ForAllValues:StringLike"]["dynamodb:LeadingKeys"]
        return leading_keys is not None and all(
            any(fnmatchcase(key, pattern) for pattern in patterns) for key in leading_keys
        )

    assert allowed(["ONBOARDING#operation-scope", "ONBOARDING#effect-scope"])
    assert not allowed(None)
    assert not allowed(["TEMPORAL#scope"])
    assert not allowed(["jobs"])
    assert not allowed(["ONBOARDING#scope", "worker-documents"])
    assert not allowed(["FOREIGN#scope"])
    api_statements = resources["ConsoleApiRole"]["Properties"]["Policies"][0][
        "PolicyDocument"
    ]["Statement"]
    conditional = next(item for item in api_statements
        if isinstance(item, list) and item[0] == "HasOnboardingFactory"
        and "ScopedCoordinationChecks" in str(item))
    assert conditional[2] == "AWS::NoValue"
    api_checks = conditional[1]
    assert api_checks["Action"] == "dynamodb:ConditionCheckItem"
    assert api_checks["Resource"] == "ConsoleStateTable.Arn"
    assert api_checks["Condition"] == conditions
    assert sum("dynamodb:ConditionCheckItem" in str(item) for item in api_statements) == 1
    assert sum("dynamodb:ConditionCheckItem" in str(item) for item in statements) == 1


def test_console_reference_stack_is_private_and_not_in_a_default_vpc() -> None:
    template = _template()
    resources = template["Resources"]
    function = resources["ConsoleApiFunction"]["Properties"]
    assert "VpcConfig" not in function
    web = resources["ConsoleWebBucket"]["Properties"]
    assert all(web["PublicAccessBlockConfiguration"].values())
    distribution = resources["ConsoleDistribution"]["Properties"]["DistributionConfig"]
    assert distribution["Origins"][0]["OriginAccessControlId"]


def test_console_hosted_auth_and_async_work_requests_are_structural() -> None:
    template = _template()
    resources = template["Resources"]
    authorizer = resources["ConsoleHttpApi"]["Properties"]["Auth"]
    assert authorizer["DefaultAuthorizer"] == "ConsoleJwtAuthorizer"
    function = resources["ConsoleApiFunction"]["Properties"]
    assert function["Environment"]["Variables"]["AIGP_CONSOLE_AUTH_MODE"] == "oidc"
    assert function["Environment"]["Variables"]["AIGP_CONSOLE_API_BASE_PATH"] == "/${StageName}"
    assert function["Environment"]["Variables"]["AIGP_CONSOLE_SCOPE_CLAIM"] == "ScopeClaim"
    event_pattern = resources["ConsoleWorkRequestRule"]["Properties"]["EventPattern"]
    assert set(event_pattern["detail-type"]) == {
        "aigp.console.ci.requested",
        "aigp.console.promotion.requested",
        "aigp.console.review.requested",
        "aigp.console.execution.requested",
        "aigp.console.onboarding.requested",
    }
    key_policy = resources["ConsoleKey"]["Properties"]["KeyPolicy"]["Statement"]
    eventbridge_key_access = next(
        statement for statement in key_policy if statement["Sid"] == "EventBridgeQueueEncryption"
    )
    assert eventbridge_key_access["Principal"]["Service"] == "events.amazonaws.com"
    assert set(eventbridge_key_access["Action"]) == {
        "kms:Decrypt",
        "kms:GenerateDataKey",
    }
    for queue_name in ("ConsoleWorkRequestQueue", "ConsoleDeadLetterQueue"):
        assert resources[queue_name]["Properties"]["KmsMasterKeyId"] == "ConsoleKey.Arn"
    requirement_tag = next(
        tag
        for tag in resources["ConsoleApiRole"]["Properties"]["Tags"]
        if tag["Key"] == "aigp:permission-requirements"
    )
    assert requirement_tag["Value"] == ("harness.console.state harness.console.dispatch")
    no_cache = resources["ConsoleNoCachePolicy"]["Properties"]["CachePolicyConfig"]
    assert no_cache["DefaultTTL"] == no_cache["MinTTL"] == no_cache["MaxTTL"] == 0
    forwarded = no_cache["ParametersInCacheKeyAndForwardedToOrigin"]
    assert forwarded["EnableAcceptEncodingGzip"] is False
    assert forwarded["EnableAcceptEncodingBrotli"] is False
    distribution = resources["ConsoleDistribution"]["Properties"]["DistributionConfig"]
    assert "CustomErrorResponses" not in distribution
    assert template["Outputs"]["ConsoleWebBucketName"]["Value"] == "ConsoleWebBucket"


def test_console_extension_is_an_optional_layer_not_a_consumer_import() -> None:
    template = _template()
    parameters = template["Parameters"]
    assert "AdoptionFactory" in parameters
    assert "AdoptionLayerArn" in parameters
    consumer_name = "mort" + "gage"
    assert consumer_name not in TEMPLATE.read_text().lower()


def test_owned_identity_logs_are_encrypted_retained_and_do_not_adopt_legacy_logs() -> None:
    resources = _template()["Resources"]
    logs = resources["ConsoleClaimsLogGroup"]
    function = resources["ConsoleClaimsFunction"]["Properties"]
    assert logs["Condition"] == resources["ConsoleClaimsFunction"]["Condition"] == "HasBuiltInCognito"
    assert logs["DeletionPolicy"] == "NamedDataDeletionPolicy"
    assert logs["UpdateReplacePolicy"] == "DataDeletionPolicy"
    properties = logs["Properties"]
    assert properties["LogGroupName"] == "/aws/lambda/${AWS::StackName}-identity-claims"
    assert properties["LogGroupName"] != "/aws/lambda/${AWS::StackName}-claims"
    assert properties["RetentionInDays"] == "LogRetentionDays"
    assert properties["KmsKeyId"] == "ConsoleKey.Arn"
    assert function["LoggingConfig"] == {"LogGroup": "ConsoleClaimsLogGroup", "LogFormat": "JSON"}
    tags = {tag["Key"]: tag["Value"] for tag in properties["Tags"]}
    assert tags == {
        "aigp:project": "AIGP", "aigp:owner": "AIGP", "aigp:layer": "platform",
        "aigp:capability": "identity", "aigp:purpose": "operational",
        "aigp:managed-by": "cloudformation", "aigp:source-stack": "AWS::StackId",
        "aigp:hardening-mode": "HardeningMode",
    }
    policies = resources["ConsoleAuthRole"]["Properties"]["Policies"]
    assert len(policies) == 1
    statements = policies[0]["PolicyDocument"]["Statement"]
    assert statements == [{
        "Effect": "Allow",
        "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
        "Resource": "ConsoleClaimsLogGroup.Arn",
    }]
    assert "ManagedPolicyArns" not in resources["ConsoleAuthRole"]["Properties"]
    assert resources["ConsoleUserPool"]["DeletionPolicy"] == "Retain"
    assert function["FunctionName"] == "${AWS::StackName}-claims"


def test_identity_directory_uses_conditional_exact_pool_read_permissions():
    template = _template()
    statements = template["Resources"]["ConsoleApiRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    conditional = next(statement for statement in statements
        if isinstance(statement, list) and statement[0] == "HasCognitoDirectory")
    permission = conditional[1]
    assert conditional[2] == "AWS::NoValue"
    assert permission["Sid"] == "AssignedIdentityDirectory"
    assert permission["Effect"] == "Allow"
    assert set(permission["Action"]) == {
        "cognito-idp:DescribeUserPool",
        "cognito-idp:ListIdentityProviders", "cognito-idp:ListUsersInGroup",
    }
    assert permission["Resource"] == [
        "UsesBuiltInCognito", "ConsoleUserPool.Arn",
        "arn:${AWS::Partition}:cognito-idp:${ExternalIdentityRegion}:${AWS::AccountId}:userpool/${ExternalUserPoolId}",
    ]
    assert "*" not in str(permission["Resource"])
    enabled = template["Resources"]["ConsoleApiFunction"]["Properties"]["Environment"]["Variables"]["AIGP_CONSOLE_IDENTITY_DIRECTORY_ENABLED"]
    assert enabled == ["HasCognitoDirectory", "true", "false"]
    condition = template["Conditions"]["HasCognitoDirectory"]
    assert condition[0] == ["EnableIdentityDirectory", "true"]
    assert condition[1][0] == "UsesBuiltInCognito"
    assert condition[1][1][0] == ["IdentityProviderKind", "cognito"]
    assert "ExternalUserPoolId" in str(condition[1][1][1])
    assert template["Parameters"]["EnableIdentityDirectory"]["AllowedValues"] == ["true", "false"]
    assert "cognito-idp:DescribeUserPoolClient" not in str(statements)
    verifier = next(statement for statement in statements
        if isinstance(statement, list) and statement[0] == "HasNativeReadVerifier")
    assert verifier[1] == {
        "Sid": "FixedNativeIdentityReadVerifier", "Effect": "Allow",
        "Action": "lambda:InvokeFunction", "Resource": "NativeReadVerifierFunctionArn",
    }
    assert verifier[2] == "AWS::NoValue"
    env = template["Resources"]["ConsoleApiFunction"]["Properties"]["Environment"]["Variables"]
    assert env["AIGP_CONSOLE_NATIVE_READ_VERIFIER_ARN"] == "NativeReadVerifierFunctionArn"
    assert env["AIGP_CONSOLE_NATIVE_READ_INVENTORY_DIGEST"] == "NativeReadInventoryDigest"
    assert "PairedNativeReadVerifier" in template["Rules"]


def test_current_onboarding_authority_rechecks_only_the_assigned_pool_when_enabled():
    template = _template()
    for role in ("ConsoleApiRole", "ConsoleWorkerRole"):
        statements = template["Resources"][role]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
        conditional = next(statement for statement in statements
                           if isinstance(statement, list) and statement[0] == "HasCurrentOnboardingIdentity")
        permission = conditional[1]
        assert permission["Sid"] == "CurrentOnboardingIdentity"
        assert set(permission["Action"]) == {
            "cognito-idp:AdminGetUser", "cognito-idp:AdminListGroupsForUser",
        }
        assert permission["Resource"][0] == "UsesBuiltInCognito"
        assert "*" not in str(permission["Resource"])
        assert conditional[2] == "AWS::NoValue"
    assert template["Conditions"]["HasCurrentOnboardingIdentity"][0] == "HasOnboardingFactory"


def test_durable_api_records_use_allowed_partitions_without_worker_journal_write_access():
    from types import SimpleNamespace

    from boto3.dynamodb.types import TypeDeserializer

    from aigp_console_api.contracts import EvidenceProjection, WorkerDocument, utc_now
    from aigp_console_api.control_configuration_contracts import ControlConfigurationRecord
    from aigp_console_api.providers.aws.state import dynamo_console_state
    from aigp_console_api.work import commit_records

    statements = _template()["Resources"]["ConsoleApiRole"]["Properties"]["Policies"][0][
        "PolicyDocument"
    ]["Statement"]
    write_policy = next(item for item in statements if item["Sid"] == "AuthorizedCommandWrites")
    allowed = set(write_policy["Condition"]["ForAllValues:StringEquals"]["dynamodb:LeadingKeys"])
    assert {"commands", "command-results", "validation-evidence", "resilience-overrides", "owner-control-configurations"} <= allowed
    assert not allowed & {"worker-documents", "evidence", "candidates"}
    rows = {}
    decoder = TypeDeserializer()

    class Table:
        def get_item(self, *, Key, **kwargs):
            return {"Item": rows[tuple(Key.values())]} if tuple(Key.values()) in rows else {}

        def query(self, *, KeyConditionExpression, **kwargs):
            kind = KeyConditionExpression.get_expression()["values"][1]
            return {"Items": [value for (partition, _), value in rows.items() if partition == kind]}

    class TransactionClient:
        def transact_write_items(self, *, TransactItems):
            for write in TransactItems:
                item = {key: decoder.deserialize(value) for key, value in write["Put"]["Item"].items()}
                assert item["pk"] in allowed
                rows[(item["pk"], item["sk"])] = item

    session = SimpleNamespace(
        resource=lambda *args, **kwargs: SimpleNamespace(Table=lambda name: Table()),
        client=lambda *args, **kwargs: TransactionClient(),
    )
    state = dynamo_console_state(table_name="fixture", region_name="fixture", session=session)
    command = WorkerDocument(document_ref="command:job:fixture", attributes={"operation": "fixture"})
    result = WorkerDocument(document_ref="override-result:fixture", attributes={"version": 1})
    proof = EvidenceProjection(
        evidence_ref="evidence:composition-validation:fixture", journey_ref="journey:fixture",
        category="Composition validation", outcome="passed", producer="fixture", observed_at=utc_now(),
        attributes={"valid": True},
    )
    owner_configuration = ControlConfigurationRecord(application_ref="application:fixture", capability="gateway",
        version=1, configuration={"enabled": False}, digest="sha256:" + "a" * 64,
        updated_at=utc_now(), updated_by_ref="actor:fixture")
    commit_records(state, (
        ("worker_documents", command.document_ref, command, None),
        ("worker_documents", result.document_ref, result, None),
        ("evidence", proof.evidence_ref, proof, None),
        ("control_configurations", "control-configuration:fixture", owner_configuration, None),
    ))
    assert state.worker_documents[command.document_ref] == command
    assert state.worker_documents[result.document_ref] == result
    assert set(state.worker_documents) == {command.document_ref, result.document_ref}
    assert state.evidence[proof.evidence_ref] == proof
    assert state.evidence.values() == [proof]
    assert state.control_configurations["control-configuration:fixture"] == owner_configuration
    assert rows[("owner-control-configurations", "control-configuration:fixture")]["version"] == 1
    assert state.worker_documents.partition("environment-lease:fixture") == "worker-documents"
    assert state.worker_documents.partition("preparation:fixture") == "worker-documents"
    assert state.evidence.partition("evidence:provider:fixture") == "evidence"
    # np 2026-12-09: the T-obs-2 masking receipt is an API write, so it lands in an API-writable partition.
    assert state.evidence.partition("log-masking:/aigp/platform/bedrock/model-invocations:20261209T062352Z") \
        == "validation-evidence"


def test_hardening_parameters_default_to_production_and_drive_only_data_resources():
    template = _template()
    parameters, resources = template["Parameters"], template["Resources"]
    assert template["Transform"] == ["AWS::LanguageExtensions", "AWS::Serverless-2016-10-31"]
    assert {name: parameters[name]["Default"] for name in (
        "HardeningMode", "DataDeletionPolicy", "PointInTimeRecovery", "BucketVersioning", "LogRetentionDays",
        "ApprovalIssuer", "OnboardingFactory",
    )} == {
        "HardeningMode": "production", "DataDeletionPolicy": "Retain", "PointInTimeRecovery": "true",
        "BucketVersioning": "Enabled", "LogRetentionDays": 30,
        "ApprovalIssuer": "aigp_console_api.providers.aws.reference:approval_issuer_factory", "OnboardingFactory": "",
    }
    assert 7 in parameters["LogRetentionDays"]["AllowedValues"]
    variables = resources["ConsoleApiFunction"]["Properties"]["Environment"]["Variables"]
    assert variables["AIGP_HARDENING_MODE"] == "HardeningMode"
    assert variables["AIGP_CONSOLE_APPROVAL_ISSUER"] == "ApprovalIssuer"
    for name in ("ConsoleStateTable", "ConsoleManifestBucket", "ConsoleWebBucket", "ConsoleAccessLogGroup"):
        assert resources[name]["DeletionPolicy"] == resources[name]["UpdateReplacePolicy"] == "DataDeletionPolicy"
    assert parameters["NamedDataDeletionPolicy"]["Default"] == "RetainExceptOnCreate"
    for name in ("ConsoleApiLogGroup", "ConsoleWorkerLogGroup", "ConsoleClaimsLogGroup"):
        assert resources[name]["DeletionPolicy"] == "NamedDataDeletionPolicy"
        assert resources[name]["UpdateReplacePolicy"] == "DataDeletionPolicy"
    for resource in resources.values():
        if resource["Type"] == "AWS::Logs::LogGroup":
            assert resource["Properties"]["RetentionInDays"] == "LogRetentionDays"
    assert resources["ConsoleStateTable"]["Properties"]["PointInTimeRecoverySpecification"] == {
        "PointInTimeRecoveryEnabled": "PointInTimeRecovery"}
    assert resources["ConsoleWebBucket"]["Properties"]["VersioningConfiguration"] == {"Status": "BucketVersioning"}
    # host.py pins deploy artifacts by S3 VersionId, so the manifest bucket stays versioned in every profile.
    assert resources["ConsoleManifestBucket"]["Properties"]["VersioningConfiguration"] == {"Status": "Enabled"}
    for name in ("ConsoleOnboardingCursorSecret", "ConsoleKey", "ConsoleCandidateKey", "ConsoleApprovalKey", "ConsoleUserPool"):
        assert resources[name]["DeletionPolicy"] == resources[name]["UpdateReplacePolicy"] == "Retain"
    assert "Mappings" not in template and "IsDemo" not in template["Conditions"]


def test_admin_identity_is_conditional_pool_scoped_and_has_no_group_create():
    """CON-3 (G6a): memberships and invitations on the one pool ARN; spokes stay the Controller's."""
    template = _template()
    statements = template["Resources"]["ConsoleApiRole"]["Properties"]["Policies"][0]["PolicyDocument"]["Statement"]
    admin = [statement for statement in statements if isinstance(statement, list) and statement[0] == "HasAdminIdentity"]
    identity, settings = (item[1] for item in admin)
    assert all(item[2] == "AWS::NoValue" for item in admin)
    assert identity["Sid"] == "AdminIdentityInExistingPool" and identity["Effect"] == "Allow"
    assert set(identity["Action"]) == {
        "cognito-idp:ListGroups", "cognito-idp:ListUsersInGroup", "cognito-idp:AdminGetUser",
        "cognito-idp:AdminListGroupsForUser", "cognito-idp:AdminCreateUser", "cognito-idp:AdminAddUserToGroup",
        "cognito-idp:AdminRemoveUserFromGroup", "cognito-idp:AdminUserGlobalSignOut",
    }
    assert identity["Resource"] == [
        "UsesBuiltInCognito", "ConsoleUserPool.Arn",
        "arn:${AWS::Partition}:cognito-idp:${ExternalIdentityRegion}:${AWS::AccountId}:userpool/${ExternalUserPoolId}",
    ]
    assert settings["Action"] == ["ssm:GetParameter", "ssm:GetParameterHistory", "ssm:PutParameter"]
    assert settings["Resource"] == "arn:${AWS::Partition}:ssm:${AWS::Region}:${AWS::AccountId}:parameter/aigp/${AWS::StackName}/console/settings"
    assert template["Parameters"]["EnableAdminIdentity"]["Default"] == "false"
    assert template["Conditions"]["HasAdminIdentity"][1] == "HasCognitoDirectory"
    variables = template["Resources"]["ConsoleApiFunction"]["Properties"]["Environment"]["Variables"]
    assert variables["AIGP_CONSOLE_ADMIN_IDENTITY_ENABLED"] == ["HasAdminIdentity", "true", "AWS::NoValue"]
    assert template["Resources"]["ConsoleIdentityAdminGroup"]["Properties"]["GroupName"] == "console-identity-admin"
    for forbidden in ("CreateGroup", "DeleteGroup", "UpdateUserPool", "AdminDeleteUser", "AdminDisableUser"):
        assert f"cognito-idp:{forbidden}" not in str(admin)


def test_a_schema_switch_recycles_the_console_api_containers():
    # hosted_settings caches AigpAgentsSettings per container; only a function configuration change recycles them.
    description = str(_template()["Resources"]["ConsoleApiFunction"]["Properties"]["Description"])
    assert all(f"${{{name}}}" in description for name in ("GatewayHeadSchema", "GatewayOverridesSchema", "PolicyEngineMode"))


def test_spoke_create_and_delete_write_only_partitions_the_api_role_grants():
    # np 2026-12-10: POST /v1/spokes answered 500, no PutItem on the spokes partition. Read every ConsoleApiRole
    # policy (inline and managed) and check each item SpokeService writes or deletes.
    from types import SimpleNamespace

    from aigp_console_api.providers.aws.state import dynamo_console_state

    template = _template()
    resources = template["Resources"]
    documents = [item["PolicyDocument"] for item in resources["ConsoleApiRole"]["Properties"]["Policies"]
                 if isinstance(item, dict)] + [  # _untagged leaves conditional (Fn::If) policies as lists
        resource["Properties"]["PolicyDocument"] for resource in resources.values()
        if resource["Type"] in {"AWS::IAM::ManagedPolicy", "AWS::IAM::Policy"}
        and "ConsoleApiRole" in resource["Properties"].get("Roles", [])]

    def granted(action):
        return {key for document in documents for item in document["Statement"] if isinstance(item, dict)
                if action in ([item["Action"]] if isinstance(item["Action"], str) else item["Action"])
                for key in item.get("Condition", {}).get("ForAllValues:StringEquals", {}).get("dynamodb:LeadingKeys", [])}

    state = dynamo_console_state(table_name="fixture", region_name="fixture", session=SimpleNamespace(
        resource=lambda *args, **kwargs: SimpleNamespace(Table=lambda name: None),
        client=lambda *args, **kwargs: None))
    written = {state.scopes.partition("scope:fixture"), state.spokes.partition("spoke:fixture")}
    assert written == {"spokes", "scopes"}
    assert written <= granted("dynamodb:PutItem")
    assert written <= granted("dynamodb:DeleteItem")
    # np 2026-12-12: the use-case delete removes the head, the versions and the binding plan (use_case_registry.delete).
    deleted = {state.use_cases.partition("x"), state.use_case_versions.partition("x@000001"),
               state.binding_plans.partition("x")}
    assert deleted == {"use_cases", "use-case-versions", "binding_plans"} and deleted <= granted("dynamodb:DeleteItem")
    # np 2026-12-10: POST /v1/control/releases answered 500; QualificationService._commit puts both in one transaction.
    released = {state.release_records.partition("release:fixture"), state.release_outbox.partition("release-event:fixture")}
    assert released == {"release-records", "release-outbox"}
    assert released <= granted("dynamodb:PutItem")
