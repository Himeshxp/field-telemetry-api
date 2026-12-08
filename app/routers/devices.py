from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.reports import Gap, ReadingPage
from app.services.readings import find_gaps, list_readings

router = APIRouter(prefix="/devices", tags=["Devices"])


@router.get("/{device_id}/readings", response_model=ReadingPage)
def get_readings(
    device_id: str,
    db: Annotated[Session, Depends(get_db)],
    start: Annotated[AwareDatetime | None, Query(alias="from", description="Inclusive timestamp, with timezone")] = None,
    end: Annotated[AwareDatetime | None, Query(alias="to", description="Exclusive timestamp, with timezone")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    cursor: Annotated[str | None, Query(max_length=2048)] = None,
):
    return list_readings(db, device_id, start, end, limit, cursor)


@router.get("/{device_id}/gaps", response_model=list[Gap])
def get_gaps(device_id: str, db: Annotated[Session, Depends(get_db)]):
    return find_gaps(db, device_id)
