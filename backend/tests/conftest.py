"""테스트 공통 설정. 앱을 import하기 전에 환경 변수를 정해, 진짜 .env·MariaDB를 건드리지 않게 한다 (SQLite 임시 DB)."""
import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="dororok-test-"))
os.environ.update({
    "APP_ENV": "local",
    "DATABASE_URL": f"sqlite:///{_TMP / 'test.db'}",
    "STORAGE_DIR": str(_TMP / "storage"),
    "JWT_SECRET": "test-secret-test-secret-test-secret-0123456789",
    "ANALYZER": "mock",
    "AUTO_ANALYZE": "true",
    "CHUNK_SIZE_MB": "1",
    "DOROROK_WORKER_TOKEN": "",
    "PUBLIC_BASE_URL": "http://testserver",
    "CLIP_WAIT_POLL_SEC": "0.2",
    "SMTP_HOST": "",  # 메일은 보내지 않고 로그로 (인증번호를 로그에서 읽는다)
    "DELETE_SOURCE_AFTER_ANALYSIS": "true",
    "SOURCE_KEEP_MIN": "10",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.main import app  # noqa: E402

API = settings.api_prefix


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def make_user(client):
    """회원을 만들고 (머리글, 응답 user) 를 돌려주는 함수. 이메일은 호출마다 새로 만든다."""
    counter = iter(range(1, 10_000))

    def make(name="테스터", password="password123"):
        email = f"user{next(counter)}-{os.urandom(3).hex()}@example.com"
        assert client.post(f"{API}/auth/signup", json={"name": name, "email": email, "password": password}).status_code == 201
        r = client.post(f"{API}/auth/login", json={"email": email, "password": password})
        assert r.status_code == 200
        body = r.json()
        return {"Authorization": f"Bearer {body['access_token']}"}, body["user"], password

    return make


@pytest.fixture(scope="session")
def sample_mp4() -> bytes:
    """ffmpeg로 만든 3초짜리 작은 mp4. ffmpeg가 없으면 영상이 필요한 테스트를 건너뛴다."""
    import shutil
    import subprocess
    if not (shutil.which(settings.ffmpeg_path) and shutil.which(settings.ffprobe_path)):
        pytest.skip("ffmpeg/ffprobe가 없어 영상 테스트를 건너뜀")
    path = _TMP / "sample.mp4"
    subprocess.run([settings.ffmpeg_path, "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)],
                   check=True, capture_output=True)
    return path.read_bytes()


def wait_done(client, headers, video_id, timeout=60):
    """영상 status가 done/failed가 될 때까지 기다린다."""
    import time
    end = time.time() + timeout
    while time.time() < end:
        v = client.get(f"{API}/videos/{video_id}", headers=headers).json()
        if v["status"] in ("done", "failed"):
            return v
        time.sleep(0.3)
    raise AssertionError(f"분석이 끝나지 않음: {v}")
