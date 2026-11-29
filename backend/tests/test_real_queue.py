"""ANALYZER=real(GPU 작업 큐) 경로 확인. 설정이 import 때 정해지므로 별도 프로세스에서, 가짜 GPU 워커로 끝까지 돌려 본다.

로그인 토큰(사용자 인증)과 /gpu 워커 토큰이 서로 다른 것도 확인한다.
"""
import subprocess
import sys
import textwrap
from pathlib import Path

SCRIPT = textwrap.dedent('''
    import hashlib, os, subprocess, sys, tempfile, time
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp(prefix="dororok-real-"))
    os.environ.update({"APP_ENV": "local", "DATABASE_URL": f"sqlite:///{tmp / 't.db'}", "STORAGE_DIR": str(tmp / "s"),
        "JWT_SECRET": "j" * 40, "ANALYZER": "real", "DOROROK_WORKER_TOKEN": "w" * 40, "GPU_POLL_SEC": "0.3",
        "PUBLIC_BASE_URL": "http://testserver"})
    from fastapi.testclient import TestClient
    from app.main import app
    mp4 = tmp / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10", "-pix_fmt", "yuv420p",
                    str(mp4)], check=True, capture_output=True)
    data = mp4.read_bytes()
    API = "/api/v1"
    W = {"Authorization": "Bearer " + "w" * 40}
    with TestClient(app) as c:
        assert c.post(f"{API}/auth/signup", json={"name": "t", "email": "t@example.com", "password": "password123"}).status_code == 201
        tok = c.post(f"{API}/auth/login", json={"email": "t@example.com", "password": "password123"}).json()["access_token"]
        H = {"Authorization": f"Bearer {tok}"}
        r = c.post(f"{API}/videos", headers=H, files={"file": ("a.mp4", data, "video/mp4")})
        assert r.status_code == 201, r.text
        vid = r.json()["id"]
        # 사용자 토큰으로는 /gpu 를 못 열고, 워커 토큰으로는 /api 를 못 연다
        assert c.post("/gpu/jobs/claim", headers={**H, "Content-Type": "application/json"}, content=b"{}").status_code == 401
        assert c.get(f"{API}/videos", headers=W).status_code == 401
        job = None
        for _ in range(50):
            r = c.post("/gpu/jobs/claim", headers={**W, "Content-Type": "application/json"}, content=b"{}")
            if r.status_code == 200:
                job = r.json(); break
            time.sleep(0.2)
        assert job and job["upload_id"] == vid, job
        L = {**W, "X-Lease-Token": job["lease_token"]}
        src = c.get(f"/gpu/jobs/{job['job_id']}/source", headers=L)
        assert src.status_code == 200 and hashlib.sha256(src.content).hexdigest() == job["sha256"]
        res = {"video_id": vid, "source_sha256": job["sha256"], "frames": 30, "fps": 10, "device": "cpu", "events": []}
        r = c.post(f"/gpu/jobs/{job['job_id']}/result", headers={**L, "Content-Type": "application/json"}, json=res)
        assert r.status_code == 200, r.text
        for _ in range(60):
            v = c.get(f"{API}/videos/{vid}", headers=H).json()
            if v["status"] in ("done", "failed"):
                break
            time.sleep(0.3)
        assert v["status"] == "done" and v["analyzer"] == "real", v
        assert c.get(f"{API}/videos/{vid}/events", headers=H).json() == []
    print("REAL_OK")
''')


def test_real_gpu_queue_path_with_fake_worker():
    backend = Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=backend, capture_output=True, text=True, timeout=120,
                       env={**__import__("os").environ, "PYTHONPATH": str(backend)})
    assert "REAL_OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
