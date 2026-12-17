# MCP interceptor event fixtures (F5.1)

Redacted native AgentCore Gateway MCP interceptor events. Every interceptor
change runs the round-trip tests in `test_shared_gateway.py` against them.

Provenance: shaped from the documented interceptor event contract. Each file
carries `"_provenance": "documented-shape"` until the D1 live batch replaces it
with a redacted recording (`"_provenance": "recorded:<receipt id>"`). The
`authorization` header is a test placeholder, never a token.
