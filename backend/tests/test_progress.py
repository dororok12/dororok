"""분석 진행률 (POST /gpu/jobs/{job}/progress → GET /videos 의 progress). ANALYZER=real 이라 별도 프로세스에서 돌린다."""
import subprocess
import sys
import textwrap
from pathlib import Path

SCRIPT = textwrap.dedent('''
    import os, sqlite3, subprocess, tempfile, time
    from datetime import datetime
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp(prefix="dororok-progress-"))
    os.environ.update({"APP_ENV": "local", "DATABASE_URL": f"sqlite:///{tmp / 't.db'}", "STORAGE_DIR": str(tmp / "s"),
        "JWT_SECRET": "j" * 40, "ANALYZER": "real", "DOROROK_WORKER_TOKEN": "w" * 40, "GPU_POLL_SEC": "0.2",
        "PUBLIC_BASE_URL": "http://testserver"})
    from fastapi.testclient import TestClient
    from app.config import gpu_queue_db
    from app.main import app
    from app.models import Video
    from app.services import progress_service
    mp4 = tmp / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10", "-pix_fmt", "yuv420p",
                    str(mp4)], check=True, capture_output=True)
    data = mp4.read_bytes()
    API = "/api/v1"
    W = {"Authorization": "Bearer " + "w" * 40}
    J = {**W, "Content-Type": "application/json"}

    def user(c, email):
        assert c.post(f"{API}/auth/signup", json={"name": "t", "email": email, "password": "password123"}).status_code == 201
        tok = c.post(f"{API}/auth/login", json={"email": email, "password": "password123"}).json()["access_token"]
        return {"Authorization": f"Bearer {tok}"}

    def claim(c):
        for _ in range(50):
            r = c.post("/gpu/jobs/claim", headers=J, content=b"{}")
            if r.status_code == 200:
                return r.json()
            time.sleep(0.2)
        raise AssertionError("claim 실패")

    def video(c, H, vid):
        r = c.get(f"{API}/videos/{vid}", headers=H)
        assert r.status_code == 200, r.text
        return r.json()

    def wait(c, H, vid, cond, what):
        for _ in range(100):
            v = video(c, H, vid)
            if cond(v):
                return v
            time.sleep(0.1)
        raise AssertionError(f"{what}: {v}")

    with TestClient(app) as c:
        H, H2 = user(c, "a@example.com"), user(c, "b@example.com")
        vid = c.post(f"{API}/videos", headers=H, files={"file": ("a.mp4", data, "video/mp4")}).json()["id"]
        v = video(c, H, vid)
        assert v["status"] == "queued" and v["progress"] is None, v
        job = claim(c)
        assert job["upload_id"] == vid
        url = f"/gpu/jobs/{job['job_id']}/progress"
        L = {**J, "X-Lease-Token": job["lease_token"]}
        v = wait(c, H, vid, lambda v: v["status"] == "processing", "processing 안 됨")
        assert v["progress"] is None, v  # 워커가 아직 진행률을 안 보냄 → 일반 스피너

        body = {"sequence": 25, "stage": "inference", "progress_percent": 41, "processed_frames": 900,
                "total_frames": 1800, "processing_fps": 6.94, "eta_seconds": 129.7}
        # 인증·임대·형식 검사
        assert c.post(url, headers={**L, "Authorization": "Bearer " + "x" * 40}, json=body).status_code == 401
        assert c.post(url, headers={**H, "Content-Type": "application/json", "X-Lease-Token": job["lease_token"]},
                      json=body).status_code == 401  # 사용자 토큰으로는 안 됨
        assert c.post(url, headers={**J, "X-Lease-Token": "wrong"}, json=body).status_code == 409
        assert c.post(url, headers=J, json=body).status_code == 409  # 임대 토큰 없음
        assert c.post(f"/gpu/jobs/{'0' * 32}/progress", headers=L, json=body).status_code == 409  # 다른 작업
        assert c.get(url, headers=L).status_code == 405
        for bad in ({**body, "progress_percent": 96}, {**body, "progress_percent": -1}, {**body, "sequence": 0},
                    {**body, "sequence": True}, {**body, "stage": "server_clips"}, {**body, "stage": "done"},
                    {**body, "stage": "Bad Stage"}, {**body, "total_frames": 0}, {**body, "processing_fps": 0},
                    {**body, "eta_seconds": -1}, {k: v for k, v in body.items() if k != "sequence"}, [body]):
            assert c.post(url, headers=L, json=bad).status_code == 422, bad
        assert c.post(url, headers=L, content=b"{" + b" " * 2000 + b"}").status_code == 413
        assert video(c, H, vid)["progress"] is None  # 잘못된 요청은 저장 안 됨

        # 저장 → 상세·목록에 보임
        r = c.post(url, headers=L, json={**body, "future_field": 1})  # 모르는 키는 무시
        assert r.status_code == 204 and r.content == b"", r.text
        p = video(c, H, vid)["progress"]
        assert p["stage"] == "inference" and p["stage_label"] == "객체 인식 중" and p["progress_percent"] == 41, p
        assert (p["processed_frames"], p["total_frames"], p["processing_fps"], p["eta_seconds"]) == (900, 1800, 6.94, 129.7), p
        assert p["updated_at"] is not None
        listed = {x["id"]: x for x in c.get(f"{API}/videos", headers=H).json()}
        assert listed[vid]["progress"]["progress_percent"] == 41
        # 남의 영상 진행률은 안 보임
        assert c.get(f"{API}/videos/{vid}", headers=H2).status_code == 404
        assert c.get(f"{API}/videos", headers=H2).json() == []

        # 오래된 sequence는 무시 (204), 같은 임대에서 %는 줄지 않음
        assert c.post(url, headers=L, json={**body, "sequence": 24, "progress_percent": 60}).status_code == 204
        assert c.post(url, headers=L, json={**body, "sequence": 25, "progress_percent": 60}).status_code == 204
        assert video(c, H, vid)["progress"]["progress_percent"] == 41
        assert c.post(url, headers=L, json={"sequence": 26, "stage": "rules", "progress_percent": 30}).status_code == 204
        p = video(c, H, vid)["progress"]
        assert (p["stage"], p["stage_label"], p["progress_percent"], p["processed_frames"], p["processing_fps"]) == \\
            ("rules", "교통위반 판정 중", 41, None, None), p
        # heartbeat는 그대로
        assert c.post(f"/gpu/jobs/{job['job_id']}/heartbeat", headers=L, json={}).status_code == 200

        # 임대 만료 → 재할당: 예전 진행률은 안 보이고, 예전 임대는 409, 새 임대는 sequence 1부터 다시
        with sqlite3.connect(gpu_queue_db()) as db:
            db.execute("UPDATE gpu_jobs SET expires=? WHERE job_id=?", (time.time() - 1, job["job_id"]))
        assert c.post(url, headers=L, json={**body, "sequence": 27}).status_code == 409
        job2 = claim(c)
        assert job2["job_id"] == job["job_id"] and job2["lease_token"] != job["lease_token"]
        L2 = {**J, "X-Lease-Token": job2["lease_token"]}
        assert video(c, H, vid)["progress"] is None
        assert c.post(url, headers=L, json={**body, "sequence": 99}).status_code == 409
        assert c.post(url, headers=L2, json={"sequence": 1, "stage": "downloading", "progress_percent": 2}).status_code == 204
        p = video(c, H, vid)["progress"]
        assert (p["stage"], p["progress_percent"]) == ("downloading", 2), p
        assert c.post(url, headers=L2, json={"sequence": 2, "stage": "submitting", "progress_percent": 95}).status_code == 204

        # 결과 제출 → done 100, 끝난 작업의 늦은 진행률은 409
        res = {"video_id": vid, "source_sha256": job2["sha256"], "frames": 30, "fps": 10, "device": "cpu", "events": []}
        assert c.post(f"/gpu/jobs/{job['job_id']}/result", headers=L2, json=res).status_code == 200
        assert c.post(url, headers=L2, json={"sequence": 3, "stage": "submitting", "progress_percent": 95}).status_code == 409
        v = wait(c, H, vid, lambda v: v["status"] == "done", "done 안 됨")
        assert v["progress"] == {"stage": "done", "stage_label": "분석 완료", "progress_percent": 100,
                                 "processed_frames": None, "total_frames": None, "processing_fps": None,
                                 "eta_seconds": None, "updated_at": None}, v
        time.sleep(0.5)
        with sqlite3.connect(gpu_queue_db()) as db:  # 끝난 작업의 진행률 행은 폴러가 지운다
            assert db.execute("SELECT COUNT(*) FROM gpu_progress").fetchone()[0] == 0

    # 서버 단계·실패는 DB 값만으로 정해진다
    now = datetime.now()
    rows = [Video(id="a", status="processing", analyzed_at=now, analyzer="real", job_id="x" * 32),
            Video(id="b", status="failed", error="analysis_failed", analyzer="real"),
            Video(id="c", status="uploaded"), Video(id="d", status="processing", analyzer="mock")]
    out = progress_service.for_videos(rows)
    assert (out["a"]["stage"], out["a"]["progress_percent"], out["a"]["stage_label"]) == ("server_clips", 98, "증거 클립 만드는 중")
    assert out["b"] is None and out["c"] is None and out["d"] is None, out
    print("PROGRESS_OK")
''')


def test_progress_api_with_fake_worker():
    backend = Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=backend, capture_output=True, text=True, timeout=180,
                       env={**__import__("os").environ, "PYTHONPATH": str(backend)})
    assert "PROGRESS_OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
