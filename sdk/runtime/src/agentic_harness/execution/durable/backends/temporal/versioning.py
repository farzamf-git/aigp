"""Temporal Worker release identity."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class WorkerRelease:
    deployment_name: str
    build_id: str

    def validate(self) -> None:
        if not self.deployment_name.strip() or not self.build_id.strip():
            raise ValueError("Temporal production workers require deployment_name and build_id")


__all__ = ["WorkerRelease"]
