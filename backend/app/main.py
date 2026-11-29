"""서버 입구: FastAPI 앱 생성과 라우터 등록."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models  # noqa: F401  테이블 등록
from app.config import chunks_root, clips_root, results_root, settings, uploads_root
from app.db import Base, engine, get_db
from app.routers import uploads, videos
from app.services import analysis_service, chunk_service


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
    stop_gpu_poll = None
    if settings.analyzer.lower() == "real":  # GPU 워커 결과를 GPU_POLL_SEC마다 확인
        from app.services import gpu_service
        stop_gpu_poll = gpu_service.start_poll_loop(analysis_service.poll_gpu, settings.gpu_poll_sec)
    yield
    stop_cleanup.set()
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
    version="0.4.0",
    lifespan=lifespan,
)

app.add_middleware(UploadSizeLimit)
app.include_router(videos.router, prefix=settings.api_prefix)
app.include_router(uploads.router, prefix=settings.api_prefix)

if settings.analyzer.lower() == "real":
    # GPU PC 워커 전용 주소 /gpu/jobs/... (DOROROK_WORKER_TOKEN으로 인증, 앱에서는 쓰지 않음)
    from app.services import gpu_service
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
