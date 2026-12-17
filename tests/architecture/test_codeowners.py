"""G6a: every plane-critical path needs the owner's approval through CODEOWNERS."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# IAM, KMS key policies, Cognito, the hook-up ASL, UpdateGateway callers,
# identity_prefix_guard.py and the X-11 full-field helper (plan section 3, G6a).
G6A_PATHS = (
    "/apps/console/infra/kms-access-matrix/",
    "/apps/console/infra/templates/shared-identity*.yaml",
    "/apps/console/infra/templates/np-live-check-role.yaml",
    "/apps/console/infra/templates/guard-hook.yaml",
    "/apps/console/infra/templates/shared-gateway-execution-role.yaml",
    "/apps/console/infra/iam-catalog/grants/shared-interceptors.*.yaml",
    "/apps/console/infra/templates/hookup-flow.yaml",
    "/apps/console/infra/tools/shared_gateway_bootstrap.py",
    "/apps/console/infra/tools/shared_identity.py",
    "/sdk/runtime/src/agentic_harness/governance/policies/backends/agentcore/control_plane.py",
    "/blueprints/delivery/iam/manifests/",
    "**/identity_prefix_guard.py",
)


def test_every_g6a_path_is_owned_by_the_owner_after_all_broader_rules() -> None:
    rules = [
        line.split()
        for line in (ROOT / ".github/CODEOWNERS").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    patterns = [rule[0] for rule in rules]
    owners = set()
    for path in G6A_PATHS:
        assert path in patterns, f"CODEOWNERS misses G6a path {path}"
        index = len(patterns) - 1 - patterns[::-1].index(path)
        owners.add(tuple(rules[index][1:]))
    # One person owns every G6a path (a handle, not a team), so no team member can approve alone.
    # The handle is read, not named here: the public export renames the owner.
    assert len(owners) == 1, f"G6a paths have different owners: {sorted(owners)}"
    (owner,) = owners
    assert len(owner) == 1 and owner[0].startswith("@") and "/" not in owner[0], owner
    # The last matching pattern wins, so no broader rule may follow the G6a block.
    first = min(patterns.index(path) for path in G6A_PATHS)
    assert set(patterns[first:]) == set(G6A_PATHS)
