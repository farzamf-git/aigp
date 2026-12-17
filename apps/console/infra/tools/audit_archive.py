"""Audit archive read-back (plan CTL-6, gap 7): assert Object Lock mode and retention before the first write.

The caller passes the ``GetObjectLockConfiguration`` response it read; this module makes no AWS call.
Retention is the bundle's ``keys_storage.retention_days``; the mode is GOVERNANCE in np.
"""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def object_lock_findings(response: Mapping[str, Any], *, mode: str, days: int) -> list[str]:
    """Why the archive is not safe to write to (empty when it is). Anything unreadable is a finding."""
    configuration = response.get("ObjectLockConfiguration") or {}
    retention = (configuration.get("Rule") or {}).get("DefaultRetention") or {}
    findings = []
    if configuration.get("ObjectLockEnabled") != "Enabled":
        findings.append("Object Lock is not enabled on the archive bucket")
    if retention.get("Mode") != mode:
        findings.append(f"default retention mode is {retention.get('Mode')}, not {mode}")
    if "Years" in retention or retention.get("Days") != days:
        findings.append(f"default retention is {retention.get('Days')} days"
                        f"{' or ' + str(retention['Years']) + ' years' if 'Years' in retention else ''}, not {days} days")
    return findings
