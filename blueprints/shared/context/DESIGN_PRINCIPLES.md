# Design principles

1. Authorize before selecting, transforming, caching, or rendering.
2. Whitelist sources, slots, fields, sensitivity labels, and destinations.
3. Treat retrieved text as data unless an explicit authority says otherwise.
4. Security/correctness passes are mandatory; efficiency tactics are selectable.
5. Every lossy tactic is named, versioned, testable, and visible in evidence.
6. Preserve reversible references when large content is offloaded.
7. Keep content, credentials, tokens, and raw identity out of telemetry.
8. Fail closed on missing authorization, unknown tactics, expired facts, and
   final budget violations.
9. Keep provider SDKs behind source or tactic adapters.
10. Keep application projections and business policy in the consumer.
11. Make exact local behavior deterministic and model tactics optional.
12. Evaluate context quality as well as final model output.
