"""회의 결정사항(0.7.0): 회원 탈퇴, 카카오 로그인, 영상보관함 목록, 클립 삭제·다운로드,
원본 자동 삭제, 클립 3일 보관, 업로드 60개 제한, 관리자 API."""
import io
import json
import urllib.error
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import Event, User, Video
from app.services import clip_plan, kakao_service, retention_service
from app.services.auth_service import AuthError
from tests.conftest import API, wait_done


def _upload(client, headers, mp4, name="a.mp4"):
    return client.post(f"{API}/videos", headers=headers, files={"file": (name, mp4, "video/mp4")})


@pytest.fixture()
def done_video(client, make_user, sample_mp4):
    headers, user, password = make_user()
    r = _upload(client, headers, sample_mp4)
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    assert wait_done(client, headers, vid)["status"] == "done"
    events = client.get(f"{API}/videos/{vid}/events", headers=headers).json()
    assert events and events[0]["clip_status"] == "done"
    return SimpleNamespace(headers=headers, user=user, password=password, vid=vid, events=events)


def _db_update(model, key, **values):
    db = SessionLocal()
    try:
        obj = db.get(model, key)
        for k, v in values.items():
            setattr(obj, k, v)
        db.commit()
    finally:
        db.close()


def _exists(model, key) -> bool:
    db = SessionLocal()
    try:
        return db.get(model, key) is not None
    finally:
        db.close()


# ---------- 회원 탈퇴 ----------

def test_withdraw_deletes_everything(client, done_video):
    d = done_video
    clip = Path(SessionLocal().get(Event, d.events[0]["id"]).clip_path)
    assert clip.exists()
    r = client.request("DELETE", f"{API}/auth/me", headers=d.headers, json={"password": "wrong-password"})
    assert r.status_code == 401
    r = client.request("DELETE", f"{API}/auth/me", headers=d.headers, json={"password": d.password})
    assert r.status_code == 204
    assert client.get(f"{API}/auth/me", headers=d.headers).status_code == 401
    assert not _exists(Video, d.vid) and not clip.exists()
    assert not (settings.storage_dir / "uploads" / d.vid).exists()
    # 같은 이메일로 다시 가입할 수 있다
    r = client.post(f"{API}/auth/signup", json={"name": "다시", "email": d.user["email"], "password": "password123"})
    assert r.status_code == 201


# ---------- 카카오 로그인 ----------

