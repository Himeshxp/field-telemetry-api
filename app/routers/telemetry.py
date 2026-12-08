from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Farm
from app.schemas.telemetry import TelemetryBatch, TelemetryResult
from app.services.auth import authenticate_gateway
from app.services.telemetry import ingest

router = APIRouter(tags=["Telemetry"])


@router.post("/telemetry", response_model=TelemetryResult)
def post_telemetry(
    batch: TelemetryBatch,
    farm: Annotated[Farm, Depends(authenticate_gateway)],
    db: Annotated[Session, Depends(get_db)],
):
    if len(batch.readings) > 500:
        raise HTTPException(status_code=413, detail="A batch may contain at most 500 readings")
    return ingest(db, farm.id, batch.readings)
