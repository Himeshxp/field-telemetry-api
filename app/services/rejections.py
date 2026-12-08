from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Farm, Rejection
from app.schemas.reports import RejectionOut, RejectionPage


def list_rejections(
    db: Session, farm_id: int, reason: str | None, limit: int, after_id: int,
) -> RejectionPage:
    if db.get(Farm, farm_id) is None:
        raise HTTPException(status_code=404, detail="Farm not found")
    query = select(Rejection).where(Rejection.farm_id == farm_id, Rejection.id > after_id)
    if reason is not None:
        query = query.where(Rejection.reason == reason)
    rows = list(db.scalars(query.order_by(Rejection.id).limit(limit + 1)))
    return RejectionPage(
        items=[RejectionOut.model_validate(row) for row in rows[:limit]],
        next_after_id=rows[limit - 1].id if len(rows) > limit else None,
    )
