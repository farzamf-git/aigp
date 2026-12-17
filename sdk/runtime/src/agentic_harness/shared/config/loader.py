"""YAML configuration loading with graceful fallback.

``load_yaml`` reads a YAML file into a plain dict, degrading to an empty dict
(with a warning) when the file is missing or malformed — so a process can still
start on env vars + model defaults. ``build_section`` maps one YAML section onto
a config model, letting the model's field defaults fill anything absent (single
source of truth = the model, not repeated defaults at the call site).
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TypeVar

logger = logging.getLogger(__name__)

_ModelT = TypeVar("_ModelT")


def load_yaml(path: str | Path, *, required: bool = False) -> dict:
    """Load a YAML file into a dict.

    Optional configuration preserves the historical defaults fallback. Required
    configuration fails closed on missing, malformed, or non-object content.
    """
    import yaml

    path = Path(path)
    try:
        with open(path) as f:
            data = yaml.safe_load(f) or {}
        if not isinstance(data, dict):
            raise ValueError(f"Config file {path} must contain a YAML object")
        logger.info("Loaded configuration from %s", path)
        return data
    except FileNotFoundError:
        if required:
            raise
        logger.warning("Config file not found at %s, using defaults + env vars", path)
        return {}
    except yaml.YAMLError as e:
        if required:
            raise ValueError(f"Error parsing required config file {path}") from e
        logger.warning("Error parsing config file %s: %s, using defaults + env vars", path, e)
        return {}


def build_section(model: type[_ModelT], data: dict | None, **overrides) -> _ModelT:
    """Construct ``model`` from a YAML section dict plus explicit overrides.

    Missing keys fall through to the model's field defaults. ``overrides`` win
    over the YAML data (e.g. a derived value computed elsewhere).
    """
    return model(**{**(data or {}), **overrides})
