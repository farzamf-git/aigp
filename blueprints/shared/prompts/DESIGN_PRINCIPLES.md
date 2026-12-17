# Design principles

1. **Folders represent ownership.** Artifact models, composition, resolution,
   governance, lifecycle, storage, evidence, and providers change for different
   reasons and therefore live behind explicit boundaries.

2. **A prompt is an immutable artifact.** Every resolved or composed prompt has
   a name, version, source, and content hash.

3. **Content determines identity.** One SHA-256 convention creates stable,
   comparable references across local, S3, composed, and bundle sources.

4. **The host chooses what is active.** AIGP accepts an active-version
   map or activation port; it does not embed application release choices.

5. **Provider adapters point inward.** AWS, AgentCore, caching, and evaluation
   integrations implement Prompt-owned ports. Generic modules do not initialize
   provider SDKs.

6. **Optimization cannot silently become production.** Config-bundle prompts
   are request-scoped. Optimization candidates still require host evaluation,
   publication, and activation.

7. **Quality enforcement is deterministic and explicit.** No policy is applied
   by accident; when supplied, it fails closed before caching or return.

8. **Evidence is payload-free by construction.** Prompt text, variables, raw
   identity, credentials, provider paths, and exception messages never enter
   lifecycle evidence.

9. **Telemetry is fail-open.** An unavailable evidence sink cannot change
   prompt composition or resolution.

10. **Fallback is narrow.** Only normalized `PromptStoreError` failures trigger
    the secondary store. Programming and policy errors are not hidden.

11. **Configuration belongs to the capability.** Prompt settings derive from
    the shared Config primitive but are defined and documented by Prompts.

12. **Compatibility is a migration tool.** Package-root and old flat imports
    remain stable while internal code and new consumers use canonical ownership
    paths.

13. **Applications extend, not fork.** Consumer supplies content, versions,
    adapters, and policy choices without copying AIGP implementation.
