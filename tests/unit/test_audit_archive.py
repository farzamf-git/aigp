"""CTL-6: the audit archive read-back refuses anything but the expected Object Lock mode and retention."""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("aigp_audit_archive", ROOT / "apps/console/infra/tools/audit_archive.py")
archive = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(archive)


def _response(enabled="Enabled", **retention):
    return {"ObjectLockConfiguration": {"ObjectLockEnabled": enabled, "Rule": {"DefaultRetention": retention}}}


def test_the_expected_mode_and_retention_pass():
    assert archive.object_lock_findings(_response(Mode="GOVERNANCE", Days=1), mode="GOVERNANCE", days=1) == []


def test_a_wrong_or_missing_lock_is_refused():
    cases = [
        ({}, "not enabled"),
        (_response(enabled="Disabled", Mode="GOVERNANCE", Days=1), "not enabled"),
        (_response(Mode="COMPLIANCE", Days=1), "mode is COMPLIANCE"),
        (_response(Mode="GOVERNANCE", Days=30), "30 days"),
        (_response(Mode="GOVERNANCE", Years=1), "1 years"),
        ({"ObjectLockConfiguration": {"ObjectLockEnabled": "Enabled"}}, "mode is None"),
    ]
    for response, reason in cases:
        findings = archive.object_lock_findings(response, mode="GOVERNANCE", days=1)
        assert any(reason in finding for finding in findings), (response, findings)
