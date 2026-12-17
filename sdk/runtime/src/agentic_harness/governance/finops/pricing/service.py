"""Exact rate-card pricing from immutable provider snapshots."""

from __future__ import annotations

import base64
import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from threading import RLock

from agentic_harness.governance.finops.contracts.models import (
    CostEstimate,
    PricingStatus,
    RateCardSnapshot,
    SignedRateCardArtifact,
)


class StaticRateCardProvider:
    """Return an injected snapshot; refresh is an explicit deployment concern."""

    def __init__(self, snapshot: RateCardSnapshot) -> None:
        self._snapshot = snapshot

    def snapshot(self) -> RateCardSnapshot:
        return self._snapshot


def canonical_rate_card_payload(snapshot: RateCardSnapshot) -> bytes:
    """Return the stable UTF-8 payload signed by deployment automation."""

    return json.dumps(
        snapshot.model_dump(mode="json", round_trip=True),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


class KmsSignedRateCardProvider:
    """Load a signed S3 artifact and verify integrity/freshness with AWS KMS.

    Signature verification happens on load. Every access still enforces the
    signed validity window; an expired artifact is atomically refreshed or the
    request fails closed rather than using stale prices.
    """

    def __init__(
        self,
        *,
        bucket: str,
        key: str,
        signing_key_ref: str,
        region_name: str | None = None,
        s3_client=None,
        kms_client=None,
        clock=None,
    ) -> None:
        if not bucket or not key or not signing_key_ref:
            raise ValueError("signed rate card requires bucket, key, and signing key")
        if s3_client is None or kms_client is None:
            import boto3

            s3_client = s3_client or boto3.client("s3", region_name=region_name)
            kms_client = kms_client or boto3.client("kms", region_name=region_name)
        self._bucket = bucket
        self._key = key
        self._signing_key_ref = signing_key_ref
        self._s3 = s3_client
        self._kms = kms_client
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = RLock()
        self._artifact = self._load()

    def _load(self) -> SignedRateCardArtifact:
        response = self._s3.get_object(Bucket=self._bucket, Key=self._key)
        body = response["Body"]
        try:
            raw = body.read()
        finally:
            body.close()
        artifact = SignedRateCardArtifact.model_validate_json(raw)
        if artifact.signing_key_ref != self._signing_key_ref:
            raise ValueError("rate-card signing key does not match deployment binding")
        now = self._clock()
        if now < artifact.issued_at or now >= artifact.expires_at:
            raise ValueError("rate-card artifact is not currently valid")
        payload = canonical_rate_card_payload(artifact.snapshot)
        digest = hashlib.sha256(payload).hexdigest()
        if digest != artifact.payload_sha256:
            raise ValueError("rate-card payload digest mismatch")
        verification = self._kms.verify(
            KeyId=self._signing_key_ref,
            Message=bytes.fromhex(digest),
            MessageType="DIGEST",
            Signature=base64.b64decode(artifact.signature_b64, validate=True),
            SigningAlgorithm=artifact.signing_algorithm,
        )
        if not verification.get("SignatureValid", False):
            raise ValueError("rate-card KMS signature is invalid")
        return artifact

    def snapshot(self) -> RateCardSnapshot:
        with self._lock:
            now = self._clock()
            if self._artifact.issued_at <= now < self._artifact.expires_at:
                return self._artifact.snapshot
            self._artifact = self._load()
            return self._artifact.snapshot

    def refresh(self) -> RateCardSnapshot:
        """Atomically verify and replace the cached signed artifact."""

        with self._lock:
            self._artifact = self._load()
            return self._artifact.snapshot


class CostEstimator:
    """Price usage quantities with exact Decimal arithmetic."""

    def __init__(self, rate_cards) -> None:
        self._rate_cards = rate_cards

    def estimate(
        self,
        *,
        service: str,
        operation: str,
        quantities: dict[str, Decimal | int | str],
        resource_ref: str | None = None,
        pricing_dimensions: dict[str, str] | None = None,
        require_exact_dimensions: bool = False,
    ) -> CostEstimate:
        snapshot = self._rate_cards.snapshot()
        amount = Decimal("0")
        missing: list[str] = []
        priced = 0
        for unit in sorted(quantities):
            quantity = Decimal(str(quantities[unit]))
            if quantity < 0 or not quantity.is_finite():
                raise ValueError("usage quantities must be finite and non-negative")
            line = snapshot.line_for(
                service=service,
                operation=operation,
                unit=unit,
                resource_ref=resource_ref,
                dimensions=pricing_dimensions,
                require_exact_dimensions=require_exact_dimensions,
            )
            if line is None:
                if quantity:
                    missing.append(unit)
                continue
            amount += (quantity / line.unit_size) * line.price_per_unit
            priced += 1
        if missing and priced:
            status = PricingStatus.PARTIAL
        elif missing:
            status = PricingStatus.UNPRICED
        else:
            status = PricingStatus.PRICED
        return CostEstimate(
            amount=amount,
            currency=snapshot.currency,
            pricing_status=status,
            rate_card_version=snapshot.version,
            unpriced_units=tuple(missing),
        )
