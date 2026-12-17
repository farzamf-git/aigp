# Control-plane domain

The control plane owns target cataloging, authenticated invocation boundaries,
and governed selection:

- Registry describes approved capabilities and endpoints.
- Routing chooses among eligible targets and manages resilience.
- Gateway authenticates, authorizes, validates, meters, and transports calls.

These responsibilities remain separate even though consumers often adopt all
three together.

> **Two meanings of "control plane".** This folder is the SDK capability domain
> `control_plane` (Gateway, Registry, Routing libraries). It is not the AIGP
> Control plane (the Console workspace that defines policy and the baseline);
> in the target, Control defines and Execution enforces at the Gateway.
> Target (plan CTL-1, EXE-2): [platform planes](../../docs/platform-planes.html), [implementation plan](../../docs/ROADMAP.md).
