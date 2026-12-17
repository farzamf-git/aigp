"""Gate: every setting a Console Lambda handler requires is provided before deploy (handler requirements).

Each console.yaml function's handler module declares what it needs: ``REQUIRED_ENVIRONMENT`` when it has one, else
its literal ``environ["AIGP_..."]`` reads. Each must be set unconditionally by the template (or, for the API, by the
hosted-settings parameter), and a parameter it comes from must have a non-empty default or be supplied by host.py up
for np (np.toml, hardening.toml, the bundle edition). The outbox ran with an empty AIGP_CONTROL_HUB_SCOPE_REF because
nothing supplied ControlHubScopeRef (live 2026-11-11).
"""
import importlib
import importlib.util
import inspect
import re
from pathlib import Path

import pytest
import yaml

from aigp_console_api import hosted_settings

ROOT = Path(__file__).resolve().parents[4]
spec = importlib.util.spec_from_file_location("handler_requirements_host", ROOT / "apps/console/infra/tools/host.py")
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)
TEMPLATE = yaml.load((ROOT / "apps/console/infra/templates/console.yaml").read_text(encoding="utf-8"),
                     Loader=host.CfnLoader)
NP = host.environments().load("np")
FUNCTIONS = {name: body["Properties"] for name, body in TEMPLATE["Resources"].items()
             if body["Type"] in {"AWS::Serverless::Function", "AWS::Lambda::Function"}}
READ = re.compile(r"""environ\[\s*["'](AIGP_\w+)["']\s*\]""")
NO_VALUE = {"Ref": "AWS::NoValue"}
# The parameters Hosting.plan sets itself (the artifact, the revision, the callback); checked against its source below.
PLAN_PARAMETERS = ("StageName", "LambdaArtifactBucket", "LambdaArtifactKey", "LambdaArtifactVersion", "SourceRevision",
                   "ReferenceStackName", "AigpEnvironment", "CallbackOrigin", "PermissionsBoundaryArn")


def supplied_by_up():
    """The console.yaml parameters host.py up sets for np beyond the template defaults."""
    return {*NP.get("platform", {}), *NP.get("platform_from_outputs", {}), *NP.get("identity", {}),
            *NP.get("identity_from_ssm", {}), *host.hardening_parameters(TEMPLATE),
            *host.agent_model_parameters(TEMPLATE), *host.observer_parameters(TEMPLATE), *host.CONSOLE_EDITION_PARAMETERS,
            *host.AUTHORIZATION_PARAMETERS, *PLAN_PARAMETERS}


def requirements(handler):
    """The environment variable names a Lambda handler's module declares it needs."""
    module = importlib.import_module(handler.rpartition(".")[0])
    declared = getattr(module, "REQUIRED_ENVIRONMENT", None)
    if declared is not None:
        return set(declared.values() if isinstance(declared, dict) else declared)
    return set(READ.findall(Path(module.__file__).read_text(encoding="utf-8")))


def gaps(value, supplied):
    """Why a template value can be empty or absent; [] when it is always provided."""
    if value == NO_VALUE:
        return ["absent on one condition branch"]
    if isinstance(value, dict) and set(value) == {"Fn::If"}:
        _name, accepted, rejected = value["Fn::If"]
        return gaps(accepted, supplied) + gaps(rejected, supplied)
    if isinstance(value, dict) and set(value) == {"Ref"} and value["Ref"] in TEMPLATE["Parameters"]:
        name = value["Ref"]
        if str(TEMPLATE["Parameters"][name].get("Default", "")) or name in supplied:
            return []
        return [f"parameter {name} defaults to empty and host.py up does not supply it"]
    return [] if value != "" else ["an empty literal"]


CASES = [(name, env) for name, properties in FUNCTIONS.items() for env in sorted(requirements(properties["Handler"]))]


def test_every_console_handler_is_checked():
    assert {name for name, _ in CASES} >= {"ControlBundleOutboxFunction"}
    source = inspect.getsource(host.Hosting.plan)
    assert all(f"'{name}'" in source for name in PLAN_PARAMETERS)


@pytest.mark.parametrize(("function", "env"), CASES)
def test_handler_requirement_is_provided(function, env):
    variables = (FUNCTIONS[function].get("Environment") or {}).get("Variables") or {}
    if env not in variables:
        assert function == "ConsoleApiFunction" and env in hosted_settings.SETTINGS, \
            f"{function} requires {env}; console.yaml does not set it"
        return
    assert not gaps(variables[env], supplied_by_up()), f"{function} requires {env}: {gaps(variables[env], supplied_by_up())}"


def test_hub_scope_comes_from_the_hub_file():
    assert NP["platform"]["ControlHubScopeRef"] == "hub:scope_ref"
    assert host.platform_values({"platform": {"ControlHubScopeRef": "hub:scope_ref"},
                                 "np_acceptance": NP["np_acceptance"]}) == {
        "ControlHubScopeRef": host.hub_catalog(NP)["scope_ref"]}


def test_the_outbox_reads_the_interceptors_approved_configuration_pin_from_its_one_profile():
    # live 2026-11-12: the Console had no OnboardingConfiguration*, so the outbox never advanced the Gateway head.
    # DR24 A1: no copy of the pin; the outbox and the interceptors read the foundation's pin profile at run time.
    sources = NP["platform_from_outputs"]
    assert not any(name.startswith("GatewayHeadConfiguration") for name in sources)
    assert {sources[f"GatewayApprovedConfiguration{field}Id"] for field in ("Environment", "Profile")} == {
        f"aigp-np-gw-foundation/GatewayApprovedConfiguration{field}Id" for field in ("Environment", "Profile")}
    variables = FUNCTIONS["ControlBundleOutboxFunction"]["Environment"]["Variables"]
    assert "AIGP_CONSOLE_ONBOARDING_CONFIGURATION" not in variables
    assert {f"AIGP_CONSOLE_ONBOARDING_CONFIGURATION_{field}" for field in ("APPLICATION", "ENVIRONMENT", "PROFILE")} \
        <= variables.keys()
