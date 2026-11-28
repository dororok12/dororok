"""서버 입구: FastAPI 앱 생성과 라우터 등록."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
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
    yield
    stop_cleanup.set()


app = FastAPI(
    title="블랙박스 교통법규 신고 도우미 API",
    version="0.4.0",
    lifespan=lifespan,
)

app.include_router(videos.router, prefix=settings.api_prefix)
app.include_router(uploads.router, prefix=settings.api_prefix)


@app.get("/health", tags=["system"])
def health(db: Session = Depends(get_db)):
    """서버와 DB 연결 상태 확인."""
    try:
        db.execute(text("SELECT 1"))
        db_status = "ok"
    except Exception as e:  # DB가 꺼져 있어도 서버 자체는 응답한다
        db_status = f"error: {e.__class__.__name__}"
    return {"status": "ok", "db": db_status, "env": settings.app_env, "analyzer": settings.analyzer}
