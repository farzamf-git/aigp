"""Compatibility entry point for the Git changed-files integration."""

from agentic_harness_delivery.ci.integrations.git.changed_files import changed_python_paths, main

__all__ = ["changed_python_paths", "main"]

if __name__ == "__main__":
    raise SystemExit(main())
