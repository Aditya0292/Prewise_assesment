import json
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

SCHEMA_VERSION = "1.0"
PACK = Path(__file__).resolve().parents[2] / "prompts" / "v1"
Language = Literal["en", "hi", "mr", "hi-Latn", "mr-Latn", "mixed", "und"]
Authority = Literal["decision_maker", "recommender", "other"]
Intent = Literal["purchase", "exploring", "non_buyer", "unclear"]
Risk = Literal[
    "human_request",
    "complaint",
    "legal",
    "abuse",
    "opt_out",
    "manipulation",
    "uncertain",
]
BusinessField = Literal[
    "need", "company", "location", "budget", "timeline", "authority", "intent"
]
BUSINESS_FIELDS: tuple[BusinessField, ...] = (
    "need",
    "company",
    "location",
    "budget",
    "timeline",
    "authority",
    "intent",
)
FieldText = Annotated[str, StringConstraints(min_length=1, max_length=240)]
Quote = Annotated[str, StringConstraints(min_length=1, max_length=360)]
TurnID = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
Days = Annotated[int, Field(ge=0, le=3650)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Budget(StrictModel):
    currency: Literal["INR", "USD", "EUR", "GBP"] | None
    min_amount: Annotated[Decimal, Field(ge=0, le=10**12, decimal_places=2)] | None
    max_amount: Annotated[Decimal, Field(ge=0, le=10**12, decimal_places=2)] | None

    @model_validator(mode="after")
    def ordered_bounds(self):
        if self.min_amount is None and self.max_amount is None:
            raise ValueError("A known budget needs a bound")
        if (
            self.min_amount is not None
            and self.max_amount is not None
            and self.min_amount > self.max_amount
        ):
            raise ValueError("Inverted budget")
        return self


class Timeline(StrictModel):
    min_days: Days | None
    max_days: Days | None
    original: Quote

    @model_validator(mode="after")
    def ordered_bounds(self):
        if (
            self.min_days is not None
            and self.max_days is not None
            and self.min_days > self.max_days
        ):
            raise ValueError("Inverted timeline")
        return self


class Evidence[T](StrictModel):
    value: T
    turn_id: TurnID
    quote: Quote


class Conflict(StrictModel):
    field: BusinessField
    turn_ids: Annotated[list[TurnID], Field(min_length=1, max_length=4)]


class Qualification(StrictModel):
    language: Language
    need: Evidence[FieldText] | None
    company: Evidence[FieldText] | None
    location: Evidence[FieldText] | None
    budget: Evidence[Budget] | None
    timeline: Evidence[Timeline] | None
    authority: Evidence[Authority] | None
    intent: Evidence[Intent] | None
    risk_flags: Annotated[list[Risk], Field(max_length=7)]
    missing_fields: Annotated[list[BusinessField], Field(max_length=7)]
    conflicts: Annotated[list[Conflict], Field(max_length=7)]

    @model_validator(mode="after")
    def consistent_shape(self):
        missing = {field for field in BUSINESS_FIELDS if getattr(self, field) is None}
        if missing != set(self.missing_fields) or len(self.missing_fields) != len(
            missing
        ):
            raise ValueError("Inconsistent missing fields")
        if len(set(self.risk_flags)) != len(self.risk_flags):
            raise ValueError("Duplicate risk flags")
        conflict_fields = {conflict.field for conflict in self.conflicts}
        if (
            len(conflict_fields) != len(self.conflicts)
            or not conflict_fields <= missing
        ):
            raise ValueError("Conflicting fields must be unknown")
        for conflict in self.conflicts:
            if len(set(conflict.turn_ids)) != len(conflict.turn_ids):
                raise ValueError("Duplicate conflict turn ID")
        return self


def schema_text() -> str:
    return (
        json.dumps(Qualification.model_json_schema(), indent=2, sort_keys=True) + "\n"
    )
