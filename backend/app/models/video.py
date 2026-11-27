"""업로드된 주행 영상."""
import uuid
from datetime import datetime

from sqlalchemy import DateTime, Double, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class VideoStatus:
    UPLOADED = "uploaded"      # 저장 완료, 사건 대기
    PROCESSING = "processing"  # 클립 생성 중
    DONE = "done"              # 모든 사건 클립 완료
    FAILED = "failed"          # 영상 읽기 실패 등


class Video(Base):
    __tablename__ = "videos"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=lambda: uuid.uuid4().hex)
    # 팀 공통 영상 ID (승아 님 정답표·유빈 님 JSON의 video_id). 없으면 id를 그대로 쓴다.
    external_id: Mapped[str | None] = mapped_column(String(64), unique=True, index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(512))
    size_bytes: Mapped[int] = mapped_column()
    duration_sec: Mapped[float | None] = mapped_column(Double)
    status: Mapped[str] = mapped_column(String(20), default=VideoStatus.UPLOADED)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    events: Mapped[list["Event"]] = relationship(back_populates="video", order_by="Event.event_sec")  # noqa: F821
