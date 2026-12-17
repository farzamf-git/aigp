# Best practices

- Validate the declared profile during application startup.
- Use the smallest profile that satisfies the application's requirements.
- Use `full` for reference applications intended to demonstrate every
  capability.
- Import behavior from its owning `agentic_*` package.
- Review profile changes like architecture changes: they alter the active
  governance and operational surface.
- Test that the application's declared profile and installed packages agree.
