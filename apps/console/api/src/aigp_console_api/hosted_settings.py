"""Hosted Console API settings kept outside the 4 KB Lambda environment (X-6b, X-12, CTL-4, CTL-5, CTL-9, OBS-1, CON-1, BLD-3, EXE-1).

console.yaml writes them to one SSM parameter per stack; the API reads it once at start and fills
only unset variables, so a declared environment variable still overrides it. Fail closed: a hosted
API that cannot read or parse the parameter does not start.
"""
from __future__ import annotations

import json
import os

SETTINGS = frozenset({
    "AIGP_AGENTS_GATEWAY_URL", "AIGP_AGENTS_GUARDRAIL_ID", "AIGP_AGENTS_GUARDRAIL_VERSION",
    "AIGP_SECURITY_AGENT_SPACE_ID", "AIGP_DEVOPS_AGENT_SPACE_ID",
    "AIGP_DEVOPS_AGENT_REGION", "AIGP_AGENT_REGISTRY_ARNS", "AIGP_POLICY_ENGINE", "AIGP_GUARDRAILS", "AIGP_OBSERVER_DASHBOARDS",  # CTL-5, CTL-9, OBS-1
    "AIGP_CONSOLE_REVIEWER_POOLS",  # CON-1
    "AIGP_CONSOLE_DEMO_USE_CASE",  # 12 Dec: the use case the Control delete route refuses
    "AIGP_TRY_AGENT_GATEWAY_URL", "AIGP_TRY_AGENT_TARGETS",  # BLD-3
    "AIGP_OBSERVER_CONVERSATION_LOG_PREFIXES",  # DR16 conversation view
    # #846/#849 ObserverConfig deep links (host.observer_parameters fills them from ObserverConfig's defaults)
    "AIGP_OBSERVER_CONSOLE_URL_TEMPLATE", "AIGP_OBSERVER_AGENTCORE_SESSION_FRAGMENT", "AIGP_OBSERVER_RUNTIME_ENDPOINT",
    "AIGP_HOOKUP_STATE_MACHINE_ARN", "AIGP_HOOKUP_APPROVAL_TABLE", "AIGP_HOOKUP_KIT_KEY_ARN",  # EXE-1
    "AIGP_HOOKUP_KEYS_BY_ARTIFACT_TYPE",
    "AIGP_BUILD_SOURCE_BUCKET",  # #830 Build package view: the one source bucket it reads
    "AIGP_PROVISIONING_STATE_MACHINE_ARN",  # T8.13
    "AIGP_PROVISIONING_TASK_FUNCTION", "AIGP_HOOKUP_TASK_FUNCTION",  # T10.12 model routes
    "AIGP_GATEWAY_OPERATOR_STATE_MACHINE_ARN",  # T10.13 gateway_operator_routes
    "AIGP_CONSOLE_CATALOG_KEY_ARNS",  # KMS-4: the platform key, the only key a catalog may name
    "AIGP_GATEWAY_OVERRIDES_SCHEMA",  # v2 once every interceptor reads budget caps (console.yaml GatewayOverridesSchema)
    # DR24 A1: the approved-configuration pin profile (platform_onboarding.pinned_values; the pause forbid path).
    "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_APPLICATION", "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_ENVIRONMENT",
    "AIGP_CONSOLE_ONBOARDING_CONFIGURATION_PROFILE",
})
# T10.4: read from the verified hub head now; a parameter from before the next Console up may still hold them (ignored).
RETIRED_SETTINGS = frozenset({"AIGP_AGENTS_EVALUATIONS", "AIGP_IAM_ANALYSIS", "AIGP_ONBOARDING_WINDOW_HOURS"})
# Stored as a JSON object, not a string: CloudFormation !Sub cannot escape JSON into a JSON string.
JSON_SETTINGS = frozenset({"AIGP_CONSOLE_REVIEWER_POOLS", "AIGP_TRY_AGENT_TARGETS", "AIGP_HOOKUP_KEYS_BY_ARTIFACT_TYPE"})
API_SUFFIX = "-api"  # console.yaml names the API function "${AWS::StackName}-api"


def parameter_name(function_name: str) -> str:
    """The SSM parameter of the function's helper-agent settings."""
    return f"/aigp/console/{function_name.removesuffix(API_SUFFIX)}/agents"


def apply_hosted_settings(environ=None, client=None) -> None:
    """Load the hosted helper-agent settings into the environment of the API function."""
    environ = os.environ if environ is None else environ
    function = environ.get("AWS_LAMBDA_FUNCTION_NAME", "")
    if not function.endswith(API_SUFFIX) or not environ.get("AIGP_CONSOLE_STATE_TABLE"):
        return  # local development and the other Console functions read no agent settings
    name = parameter_name(function)
    if client is None:
        import boto3

        from agentic_harness.shared.aws import sdk_config

        client = boto3.client("ssm", region_name=environ["AWS_REGION"],
                              config=sdk_config(connect_timeout=3, read_timeout=5, max_attempts=2))
    values = json.loads(client.get_parameter(Name=name)["Parameter"]["Value"])
    if isinstance(values, dict):
        values = {key: value for key, value in values.items() if key not in RETIRED_SETTINGS}
    if not isinstance(values, dict) or set(values) != SETTINGS or not all(
            isinstance(v, str) or (k in JSON_SETTINGS and isinstance(v, dict)) for k, v in values.items()):
        raise RuntimeError(f"{name} must hold exactly {sorted(SETTINGS)} as strings ({sorted(JSON_SETTINGS)} as objects)")
    for key, value in values.items():
        if value:
            environ.setdefault(key, value if isinstance(value, str) else json.dumps(value, separators=(",", ":")))


__all__ = ["SETTINGS", "apply_hosted_settings", "parameter_name"]
