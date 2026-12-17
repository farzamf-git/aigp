"""CON-3: the shared prefix guard admits console-* and spoke-* groups only (risk 33, G6a)."""
from __future__ import annotations

import pytest

from aigp_console_api.identity_prefix_guard import GroupOutsidePrefix, assert_managed_group


@pytest.mark.parametrize("name", ["console-builder", "console-identity-admin", "spoke-payments"])
def test_console_and_spoke_groups_pass(name):
    assert assert_managed_group(name) == name


@pytest.mark.parametrize("name", ["finops-admins", "coa-admins", "aigp-console-admin", "console-", "spoke-",
                                  "Console-builder", "console-builder ", "console-a\nb", None, 7])
def test_other_demos_groups_and_malformed_names_are_refused(name):
    with pytest.raises(GroupOutsidePrefix):
        assert_managed_group(name)