def test_kakao_login(client, monkeypatch, make_user):
    monkeypatch.setattr(settings, "kakao_app_id", "")
    assert client.post(f"{API}/auth/kakao", json={"access_token": "t"}).status_code == 503

    monkeypatch.setattr(settings, "kakao_app_id", "123")
    profiles = {"tok-new": {"kakao_id": "k1", "email": None, "nickname": "카톡이"}}

    def fake(token):
        if token not in profiles:
            raise AuthError(kakao_service.BAD_TOKEN, 401)
        return profiles[token]
    monkeypatch.setattr(kakao_service, "fetch_profile", fake)

    assert client.post(f"{API}/auth/kakao", json={"access_token": "bad"}).status_code == 401
    r = client.post(f"{API}/auth/kakao", json={"access_token": "tok-new"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["is_new_user"] and body["user"]["login_type"] == "kakao" and body["user"]["email"] is None
    h = {"Authorization": f"Bearer {body['access_token']}"}
    assert client.get(f"{API}/auth/me", headers=h).json()["name"] == "카톡이"
    # 두 번째 로그인은 같은 회원
    r2 = client.post(f"{API}/auth/kakao", json={"access_token": "tok-new"}).json()
    assert not r2["is_new_user"] and r2["user"]["user_id"] == body["user"]["user_id"]
    # 카카오 회원은 이메일 로그인 불가, 탈퇴는 비밀번호 없이
    assert client.request("DELETE", f"{API}/auth/me", headers=h).status_code == 204

    # 카카오가 확인한 이메일이 이미 가입돼 있으면 그 회원에 연결
    _, user, password = make_user()
    profiles["tok-link"] = {"kakao_id": "k2", "email": user["email"], "nickname": "x"}
    r = client.post(f"{API}/auth/kakao", json={"access_token": "tok-link"}).json()
    assert r["user"]["user_id"] == user["user_id"] and not r["is_new_user"]
    assert r["user"]["login_type"] == "email"  # 비밀번호도 있으니 이메일 로그인도 계속 된다
    assert client.post(f"{API}/auth/login", json={"email": user["email"], "password": password}).status_code == 200


def test_kakao_login_with_code(client, monkeypatch):
    """웹뷰 앱(카카오 JS SDK): {code, redirect_uri} → 서버가 REST API 키로 토큰 교환 → 로그인."""
    monkeypatch.setattr(settings, "kakao_app_id", "")
    monkeypatch.setattr(settings, "kakao_rest_api_key", "")
    body = {"code": "c1", "redirect_uri": "https://localhost/oauth/kakao"}
    assert client.post(f"{API}/auth/kakao", json=body).status_code == 503  # REST API 키 없음

    monkeypatch.setattr(settings, "kakao_rest_api_key", "rest-key")
    monkeypatch.setattr(settings, "kakao_client_secret", "sec")
    sent = []

    class Resp:
        def __init__(self, data):
            self.data = data

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps(self.data).encode()

    def fake_urlopen(req, timeout=None):
        url = req.full_url
        if url.endswith("/oauth/token"):
            form = dict(urllib.parse.parse_qsl(req.data.decode()))
            sent.append(form)
            if form["code"] != "c1":
                raise urllib.error.HTTPError(url, 400, "bad", {}, io.BytesIO(
                    b'{"error":"invalid_grant","error_code":"KOE320"}'))
            return Resp({"access_token": "kakao-at", "token_type": "bearer"})
        assert req.headers["Authorization"] == "Bearer kakao-at"
        if url.endswith("/v2/user/me"):
            return Resp({"id": 777, "kakao_account": {"profile": {"nickname": "코드로"}}})
        raise AssertionError(url)  # KAKAO_APP_ID가 없으면 access_token_info는 부르지 않는다

    monkeypatch.setattr(kakao_service.urllib.request, "urlopen", fake_urlopen)

    r = client.post(f"{API}/auth/kakao", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["is_new_user"] and r.json()["user"]["name"] == "코드로"
    assert sent[-1] == {"grant_type": "authorization_code", "client_id": "rest-key", "client_secret": "sec",
                        "redirect_uri": "https://localhost/oauth/kakao", "code": "c1"}
    # 같은 카카오 계정으로 다시 → 같은 회원
    again = client.post(f"{API}/auth/kakao", json={**body, "redirect_uri": "http://localhost:5173/oauth/kakao"})
    assert again.status_code == 200 and again.json()["user"]["user_id"] == r.json()["user"]["user_id"]

    # 만료·재사용된 코드 401, 등록 안 된 redirect_uri 400, 형식 오류 422
    assert client.post(f"{API}/auth/kakao", json={**body, "code": "used"}).status_code == 401
    assert client.post(f"{API}/auth/kakao", json={**body, "redirect_uri": "https://evil.example/cb"}).status_code == 400
    assert client.post(f"{API}/auth/kakao", json={"code": "c1"}).status_code == 422
    assert client.post(f"{API}/auth/kakao", json={}).status_code == 422
    assert client.post(f"{API}/auth/kakao", json={**body, "access_token": "x"}).status_code == 422


# ---------- 영상보관함 목록 · 클립 삭제 · 다운로드 ----------

def test_library_list_download_and_delete(client, make_user, done_video):
    d = done_video
    page = client.get(f"{API}/events", headers=d.headers).json()
    assert page["total"] == len(d.events)
    item = page["items"][0]
    assert item["clip_expires_at"] and item["download_url"].endswith("&download=1")
    assert item["original_filename"] == "a.mp4"
    exp = datetime.fromisoformat(item["clip_expires_at"])
    assert timedelta(days=2, hours=23) < exp - datetime.now() <= timedelta(days=3)

    path = item["clip_url"].replace("http://testserver", "")
    r = client.get(path)
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("inline")
    r = client.get(path + "&download=1")
    assert r.status_code == 200 and r.headers["content-disposition"].startswith("attachment")

    assert client.get(f"{API}/events", headers=make_user()[0]).json() == {"total": 0, "items": []}
    assert client.get(f"{API}/events?clip_status=failed", headers=d.headers).json()["total"] == 0

    # 남의 사건은 못 지움
    eid = item["id"]
    assert client.delete(f"{API}/events/{eid}", headers=make_user()[0]).status_code == 404
    clip = Path(SessionLocal().get(Event, eid).clip_path)
    assert client.delete(f"{API}/events/{eid}", headers=d.headers).status_code == 204
    assert not clip.exists() and not _exists(Event, eid)
    assert _exists(Video, d.vid)  # 원본이 아직 있으므로 영상은 남는다


# ---------- 원본 자동 삭제 · 클립 보관 기간 ----------

def test_source_deleted_after_analysis(client, done_video, monkeypatch):
    d = done_video
    src = settings.storage_dir / "uploads" / d.vid
    assert src.exists()
    retention_service.run_once()
    assert src.exists()  # 분석 직후에는 아직 (SOURCE_KEEP_MIN 대기)

    old = datetime.now() - timedelta(minutes=settings.source_keep_min + 1)
    _db_update(Video, d.vid, updated_at=old)
    # 앞뒤 영상이 클립을 만드는 중이면 안 지운다
    busy = SimpleNamespace(status="processing", events=[])
    monkeypatch.setattr(clip_plan, "dependents", lambda db, v: [busy])
    retention_service.run_once()
    assert src.exists()
    monkeypatch.undo()

    _db_update(Video, d.vid, updated_at=old)
    retention_service.run_once()
    assert not src.exists()
    v = client.get(f"{API}/videos/{d.vid}", headers=d.headers).json()
    assert v["source_deleted"] is True and v["clips_done"] == len(d.events)
    assert client.post(f"{API}/videos/{d.vid}/analyze", headers=d.headers).status_code == 409
    assert client.post(f"{API}/videos/{d.vid}/clips", headers=d.headers).status_code == 409
    # 클립은 그대로 재생된다
    clip_path = client.get(f"{API}/events", headers=d.headers).json()["items"][0]["clip_url"].replace(
        "http://testserver", "")
    assert client.get(clip_path).status_code == 200

    # 3일이 지나면 클립과 사건이 지워지고, 남은 게 없으니 영상 기록도 정리된다
    for e in d.events:
        _db_update(Event, e["id"], clip_expires_at=datetime.now() - timedelta(seconds=1))
    retention_service.run_once()
    assert client.get(f"{API}/events", headers=d.headers).json()["total"] == 0
    assert not _exists(Video, d.vid)


def test_source_kept_while_user_is_uploading(client, done_video):
    d = done_video
    _db_update(Video, d.vid, updated_at=datetime.now() - timedelta(hours=1))
    r = client.post(f"{API}/uploads", headers=d.headers, json={"filename": "b.mp4", "total_size": 10})
    assert r.status_code == 201
    retention_service.run_once()
    assert (settings.storage_dir / "uploads" / d.vid).exists()
    client.delete(f"{API}/uploads/{r.json()['upload_id']}", headers=d.headers)
    retention_service.run_once()
    assert not (settings.storage_dir / "uploads" / d.vid).exists()


def test_source_kept_until_all_user_videos_finished(client, done_video):
    """같은 회원의 다른 영상이 아직 분석 중이면, 끝난 영상의 원본도 지우지 않는다."""
    d = done_video
    src = settings.storage_dir / "uploads" / d.vid
    old = datetime.now() - timedelta(hours=1)
    _db_update(Video, d.vid, updated_at=old)
    other_id = "00000000-0000-4000-8000-000000000001"
    db = SessionLocal()
    try:
        other = Video(id=other_id, user_id=d.user["user_id"],
                      original_filename="b.mp4", stored_path="x", size_bytes=1, status="processing")
        db.add(other)
        db.commit()
    finally:
        db.close()
    retention_service.run_once()
    assert src.exists()  # 다른 영상이 분석 중

    # 그 영상도 끝났지만 막 끝났으면 SOURCE_KEEP_MIN 동안은 남긴다 (앱이 결과를 받아 갈 시간)
    _db_update(Video, other_id, status="done", updated_at=datetime.now())
    retention_service.run_once()
    assert src.exists()

    _db_update(Video, other_id, updated_at=old)
    retention_service.run_once()
    assert not src.exists()
    assert client.get(f"{API}/videos/{d.vid}", headers=d.headers).json()["source_deleted"] is True


def test_source_not_deleted_when_disabled(client, done_video, monkeypatch):
    monkeypatch.setattr(settings, "delete_source_after_analysis", False)
    _db_update(Video, done_video.vid, updated_at=datetime.now() - timedelta(hours=1))
    retention_service.run_once()
    assert (settings.storage_dir / "uploads" / done_video.vid).exists()


def test_failed_source_kept_for_retry(client, done_video, monkeypatch):
    """분석이 실패한 영상의 원본은 다시 분석할 수 있게 자동 삭제하지 않는다 (FAILED_SOURCE_KEEP_DAYS=0: 무기한)."""
    d = done_video
    src = settings.storage_dir / "uploads" / d.vid
    _db_update(Video, d.vid, status="failed", error="analysis_failed", updated_at=datetime.now() - timedelta(days=30))
    retention_service.run_once()
    assert src.exists()
    assert client.get(f"{API}/videos/{d.vid}", headers=d.headers).json()["source_deleted"] is False

    # 보관 기간을 정하면 실패한 지 그만큼 지난 원본만 지운다
    monkeypatch.setattr(settings, "failed_source_keep_days", 7)
    _db_update(Video, d.vid, updated_at=datetime.now() - timedelta(days=6))
    retention_service.run_once()
    assert src.exists()
    monkeypatch.setattr(settings, "failed_source_keep_days", 0)

    # 원본이 남아 있으니 다시 분석할 수 있다
    assert client.post(f"{API}/videos/{d.vid}/analyze", headers=d.headers).status_code == 202
    assert wait_done(client, d.headers, d.vid)["status"] == "done"


def test_failed_source_deleted_after_keep_days(client, done_video, monkeypatch):
    d = done_video
    src = settings.storage_dir / "uploads" / d.vid
    monkeypatch.setattr(settings, "failed_source_keep_days", 7)
    _db_update(Video, d.vid, status="failed", error="analysis_failed", updated_at=datetime.now() - timedelta(days=8))
    retention_service.run_once()
    assert not src.exists()
    assert client.get(f"{API}/videos/{d.vid}", headers=d.headers).json()["source_deleted"] is True


# ---------- 업로드 개수 제한 ----------

def test_upload_limit(client, make_user, monkeypatch):
    monkeypatch.setattr(settings, "max_active_uploads", 2)
    h = make_user()[0]
    for i in range(2):
        assert client.post(f"{API}/uploads", headers=h, json={"filename": f"{i}.mp4", "total_size": 10}).status_code == 201
    r = client.post(f"{API}/uploads", headers=h, json={"filename": "x.mp4", "total_size": 10})
    assert r.status_code == 429 and "2개" in r.json()["detail"]
    assert client.post(f"{API}/videos", headers=h, files={"file": ("x.mp4", b"0", "video/mp4")}).status_code == 429
    # 다른 회원은 상관없음
    assert client.post(f"{API}/uploads", headers=make_user()[0],
                       json={"filename": "y.mp4", "total_size": 10}).status_code == 201


# ---------- 관리자 ----------

def test_admin(client, make_user, done_video, monkeypatch):
    d = done_video
    h_user = make_user()[0]
    assert client.get(f"{API}/admin/stats", headers=h_user).status_code == 403
    assert client.get(f"{API}/admin/stats").status_code == 401

    h_admin, admin, password = make_user()
    monkeypatch.setattr(settings, "admin_emails", admin["email"].upper())
    login = client.post(f"{API}/auth/login", json={"email": admin["email"], "password": password}).json()
    assert login["user"]["role"] == "admin"

    stats = client.get(f"{API}/admin/stats", headers=h_admin).json()
    assert stats["users"] >= 3 and stats["admins"] >= 1 and "uploads" in stats["storage_bytes"]
    users = client.get(f"{API}/admin/users", headers=h_admin, params={"q": d.user["email"]}).json()
    assert users["total"] == 1 and users["items"][0]["video_count"] == 1
    vids = client.get(f"{API}/admin/videos", headers=h_admin, params={"user_id": d.user["user_id"]}).json()
    assert vids["items"][0]["id"] == d.vid and vids["items"][0]["user_email"] == d.user["email"]
    evs = client.get(f"{API}/admin/events", headers=h_admin, params={"user_id": d.user["user_id"]}).json()
    assert evs["total"] == len(d.events)
    # 관리자는 남의 클립도 토큰으로 볼 수 있다
    eid = d.events[0]["id"]
    assert client.get(f"{API}/events/{eid}/clip", headers=h_admin).status_code == 200
    assert client.get(f"{API}/events/{eid}/clip", headers=h_user).status_code == 404

    # 역할 바꾸기
    uid = client.get(f"{API}/auth/me", headers=h_user).json()["user_id"]
    assert client.patch(f"{API}/admin/users/{uid}", headers=h_admin, json={"role": "boss"}).status_code == 400
    assert client.patch(f"{API}/admin/users/{uid}", headers=h_admin, json={"role": "admin"}).json()["role"] == "admin"
    assert client.get(f"{API}/admin/stats", headers=h_user).status_code == 200
    assert client.patch(f"{API}/admin/users/{admin['user_id']}", headers=h_admin,
                        json={"role": "user"}).status_code == 400  # 자기 권한은 못 뺌

    # 강제 탈퇴
    assert client.delete(f"{API}/admin/users/{d.user['user_id']}", headers=h_admin).status_code == 204
    assert not _exists(User, d.user["user_id"]) and not _exists(Video, d.vid)
