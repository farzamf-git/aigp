from agentic_harness.execution.runtime.agentcore import normalize_request_context


def test_runtime_resolves_identity_evidence_separately():
    context = normalize_request_context(
        {"request_headers": {"x-job": "job-1"}},
        identity_resolver=lambda _headers, _raw: {"opaque": "identity"},
        identity_evidence_resolver=lambda identity, headers, _raw: {
            "job_ref": headers["x-job"],
            "identity_present": identity is not None,
        },
    )
    assert context.identity == {"opaque": "identity"}
    assert context.identity_evidence == {"job_ref": "job-1", "identity_present": True}
