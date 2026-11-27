"""MariaDB 연결과 요청별 DB 세션."""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    """모든 테이블 모델이 상속하는 기본 클래스 (app/models/)."""


def get_db():
    """라우터에서 Depends(get_db)로 받아 쓰는 DB 세션."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
