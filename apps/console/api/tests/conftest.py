"""The verified hub head's edition for every Console API test (T10.4): no test reads DynamoDB or S3 for it."""

from types import SimpleNamespace

import pytest

from aigp_console_api import control_bundles, demo_mode

HUB_EDITION = {"IamAnalysis": "block", "OnboardingWindowHours": "4", "AigpAgentsEvaluations": "off"}


@pytest.fixture(autouse=True)
def hub_edition(monkeypatch):
    """Tests change ``hub_edition`` (a dict) to move a switch; ``hub_edition.clear()`` is a head without an edition."""
    edition = dict(HUB_EDITION)
    monkeypatch.setattr(control_bundles, "hub_pair", lambda _environ: (
        SimpleNamespace(edition=SimpleNamespace(parameters=edition) if edition else None), None))
    return edition


@pytest.fixture(autouse=True)
def separation_of_duties(monkeypatch):
    """hardening.toml's ``separation_of_duties`` reads as missing (on, fail closed) unless a test calls the setter
    with False (off), True (on) or None (missing); every other profile value stays the file's."""
    setting = {"value": None}
    real = demo_mode.hardening_profile

    def profile():
        mode, values = real()
        values.pop("separation_of_duties", None)
        return mode, values if setting["value"] is None else {**values, "separation_of_duties": setting["value"]}

    monkeypatch.setattr(demo_mode, "hardening_profile", profile)
    return lambda value: setting.update(value=value)
