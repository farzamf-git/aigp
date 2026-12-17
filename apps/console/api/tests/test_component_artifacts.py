"""DR24 A6: one Lambda artifact per component; a Console-only change leaves the component digests unchanged."""
import csv
import importlib.util
import io
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location("component_bundle", ROOT / "apps/console/infra/tools/build_bundle.py")
builder = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(builder)
SOURCE = ROOT / "apps/console/api/src"
DIST_INFO = "aigp_console_api-0.4.0.dist-info"


def installed(tmp_path):
    """A Lambda target as build() archives it: the Console package with the data files build() copies into it (the
    tag policy hookup_lambda reads at import, the kit guard, the lists), its RECORD and one dependency."""
    target = tmp_path / "lambda"
    shutil.copytree(SOURCE / "aigp_console_api", target / "aigp_console_api",
                    ignore=shutil.ignore_patterns("__pycache__"))
    builder.add_create_time_only(target)
    builder.add_hardening_profile(target)
    (target / "dependency.py").write_text("VALUE = 1\n")
    (target / DIST_INFO).mkdir()
    (target / DIST_INFO / "METADATA").write_text("Name: aigp-console-api\nVersion: 0.4.0\n")
    record(target)
    return target


def record(target):
    """Build the wheel RECORD text for the files under the target folder."""
    rows = [[path.relative_to(target).as_posix(), builder.record_hash(path.read_bytes()), str(path.stat().st_size)]
            for path in sorted((target / "aigp_console_api").rglob("*")) if path.is_file()]
    output = io.StringIO()
    csv.writer(output, lineterminator="\n").writerows([*rows, [f"{DIST_INFO}/RECORD", "", ""]])
    (target / DIST_INFO / "RECORD").write_text(output.getvalue())


def build(target, output):
    """Write the Lambda and component archives and return their digests."""
    output.mkdir()
    builder.write_lambda_archive(target, output / "console-lambda.zip")
    artifacts = builder.write_component_archives(target, output)
    return {"console-lambda": builder.digest(output / "console-lambda.zip"),
            **{name: item["sha256"] for name, item in artifacts.items()}}


def test_each_component_is_reproducible_and_a_console_only_change_leaves_it_unchanged(tmp_path):
    target = installed(tmp_path)
    first = build(target, tmp_path / "one")
    assert build(target, tmp_path / "two") == first  # the same tree gives the same bytes
    console_only = target / "aigp_console_api/main.py"
    console_only.write_text(console_only.read_text() + "\n# a Console-only change\n")
    record(target)
    after = build(target, tmp_path / "three")
    assert after["console-lambda"] != first["console-lambda"]
    assert {name: after[name] for name in builder.COMPONENT_ARTIFACTS} == {
        name: first[name] for name in builder.COMPONENT_ARTIFACTS}
    interceptor = target / "aigp_console_api/providers/aws/shared_gateway.py"
    interceptor.write_text(interceptor.read_text() + "\n# an interceptor change\n")
    record(target)
    rolled = build(target, tmp_path / "four")
    assert rolled["gateway-interceptors"] != after["gateway-interceptors"]
    assert rolled["hookup-task"] == after["hookup-task"]


def test_a_component_zip_keeps_its_dependencies_and_a_record_of_only_its_files(tmp_path):
    target = installed(tmp_path)
    build(target, tmp_path / "out")
    with zipfile.ZipFile(tmp_path / "out" / "gateway-interceptors.zip") as archive:
        names = set(archive.namelist())
        rows = list(csv.reader(archive.read(f"{DIST_INFO}/RECORD").decode().splitlines()))
    assert {"dependency.py", f"{DIST_INFO}/METADATA", "aigp_console_api/providers/aws/shared_gateway.py",
            "aigp_console_api/pause_state.schema.json"} <= names
    assert "aigp_console_api/main.py" not in names and "aigp_console_api/aigp_agents/agents/assistant.toml" not in names
    assert {row[0] for row in rows} <= names


def test_a_missing_handler_module_fails_the_build(tmp_path):
    with pytest.raises(ValueError, match="handler module is not in the installed package"):
        builder.module_closure(SOURCE, ("aigp_console_api.not_a_module",))


