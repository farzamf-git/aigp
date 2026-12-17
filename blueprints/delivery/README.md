# Delivery domain

Delivery packages turn validated source and release evidence into deployed AWS
resources: CI, CD, deployment mechanics, and governed IAM planning,
least-privilege validation, simulation, and construction.

> **Target (plan BLD-1, BLD-2, CTL-3, EXE-1, EXE-4):** CI runs in Build and CD runs in Execution, both from the Control CI/CD baseline; spokes add or tighten steps, never remove them. See [platform planes](../../docs/platform-planes.html) and the [implementation plan](../../docs/ROADMAP.md).

Delivery may consume definitions from other domains, but no shared,
governance, execution, or control-plane package may import delivery behavior.
