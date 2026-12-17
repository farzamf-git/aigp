"""EXE-1: the Console Lambda zip ships the create-time-only list where the hook-up flow reads it."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SPEC = importlib.util.spec_from_file_location("create_time_only_builder", ROOT / "apps/console/infra/tools/build_bundle.py")
BUILDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(BUILDER)


def test_lambda_zip_ships_the_list_and_the_hook_up_flow_resolves_it(tmp_path):
    # In Lambda, parents[4] of hookup_flow.py is "/", so the list must sit next to the module.
    target = tmp_path / "installation"
    shutil.copytree(ROOT / "apps/console/api/src/aigp_console_api", target / "aigp_console_api",
                    ignore=shutil.ignore_patterns("__pycache__"))
    BUILDER.add_create_time_only(target)
    archive = tmp_path / "console-lambda.zip"
    BUILDER.write_lambda_archive(target, archive)
    task = tmp_path / "var/task"
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.read(str(BUILDER.CREATE_TIME_ONLY_TARGET)) == BUILDER.CREATE_TIME_ONLY_SOURCE.read_bytes()
        # AIGP's one kit guard file, the rules the flow's preflight requires a kit to have passed.
        assert bundle.read(str(BUILDER.KIT_GUARD_TARGET)) == BUILDER.KIT_GUARD_SOURCE.read_bytes()
        # DR32: the model limits the Console's catalog activation checks (catalog_validation).
        assert bundle.read(str(BUILDER.MODEL_LIMITS_TARGET)) == BUILDER.MODEL_LIMITS_SOURCE.read_bytes()
        # T9.10: the owner registry the Console's one read route serves (value_owner_routes).
        assert bundle.read(str(BUILDER.VALUE_OWNERS_TARGET)) == BUILDER.VALUE_OWNERS_SOURCE.read_bytes()
        bundle.extractall(task)
    probe = ("import sys; sys.path.insert(0, sys.argv[1]); from aigp_console_api.onboarding import hookup_flow as h; "
             "print(h.CREATE_TIME_ONLY_FILE); assert h.load_create_time_only()['properties']; "
             "assert h.KIT_GUARD_FILE.parent == h.CREATE_TIME_ONLY_FILE.parent and h.kit_guard_rules(); "
             "from aigp_console_api import catalog_validation as c; "
             "assert c.MODEL_LIMITS_FILE == c._BUNDLED_MODEL_LIMITS and c.MODEL_LIMITS_FILE.is_file(); "
             "from aigp_console_api import value_owner_routes as v; assert v.VALUE_OWNERS_FILE == v._BUNDLED and v.value_owners()")
    environment = {key: value for key, value in os.environ.items() if key != "AIGP_CREATE_TIME_ONLY_FILE"}
    result = subprocess.run([sys.executable, "-c", probe, str(task)], capture_output=True, text=True,
                            env=environment, check=False)
    assert result.returncode == 0, result.stderr
    assert Path(result.stdout.strip()) == (task / BUILDER.CREATE_TIME_ONLY_TARGET).resolve()


def test_the_copy_refuses_an_installation_without_the_console_package(tmp_path):
    with pytest.raises(ValueError, match="onboarding module"):
        BUILDER.add_create_time_only(tmp_path)


def test_the_build_adds_the_list_before_it_writes_the_zip():
    source = (ROOT / "apps/console/infra/tools/build_bundle.py").read_text(encoding="utf-8")
    assert source.index("add_create_time_only(target)") < source.index("write_lambda_archive(target, archive)")
