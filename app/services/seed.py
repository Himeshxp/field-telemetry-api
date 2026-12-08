from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Device, Farm, Zone
from app.schemas.seed import SeedData


def seed_database(db: Session, data: SeedData) -> dict[str, int]:
    """Add missing topology atomically. Conflicts fail instead of silently moving devices."""
    counts = {"farms": 0, "zones": 0, "devices": 0}
    with db.begin():
        for source_farm in data.farms:
            farm = db.scalar(select(Farm).where(Farm.name == source_farm.name))
            if farm is None:
                farm = Farm(name=source_farm.name, timezone=source_farm.timezone, gateway_key=source_farm.gateway_key)
                db.add(farm)
                db.flush()
                counts["farms"] += 1
            elif (farm.timezone, farm.gateway_key) != (source_farm.timezone, source_farm.gateway_key):
                raise ValueError("Existing farm conflicts with seed; no changes were saved")
            for source_zone in source_farm.zones:
                zone = db.scalar(select(Zone).where(Zone.farm_id == farm.id, Zone.name == source_zone.name))
                if zone is None:
                    zone = Zone(farm_id=farm.id, name=source_zone.name, area_hectares=source_zone.area_hectares)
                    db.add(zone)
                    db.flush()
                    counts["zones"] += 1
                elif zone.area_hectares != source_zone.area_hectares:
                    raise ValueError("Existing zone conflicts with seed; no changes were saved")
                for source_device in source_zone.devices:
                    device = db.get(Device, source_device.id)
                    if device is None:
                        db.add(Device(id=source_device.id, zone_id=zone.id, type=source_device.type))
                        db.flush()
                        counts["devices"] += 1
                    elif (device.zone_id, device.type) != (zone.id, source_device.type):
                        raise ValueError("Existing device conflicts with seed; no changes were saved")
    return counts
