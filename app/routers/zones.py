from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.reports import DailyRollup, IrrigationEvent
from app.services.analytics import daily_rollups, irrigation_events

router = APIRouter(prefix="/zones", tags=["Zones"])


@router.get("/{zone_id}/daily", response_model=list[DailyRollup])
def get_daily(
    zone_id: int,
    db: Annotated[Session, Depends(get_db)],
    start: Annotated[date, Query(alias="from", description="First local date, inclusive")],
    end: Annotated[date, Query(alias="to", description="Last local date, inclusive")],
):
    return daily_rollups(db, zone_id, start, end)


@router.get("/{zone_id}/irrigation-events", response_model=list[IrrigationEvent])
def get_irrigation_events(
    zone_id: int,
    db: Annotated[Session, Depends(get_db)],
    start: Annotated[date, Query(alias="from", description="First local date, inclusive")],
    end: Annotated[date, Query(alias="to", description="Last local date, inclusive")],
):
    return irrigation_events(db, zone_id, start, end)
