"""Conditional extension of an existing application without touching its old environments."""

import hashlib

from aigp_console_api.onboarding.service import (
    INDEX_SCOPE,
    actor,
    binding_key,
    header,
    invalid,
    new_ref,
)
from aigp_console_api.onboarding_contracts import (
    ApplicationAdmission,
    ApplicationRegistration,
    ApplicationWorkspaceMetadata,
    EnvironmentBinding,
    ScopeBindingIndex,
    changed,
)
from aigp_console_api.onboarding_repository import Check, Write

ACTION = "onboarding:allocate:environments"


def extend_environments(service, application_ref, principal, key, envelope):
    payload = envelope.payload
    organisation = payload.organisation_ref
    principal.require("onboarding:allocate", organisation)
    principal.require("onboarding:allocate", application_ref)
    current = service.repository.get(organisation, "application", application_ref, ApplicationRegistration)
    if current is None or (
        current.ref, current.scope_ref, current.application_ref, current.organisation_ref
    ) != (application_ref, organisation, application_ref, organisation):
        raise invalid("Application registration is unavailable.", "resource_unavailable", 404)
    if current.security_domain_ref != principal.identity.security_domain_id:
        raise invalid("Application security domain is not permitted.", "action_denied", 403)
    if current.registration_state not in {"allocated", "active"}:
        raise invalid("A retiring or retired application cannot add environments.", status=409)
    # The URL's canonical application is part of the command identity through
    # its required subject, including cached replies after later revisions.
    if envelope.subject_ref != current.ref or envelope.expected_revision < 1:
        raise invalid("Select the current application registration subject.", "revision_conflict", 409)
    selected = set(payload.allocation_policy_refs)
    policies = []
    for environment in payload.environment_refs:
        matching = tuple(
            policy for policy in service.policies
            if policy.policy_ref in selected and policy.organisation_ref == organisation
            and policy.environment == environment and policy.security_domain_ref == current.security_domain_ref
            and policy.application_ref == application_ref
            and current.owner_ref in policy.permitted_owner_refs
            and current.source_repository_ref in policy.permitted_repository_refs
            and current.data_classification_ref in policy.permitted_data_classification_refs
        )
        if len(matching) != 1 or not matching[0].scope_ref:
            raise invalid("Select one exact approved application/environment policy.",
                          "allocation_policy_denied", 403)
        policy = matching[0]
        # A policy is a deployment-owned choice, never a replacement for resource grants.
        principal.require("onboarding:allocate", environment)
        principal.require("onboarding:allocate", policy.scope_ref)
        policies.append(policy)
    if selected != {policy.policy_ref for policy in policies}:
        raise invalid("Selected policies differ from the requested environment set.")
    if len({policy.scope_ref for policy in policies}) != len(policies):
        raise invalid("Each new environment requires a distinct approved scope.", "allocation_scope_conflict", 409)

    previous, _, _ = service._existing(organisation, ACTION, principal, key, envelope)
    if previous is not None:
        return service.replay_result(previous, ApplicationRegistration)
    service._expected(envelope, current)
    if set(current.environment_refs).intersection(payload.environment_refs):
        raise invalid("An existing environment cannot be reallocated.", "allocation_scope_conflict", 409)
    if len(current.environment_refs) != len(set(current.environment_refs)):
        raise invalid("Existing application environment inventory is inconsistent.", status=409)
    if len(current.environment_refs) + len(payload.environment_refs) > 32:
        raise invalid("An application supports at most 32 allocated environments.")

    # Exact private ownership lookups do not expose the old environments. Their
    # revision checks prevent a concurrent alias/ownership change from slipping
    # between validation and the atomic extension, while no old record is written.
    checks, old_scopes = [], set()
    for environment in current.environment_refs:
        index_ref = binding_key(application_ref, environment)
        index = service.repository.get(INDEX_SCOPE, "binding-index", index_ref, ScopeBindingIndex)
        if index is None or (
            index.ref, index.scope_ref, index.application_ref, index.environment
        ) != (index_ref, INDEX_SCOPE, application_ref, environment):
            raise invalid("Existing application environment ownership is unavailable.", status=409)
        binding = service.repository.get(index.binding_scope_ref, "binding",
                                         index.environment_binding_ref, EnvironmentBinding)
        if binding is None or (
            binding.ref, binding.scope_ref, binding.application_ref, binding.environment, binding.security_domain_ref
        ) != (index.environment_binding_ref, index.binding_scope_ref,
              application_ref, environment, current.security_domain_ref):
            raise invalid("Existing application environment ownership differs.", status=409)
        old_scopes.add(index.binding_scope_ref)
        checks.extend((
            Check(INDEX_SCOPE, "binding-index", index.ref, index.revision),
            Check(binding.scope_ref, "binding", binding.ref, binding.revision),
        ))
    if old_scopes.intersection(policy.scope_ref for policy in policies):
        raise invalid("A new environment cannot reuse an existing scope.", "allocation_scope_conflict", 409)

    by = actor(principal)
    updated = changed(current, by, environment_refs=(*current.environment_refs, *payload.environment_refs))
    writes = [Write(organisation, "application", current.ref, updated, current.revision)]
    for policy in policies:
        scope = policy.scope_ref
        existing, _ = service.repository.page(scope, "binding", EnvironmentBinding, limit=1)
        if existing:
            raise invalid("The approved allocation scope is already owned.", "allocation_scope_conflict", 409)
        binding_ref = "environment-binding:" + hashlib.sha256(scope.encode()).hexdigest()
        admission_ref = new_ref("admission")
        binding = EnvironmentBinding(
            **header(binding_ref, scope, by), application_ref=application_ref,
            environment=policy.environment, environment_policy_ref=policy.policy_ref,
            security_domain_ref=policy.security_domain_ref,
            platform_baseline_ref=policy.platform_baseline_ref,
            platform_baseline_version=policy.platform_baseline_version,
            platform_baseline_digest=policy.platform_baseline_digest,
            application_baseline_ref=policy.platform_baseline_ref,
            application_baseline_version=policy.platform_baseline_version,
            application_baseline_digest=policy.platform_baseline_digest,
            source_policy_ref=policy.source_policy_ref, admission_ref=admission_ref,
            workspace_metadata=ApplicationWorkspaceMetadata(
                application_ref=application_ref, environment=policy.environment, scope_ref=scope,
                display_name=current.display_name, use_case_ref=current.use_case_ref, owner_ref=current.owner_ref,
            ),
        )
        admission = ApplicationAdmission(
            **header(admission_ref, scope, by), application_ref=application_ref,
            environment=policy.environment, policy_ref=policy.policy_ref,
            last_transition_reason="environment_extension_quarantined",
        )
        index_ref = binding_key(application_ref, policy.environment)
        index = ScopeBindingIndex(
            **header(index_ref, INDEX_SCOPE, by), application_ref=application_ref,
            environment=policy.environment, environment_binding_ref=binding_ref,
            binding_scope_ref=scope,
        )
        writes.extend((Write(scope, "binding", binding.ref, binding),
                       Write(scope, "admission", admission.ref, admission),
                       Write(INDEX_SCOPE, "binding-index", index.ref, index)))
    return service._commit(organisation, ACTION, principal, key, envelope,
                           (*checks, *writes), "application", updated)
