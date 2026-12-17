"""Repository hygiene and compatibility-retirement controls."""

from __future__ import annotations

import hashlib
import importlib
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_retired_020_surfaces_do_not_return() -> None:
    inventory = tomllib.loads(
        (ROOT / "blueprints/release/deprecations.toml").read_text(encoding="utf-8")
    )
    retired = {entry["name"]: entry for entry in inventory["retired"]}

    runtime = importlib.import_module(retired["runtime-provider-root-reexports"]["path"])
    assert runtime.__all__ == []
    assert not hasattr(runtime, "AgentCoreRuntimeHost")

    identity = importlib.import_module(retired["identity-flat-telemetry-wrappers"]["path"])
    for symbol in retired["identity-flat-telemetry-wrappers"]["symbols"]:
        assert not hasattr(identity, symbol)

    jobs = ROOT / "sdk/delivery/src/agentic_harness_delivery/ci/jobs.py"
    assert not jobs.exists()


def test_retired_resource_sweeper_methods_do_not_return() -> None:
    inventory = tomllib.loads((ROOT / "blueprints/release/deprecations.toml").read_text(encoding="utf-8"))
    (entry,) = [item for item in inventory["retired"] if item["name"] == "unregistered-resource-sweepers"]
    module = importlib.import_module(entry["path"])
    for symbol in entry["symbols"]:
        owner, method = symbol.split(".")
        assert not hasattr(getattr(module, owner), method), symbol


def test_deprecated_route_switching_is_read_but_never_written() -> None:
    inventory = tomllib.loads((ROOT / "blueprints/release/deprecations.toml").read_text(encoding="utf-8"))
    (entry,) = [item for item in inventory["deprecated"] if item["name"] == "client-side-model-route-switching"]
    catalog = importlib.import_module(entry["path"])
    arn = "arn:aws:bedrock:us-west-2:111122223333:application-inference-profile/"
    legacy = {"model_id": "m", "region": "us-west-2", "inference_profile_arn": arn + "a",
              "source_profile_arn": arn + "s", "destination_model_arns": [arn + "d"], "use_case_ref": "u",
              "lob_ref": "l", "fallback_profile_arn": arn + "b", "switch_on": ["throttling"], "max_switches": 1}
    route = catalog.ModelRoute.model_validate(legacy)  # an old signed catalog still validates
    assert "switch_on" not in route.model_dump() and "max_switches" not in route.model_dump()
    sources = (ROOT / "sdk/runtime/src/agentic_harness/control_plane/gateway").rglob("*.py")
    assert not [path for path in sources if ".status_code = " in path.read_text(encoding="utf-8")]


def test_root_tools_placeholder_does_not_return() -> None:
    tools = ROOT / "tools"
    if tools.exists():
        assert (tools / "local_ci.py").is_file()
        # platform_planes builds docs/platform-planes.html (plan X-3); it is a docs generator, not a placeholder.
        assert {path.name for path in tools.iterdir() if path.name != "__pycache__"} == {
            "local_ci.py",
            "platform_planes",
            "check_cfn.py",
        }


def test_capability_architecture_assets_are_not_exact_root_duplicates() -> None:
    duplicates: list[str] = []
    for architecture_dir in (ROOT / "blueprints").glob("**/architecture"):
        if not architecture_dir.is_dir():
            continue
        capability = architecture_dir.parent
        for nested in architecture_dir.iterdir():
            root_copy = capability / f"architecture{nested.suffix}"
            if not root_copy.is_file() or not nested.is_file():
                continue
            if hashlib.sha256(root_copy.read_bytes()).digest() == hashlib.sha256(
                nested.read_bytes()
            ).digest():
                duplicates.append(f"{root_copy.relative_to(ROOT)} == {nested.relative_to(ROOT)}")

    assert duplicates == []
