"""Onboarding windows: the old ordinary window and the one stage window (rule G10, v16, v21).

An upper bound never renews a stored observation, plan or grant. Consumers still
check its actual interval and repeat their current state/authority checks.

The stage window is one value per stage: the edition default (the Control bundle's
``OnboardingWindowHours``: 8 h in demo, 4 h in production), a hub value of
1 to 8 h, and a spoke value that may only shorten the hub's. It never sets a
token lifetime; the hook-up flow runs on its own role.
"""

from __future__ import annotations

# The pre-v16 window of the old onboarding path; SIM-2 deletes it with that path.
ORDINARY_WORKFLOW_WINDOW_SECONDS = 20 * 60

STAGE_WINDOW_MIN_HOURS = 1
STAGE_WINDOW_MAX_HOURS = 8


def _hours(value: object, name: str) -> int:
    if type(value) is not int or not STAGE_WINDOW_MIN_HOURS <= value <= STAGE_WINDOW_MAX_HOURS:
        raise ValueError(f"{name} must be a whole number of hours from 1 to 8")
    return value


def profile_window_hours(raw: str | None) -> int:
    """The edition's OnboardingWindowHours as read from the verified hub head (T10.4, no env copy); missing or invalid
    fails."""
    value: object = int(raw) if raw is not None and raw.isdigit() else raw
    return _hours(value, "onboarding_window_hours")


def head_window_hours(environ=None) -> int:
    """The Console's OnboardingWindowHours from the verified hub head's edition (T10.4); EditionValueUnset if absent."""
    from aigp_console_api.control_bundles import hub_edition_value

    raw = hub_edition_value("OnboardingWindowHours", environ)
    return profile_window_hours(raw)


def stage_window_hours(profile_hours: int, *, hub_hours: int | None = None, spoke_hours: int | None = None) -> int:
    """Resolve one stage's window: a hub value replaces the default, a spoke value may only shorten it."""
    hours = _hours(profile_hours, "onboarding_window_hours")
    if hub_hours is not None:
        hours = _hours(hub_hours, "the hub stage window")
    if spoke_hours is not None:
        if _hours(spoke_hours, "the spoke stage window") > hours:
            raise ValueError("a spoke may only shorten the hub's stage window")
        hours = spoke_hours
    return hours


__all__ = [
    "ORDINARY_WORKFLOW_WINDOW_SECONDS",
    "STAGE_WINDOW_MAX_HOURS",
    "STAGE_WINDOW_MIN_HOURS",
    "head_window_hours",
    "profile_window_hours",
    "stage_window_hours",
]
