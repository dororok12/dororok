"""0.9.3: 관리자 웹 회원별 업로드 목록 (GET /admin/users/{id}/uploads). DB 스키마·기존 API는 그대로."""
from datetime import datetime, timedelta

import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import Event, Video
from app.services.analysis_service import CANCELLING
from tests.conftest import API


@pytest.fixture()
def admin_headers(client, make_user, monkeypatch):
    h, user, password = make_user()
    monkeypatch.setattr(settings, "admin_emails", user["email"])
    login = client.post(f"{API}/auth/login", json={"email": user["email"], "password": password}).json()
    assert login["user"]["role"] == "admin"
    return {"Authorization": f"Bearer {login['access_token']}"}


def _video(db, user_id, name, status, created_at, error=None, events=()):
    v = Video(user_id=user_id, original_filename=name, stored_path="x/source.mp4", size_bytes=1,
              status=status, error=error, created_at=created_at)
    db.add(v)
    db.flush()
    for i, t in enumerate(events):
        db.add(Event(video_id=v.id, kind="k", type=t, status="SUSPECTED", start_sec=i, end_sec=i + 1,
                     dedup_key=f"{v.id}-{i}", raw={}))
    return v.id


@pytest.fixture()
def uploads(make_user):
    """회원 A: 영상 4개 (완료+사건 3건, 실패, 취소 처리 중, 파일명 없음). 회원 B: 영상 1개."""
    _, a, _ = make_user()
    _, b, _ = make_user()
    t0 = datetime(2026, 12, 8, 3, 0, 0)  # UTC = 한국 12:00
    db = SessionLocal()
    try:
        ids = {
            "done": _video(db, a["user_id"], "OWD_20261125_124116_F.mp4", "done", t0,
                           events=["RED_LIGHT", "BUS_LANE", "RED_LIGHT"]),
            "failed": _video(db, a["user_id"], "broken.mp4", "failed", t0 + timedelta(minutes=1), error="invalid_upload"),
            "cancelled": _video(db, a["user_id"], "cancel.mp4", "failed", t0 + timedelta(minutes=2), error=CANCELLING),
            "noname": _video(db, a["user_id"], "", "queued", t0 + timedelta(minutes=3)),
            "other": _video(db, b["user_id"], "other.mp4", "done", t0, events=["SAFETY_ZONE"]),
        }
        db.commit()
    finally:
        db.close()
    return a, b, ids


def test_user_uploads_requires_admin(client, make_user, admin_headers):
    h, u, _ = make_user()
    path = f"{API}/admin/users/{u['user_id']}/uploads"
    assert client.get(path).status_code == 401
    assert client.get(path, headers=h).status_code == 403
    assert client.get(f"{API}/admin/users/999999/uploads", headers=admin_headers).status_code == 404


def test_user_uploads_list_and_counts(client, admin_headers, uploads):
    a, b, ids = uploads
    r = client.get(f"{API}/admin/users/{a['user_id']}/uploads", headers=admin_headers)
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["user_id"] == a["user_id"] and d["video_count"] == d["total"] == 4 and d["event_count"] == 3
    assert d["videos_by_status"] == {"done": 1, "failed": 1, "cancelled": 1, "queued": 1}
    assert d["events_by_type"] == [{"type": "RED_LIGHT", "type_label": "신호위반", "count": 2},
                                   {"type": "BUS_LANE", "type_label": "버스전용차로 통행", "count": 1}]

    items = d["items"]
    assert [v["id"] for v in items] == [ids["noname"], ids["cancelled"], ids["failed"], ids["done"]]  # 최근 순
    assert ids["other"] not in [v["id"] for v in items]  # 다른 회원 영상은 안 나옴
    by_id = {v["id"]: v for v in items}
    done = by_id[ids["done"]]
    assert done["name"] == "OWD_20261125_124116_F.mp4" and done["status_label"] == "완료" and done["event_count"] == 3
    assert done["created_at"].startswith("2026-12-08T03:00:00")  # UTC 그대로 (화면에서 +9시간)
    assert by_id[ids["failed"]]["status"] == "failed" and by_id[ids["failed"]]["status_label"] == "실패"
    assert by_id[ids["failed"]]["error"] == "invalid_upload" and by_id[ids["failed"]]["event_count"] == 0
    assert by_id[ids["cancelled"]]["status"] == "cancelled" and by_id[ids["cancelled"]]["status_label"] == "취소"
    assert by_id[ids["noname"]]["name"] == ids["noname"]  # 파일명이 없으면 영상 ID
    assert by_id[ids["noname"]]["status_label"] == "분석 대기"


def test_user_uploads_paging(client, admin_headers, uploads):
    a, _, ids = uploads
    d = client.get(f"{API}/admin/users/{a['user_id']}/uploads?limit=2&offset=2", headers=admin_headers).json()
    assert d["total"] == 4 and [v["id"] for v in d["items"]] == [ids["failed"], ids["done"]]
    assert d["event_count"] == 3 and len(d["events_by_type"]) == 2  # 통계는 페이지와 상관없이 전체


def test_user_uploads_empty_and_existing_list_unchanged(client, make_user, admin_headers, uploads):
    _, u, _ = make_user()
    d = client.get(f"{API}/admin/users/{u['user_id']}/uploads", headers=admin_headers).json()
    assert d == {"user_id": u["user_id"], "video_count": 0, "event_count": 0, "videos_by_status": {},
                 "events_by_type": [], "total": 0, "items": []}
    a = uploads[0]
    row = next(x for x in client.get(f"{API}/admin/users?q={a['email']}", headers=admin_headers).json()["items"])
    assert row["video_count"] == 4 and row["event_count"] == 3  # 기존 회원 목록 응답 그대로


def test_admin_page_has_uploads_toggle(client):
    js = client.get("/admin/admin.js").text
    assert "/uploads" in js and "toggleUploads" in js
