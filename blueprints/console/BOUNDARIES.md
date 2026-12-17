# Console boundaries

1. Control owns control lifecycle mutations.
2. Build can inspect effective controls but cannot activate or weaken them.
3. Build ends at CI and contains no deployment command.
4. Execute accepts only certified candidates and owns CD.
5. The browser has no AWS SDK and no AWS credentials.
6. The API calls public SDK surfaces, never private capability internals.
7. Consumer-specific labels, policy rules, payloads, and projections live in
   the consumer repository.
8. Monitoring data is not authorization truth.
9. Journey references are correlation keys, never credentials.
10. Execute resilience actions use durable fleet overrides, not process memory.
