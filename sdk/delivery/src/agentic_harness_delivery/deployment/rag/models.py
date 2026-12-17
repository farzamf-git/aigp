"""Application-neutral desired state for managed RAG infrastructure."""

from __future__ import annotations

import re
from dataclasses import dataclass

_PORTABLE_ID = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
_PREFIX = re.compile(r"^(?!/)(?!.*//)[A-Za-z0-9!_.*'()/-]{1,300}$")


@dataclass(frozen=True, slots=True)
class ManagedRagStackSpec:
    """Parameters for one application-owned managed Knowledge Base stack."""

    application_id: str
    environment: str
    source_prefix: str = "published/"
    metadata_prefix: str = "metadata/"
    maximum_file_size_mb: int = 50
    deletion_protection_threshold: int = 15
    acl_enabled: bool = False
    global_acl_s3_uri: str | None = None

    def __post_init__(self) -> None:
        if not _PORTABLE_ID.fullmatch(self.application_id):
            raise ValueError("application_id must be a portable lowercase identifier")
        if not _PORTABLE_ID.fullmatch(self.environment):
            raise ValueError("environment must be a portable lowercase identifier")
        for label, value in (
            ("source_prefix", self.source_prefix),
            ("metadata_prefix", self.metadata_prefix),
        ):
            if not _PREFIX.fullmatch(value) or not value.endswith("/"):
                raise ValueError(f"{label} must be a relative S3 prefix ending in '/'")
        if not 1 <= self.maximum_file_size_mb <= 500:
            raise ValueError("maximum_file_size_mb must be between 1 and 500")
        if not 0 <= self.deletion_protection_threshold <= 100:
            raise ValueError("deletion_protection_threshold must be between 0 and 100")
        if self.acl_enabled != bool(self.global_acl_s3_uri):
            raise ValueError("acl_enabled and global_acl_s3_uri must be configured together")
        if self.global_acl_s3_uri and not self.global_acl_s3_uri.startswith("s3://"):
            raise ValueError("global_acl_s3_uri must use s3://")

    def cloudformation_parameters(self) -> dict[str, str]:
        """Return deterministic CloudFormation parameter values."""

        return {
            "ApplicationId": self.application_id,
            "Environment": self.environment,
            "SourcePrefix": self.source_prefix,
            "MetadataPrefix": self.metadata_prefix,
            "MaximumFileSizeInMegaBytes": str(self.maximum_file_size_mb),
            "DeletionProtectionThreshold": str(self.deletion_protection_threshold),
            "AclEnabled": "true" if self.acl_enabled else "false",
            "GlobalAclS3Uri": self.global_acl_s3_uri or "",
        }
