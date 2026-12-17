# Support

Use the [GitHub issue tracker](https://github.com/farzamf-git/aigp/issues)
for reproducible bugs, documentation errors and feature requests. The responsible
maintainer is the owner of [farzamf-git/aigp](https://github.com/farzamf-git/aigp). Start with the [installation guide](docs/installation.md),
[architecture source map](docs/architecture-source-map.md) and
[current roadmap](blueprints/docs/ROADMAP.md). For vulnerabilities or suspected
credentials, follow [SECURITY.md](SECURITY.md) and use private disclosure.

Include the exact AIGP SDK and Console/consumer versions, relevant configuration
references, expected and observed behavior, and a minimal reproduction with
secrets and business payloads removed. Describe whether the result came from
source review, local/controlled testing or an actual provider environment.

Maintainers review reusable SDK contracts, documented integration seams and the
Console composition. The adopting application owns its business rules, provider
accounts, deployment credentials, environment configuration and ordinary
business acceptance. Optional services and framework/provider adapters retain
their declared compatibility and evidence requirements.

The project does not publish a response-time, availability or paid-support
commitment. Security fixes target the current main branch and latest SDK patch
as described in the security policy. Published artifacts retain their immutable
provenance. A source fix, signed release and consumer deployment have separate
status; report the version actually installed.

The selected confidential disclosure channel is GitHub private vulnerability
reporting as described in SECURITY.md. Its actual availability follows the
repository's eligibility and settings; a profile or issue tracker is not a
private-message channel. Keep sensitive details out of support requests.
