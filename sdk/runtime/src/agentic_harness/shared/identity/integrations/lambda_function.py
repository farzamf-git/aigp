"""Module alias for the relocated optional Gateway Lambda extension."""

import sys

from agentic_harness.shared.identity.integrations.gateway import lambda_function as _implementation

sys.modules[__name__] = _implementation
