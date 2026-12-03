"""사용자 웹사이트(프론트 npm run build 결과 dist)를 API 서버와 같은 주소에서 내보낸다.

서버가 http뿐이라 웹사이트를 https 호스팅(Vercel 등)에 올리면 브라우저가 http API 요청을 막는다(혼합 콘텐츠).
그래서 같은 서버(http://<EC2>:8000/)에서 웹사이트를 내보낸다. 같은 주소라 CORS도 필요 없다.

    WEB_DIST_DIR 폴더(기본 backend/web)에 dist 안의 파일(index.html, assets/ ...)을 그대로 넣는다.
    - 폴더에 있는 파일이면 그 파일 (예: /assets/index-abc.js, /favicon-32.png)
    - 없는 주소면 index.html (리액트 화면 주소: /login, /oauth/kakao 등 새로고침해도 열리게)
    - API 주소(/api/v1, /gpu, /docs, /redoc, /openapi.json, /health)는 건드리지 않는다 → 없는 API는 그대로 404
    - /admin 은 관리자 웹(backend/admin/, git에 포함). mount_admin()이 따로 내보내고 여기서는 건드리지 않는다
    - 폴더나 index.html이 없으면 웹사이트 기능은 꺼진 것과 같다 (전부 404). 폴더를 넣거나 바꿀 때 서버 재시작은 필요 없다
"""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings

_NO_CACHE = {"Cache-Control": "no-cache"}           # index.html은 늘 새로 받게 (새 빌드 바로 반영)
_LONG_CACHE = {"Cache-Control": "public, max-age=31536000, immutable"}  # assets/는 파일 이름에 해시가 있음


def _reserved(path: str) -> bool:
    api = settings.api_prefix.strip("/")
    first = path.split("/", 1)[0]
    return first in {api.split("/", 1)[0], "gpu", "docs", "redoc", "openapi.json", "health", "admin"}


def dist_dir() -> Path:
    return Path(settings.web_dist_dir).resolve()


def _file_in_dist(root: Path, path: str) -> Path | None:
    if not path:
        return None
    try:
        p = (root / path).resolve()
        p.relative_to(root)  # ../ 로 폴더 밖을 못 읽게
    except (ValueError, OSError):
        return None
    return p if p.is_file() else None


ADMIN_DIR = Path(__file__).resolve().parent.parent / "admin"  # backend/admin (HTML+JS, 빌드 없음)


class _NoCacheStatic(StaticFiles):
    """관리자 웹 파일은 늘 새로 받게 (서버에서 git pull 하면 바로 반영)."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def mount_admin(app: FastAPI) -> None:
    """관리자 웹을 /admin/ 에서 내보낸다. mount()(사용자 웹 / 폴백)보다 먼저 등록해야 한다."""

    @app.get("/admin", include_in_schema=False)
    def admin_redirect():
        return RedirectResponse("/admin/")

    app.mount("/admin", _NoCacheStatic(directory=ADMIN_DIR, html=True, check_dir=False), name="admin-web")


def mount(app: FastAPI) -> None:
    """맨 마지막에 등록해야 한다 (다른 API 주소가 먼저 잡히도록)."""

    @app.get("/{full_path:path}", include_in_schema=False)
    def web(full_path: str):
        if _reserved(full_path):
            raise HTTPException(404, "Not Found")
        root = dist_dir()
        index = root / "index.html"
        if not index.is_file():
            raise HTTPException(404, "Not Found")
        f = _file_in_dist(root, full_path)
        if f is not None and f != index:
            headers = _LONG_CACHE if full_path.startswith("assets/") else None
            return FileResponse(f, headers=headers)
        return FileResponse(index, media_type="text/html", headers=_NO_CACHE)
