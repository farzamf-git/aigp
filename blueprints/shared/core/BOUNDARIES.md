# Boundaries

The composition package owns capability metadata, profiles, packaging extras,
installation validation, and a non-secret manifest.

It does not own dependency injection, runtime lifecycle, service discovery,
authorization decisions, telemetry export, AWS clients, or domain policy.
Those remain with capability libraries and the consuming application.
