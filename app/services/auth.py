from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Farm

gateway_header = APIKeyHeader(name="X-Gateway-Key", auto_error=False)


def authenticate_gateway(
    key: Annotated[str | None, Depends(gateway_header)],
    db: Annotated[Session, Depends(get_db)],
) -> Farm:
    farm = db.scalar(select(Farm).where(Farm.gateway_key == key)) if key else None
    if farm is None:
        raise HTTPException(status_code=401, detail="Missing or invalid gateway key")
    return farm
