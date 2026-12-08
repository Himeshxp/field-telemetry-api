from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Name = Annotated[str, Field(min_length=1, max_length=200)]


class SeedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class SeedDevice(SeedModel):
    id: Annotated[str, Field(min_length=1, max_length=100)]
    type: Literal["flow_meter", "soil_moisture"]


class SeedZone(SeedModel):
    name: Name
    area_hectares: Annotated[float, Field(gt=0)]
    devices: list[SeedDevice]


class SeedFarm(SeedModel):
    name: Name
    timezone: Annotated[str, Field(min_length=1, max_length=100)]
    gateway_key: Annotated[str, Field(min_length=1, max_length=255, repr=False)]
    zones: list[SeedZone]

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Must be a valid IANA timezone") from None
        return value


class SeedData(SeedModel):
    farms: list[SeedFarm]

    @model_validator(mode="after")
    def unique_identifiers(self):
        def unique(values):
            return len(values) == len(set(values))

        if not unique([f.name for f in self.farms]) or not unique([f.gateway_key for f in self.farms]):
            raise ValueError("Farm names and gateway keys must be unique")
        if not unique([d.id for f in self.farms for z in f.zones for d in z.devices]):
            raise ValueError("Device IDs must be globally unique")
        if any(not unique([z.name for z in f.zones]) for f in self.farms):
            raise ValueError("Zone names must be unique within each farm")
        return self
