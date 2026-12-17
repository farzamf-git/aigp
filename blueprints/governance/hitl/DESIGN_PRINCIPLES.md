# Design principles

1. Human decisions are authenticated commands, not chat messages.
2. Durable state outranks process memory and streaming connections.
3. Authorization is repeated at the transaction boundary.
4. Every reviewer contributes at most one immutable vote per cycle; only a
   terminal quorum produces a release intent.
5. Business payloads and business policy remain product-owned.
6. Workflow/database/framework adapters are replaceable.
7. Every retry is expected; versions and idempotency make retries safe.
8. Ordered events are allocated from state versions, never stream length.
9. Streaming is a projection; durable state and authorization remain primary.
10. Each ownership module is independently usable and has no Consumer or AWS
    runtime dependency.
11. Resource authorization evidence and local workflow-control evidence are
    purpose-labelled and never conflated.
