from agentic_harness.execution.cache import CacheKeyFactory, scope_from_identity_evidence
from agentic_harness.shared.observability import IdentityEvidence


def test_cache_scope_binds_authority_target_contract_and_release():
    scope = scope_from_identity_evidence(
        IdentityEvidence(
            authority_ref="authority-1",
            authority_version=4,
            target_ref="target-1",
            contract_ref="contract-1",
            release_ref="release-1",
        ),
        CacheKeyFactory(b"a" * 32),
        namespace="responses",
    )
    assert scope.authority_digest
    assert scope.target_digest
    assert scope.contract_digest
    assert scope.release_digest
