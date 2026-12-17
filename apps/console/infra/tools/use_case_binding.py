"""The use-case binding stack's render path (T8.12): one template for every use case, its values per record.

``template`` is ``use-case-binding.yaml`` as host.py plans it (iam_render composes the included templates). It does
not depend on the record, so a second use case renders the same template with its own ``parameters``: no platform
template, np.toml step or catalog row changes. The values and plan refusals live in
aigp_console_api.onboarding.use_case_binding, so the Control provisioning flow (T8.13) runs the same code.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

from aigp_console_api.onboarding import use_case_binding as _binding
from aigp_console_api.onboarding.use_case_binding import BindingRefused, plan_refusals, stack_name

ROOT = Path(__file__).resolve().parents[4]
TEMPLATE = ROOT / "apps/console/infra/use-case-binding.yaml"


def _host():
    if "aigp_console_host" not in sys.modules:
        spec = importlib.util.spec_from_file_location("aigp_console_host", Path(__file__).with_name("host.py"))
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return sys.modules["aigp_console_host"]


def template(path: Path = TEMPLATE) -> dict[str, Any]:
    return _host().load_planned_template(path)


def parameters(record, *, body: dict[str, Any] | None = None, **values) -> dict[str, str]:
    """aigp_console_api.onboarding.use_case_binding.parameters on the planned template by default."""
    return _binding.parameters(record, body=template() if body is None else body, **values)


__all__ = ["BindingRefused", "parameters", "plan_refusals", "stack_name", "template"]
