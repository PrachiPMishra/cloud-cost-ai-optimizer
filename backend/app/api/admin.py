"""One-off maintenance endpoint for deployments where the database isn't
reachable from the operator's machine (e.g. Render's free Postgres behind
an IP allow-list). Disabled unless ADMIN_TOKEN is set; remove the env var
(or this module) once the maintenance is done.

It only runs idempotent operations: seeding reference pricing (skipped if
already present) and removing exact-duplicate usage rows.
"""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models.base import get_db
from app.pricing.seed_data import seed_pricing

router = APIRouter()

PRICING_PROVIDERS = ("aws", "synthetic")

_DEDUPE_SQL = text(
    """
    DELETE FROM usage_records
    WHERE id IN (
        SELECT id FROM (
            SELECT id,
                   ROW_NUMBER() OVER (
                       PARTITION BY resource_id, timestamp, usage_type
                       ORDER BY id
                   ) AS rn
            FROM usage_records
        ) ranked
        WHERE rn > 1
    )
    """
)


def require_admin_token(x_admin_token: str | None = Header(default=None)) -> None:
    expected = get_settings().admin_token
    if not expected:
        raise HTTPException(status_code=404, detail="Not Found")
    if x_admin_token is None or not hmac.compare_digest(x_admin_token, expected):
        raise HTTPException(status_code=403, detail="Invalid admin token")


@router.post("/maintenance", dependencies=[Depends(require_admin_token)])
def run_maintenance(db: Session = Depends(get_db)) -> dict:
    pricing_rows_inserted = {p: seed_pricing(db, provider=p) for p in PRICING_PROVIDERS}
    duplicates_removed = db.execute(_DEDUPE_SQL).rowcount
    db.commit()
    return {
        "pricing_rows_inserted": pricing_rows_inserted,
        "duplicate_usage_rows_removed": duplicates_removed,
    }
