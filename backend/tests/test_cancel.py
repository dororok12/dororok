"""분석 대기(queued) 영상 취소: DELETE /videos/{id} (0.7.3).

- mock: 작업 스레드에 넘기는 것을 잠시 붙잡아 영상을 queued에 두고 취소 → 204, 파일·행 삭제, 업로드 한도에서 바로 빠짐
- 작업 스레드가 먼저 가져간 직후(processing) 취소 → 409
- real(GPU 큐): queued 작업은 큐에서도 빠지고 워커가 못 가져감. 워커가 이미 claim했으면 409 (별도 프로세스)
"""
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app.config import settings
from app.db import SessionLocal
from app.services import analysis_service, video_service
from tests.conftest import API, wait_done

BUSY_MSG = "분석이 끝난 뒤 삭제할 수 있어요"


@pytest.fixture()
def held_jobs(monkeypatch):
    """작업 스레드에 넘기는 작업을 실행하지 않고 모아 둔다 (영상이 queued에 머문다)."""
    jobs = []
    monkeypatch.setattr(analysis_service, "_submit", lambda fn, vid: jobs.append((fn, vid)))
    return jobs


def _upload(client, headers, mp4):
    r = client.post(f"{API}/videos", headers=headers, files={"file": ("a.mp4", mp4, "video/mp4")})
    assert r.status_code == 201, r.text
    return r.json()


def test_cancel_queued_video(client, make_user, sample_mp4, held_jobs):
    headers, _, _ = make_user()
    v = _upload(client, headers, sample_mp4)
    assert v["status"] == "queued"
    folder = video_service.upload_dir(v["id"])
    assert folder.exists()

    assert client.delete(f"{API}/videos/{v['id']}", headers=headers).status_code == 204
    assert client.get(f"{API}/videos/{v['id']}", headers=headers).status_code == 404
    assert not folder.exists()
    assert all(x["id"] != v["id"] for x in client.get(f"{API}/videos", headers=headers).json())

    # 붙잡아 둔 작업이 나중에 돌아도 아무 일 없이 끝난다
    for fn, vid in held_jobs:
        fn(vid)
    assert not folder.exists()


def test_cancel_other_users_video_404(client, make_user, sample_mp4, held_jobs):
    headers, _, _ = make_user()
    v = _upload(client, headers, sample_mp4)
    assert client.delete(f"{API}/videos/{v['id']}", headers=make_user()[0]).status_code == 404
    assert client.get(f"{API}/videos/{v['id']}", headers=headers).json()["status"] == "queued"


def test_cancel_after_worker_started_409(client, make_user, sample_mp4, held_jobs):
    """작업 스레드가 queued → processing 으로 가져간 직후 취소 요청 → 409, 영상은 그대로."""
    headers, _, _ = make_user()
    v = _upload(client, headers, sample_mp4)
    db = SessionLocal()
    try:
        assert analysis_service._start_if_queued(db, v["id"])
    finally:
        db.close()
    r = client.delete(f"{API}/videos/{v['id']}", headers=headers)
    assert r.status_code == 409 and BUSY_MSG in r.json()["detail"]
    assert client.get(f"{API}/videos/{v['id']}", headers=headers).json()["status"] == "processing"
    assert video_service.upload_dir(v["id"]).exists()


def test_cancel_loses_race_to_worker(client, make_user, sample_mp4, held_jobs):
    """라우터가 queued를 본 뒤, 취소의 조건부 UPDATE 전에 작업 스레드가 가져간 경우 → False(409), 영상 유지."""
    headers, _, _ = make_user()
    v = _upload(client, headers, sample_mp4)
    db = SessionLocal()
    try:
        from app.models import Video
        video = db.get(Video, v["id"])
        assert video.status == "queued"
        other = SessionLocal()
        try:
            assert analysis_service._start_if_queued(other, v["id"])
        finally:
            other.close()
        assert analysis_service.cancel_queued(db, video) is False
        db.refresh(video)
        assert video.status == "processing" and video.error is None
    finally:
        db.close()
    # 반대로 취소가 먼저면 작업 스레드는 시작하지 못한다
    v2 = _upload(client, headers, sample_mp4)
    assert client.delete(f"{API}/videos/{v2['id']}", headers=headers).status_code == 204
    db = SessionLocal()
    try:
        assert analysis_service._start_if_queued(db, v2["id"]) is False
    finally:
        db.close()


