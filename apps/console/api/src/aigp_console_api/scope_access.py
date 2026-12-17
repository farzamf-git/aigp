"""Scope authorization helpers shared by the Console route modules."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Annotated

from fastapi import Depends, HTTPException
from pydantic import ValidationError

from aigp_console_api.auth import ConsolePrincipal, development_auth, resolve_principal

Principal = Annotated[ConsolePrincipal, Depends(resolve_principal)]


def scope_access(state, onboarding) -> SimpleNamespace:
    # The helpers close over one state and onboarding service, exactly as in create_app.
    """The scope authorization helpers over one state and onboarding service."""
    def allocated_application_binding(principal, action, application_ref, binding_cache=None, *,
                                      environment=None):
        """Resolve missing application metadata from finite, already-granted ownership."""
        key = (action, application_ref, environment)
        if binding_cache is not None and key in binding_cache:
            return binding_cache[key]
        result = None
        # A wildcard, an environment grant, or an application alias does not
        # establish either canonical application authority or partition ownership.
        if (application_ref.startswith("application:") and application_ref in principal.scope_refs
                and action in principal.actions):
            from aigp_console_api.onboarding.service import INDEX_SCOPE, binding_key
            from aigp_console_api.onboarding_contracts import EnvironmentBinding, ScopeBindingIndex

            candidates = sorted(ref for ref in principal.scope_refs
                                if ref.startswith("application-environment:"))
            if len(candidates) <= 128:
                for candidate in candidates:
                    try:
                        principal.require(action, candidate)
                    except HTTPException as error:
                        if error.status_code != 403:
                            raise
                        continue
                    candidate_scope = state.scopes.get(candidate)
                    if (candidate_scope is not None
                            and candidate_scope.security_domain_ref != principal.identity.security_domain_id):
                        continue
                    try:
                        records = onboarding.repository.list(candidate, "binding", EnvironmentBinding, limit=2)
                    except ValidationError:
                        # Invalid stored metadata cannot become authority, nor
                        # disclose the rejected record in a validation response.
                        continue
                    if len(records) != 1:
                        continue
                    binding = records[0]
                    if (binding.scope_ref != candidate or binding.application_ref != application_ref
                            or binding.security_domain_ref != principal.identity.security_domain_id
                            or (environment is not None and binding.environment != environment)
                            or binding.environment not in principal.scope_refs):
                        continue
                    try:
                        principal.require(action, binding.environment)
                    except HTTPException as error:
                        if error.status_code != 403:
                            raise
                        continue
                    index_ref = binding_key(application_ref, binding.environment)
                    try:
                        index = onboarding.repository.get(INDEX_SCOPE, "binding-index", index_ref, ScopeBindingIndex)
                    except ValidationError:
                        continue
                    if (index is not None and index.ref == index_ref and index.scope_ref == INDEX_SCOPE
                            and index.application_ref == application_ref and index.environment == binding.environment
                            and index.binding_scope_ref == candidate and index.environment_binding_ref == binding.ref):
                        result = binding
                        break
        if binding_cache is not None:
            binding_cache[key] = result
            if result is not None and environment is not None:
                binding_cache.setdefault((action, application_ref, None), result)
        return result

    def authorize_scope(principal, action, scope_ref, scope_cache=None, decision_cache=None,
                        binding_cache=None):
        key = (action, scope_ref)
        if decision_cache is not None and key in decision_cache:
            cached = decision_cache[key]
            if isinstance(cached, HTTPException):
                raise cached
            return cached
        try:
            try:
                decision = principal.require(action, scope_ref)
            except HTTPException as denied:
                # CTL-2: a spoke is governed from its hub (create and delete check the hub scope), so a grant of the
                # recorded hub scope covers the spoke scope; nothing else inherits.
                hub = next((spoke.hub_scope_ref for spoke in state.spokes.values() if spoke.scope_ref == scope_ref),
                           None)
                if denied.status_code != 403 or hub is None:
                    raise
                decision = principal.require(action, hub)
            scope =(scope_cache if scope_cache is not None else state.scopes).get(scope_ref)
            if not development_auth():
                if ((scope is None and allocated_application_binding(
                        principal, action, scope_ref, binding_cache) is None)
                        or (scope is not None and scope.security_domain_ref != principal.identity.security_domain_id)):
                    raise HTTPException(403, "Resource security domain is not permitted.")
        except HTTPException as error:
            if decision_cache is not None and error.status_code == 403:
                decision_cache[key] = error
            raise
        if decision_cache is not None:
            decision_cache[key] = decision
        return decision

    def authorize_selected_scope_pair(principal, action, application_ref, environment, binding_cache):
        """A missing environment descriptor validates only its exact selected pair."""
        if (application_ref is not None and environment is not None
                and environment not in state.scopes
                and not development_auth()):
            principal.require(action, application_ref)
            principal.require(action, environment)
            # Registered metadata always takes precedence over an allocation.
            if application_ref in state.scopes:
                authorize_scope(principal, action, application_ref, binding_cache=binding_cache)
            binding = allocated_application_binding(principal, action, application_ref,
                                                    binding_cache, environment=environment)
            if binding is None:
                raise HTTPException(403, "Resource security domain is not permitted.")
            return
        for scope_ref in (application_ref, environment):
            if scope_ref is not None:
                authorize_scope(principal, action, scope_ref, binding_cache=binding_cache)

    def permitted_scope(principal, action, scope_ref, *, binding_cache=None):
        try:
            authorize_scope(principal, action, scope_ref, binding_cache=binding_cache)
        except HTTPException as error:
            if error.status_code != 403:
                raise
            return False
        return True

    def authorize_job(principal, job, action=None, snapshot=None, decision_cache=None):
        records = snapshot or state
        scopes = snapshot.scopes if snapshot is not None else None
        def allowed(action, ref):
            return authorize_scope(principal, action, ref, scopes, decision_cache)
        if job.kind.startswith("deployment-"):
            matching = [review for review in records.deployment_reviews.values()
                        if review.journey_ref == job.journey_ref]
            if not matching:
                raise HTTPException(403, "Deployment job has no authorized review binding.")
            read = action or ("execute:read" if "execute:read" in principal.actions or "*" in principal.actions
                              else "fleet:read")
            for review in matching:
                allowed(read, review.environment)
                allowed(read, review.application_ref)
            return
        if ("build:read" not in principal.actions and "*" not in principal.actions
                and "fleet:read" in principal.actions and job.kind == "ci"):
            candidates = [record.secondary_ref for record in records.idempotency.values()
                          if record.operation == "build.submit_ci" and record.result_ref == job.job_ref]
            lineage = [review for review in records.deployment_reviews.values()
                       if review.state == "verified" and review.candidate_ref in candidates]
            if not lineage and "execute:read" in principal.actions:
                lineage = [nomination for nomination in records.nominations.values()
                           if nomination.candidate_ref in candidates]
            if lineage:
                for review in lineage:
                    allowed(action or "fleet:read", review.application_ref)
                    allowed(action or "fleet:read", review.environment)
                return
        system = records.systems.get(job.scope_ref)
        scope_ref = system.application_ref if system else job.scope_ref
        allowed(action or "build:read", scope_ref)

    def authorize_review(principal, action, ref):
        principal.require(action)
        item = state.deployment_reviews.get(ref)
        if item is None:
            raise HTTPException(404, "Deployment review not found.")
        authorize_scope(principal, action, item.environment)
        authorize_scope(principal, action, item.application_ref)
        return item

    def read_action(principal, *choices):
        for action in choices:
            if action in principal.actions or "*" in principal.actions:
                return action
        principal.require(choices[0])

    def authorized_applications(principal, action):
        return {scope.safe_ref for scope in state.scopes.values()
                if scope.scope_type == "application"
                and permitted_scope(principal, action, scope.safe_ref)}

    def allocated_workspace(principal, application_ref, environment, actions):
        """Resolve a selected exact composite grant without scanning global state."""
        from aigp_console_api.onboarding_contracts import EnvironmentBinding
        if not application_ref or not environment or application_ref in state.scopes:
            return None
        allowed = False
        for action in actions:
            try:
                principal.require(action, application_ref)
            except HTTPException as error:
                if error.status_code != 403:
                    raise
            else:
                allowed = True
                break
        if not allowed:
            raise HTTPException(403, "The selected workspace requires an exact authorized scope.")
        bindings = onboarding.repository.list(application_ref, "binding", EnvironmentBinding, limit=2)
        matches = [binding for binding in bindings if binding.scope_ref == application_ref
                   and binding.environment == environment]
        if len(matches) != 1:
            raise HTTPException(404, "The selected application environment is unavailable.")
        binding = matches[0]
        if binding.security_domain_ref and binding.security_domain_ref != principal.identity.security_domain_id:
            raise HTTPException(403, "The selected workspace requires an authorized security domain.")
        return binding

    def allocated_permission(binding):
        def allowed(principal, action, scope):
            if scope != binding.scope_ref:
                return permitted_scope(principal, action, scope)
            if binding.security_domain_ref and binding.security_domain_ref != principal.identity.security_domain_id:
                return False
            try:
                principal.require(action, binding.scope_ref)
            except HTTPException as error:
                if error.status_code != 403:
                    raise
                return False
            return True
        return allowed

    return SimpleNamespace(
        allocated_application_binding=allocated_application_binding, authorize_scope=authorize_scope,
        authorize_selected_scope_pair=authorize_selected_scope_pair, permitted_scope=permitted_scope,
        authorize_job=authorize_job, authorize_review=authorize_review, read_action=read_action,
        authorized_applications=authorized_applications, allocated_workspace=allocated_workspace,
        allocated_permission=allocated_permission)
