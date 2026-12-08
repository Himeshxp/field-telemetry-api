from typing import Any
import math

from pydantic import BaseModel, Field, field_validator


class TelemetryBatch(BaseModel):
    # Individual rows are validated in the service so one bad row cannot fail a batch.
    readings: list[Any] = Field(description="At most 500 raw readings; each is validated independently.")

    @field_validator("readings")
    @classmethod
    def standard_json_numbers(cls, readings):
       
        pending = list(readings)
        while pending:
            value = pending.pop()
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("Request must contain only finite JSON numbers")
            if isinstance(value, dict):
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
        return readings


class RejectedReading(BaseModel):
    index: int
    reason: str


class TelemetryResult(BaseModel):
    accepted: int = 0
    duplicates: int = 0
    rejected: list[RejectedReading] = Field(default_factory=list)