def test_cancel_frees_upload_limit(client, make_user, sample_mp4, held_jobs, monkeypatch):
    monkeypatch.setattr(settings, "max_active_uploads", 1)
    headers, _, _ = make_user()
    v = _upload(client, headers, sample_mp4)
    r = client.post(f"{API}/videos", headers=headers, files={"file": ("b.mp4", sample_mp4, "video/mp4")})
    assert r.status_code == 429
    assert client.delete(f"{API}/videos/{v['id']}", headers=headers).status_code == 204
    _upload(client, headers, sample_mp4)


def test_done_video_still_deletable(client, make_user, sample_mp4):
    headers, _, _ = make_user()
    v = _upload(client, headers, sample_mp4)
    assert wait_done(client, headers, v["id"])["status"] == "done"
    assert client.delete(f"{API}/videos/{v['id']}", headers=headers).status_code == 204


REAL_SCRIPT = textwrap.dedent('''
    import os, subprocess, tempfile, time
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp(prefix="dororok-cancel-"))
    os.environ.update({"APP_ENV": "local", "DATABASE_URL": f"sqlite:///{tmp / 't.db'}", "STORAGE_DIR": str(tmp / "s"),
        "JWT_SECRET": "j" * 40, "ANALYZER": "real", "DOROROK_WORKER_TOKEN": "w" * 40, "GPU_POLL_SEC": "30",
        "PUBLIC_BASE_URL": "http://testserver"})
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
        assert c.post(f"{API}/auth/signup", json={"name": "t", "email": "t@example.com", "password": "password123"}).status_code == 201
        tok = c.post(f"{API}/auth/login", json={"email": "t@example.com", "password": "password123"}).json()["access_token"]
        H = {"Authorization": f"Bearer {tok}"}

        # 1) 워커가 아직 안 가져간 작업 → 취소 204, 큐에서도 빠져 워커는 가져갈 것이 없다
        vid = upload_and_wait_queue(H)
        assert c.get(f"{API}/videos/{vid}", headers=H).json()["status"] == "queued"
        assert c.delete(f"{API}/videos/{vid}", headers=H).status_code == 204
        assert gpu_service.queue().status(vid) is None
        assert not video_service.upload_dir(vid).exists()
        r = c.post("/gpu/jobs/claim", headers=W, content=b"{}")
        assert r.status_code != 200 or r.json().get("upload_id") != vid, r.text

        # 2) 워커가 claim한 직후(영상 상태는 아직 queued) 취소 → 409, 작업·파일 그대로
        vid = upload_and_wait_queue(H)
        r = c.post("/gpu/jobs/claim", headers=W, content=b"{}")
        assert r.status_code == 200 and r.json()["upload_id"] == vid, r.text
        assert c.get(f"{API}/videos/{vid}", headers=H).json()["status"] == "queued"
        r = c.delete(f"{API}/videos/{vid}", headers=H)
        assert r.status_code == 409 and "분석이 끝난 뒤 삭제할 수 있어요" in r.json()["detail"], r.text
        assert c.get(f"{API}/videos/{vid}", headers=H).json()["status"] == "queued"
        assert gpu_service.queue().status(vid)["state"] == "running"
        assert video_service.upload_dir(vid).exists()
    print("CANCEL_REAL_OK")
''')


def test_cancel_real_gpu_queue():
    backend = Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "-c", REAL_SCRIPT], cwd=backend, capture_output=True, text=True, timeout=120,
                       env={**__import__("os").environ, "PYTHONPATH": str(backend)})
    assert "CANCEL_REAL_OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
