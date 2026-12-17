# Design principles

1. **Ownership before technology.** Domain intent, use cases, ports, providers,
   and integrations have separate packages.
2. **Typed registration, not arbitrary dictionaries.** Every managed target is
   represented by a validated manifest.
3. **Validate the full batch before mutation.** One invalid target must not
   leave a partially published topology.
4. **Use the GA managed Registry maximally.** Managed records use the dedicated
   control and data planes; local records remain available for unsupported or
   offline use cases.
5. **Revise instead of delete/recreate.** Existing records retain lifecycle and
   provenance through Registry revisions.
6. **Fail closed for publication, fall back for discovery.** Invalid manifests
   never publish; a data-plane outage may use catalog/config fallback.
7. **Describe requirements, never usurp owners.** Identity, Contracts, Policies,
   Health, Evaluation, and audit requirements are metadata for their owners.
8. **Bound staleness.** Discovery caches have configurable TTL and explicit
   invalidation.
9. **Opaque references, no secrets or payloads.** Catalog and telemetry contain
   only bounded metadata and purpose-separated safe references.
10. **Application-neutral core.** Consumer profiles and topology composition
    extend AIGP without introducing domain code into it.
