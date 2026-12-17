# Design principles

- Composition is explicit and immutable.
- Mandatory core is always present.
- A-la-carte selection closes conceptual integration dependencies.
- Capability ownership remains visible at import sites.
- Missing selected packages fail before traffic is accepted.
- The manifest contains package identity, never credentials or customer data.
