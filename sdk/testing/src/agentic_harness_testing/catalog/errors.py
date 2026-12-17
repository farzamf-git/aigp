"""Catalog loading and validation errors."""


class CatalogError(ValueError):
    """Base error for invalid certification catalogs."""


class ManifestDecodeError(CatalogError):
    """A manifest document could not be decoded or validated."""


class CatalogValidationError(CatalogError):
    """A loaded catalog violates cross-manifest invariants."""
