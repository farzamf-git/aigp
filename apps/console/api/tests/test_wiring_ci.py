"""CI placement of the control-delivery and agentcore-wiring stages (wiring_preflight.py): what the repository alone
proves, before any deploy. The live hops are in test_wiring_preflight.py.

Control delivery broke four times on 2026-11-12: an empty ControlHubScopeRef (#343), an IAM application ARN (#345), a
validator AppConfig refuses as draft-04 (#358) and an approved-configuration setting the outbox read two imports away
from its handler (#359). Each case below would have failed on that commit.
"""
import importlib.util
import json
import sys
from pathlib import Path

import jsonschema
import pytest
import yaml

from aigp_console_api import hosted_settings

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "apps/console/infra/tools"


def _tool(name):
    spec = importlib.util.spec_from_file_location(f"wiring_ci_{name}", TOOLS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


host = _tool("host")
handler_environment = _tool("handler_environment")
deploy_preflight = _tool("deploy_preflight")
NP = host.environments().load("np")
TEMPLATES = ROOT / "apps/console/infra/templates"


def load(name):
    """Load a Console template with CloudFormation tags."""
    return yaml.load((TEMPLATES / name).read_text(encoding="utf-8"), Loader=host.CfnLoader)


# Names a handler reads with a default or only on a path it does not take in np: unset on purpose, with the reason.
OPTIONAL = {
    "AIGP_GATEWAY_APPCONFIG_POLL_SECONDS": "override_reader defaults to 10 s (5 to 15 allowed)",
    "AIGP_GATEWAY_OBSERVATION_QUEUE_URL": "only the response interceptor sends after-answer observations",
    "AIGP_CREATE_TIME_ONLY_FILE": "a local override of the packaged create-time-only list",
    "AIGP_CONSOLE_CORS_ORIGINS": "local development only; CloudFront serves the API same-origin",
    "AIGP_CONSOLE_HITL_CANCELLER": "an optional extension",
    "AIGP_CONSOLE_HITL_RESOLVER": "an optional extension",
    "AIGP_CONSOLE_IDENTITY_DIRECTORY_FACTORY": "an optional extension",
    "AIGP_CONSOLE_ASSET_CATALOGUE_FACTORY": "an optional extension",
    "AIGP_CONSOLE_MARKETPLACE_VERIFIER_FACTORY": "an optional extension",
    "AIGP_CONSOLE_ONBOARDING_CURSOR_KEY": "the cursor secret AIGP_CONSOLE_ONBOARDING_CURSOR_SECRET is the hosted one",
    "AIGP_CONSOLE_ONBOARDING_TABLE": "falls back to AIGP_CONSOLE_STATE_TABLE",
    "AIGP_OBSERVER_DASHBOARD_PREFIX": "ObserverConfig default",
    "AIGP_OBSERVER_LOB_TAG": "ObserverConfig default",
    "AIGP_OBSERVER_LOG_GROUP_TAG": "ObserverConfig default",
    "AIGP_OBSERVER_MAX_ROWS": "ObserverConfig default",
    "AIGP_OBSERVER_METRIC_NAMESPACE": "ObserverConfig default",
    "AIGP_OBSERVER_REGION": "falls back to AWS_REGION",
}
CONSOLE = "console.yaml"
# The Console API and worker gate most features on a condition (a factory, a Gateway head): there a reached name must
# be set or optional, and the names they require non-empty are test_handler_requirements.py's (their declared ones).
FEATURE_GATED = {"ConsoleApiFunction", "ConsoleWorkerFunction"}
# The np stack step that deploys each other template: its parameters must all be supplied, non-empty.
STEP_TEMPLATES = {"shared-interceptors.yaml": "np-gw-interceptors", "hookup-flow.yaml": "np-hookup",
                  "hookup-test-call.yaml": "np-test-call"}


def supplied(template_name, template):
    """The parameters np supplies a non-empty value for (beyond non-empty template defaults)."""
    if template_name == CONSOLE:
        return {*NP.get("platform", {}), *NP.get("platform_from_outputs", {}), *NP.get("identity", {}),
                *NP.get("identity_from_ssm", {}), *host.hardening_parameters(template),
                *host.agent_model_parameters(template), *host.observer_parameters(template), *host.CONSOLE_EDITION_PARAMETERS,
                *host.AUTHORIZATION_PARAMETERS, "StageName", "LambdaArtifactBucket", "LambdaArtifactKey",
                "LambdaArtifactVersion", "SourceRevision", "ReferenceStackName", "AigpEnvironment", "CallbackOrigin",
                "PermissionsBoundaryArn"}
    step = NP["stack_steps"][STEP_TEMPLATES[template_name]]
    declared = template.get("Parameters", {})
    gateway = host.gateway_parameters(NP, "boundary", "pool").get(step["stack"], {})
    literal = {key for key, value in {**gateway, **step.get("parameters", {})}.items() if str(value)}
    return (literal | {*step.get("from_hub", {}), *step.get("from_outputs", {}), *step.get("from_ssm", {}),
                       *step.get("receipt", ()), *(set(step.get("inputs", ())) - set(step.get("optional_inputs", ())))}
            | ({"SourceRevision"} & set(declared)) | ({"StageStackPrefix", "VersionInputsSha256"} & set(declared))
            | (host.EDITION_PARAMETERS & set(declared)))


def gaps(value, template, names):
    """Why a template value can be empty or absent in np; [] when it is always provided."""
    if value == {"Ref": "AWS::NoValue"}:
        return ["absent on one condition branch"]
    if isinstance(value, dict) and set(value) == {"Fn::If"}:
        name, accepted, rejected = value["Fn::If"]
        # np's supplied parameters are non-empty: a condition on them is decided; any other takes both branches
        env = deploy_preflight.environment(template, {key: "np-supplied" for key in names}, account=NP["account"],
                                           region=NP["region"], stack="np")
        chosen = deploy_preflight.condition(name, env, template)
        branches = (accepted, rejected) if chosen is None else ((accepted,) if chosen else (rejected,))
        return [gap for branch in branches for gap in gaps(branch, template, names)]
    if isinstance(value, dict) and set(value) == {"Ref"} and value["Ref"] in template.get("Parameters", {}):
        name = value["Ref"]
        default = str(template["Parameters"][name].get("Default", ""))
        return [] if default or name in names else [f"parameter {name} defaults to empty and np does not supply it"]
    return [] if value != "" else ["an empty literal"]


def functions():
    """Yield every Lambda function in the Console and step templates."""
    for name in (CONSOLE, *STEP_TEMPLATES):
        template = load(name)
        for logical, body in template["Resources"].items():
            if body["Type"] in {"AWS::Serverless::Function", "AWS::Lambda::Function"}:
                yield name, template, logical, body["Properties"]


CASES = [(name, logical) for name, _, logical, _ in functions()]


def test_every_template_function_is_checked():
    assert {logical for _, logical in CASES} >= {"ControlBundleOutboxFunction", "RequestFunction", "ResponseFunction",
                                                 "ReconcileFunction", "ObservationFunction", "TaskFunction",
                                                 "TestCallFunction"}


@pytest.mark.parametrize(("template_name", "logical"), CASES)
def test_handler_environment_is_complete(template_name, logical):
    """Every AIGP_* name the handler reaches (imports, helpers, tuples, prefixes) is set, non-empty in np."""
    template, properties = next((t, p) for n, t, lid, p in functions() if (n, lid) == (template_name, logical))
    variables = (properties.get("Environment") or {}).get("Variables") or {}
    found = handler_environment.reads(properties["Handler"], inline=(properties.get("Code") or {}).get("ZipFile"))
    names = supplied(template_name, template)
    problems = []
    for env, where in sorted(found.names.items()):
        if env in variables:
            if logical in FEATURE_GATED:
                continue
            problems += [f"{env} ({where}): {gap}" for gap in gaps(variables[env], template, names)]
        elif env in OPTIONAL or (logical == "ConsoleApiFunction" and env in hosted_settings.SETTINGS | hosted_settings.RETIRED_SETTINGS):  # retired: dropped, not read
            continue
        else:
            problems.append(f"{env} is read by {where} and {template_name} {logical} does not set it")
    for prefix, where in sorted(found.prefixes.items()):
        # the compact form (one value, newline-joined) is the prefix without its trailing underscore
        if not any(env.startswith(prefix) or env == prefix.rstrip("_") for env in variables):
            problems.append(f"{prefix}* is read by {where} and {template_name} {logical} sets no such name")
    assert not problems, "\n".join(problems)


def test_the_reach_finds_the_indirect_read_of_359():
    # the outbox reads the approved configuration through platform_onboarding.load_configuration, not its module
    found = handler_environment.reads("aigp_console_api.providers.aws.control_bundle_outbox.handler")
    assert "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_" in found.prefixes
    assert "platform_onboarding" in found.prefixes["AIGP_CONSOLE_ONBOARDING_CONFIGURATION_"]


def test_the_reach_follows_tuples_helpers_and_prefixes():
    handler_environment._self_check()


def appconfig_validators():
    """Yield every AppConfig configuration profile in the planned templates."""
    for path in sorted(TEMPLATES.glob("*.yaml")):
        template = host.load_planned_template(path)  # as planned: T9.2 validators render from the readers' models
        for logical, body in (template.get("Resources") or {}).items():
            if body.get("Type") == "AWS::AppConfig::ConfigurationProfile":
                for validator in (body.get("Properties") or {}).get("Validators") or ():
                    yield path.name, logical, validator


def test_every_appconfig_validator_is_valid_draft_04():
    # AppConfig builds a JSON_SCHEMA validator as draft-04: a schema invalid there refuses every deployment (#358)
    found = list(appconfig_validators())
    assert found, "no AppConfig validator found; the check would prove nothing"
    for name, logical, validator in found:
        if validator["Type"] == "JSON_SCHEMA":
            content = validator["Content"]
            assert isinstance(content, str), f"{name} {logical}: a validator must be a literal schema to be checked"
            jsonschema.Draft4Validator.check_schema(json.loads(content))


def test_the_outbox_hub_scope_ref_resolves_non_empty():
    # #343: the outbox fails closed on every head with an empty ControlHubScopeRef
    resolved = host.platform_values(NP)["ControlHubScopeRef"]
    assert isinstance(resolved, str) and resolved.strip(), "ControlHubScopeRef resolves empty for np"


def test_the_outbox_and_the_interceptors_read_one_gateway_head():
    # both name the foundation's AppConfig application, head environment and head profile (one owner)
    console, step = NP["platform_from_outputs"], NP["stack_steps"]["np-gw-interceptors"]["from_outputs"]
    assert console["GatewayAppConfigApplicationId"] == step["AppConfigApplicationId"]
    assert console["GatewayHeadEnvironmentId"] == step["HeadEnvironmentId"]
    assert console["GatewayHeadProfileId"] == step["HeadProfileId"]
    assert console["GatewayOverridesEnvironmentId"] == step["OverridesEnvironmentId"]
    assert console["GatewayOverridesProfileId"] == step["OverridesProfileId"]


def test_the_outbox_stream_mapping_filters_the_head_and_the_table_streams_it():
    template = load(CONSOLE)
    event = template["Resources"]["ControlBundleOutboxFunction"]["Properties"]["Events"]["HeadStream"]["Properties"]
    patterns = [item["Pattern"] for item in event["FilterCriteria"]["Filters"]]
    assert any(json.loads(item)["dynamodb"]["NewImage"]["pk"]["S"] == ["control-bundle-head"] for item in patterns)
    table = template["Resources"]["ConsoleStateTable"]["Properties"]["StreamSpecification"]
    assert table["StreamViewType"] in {"NEW_IMAGE", "NEW_AND_OLD_IMAGES"}


# --- agentcore-wiring, CI placement ------------------------------------------------------------------------------

def resource_server_scopes():
    """The resource server scopes the np identity stack creates."""
    identity = host.load_planned_template(TEMPLATES / "shared-identity.yaml")["Resources"]["ResourceServer"]["Properties"]
    with_invoke, without = identity["Scopes"]["Fn::If"][1:]
    chosen = with_invoke if NP["identity_stack"].get("GatewayInvokeScope") == "true" else without
    return {f"{NP['identity_stack']['ResourceServerIdentifier']}/{item['ScopeName']}" for item in chosen}


def test_the_gateway_scopes_are_scopes_of_the_np_resource_server():
    required = {host.platform_scope(NP, "invoke"), host.platform_scope(NP, "console")}
    assert required <= resource_server_scopes(), f"{required - resource_server_scopes()} are not pool scopes"
    assert NP["identity"]["RequiredOAuthScope"] in resource_server_scopes()


def test_the_identity_stack_outputs_the_gateway_clients_and_scope():
    outputs = load("shared-identity.yaml")["Outputs"]
    assert {"ClientId", "AgentClientId", "AgentGatewayScope", "AgentCredentialProviderName"} <= set(outputs)


def test_the_agent_client_asks_for_the_gateway_scope():
    agent = next(body["Properties"] for body in load("shared-identity.yaml")["Resources"].values()
                 if body.get("Type") == "AWS::Cognito::UserPoolClient"
                 and "client_credentials" in (body["Properties"].get("AllowedOAuthFlows") or ()))
    scopes = [item["Fn::Sub"].replace("${ResourceServerIdentifier}", NP["identity_stack"]["ResourceServerIdentifier"])
              if isinstance(item, dict) else item for item in agent["AllowedOAuthScopes"]]
    assert host.platform_scope(NP, "invoke") in scopes


def test_the_gateway_authorizer_is_custom_jwt_on_the_shared_pool():
    gateway = next(body["Properties"] for body in load("shared-services.yaml")["Resources"].values()
                   if body.get("Type") == "AWS::BedrockAgentCore::Gateway")
    assert gateway["AuthorizerType"] == "CUSTOM_JWT"
    assert "${UserPoolId}" in gateway["AuthorizerConfiguration"]["CustomJWTAuthorizer"]["DiscoveryUrl"]["Fn::Sub"]


def test_the_gateway_profiles_validate_with_the_readers_schema():
    # T9.2: AppConfig refuses at StartDeployment the overrides document the reader would refuse
    from pydantic import ValidationError

    from aigp_console_api.providers.aws.override_reader import GatewayOverrides
    resources = host.load_planned_template(TEMPLATES / "shared-services.yaml")["Resources"]
    head, overrides = (resources[name]["Properties"]["Validators"][0]
                       for name in ("GatewayHeadProfile", "GatewayOverridesProfile"))
    assert head["Type"] == overrides["Type"] == "JSON_SCHEMA" and len(head["Content"]) <= 32768  # AppConfig's limit
    schema = jsonschema.Draft4Validator(json.loads(overrides["Content"]))
    initial = json.loads(resources["GatewayOverridesInitial"]["Properties"]["Content"])
    assert not list(schema.iter_errors(initial))
    unknown = {**initial, "extra": 1}
    with pytest.raises(ValidationError):
        GatewayOverrides.model_validate(unknown)
    assert list(schema.iter_errors(unknown))
