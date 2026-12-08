import pytest
from pydantic import ValidationError

from app.schemas.seed import SeedData


@pytest.mark.parametrize("change", ["timezone", "area", "type", "duplicate_device", "duplicate_farm"])
def test_invalid_seed_rejected_before_writes(seed_data, change):
    raw = seed_data.model_dump()
    farm = raw["farms"][0]
    zone = farm["zones"][0]
    if change == "timezone":
        farm["timezone"] = "Not/A_Timezone"
    elif change == "area":
        zone["area_hectares"] = -1.0
    elif change == "type":
        zone["devices"][0]["type"] = "invalid"
    elif change == "duplicate_device":
        zone["devices"].append(zone["devices"][0].copy())
    else:
        raw["farms"].append(farm.copy())
    with pytest.raises(ValidationError):
        SeedData.model_validate(raw)
