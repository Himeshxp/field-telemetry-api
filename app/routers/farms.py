from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.reports import RejectionPage
from app.services.rejections import list_rejections

router = APIRouter(prefix="/farms", tags=["Farms"])


@router.get("/{farm_id}/rejections", response_model=RejectionPage)
def get_rejections(
    farm_id: int,
    db: Annotated[Session, Depends(get_db)],
    reason: Annotated[str | None, Query(min_length=1, max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    after_id: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
):
    return list_rejections(db, farm_id, reason, limit, after_id)