@pytest.mark.parametrize("component", sorted(builder.COMPONENT_ARTIFACTS))
def test_each_component_handler_imports_from_its_own_files_only(tmp_path, component):
    """The pruned package imports its handler modules (no module the closure missed); dependencies come from here."""
    handlers = builder.COMPONENT_ARTIFACTS[component]
    pruned = tmp_path / "pruned"
    for name, content in builder.component_entries(installed(tmp_path), handlers).items():
        if name.startswith("aigp_console_api/"):
            (pruned / name).parent.mkdir(parents=True, exist_ok=True)
            (pruned / name).write_bytes(content)
    code = (f"import sys; sys.path.insert(0, {str(pruned)!r}); import importlib\n"
            f"for name in {list(handlers)!r}:\n"
            f"    assert importlib.import_module(name).__file__.startswith({str(pruned)!r})\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path, check=False)
    assert result.returncode == 0, result.stderr[-2000:]


def coded_handlers():
    """(artifact, module, attribute) of every Lambda Handler in each artifact-coded np.toml step's template."""
    import yaml

    spec = importlib.util.spec_from_file_location("component_hosting", ROOT / "apps/console/infra/tools/host.py")
    hosting = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = hosting
    spec.loader.exec_module(hosting)
    found = []
    for step in hosting.environment_config("np")["stack_steps"].values():
        artifact = hosting.artifact_coded(step)
        if artifact not in builder.COMPONENT_ARTIFACTS:
            continue
        template = yaml.load((ROOT / step["template"]).read_text(), Loader=hosting.CfnLoader)
        for logical in hosting.artifact_functions(template):
            module, _, attribute = template["Resources"][logical]["Properties"]["Handler"].rpartition(".")
            found.append((artifact, module, attribute))
    return found


HANDLERS = coded_handlers()


def test_every_coded_template_handler_belongs_to_its_artifact():
    """A new Lambda in a new module fails here, not at invoke time: its module must be a COMPONENT_ARTIFACTS root."""
    assert {artifact for artifact, _, _ in HANDLERS} == set(builder.COMPONENT_ARTIFACTS)
    interceptors, hookup = "aigp_console_api.providers.aws.shared_gateway", "aigp_console_api.onboarding.hookup_lambda"
    assert sorted(HANDLERS) == sorted([  # each coded Lambda Handler by artifact; a new Lambda is added here on purpose
        *(("gateway-interceptors", interceptors, name)
          for name in ("request_handler", "response_handler", "observation_handler", "reconciliation_handler")),
        *(("hookup-task", hookup, name) for name in ("handler", "test_call_handler", "rate_limit_handler")),
        ("hookup-task", "aigp_console_api.onboarding.provisioning_lambda", "handler"),
        ("hookup-task", "aigp_console_api.onboarding.gateway_operator", "handler"),  # T10.13 GatewayOperatorTaskFunction
    ])
    for artifact, module, _ in HANDLERS:
        assert module in builder.COMPONENT_ARTIFACTS[artifact], (artifact, module)


@pytest.mark.parametrize("component", sorted(builder.COMPONENT_ARTIFACTS))
def test_each_template_handler_is_callable_in_its_pruned_tree(tmp_path, component):
    pruned = tmp_path / "pruned"
    for name, content in builder.component_entries(installed(tmp_path), builder.COMPONENT_ARTIFACTS[component]).items():
        if name.startswith("aigp_console_api/"):
            (pruned / name).parent.mkdir(parents=True, exist_ok=True)
            (pruned / name).write_bytes(content)
    targets = [(module, attribute) for artifact, module, attribute in HANDLERS if artifact == component]
    code = (f"import sys; sys.path.insert(0, {str(pruned)!r}); import importlib\n"
            f"for module, attribute in {targets!r}:\n"
            f"    loaded = importlib.import_module(module)\n"
            f"    assert loaded.__file__.startswith({str(pruned)!r}) and callable(getattr(loaded, attribute))\n")
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=tmp_path, check=False)
    assert targets and result.returncode == 0, result.stderr[-2000:]


def test_the_interceptor_zip_carries_the_pinned_gateway_head_reader():
    """DR24 A5: the interceptors read the v2 head (override_reader) and load the pin it names (platform_onboarding)."""
    found = builder.module_closure(SOURCE, builder.COMPONENT_ARTIFACTS["gateway-interceptors"])
    assert {"aigp_console_api.providers.aws.override_reader",
            "aigp_console_api.providers.aws.platform_onboarding"} <= set(found)


@pytest.mark.parametrize("component", sorted(builder.COMPONENT_ARTIFACTS))
def test_a_tag_policy_change_moves_the_component_zip_and_its_freshness_paths(tmp_path, component):
    """add_create_time_only copies tag-policy.json into onboarding/, which each component zip keeps, so the builder's
    freshness paths count it: a tag-policy commit makes a rebuild produce a new artifact."""
    target = installed(tmp_path)
    before = builder.component_entries(target, builder.COMPONENT_ARTIFACTS[component])
    assert builder.TAG_POLICY_TARGET.as_posix() in before
    (target / builder.TAG_POLICY_TARGET).write_text('{"changed": true}\n')
    record(target)
    after = builder.component_entries(target, builder.COMPONENT_ARTIFACTS[component])
    assert after[builder.TAG_POLICY_TARGET.as_posix()] != before[builder.TAG_POLICY_TARGET.as_posix()]
    assert "apps/console/infra/guard/tag-policy.json" in builder.component_source_paths()[component]
