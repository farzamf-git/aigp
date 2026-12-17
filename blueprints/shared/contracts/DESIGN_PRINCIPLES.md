# Design principles

1. **Ownership before file type.** Components, interfaces, agents, context,
   evidence, and guardrails are independent contract domains. Their
   implementation lives with its owner rather than in large mixed modules.

2. **One canonical definition, many projections.** API, MCP, tool, and
   structured-output shapes derive from one `InterfaceContract`.

3. **Applications own domain models.** Reusable bindings accept application
   Pydantic classes; Contracts never imports or subclasses application code.

4. **Typed control flow.** A2A routing, outcomes, retries, suspension, and
   correlation use versioned fields and discriminated models, not parsed prose.

5. **Explicit disclosure.** Delegated context is allowlisted and budgeted.
   Unknown fields are violations, and enforcement fails closed by default.

6. **Privacy-safe evidence.** Cross-package evidence carries bounded scalar
   attributes, structural findings, and opaque purpose-separated references.

7. **Provider neutrality.** The package depends only on Pydantic and the
   standard library. Provider adapters point inward to contracts and ports.

8. **Compatibility is executable.** Catalog uniqueness, schema comparison,
   version negotiation, and import-facade tests make compatibility measurable.

9. **Full validation survives projection.** A restricted provider projection
   never weakens canonical validation at the application or target boundary.

10. **Facades are temporary boundaries, not implementation homes.** Legacy
    imports re-export ownership modules explicitly and contain no behavior.
