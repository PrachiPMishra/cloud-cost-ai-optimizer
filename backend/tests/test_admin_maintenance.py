import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.config import get_settings
from app.main import app
from app.models.base import SessionLocal
from app.models.resource import Resource
from app.models.usage_record import UsageRecord

URL = "/api/admin/maintenance"


@pytest.fixture()
def client():
    return TestClient(app)


@pytest.fixture()
def admin_token():
    settings = get_settings()
    original = settings.admin_token
    settings.admin_token = "test-secret"
    yield "test-secret"
    settings.admin_token = original


def test_disabled_when_no_token_configured(client) -> None:
    assert get_settings().admin_token == ""
    assert client.post(URL, headers={"X-Admin-Token": "anything"}).status_code == 404


def test_rejects_missing_or_wrong_token(client, admin_token) -> None:
    assert client.post(URL).status_code == 403
    assert client.post(URL, headers={"X-Admin-Token": "wrong"}).status_code == 403


def test_removes_duplicate_usage_rows_and_keeps_originals(client, admin_token) -> None:
    db = SessionLocal()
    ext = f"test-admin-{uuid.uuid4().hex[:8]}"
    resource = Resource(external_id=ext, name=ext, resource_type="Compute", provider="synthetic", region="us-east-1")
    db.add(resource)
    db.commit()
    db.refresh(resource)
    ts = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def row(usage_type):
        return UsageRecord(resource_id=resource.id, timestamp=ts, usage_type=usage_type,
                           quantity=1.0, unit="u", provider="synthetic", region="us-east-1")

    db.add_all([row("requests"), row("requests"), row("requests"), row("hours_used")])
    db.commit()
    try:
        response = client.post(URL, headers={"X-Admin-Token": admin_token})
        assert response.status_code == 200
        assert response.json()["duplicate_usage_rows_removed"] >= 2

        db.expire_all()
        remaining = db.query(UsageRecord).filter(UsageRecord.resource_id == resource.id).all()
        assert sorted(r.usage_type for r in remaining) == ["hours_used", "requests"]

        second = client.post(URL, headers={"X-Admin-Token": admin_token}).json()
        assert second["duplicate_usage_rows_removed"] == 0
        assert second["pricing_rows_inserted"] == {"aws": 0, "synthetic": 0}
    finally:
        db.execute(delete(UsageRecord).where(UsageRecord.resource_id == resource.id))
        db.execute(delete(Resource).where(Resource.id == resource.id))
        db.commit()
        db.close()
