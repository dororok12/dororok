"""관리자 웹 (0.8.0): /admin 화면 서빙, 분석 대기열 보기, 대기 영상 일괄 취소."""
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app.config import settings
from app.db import SessionLocal
from app.services import analysis_service, video_service
from tests.conftest import API


@pytest.fixture()
def admin_headers(client, make_user, monkeypatch):
    h, user, password = make_user()
    monkeypatch.setattr(settings, "admin_emails", user["email"])
    login = client.post(f"{API}/auth/login", json={"email": user["email"], "password": password}).json()
    assert login["user"]["role"] == "admin"
    return {"Authorization": f"Bearer {login['access_token']}"}


@pytest.fixture()
def held_jobs(monkeypatch):
    """작업 스레드에 넘기는 작업을 실행하지 않고 모아 둔다 (영상이 queued에 머문다)."""
    jobs = []
    monkeypatch.setattr(analysis_service, "_submit", lambda fn, vid: jobs.append((fn, vid)))
    return jobs


def _upload(client, headers, mp4):
    r = client.post(f"{API}/videos", headers=headers, files={"file": ("a.mp4", mp4, "video/mp4")})
    assert r.status_code == 201, r.text
    return r.json()["id"]


# ---------- 화면 서빙 ----------

@pytest.fixture()
def user_dist(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<!doctype html><title>user-site</title>", encoding="utf-8")
    monkeypatch.setattr(settings, "web_dist_dir", tmp_path)


def test_admin_page_served_before_user_site(client, user_dist):
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code in (307, 308) and r.headers["location"] == "/admin/"
    r = client.get("/admin/")
    assert r.status_code == 200 and "도로록 관리자" in r.text and "user-site" not in r.text
    assert r.headers["cache-control"] == "no-cache"
    assert "sessionStorage" in client.get("/admin/admin.js").text
    assert client.get("/admin/admin.css").status_code == 200
    assert client.get("/admin/no-such-file.js").status_code == 404   # 사용자 웹 index.html로 넘어가지 않음
    assert "user-site" in client.get("/").text and "user-site" in client.get("/login").text  # 사용자 웹은 그대로
    assert client.get(f"{API}/admin/stats").status_code == 401  # 관리자 API는 그대로


# ---------- 분석 대기열 ----------

def test_queue_requires_admin(client, make_user):
    h = make_user()[0]
    assert client.get(f"{API}/admin/queue").status_code == 401
    assert client.get(f"{API}/admin/queue", headers=h).status_code == 403
    assert client.post(f"{API}/admin/queue/cancel-queued", headers=h).status_code == 403


def test_queue_and_cancel_all_queued(client, make_user, admin_headers, sample_mp4, held_jobs):
    h = make_user()[0]
    q1, q2, busy = (_upload(client, h, sample_mp4) for _ in range(3))
    db = SessionLocal()
    try:
        assert analysis_service._start_if_queued(db, busy)  # 작업 스레드가 가져간 영상 (processing)
    finally:
        db.close()

    q = client.get(f"{API}/admin/queue", headers=admin_headers).json()
    queued_ids = [v["id"] for v in q["queued"]]
    assert {q1, q2} <= set(queued_ids) and queued_ids.index(q1) < queued_ids.index(q2)  # 먼저 올린 순서
    assert busy in [v["id"] for v in q["processing"]] and busy not in queued_ids
    assert q["counts"]["queued"] >= 2 and q["counts"]["processing"] >= 1 and "failed" in q["counts"]
    assert q["queued"][0]["user_email"]
    assert q["gpu"]["mode"] == "mock" and q["gpu"]["online"] is None and q["gpu"]["last_seen_at"] is None

    r = client.post(f"{API}/admin/queue/cancel-queued", headers=admin_headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert {q1, q2} <= set(body["cancelled"]) and busy not in body["cancelled"]
    for vid in (q1, q2):
        assert client.get(f"{API}/videos/{vid}", headers=h).status_code == 404
        assert not video_service.upload_dir(vid).exists()
    # 분석 중 영상은 그대로
    assert client.get(f"{API}/videos/{busy}", headers=h).json()["status"] == "processing"
    assert video_service.upload_dir(busy).exists()
    assert client.get(f"{API}/admin/queue", headers=admin_headers).json()["counts"]["queued"] == 0
    # 붙잡아 둔 작업이 나중에 돌아도 취소된 영상은 다시 생기지 않는다
    for fn, vid in held_jobs:
        if vid != busy:
            fn(vid)
    assert not video_service.upload_dir(q1).exists()

    # 대기 영상이 없으면 빈 결과
    assert client.post(f"{API}/admin/queue/cancel-queued", headers=admin_headers).json() == {"cancelled": [], "skipped": []}


def test_cancel_all_skips_when_worker_wins(client, make_user, admin_headers, sample_mp4, held_jobs, monkeypatch):
    """목록을 읽은 뒤 취소 직전에 작업 스레드가 가져가면 건너뛰고(skipped) 나머지는 계속 취소한다."""
    h = make_user()[0]
    a, b = _upload(client, h, sample_mp4), _upload(client, h, sample_mp4)
    real_cancel = analysis_service.cancel_queued

    def racing_cancel(db, video):
        if video.id == a:  # 이 영상은 작업 스레드가 먼저 가져감
            other = SessionLocal()
            try:
                assert analysis_service._start_if_queued(other, a)
            finally:
                other.close()
        return real_cancel(db, video)

    monkeypatch.setattr(analysis_service, "cancel_queued", racing_cancel)
    body = client.post(f"{API}/admin/queue/cancel-queued", headers=admin_headers).json()
    assert b in body["cancelled"] and a not in body["cancelled"]
    assert [s["id"] for s in body["skipped"]] == [a] and "분석이 시작" in body["skipped"][0]["reason"]
    assert client.get(f"{API}/videos/{a}", headers=h).json()["status"] == "processing"


REAL_SCRIPT = textwrap.dedent('''
    import os, subprocess, tempfile, time
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp(prefix="dororok-admin-"))
    os.environ.update({"APP_ENV": "local", "DATABASE_URL": f"sqlite:///{tmp / 't.db'}", "STORAGE_DIR": str(tmp / "s"),
        "JWT_SECRET": "j" * 40, "ANALYZER": "real", "DOROROK_WORKER_TOKEN": "w" * 40, "GPU_POLL_SEC": "30",
        "PUBLIC_BASE_URL": "http://testserver", "ADMIN_EMAILS": "a@example.com"})
    from fastapi.testclient import TestClient
    from app.main import app
    from app.services import gpu_service, video_service
    mp4 = tmp / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10", "-pix_fmt", "yuv420p",
                    str(mp4)], check=True, capture_output=True)
    data = mp4.read_bytes()
    API = "/api/v1"
    W = {"Authorization": "Bearer " + "w" * 40, "Content-Type": "application/json"}

    def upload_and_wait_queue(H):
        r = c.post(f"{API}/videos", headers=H, files={"file": ("a.mp4", data, "video/mp4")})
        assert r.status_code == 201, r.text
        vid = r.json()["id"]
        for _ in range(50):
            if gpu_service.queue().status(vid):
                return vid
            time.sleep(0.1)
        raise AssertionError("큐에 안 들어감")

    with TestClient(app) as c:
        assert c.post(f"{API}/auth/signup", json={"name": "a", "email": "a@example.com", "password": "password123"}).status_code == 201
        tok = c.post(f"{API}/auth/login", json={"email": "a@example.com", "password": "password123"}).json()
        assert tok["user"]["role"] == "admin"
        H = {"Authorization": f"Bearer {tok['access_token']}"}

        # 1) 워커가 아직 안 왔으면 접속 기록 없음. 토큰이 틀린 요청은 접속으로 치지 않는다
        g = c.get(f"{API}/admin/queue", headers=H).json()["gpu"]
        assert g["mode"] == "real" and g["last_seen_at"] is None and g["online"] is False, g
        assert c.post("/gpu/jobs/claim", headers={**W, "Authorization": "Bearer wrong"}, content=b"{}").status_code == 401
        assert c.get(f"{API}/admin/queue", headers=H).json()["gpu"]["last_seen_at"] is None

        # 2) 대기 영상 2개 → GPU 큐에 queued 2
        v1, v2 = upload_and_wait_queue(H), upload_and_wait_queue(H)
        q = c.get(f"{API}/admin/queue", headers=H).json()
        assert q["counts"]["queued"] == 2 and q["gpu"]["jobs_by_state"] == {"queued": 2}, q

        # 3) 워커가 하나를 가져가면 접속 중, 그 영상은 일괄 취소에서 건너뜀
        r = c.post("/gpu/jobs/claim", headers=W, content=b"{}")
        assert r.status_code == 200 and r.json()["upload_id"] == v1, r.text
        g = c.get(f"{API}/admin/queue", headers=H).json()["gpu"]
        assert g["online"] is True and g["seconds_ago"] < 30 and g["last_seen_at"], g
        assert g["jobs_by_state"] == {"queued": 1, "running": 1}, g
        body = c.post(f"{API}/admin/queue/cancel-queued", headers=H).json()
        assert body["cancelled"] == [v2] and [s["id"] for s in body["skipped"]] == [v1], body
        assert gpu_service.queue().status(v2) is None and not video_service.upload_dir(v2).exists()
        assert gpu_service.queue().status(v1)["state"] == "running" and video_service.upload_dir(v1).exists()
    print("ADMIN_REAL_OK")
''')


def test_queue_real_gpu_worker_seen():
    backend = Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "-c", REAL_SCRIPT], cwd=backend, capture_output=True, text=True, timeout=120,
                       env={**__import__("os").environ, "PYTHONPATH": str(backend)})
    assert "ADMIN_REAL_OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
