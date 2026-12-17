"""Read-only owner ledger balances; commitments are never provider invoices."""
from decimal import Decimal
from typing import Annotated

from pydantic import AwareDatetime, Field, model_serializer, model_validator

from agentic_harness.shared.contracts import ImmutableSchema

Ref = Annotated[str, Field(min_length=1, max_length=512)]
BALANCE_FIELDS = (
    "committed_balance", "remaining_balance", "uncertain_liability",
    "priced_usage_estimate", "ledger_ref", "evidence_refs", "window_start", "window_end",
    "counter_ref", "counter_version",
)


class BudgetBalanceDetails(ImmutableSchema):
    """Additive evidence fields. Absent values preserve the legacy wire shape."""
    committed_balance: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    remaining_balance: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    uncertain_liability: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    priced_usage_estimate: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)
    ledger_ref: Ref | None = None
    evidence_refs: tuple[Ref, ...] = Field(default=(), max_length=32)
    window_start: AwareDatetime | None = None
    window_end: AwareDatetime | None = None
    counter_ref: Ref | None = None
    counter_version: int | None = Field(default=None, ge=0)

    @model_validator(mode="before")
    @classmethod
    def counter_version_is_not_boolean(cls, value):
        if isinstance(value, dict) and value.get("counter_version") is not None:
            version = value["counter_version"]
            if type(version) not in (int, Decimal):
                raise ValueError("Budget counter version must be an integer")
        return value

    @model_serializer(mode="wrap")
    def preserve_legacy_wire(self, handler):
        value = handler(self)
        for field in BALANCE_FIELDS:
            if value.get(field) is None or field == "evidence_refs" and not value.get(field):
                value.pop(field, None)
        return value

    @model_validator(mode="after")
    def coherent_owner_balances(self):
        amounts = (self.committed_balance, self.remaining_balance,
                   self.uncertain_liability, self.priced_usage_estimate)
        if any(value is not None for value in amounts) and (
            self.ledger_ref is None or not self.evidence_refs
            or self.window_start is None or self.window_end is None
        ):
            raise ValueError("Detailed budget balances require ledger, evidence and accounting window")
        if len(set(self.evidence_refs)) != len(self.evidence_refs):
            raise ValueError("Budget balance evidence references must be unique")
        if (self.counter_ref is None) != (self.counter_version is None):
            raise ValueError("Budget counter identity and version must be paired")
        if (self.window_start is None) != (self.window_end is None) or (
            self.window_start is not None and self.window_end <= self.window_start
        ):
            raise ValueError("Budget accounting window must advance")
        committed = self.committed_balance
        legacy = getattr(self, "usage", None)
        if committed is not None and legacy is not None and committed != legacy:
            raise ValueError("Legacy commitment and explicit committed balance disagree")
        if (self.uncertain_liability is not None or self.priced_usage_estimate is not None) and committed is None:
            raise ValueError("Budget commitment components require an explicit committed balance")
        known_components = sum((value for value in (self.uncertain_liability, self.priced_usage_estimate)
                                if value is not None), Decimal(0))
        if committed is not None and known_components > committed:
            raise ValueError("Budget commitment components exceed the committed balance")
        if self.remaining_balance is not None:
            reserved = getattr(self, "reserved", None)
            limit = getattr(self, "limit", None)
            if committed is None or reserved is None or limit is None:
                raise ValueError("Remaining allowance requires observed committed and reserved balances")
            if self.remaining_balance != max(Decimal(0), limit - committed - reserved):
                raise ValueError("Remaining allowance differs from the observed budget balances")
        return self
