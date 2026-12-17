"""The one group-name guard on the shared Cognito pool (G6a; shared by CTL-2 and CON-3).

Cognito IAM scopes ``CreateGroup`` and ``DeleteGroup`` to the pool ARN only,
never to a group name, so the Console API refuses every create, read or delete
of a group outside ``spoke-*`` before it calls Cognito. The other demos' groups
in the same pool (``console-*``, ``finops-*``, ``coa-*`` and the rest) are never
touched (risk 33).
"""

from __future__ import annotations

import re

SPOKE_GROUP = re.compile(r"spoke-[a-z][a-z0-9-]{1,40}[a-z0-9]")
# CON-3: the Admin assigns users to the Console persona groups and to existing spoke groups, nothing else.
MANAGED_GROUP = re.compile(r"(?:console|spoke)-[a-z][a-z0-9-]{1,40}[a-z0-9]")


class GroupOutsidePrefix(PermissionError):
    """The group is not a Console-managed ``spoke-*`` group."""


def assert_spoke_group(name: object) -> str:
    """Return ``name`` if it is a ``spoke-*`` group; raise before any Cognito call otherwise."""
    if not isinstance(name, str) or SPOKE_GROUP.fullmatch(name) is None:
        raise GroupOutsidePrefix(f"The Console manages only spoke-* groups, not {name!r}.")
    return name


def assert_managed_group(name: object) -> str:
    """Return ``name`` if it is a ``console-*`` or ``spoke-*`` group (CON-3 memberships); raise otherwise."""
    if not isinstance(name, str) or MANAGED_GROUP.fullmatch(name) is None:
        raise GroupOutsidePrefix(f"The Console manages only console-* and spoke-* groups, not {name!r}.")
    return name


__all__ = ["MANAGED_GROUP", "SPOKE_GROUP", "GroupOutsidePrefix", "assert_managed_group", "assert_spoke_group"]
