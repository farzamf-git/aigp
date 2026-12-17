from agentic_harness.control_plane.registry import (
    Registry,
    RegistryIdentityRequirements,
    RegistryRecord,
    RegistryRecordKind,
)


def test_registry_filters_identity_compatible_targets_without_authorizing():
    registry = Registry(
        [
            RegistryRecord(
                kind=RegistryRecordKind.TOOL,
                name="restricted",
                identity=RegistryIdentityRequirements(
                    target_id="tool-1",
                    audience="api://tool-1",
                    allowed_workload_refs=("workload-a",),
                    actor_binding_refs=("actor-a",),
                ),
            ),
            RegistryRecord(kind=RegistryRecordKind.TOOL, name="unrestricted"),
        ]
    )
    allowed = registry.identity_compatible(
        RegistryRecordKind.TOOL,
        workload_ref="workload-a",
        actor_binding_ref="actor-a",
        audience="api://tool-1",
    )
    assert [item.name for item in allowed] == ["restricted", "unrestricted"]
    denied = registry.identity_compatible(
        RegistryRecordKind.TOOL,
        workload_ref="workload-b",
    )
    assert [item.name for item in denied] == ["unrestricted"]
