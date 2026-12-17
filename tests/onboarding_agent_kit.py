"""The onboarding-agent checkout beside this repository, for the tests that compare against its kit.

Those tests hold this repository's side of the kit contract at the record's kit pin (the register snapshot). With the checkout missing,
at another commit or with changes, they skip with the reason and fix of live_runner._kit_checkout
instead of failing on a diff such as "the kit names hub:np@7; the published bundle is hub:np@6".
"""

import importlib.util
import subprocess
import sys
from functools import cache
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@cache
def _mismatch() -> str | None:
    spec = importlib.util.spec_from_file_location(
        "aigp_kit_live_runner", ROOT / "apps/console/infra/tools/live_runner.py"
    )
    runner = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = runner  # its dataclasses resolve their module
    spec.loader.exec_module(runner)
    # The checkout at its record's kit pin (the register snapshot, as tools/land.sh checks it out), clean: the commit
    # these contract tests hold (T8.6: the doctor itself checks the kit by its values, kit_check).
    pin = runner.sibling_tool("live_state").snapshot_kit_commit
    found = [runner._kit_checkout({**item["kit"], "commit": pin(item["id"])}, root=ROOT, run=subprocess.run)
             for item in runner.load_config("np")["use_cases"]]
    return None if all(ok for ok, _ in found) else "; ".join(detail for ok, detail in found if not ok)


def pinned_kit() -> bool:
    """Whether the sibling kit is the pinned one (tests that fall back to their own shapes without it)."""
    return _mismatch() is None


def require_pinned_kit() -> None:
    """Skip (a test or, at module level, its file) unless the sibling kit is the pinned one."""
    if reason := _mismatch():
        pytest.skip(f"onboarding-agent kit: {reason}", allow_module_level=True)
