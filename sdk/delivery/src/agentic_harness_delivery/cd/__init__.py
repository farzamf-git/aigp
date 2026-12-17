"""Governed, provider-neutral continuous-delivery primitives.

The stable package API is assembled by an explicit compatibility facade while
new implementation lives in ownership folders.
"""

from agentic_harness_delivery.cd.compatibility.public import *  # noqa: F403
from agentic_harness_delivery.cd.compatibility.public import __all__ as __all__
