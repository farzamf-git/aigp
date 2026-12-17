"""Demo vs production hardening mode for the Console (see docs/production-hardening.md).

Hosted stacks set ``AIGP_HARDENING_MODE`` from the ``HardeningMode``
template parameter; otherwise the file's ``mode`` applies. An unknown mode
resolves to ``production``. The profile values come from
``production/hardening.toml``: the copy build_bundle.py ships next to this
module, else the source checkout's. No file fails closed.
"""

from __future__ import annotations

import hashlib
import logging
import os
import tomllib
from pathlib import Path
from typing import Any

from aigp_console_api.onboarding.canonical import canonical_bytes

PROFILES = frozenset({"demo", "production"})
LOGGER = logging.getLogger(__name__)
# The Lambda zip (/var/task) has no repo above the package, so build_bundle.py ships the file here.
_BUNDLED = Path(__file__).resolve().with_name("hardening.toml")
_PARENTS = Path(__file__).resolve().parents
MODE_FILE = _BUNDLED if _BUNDLED.is_file() else (
    _PARENTS[5] / "production" / "hardening.toml" if len(_PARENTS) > 5 else None)


def hardening_profile(table: str = "platform") -> tuple[str, dict[str, Any]]:
    """The active mode and its ``[profiles.<mode>.<table>]`` values (``platform`` or ``infra``); a missing file raises."""
    if MODE_FILE is None or not MODE_FILE.is_file():
        raise RuntimeError("hardening.toml is in neither the Console package nor a source checkout; "
                           "rebuild the Lambda bundle with build_bundle.py")
    config = tomllib.loads(MODE_FILE.read_text(encoding="utf-8"))
    value = os.getenv("AIGP_HARDENING_MODE", config.get("mode"))
    mode = value if value in PROFILES else "production"
    return mode, dict(config.get("profiles", {}).get(mode, {}).get(table, {}))


def separation_of_duties_off() -> str | None:
    """The label approvals record when the profile's ``separation_of_duties`` reads exactly ``false`` ("off (demo)",
    owner 2026-12-12); None when it is on. Missing or unreadable means on (fail closed)."""
    try:
        mode, values = hardening_profile()
    except Exception:  # an unreadable profile keeps separation of duties
        LOGGER.warning("demo_mode.separation_of_duties_unreadable", exc_info=True)
        return None
    return f"off ({mode})" if values.get("separation_of_duties") is False else None


def separation_of_duties_waiver(same_person: bool, refusal: Exception) -> str | None:
    """The two-person rule at one Console approval site: different people give None; the same person raises
    ``refusal`` unless separation of duties is off, then gets the label the approval records."""
    if not same_person:
        return None
    waiver = separation_of_duties_off()
    if waiver is None:
        raise refusal
    return waiver


def hardening_mode() -> str:
    """The hardening mode name from hardening.toml."""
    return hardening_profile()[0]


def require_demo(feature: str) -> None:
    """Refuse the feature unless the hardening mode is demo."""
    if hardening_mode() != "demo":
        raise RuntimeError(f"{feature} is only allowed when the hardening mode is demo")


DEMO_ISSUER_REF = "issuer:aigp-demo-unsigned"


def _digest(document) -> str:
    return "sha256:" + hashlib.sha256(canonical_bytes(document)).hexdigest()


class DemoApprovalIssuer:
    """Keeps the approve step; records a digest proof instead of a KMS signature."""

    def issue(self, document):
        """Issue an unsigned demo approval proof for the document."""
        proof = {"envelope": {"decision": document}, "digest": _digest(document), "signature": None,
                 "profile": "demo-unsigned"}
        return DEMO_ISSUER_REF, canonical_bytes(proof).decode()


def verify_demo_approval(issuer_ref: str, proof: dict[str, Any], decision: dict[str, Any]) -> None:
    """The worker's check of a ``DemoApprovalIssuer`` proof: demo mode only, bound to the exact decision."""
    require_demo("Unsigned deployment approval")
    envelope = proof.get("envelope")
    if (issuer_ref != DEMO_ISSUER_REF or proof.get("profile") != "demo-unsigned" or not isinstance(envelope, dict)
            or envelope.get("decision") != decision or proof.get("digest") != _digest(decision)):
        raise ValueError("Demo approval is not bound to the exact approved decision")


def approval_issuer_factory():
    """``AIGP_CONSOLE_APPROVAL_ISSUER`` hook for demo stacks."""
    require_demo("Unsigned deployment approval")
    return DemoApprovalIssuer()
