"""Compatibility alias for the OpenSearch Serverless semantic backend."""

import sys

from agentic_harness.execution.cache.backends.opensearch import backend as _implementation

sys.modules[__name__] = _implementation
