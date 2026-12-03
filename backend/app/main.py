"""서버 입구: FastAPI 앱 생성과 라우터 등록."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.requests import Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models  # noqa: F401  테이블 등록
from app.config import chunks_root, clips_root, results_root, settings, uploads_root
from app.db import Base, SessionLocal, engine, get_db
from app import web
from app.routers import admin, auth, uploads, videos
from app.services import analysis_service, auth_service, chunk_service, retention_service


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 아직 마이그레이션 도구가 없어 시작할 때 없는 테이블만 만든다.
    # 컬럼을 바꾸면 로컬 DB는 `docker compose down -v`로 지우고 다시 띄운다.
    try:
        Base.metadata.create_all(engine)
    except Exception as e:  # DB가 꺼져 있어도 서버는 뜨고 /health에서 확인
        print(f"[startup] 테이블 생성 실패: {e.__class__.__name__}: {e}")
    for d in (uploads_root(), chunks_root(), results_root(), clips_root()):
        d.mkdir(parents=True, exist_ok=True)
    print(f"[startup] 분석기: {settings.analyzer}")
    try:  # ADMIN_EMAILS에 적힌 회원을 관리자로
        db = SessionLocal()
        try:
            auth_service.apply_admin_emails(db)
        finally:
            db.close()
    except Exception as e:
        print(f"[startup] 관리자 지정 실패: {e.__class__.__name__}: {e}")
    try:
        analysis_service.resume_unfinished()  # 서버가 분석 도중 꺼졌던 영상 이어서 처리
    except Exception as e:
        print(f"[startup] 미완료 분석 재개 실패: {e.__class__.__name__}: {e}")
    try:  # 조각 업로드: 합치다 꺼진 것 되돌리기 + 24시간 지난 것 정리, 이후 1시간마다 정리
        chunk_service.reset_interrupted()
        n = chunk_service.cleanup_expired()
        print(f"[startup] 만료된 조각 업로드 {n}건 정리")
    except Exception as e:
        print(f"[startup] 조각 업로드 정리 실패: {e.__class__.__name__}: {e}")
    stop_cleanup = chunk_service.start_cleanup_loop()
    stop_clip_wait = analysis_service.start_clip_wait_loop()  # 앞뒤 영상을 기다리는 클립 다시 확인
    stop_retention = retention_service.start_loop()  # 분석 끝난 원본·3일 지난 클립 정리 (RETENTION_POLL_SEC마다)
    stop_gpu_poll = None
    if settings.analyzer.lower() == "real":  # GPU 워커 결과를 GPU_POLL_SEC마다 확인
        from app.services import gpu_service
        stop_gpu_poll = gpu_service.start_poll_loop(analysis_service.poll_gpu, settings.gpu_poll_sec)
    yield
    stop_cleanup.set()
    stop_clip_wait.set()
    stop_retention.set()
    if stop_gpu_poll is not None:
        stop_gpu_poll.set()


class UploadSizeLimit:
    """POST /videos 본문을 받기 전에 Content-Length로 크기를 검사해 바로 413을 돌려준다.

    (FastAPI는 파일 본문을 다 받은 뒤에야 핸들러를 부르므로, 큰 파일을 끝까지 받지 않게 여기서 막는다.
    Content-Length가 없는 요청은 video_service.save_upload에서 받는 중에 검사한다)
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == f"{settings.api_prefix}/videos":
            value = dict(scope["headers"]).get(b"content-length", b"")
            # multipart 머리글 몫으로 1MB 여유를 둔다
            if value.isdigit() and int(value) > (settings.max_upload_mb + 1) * 1024 * 1024:
                response = JSONResponse({"detail": f"파일이 너무 큼 (최대 {settings.max_upload_mb}MB)"}, status_code=413)
                return await response(scope, receive, send)
        await self.app(scope, receive, send)


app = FastAPI(
    title="블랙박스 교통법규 신고 도우미 API",
    version="0.8.0",
    lifespan=lifespan,
)

app.add_middleware(UploadSizeLimit)
# 앱(Capacitor 웹뷰, https://localhost)이 부를 수 있게 허용. 가장 바깥에 두어 413 같은 오류 응답에도 CORS 머리글이 붙는다.
# 토큰은 Authorization 머리글로 보내므로 쿠키(credentials)는 허용하지 않는다.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Range"],
    expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", "Content-Disposition"],
    max_age=600,
)

_AUTH_FIELD_MESSAGES = {
    "email": "이메일 형식이 맞지 않아요.",
    "name": "이름을 1~50자로 입력해 주세요.",
    "code": "인증번호를 입력해 주세요.",
}


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError):
    """/auth 요청의 입력 오류는 앱이 detail을 그대로 보여 주므로 한국어 한 문장으로 돌려준다. 다른 API는 FastAPI 기본 형식."""
    if request.url.path.startswith(f"{settings.api_prefix}/auth"):
        err = exc.errors()[0] if exc.errors() else {}
        field = str(err.get("loc", ("",))[-1])
        if field in ("password", "new_password", "current_password"):
            msg = "비밀번호는 8자 이상이어야 해요." if err.get("type") in ("string_too_short", "string_too_long") \
                else "비밀번호를 입력해 주세요."
            if err.get("type") == "string_too_long":
                msg = "비밀번호가 너무 길어요. 128자 이하로 입력해 주세요."
        else:
            msg = _AUTH_FIELD_MESSAGES.get(field, "입력한 내용을 다시 확인해 주세요.")
        return JSONResponse({"detail": msg}, status_code=422)
    from fastapi.exception_handlers import request_validation_exception_handler
    return await request_validation_exception_handler(request, exc)


app.include_router(auth.router, prefix=settings.api_prefix)
app.include_router(videos.router, prefix=settings.api_prefix)
app.include_router(uploads.router, prefix=settings.api_prefix)
app.include_router(admin.router, prefix=settings.api_prefix)

if settings.analyzer.lower() == "real":
    # GPU PC 워커 전용 주소 /gpu/jobs/... (DOROROK_WORKER_TOKEN으로 인증, 앱에서는 쓰지 않음)
    from app.routers import gpu_turn_signals
    from app.services import gpu_service
    # 방향지시등 관측 저장 /gpu/jobs/<job>/turn-signals (워커 토큰 + 임대 확인). 아래 /gpu 마운트보다 먼저 등록해야 한다
    app.include_router(gpu_turn_signals.router)
    app.mount("/gpu", gpu_service.worker_app())


@app.get("/health", tags=["system"])
def health(db: Session = Depends(get_db)):
    """서버와 DB 연결 상태 확인."""
    try:
        db.execute(text("SELECT 1"))
        db_status = "ok"
    except Exception as e:  # DB가 꺼져 있어도 서버 자체는 응답한다
        db_status = f"error: {e.__class__.__name__}"
    return {"status": "ok", "db": db_status, "env": settings.app_env, "analyzer": settings.analyzer}


# 관리자 웹(backend/admin/)을 /admin/ 에서 내보낸다. 아래 사용자 웹 폴백보다 먼저 등록해야 한다
web.mount_admin(app)
# 사용자 웹사이트(프론트 dist)를 / 에서 내보낸다. 모든 API 주소를 등록한 뒤 맨 마지막에 둬야 한다 (app/web.py)
web.mount(app)
