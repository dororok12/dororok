"""업로드된 주행 영상과 그 분석 상태."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Double, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class VideoStatus:
    UPLOADED = "uploaded"      # 저장 완료, 아직 분석 요청 전 (AUTO_ANALYZE=false일 때만 머무름)
    QUEUED = "queued"          # 분석 대기열에 들어감
    PROCESSING = "processing"  # AI 분석 + 클립 생성 중
    DONE = "done"              # 분석과 모든 클립 완료 (사건 0건이어도 done)
    FAILED = "failed"          # 영상 거절 또는 분석 실패. error에 사유 코드
    BUSY = (QUEUED, PROCESSING)


def new_video_id() -> str:
    """유빈 님 워커가 요구하는 형식: 소문자 + 하이픈이 있는 UUID (36자)."""
    return str(uuid.uuid4())


class Video(Base):
    __tablename__ = "videos"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_video_id)
    # 팀 공통 영상 ID (승아 님 정답표·유빈 님 샘플의 video_id, 예: sample01). 없어도 된다.
    external_id: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(512))   # storage/uploads/<id>/source.mp4
    size_bytes: Mapped[int] = mapped_column(BigInteger)  # 2GB 넘는 파일도 담도록 BigInteger
    duration_sec: Mapped[float | None] = mapped_column(Double)
    status: Mapped[str] = mapped_column(String(20), default=VideoStatus.UPLOADED)
    error: Mapped[str | None] = mapped_column(Text)          # 실패 사유 코드 (예: invalid_upload)

    # 분석 기록
    analyzer: Mapped[str | None] = mapped_column(String(20))          # mock / real
    job_id: Mapped[str | None] = mapped_column(String(32))            # 워커가 준 분석 작업 ID
    linked_event_count: Mapped[int | None] = mapped_column(Integer)   # 워커가 보고한 사건 수
    analysis_ms: Mapped[int | None] = mapped_column(Integer)          # 분석에 걸린 시간
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    events: Mapped[list["Event"]] = relationship(  # noqa: F821
        back_populates="video", order_by="Event.start_sec", cascade="all, delete-orphan")
