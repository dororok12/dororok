"""서버 입구: FastAPI 앱 생성과 라우터 등록."""
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from app import models  # noqa: F401  테이블 등록
from app.config import settings
from app.db import Base, engine, get_db
from app.routers import videos


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 아직 마이그레이션 도구가 없어 시작할 때 없는 테이블만 만든다.
    # 컬럼을 바꾸면 로컬 DB는 `docker compose down -v`로 지우고 다시 띄운다.
    try:
        Base.metadata.create_all(engine)
    except Exception as e:  # DB가 꺼져 있어도 서버는 뜨고 /health에서 확인
        print(f"[startup] 테이블 생성 실패: {e.__class__.__name__}: {e}")
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    yield


app = FastAPI(
    title="블랙박스 교통법규 신고 도우미 API",
    version="0.2.0",
    lifespan=lifespan,
)

app.include_router(videos.router, prefix=settings.api_prefix)


@app.get("/health", tags=["system"])
def health(db: Session = Depends(get_db)):
    """서버와 DB 연결 상태 확인."""
    try:
        db.execute(text("SELECT 1"))
        db_status = "ok"
    except Exception as e:  # DB가 꺼져 있어도 서버 자체는 응답한다
        db_status = f"error: {e.__class__.__name__}"
    return {"status": "ok", "db": db_status, "env": settings.app_env}
