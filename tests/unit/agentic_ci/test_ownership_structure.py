"""Ownership and compatibility checks for the refactored CI capability."""

from __future__ import annotations

import importlib
import subprocess
import sys

import agentic_harness_delivery.ci
from agentic_harness_delivery.ci.contracts import CheckEvidence as OwnedCheckEvidence
from agentic_harness_delivery.ci.evidence import render_suite_json as owned_render_suite_json
from agentic_harness_delivery.ci.execution.models import CommandExecution as OwnedCommandExecution
from agentic_harness_delivery.ci.gates import run_gate as owned_run_gate
from agentic_harness_delivery.ci.integrations.git import (
    changed_python_paths as owned_changed_python_paths,
)
from agentic_harness_delivery.ci.models import CheckEvidence as LegacyCheckEvidence
from agentic_harness_delivery.ci.profiles import CIProfile as OwnedCIProfile
from agentic_harness_delivery.ci.release import ReleaseStandard as OwnedReleaseStandard
from agentic_harness_delivery.ci.standards import CIProfile as LegacyCIProfile


def test_top_level_and_legacy_imports_reexport_owned_objects() -> None:
    assert agentic_harness_delivery.ci.CheckEvidence is OwnedCheckEvidence
    assert LegacyCheckEvidence is OwnedCheckEvidence
    assert agentic_harness_delivery.ci.CIProfile is OwnedCIProfile
    assert LegacyCIProfile is OwnedCIProfile
    assert agentic_harness_delivery.ci.CommandExecution is OwnedCommandExecution
    assert agentic_harness_delivery.ci.ReleaseStandard is OwnedReleaseStandard
    assert agentic_harness_delivery.ci.run_gate is owned_run_gate
    assert agentic_harness_delivery.ci.render_suite_json is owned_render_suite_json


def test_legacy_changed_files_module_reexports_git_integration() -> None:
    legacy = importlib.import_module("agentic_harness_delivery.ci.changed_files")
    assert legacy.changed_python_paths is owned_changed_python_paths


def test_core_import_does_not_load_cloud_provider_sdks() -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import agentic_harness_delivery.ci; "
                "assert 'boto3' not in sys.modules; "
                "assert 'botocore' not in sys.modules"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr


def test_certification_contract_does_not_load_testing_or_workload_packages() -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; import agentic_harness_delivery.ci; "
                "assert 'agentic_harness_testing' not in sys.modules; "
                "assert 'example_application_testing' not in sys.modules; "
                "assert 'app' not in sys.modules"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr
