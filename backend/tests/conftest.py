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
