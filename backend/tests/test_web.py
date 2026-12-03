"""사용자 웹사이트(프론트 dist)를 / 에서 내보내기 + SPA 폴백."""
import pytest

from app.config import settings
from tests.conftest import API


@pytest.fixture()
def dist(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>dororok</title>", encoding="utf-8")
    (tmp_path / "assets" / "index-abc.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "favicon-32.png").write_bytes(b"\x89PNG")
    (tmp_path.parent / "secret.txt").write_text("secret", encoding="utf-8")
    monkeypatch.setattr(settings, "web_dist_dir", tmp_path)
    return tmp_path


def test_serves_index_files_and_spa_fallback(client, dist):
    r = client.get("/")
    assert r.status_code == 200 and "dororok" in r.text and r.headers["cache-control"] == "no-cache"
    r = client.get("/assets/index-abc.js")
    assert r.status_code == 200 and r.text == "console.log(1)" and "immutable" in r.headers["cache-control"]
    assert client.get("/favicon-32.png").content == b"\x89PNG"
    for path in ("/oauth/kakao?code=abc", "/login", "/library/12"):  # 리액트 화면 주소는 index.html
        r = client.get(path)
        assert r.status_code == 200 and "dororok" in r.text, path
    assert "secret" not in client.get("/../secret.txt").text
    assert "secret" not in client.get("/%2e%2e/secret.txt").text


def test_api_paths_untouched(client, dist):
    assert client.get(f"{API}/no-such-api").status_code == 404
    assert client.get(f"{API}/no-such-api").json() == {"detail": "Not Found"}
    assert client.get(f"{API}/videos").status_code == 401  # 기존 API는 그대로
    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/gpu/anything").status_code == 404
    assert client.post("/login").status_code == 405  # 웹사이트는 GET만


def test_disabled_without_dist(client, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "web_dist_dir", tmp_path / "missing")
    assert client.get("/").status_code == 404
    assert client.get("/login").status_code == 404


def test_defaults_cover_android_app_and_same_server_site():
    # 기본값 확인 (실제 서버 값은 .env가 정한다)
    from app.config import Settings
    assert "http://15.165.92.55:8000/oauth/kakao" in Settings.model_fields["kakao_redirect_uris"].default
    assert "https://localhost" in Settings.model_fields["cors_origins"].default.split(",")
