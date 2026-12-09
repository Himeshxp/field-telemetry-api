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

        farm_names = []
        gateway_keys = []
        device_ids = []
        zone_names_by_farm = []
        for farm in self.farms:
            farm_names.append(farm.name)
            gateway_keys.append(farm.gateway_key)
            zone_names = []
            for zone in farm.zones:
                zone_names.append(zone.name)
                for device in zone.devices:
                    device_ids.append(device.id)
            zone_names_by_farm.append(zone_names)

        if not unique(farm_names) or not unique(gateway_keys):
            raise ValueError("Farm names and gateway keys must be unique")
        if not unique(device_ids):
            raise ValueError("Device IDs must be globally unique")
        for zone_names in zone_names_by_farm:
            if not unique(zone_names):
                raise ValueError("Zone names must be unique within each farm")
        return self
