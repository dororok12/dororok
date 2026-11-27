"""위반 의심 사건과 그 클립."""
from datetime import datetime

from sqlalchemy import DateTime, Double, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class ViolationType:
    RED_LIGHT = "red_light"            # 적색 신호 직진
    ILLEGAL_UTURN = "illegal_uturn"    # 불법 유턴
    NO_TURN_SIGNAL = "no_turn_signal"  # 차로 변경 시 방향지시등 미점멸
    ALL = (RED_LIGHT, ILLEGAL_UTURN, NO_TURN_SIGNAL)


class ClipStatus:
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class Event(Base):
    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    vehicle_id: Mapped[str | None] = mapped_column(String(64))
    violation_type: Mapped[str] = mapped_column(String(32))
    event_sec: Mapped[float] = mapped_column(Double)        # 원본 영상 기준 경과 초
    rationale: Mapped[str | None] = mapped_column(Text)    # 판정 근거
    source: Mapped[str] = mapped_column(String(20), default="example")  # example(정답표) / model(유빈 님 결과)

    clip_status: Mapped[str] = mapped_column(String(20), default=ClipStatus.PENDING)
    clip_path: Mapped[str | None] = mapped_column(String(512))
    clip_start_sec: Mapped[float | None] = mapped_column(Double)  # 원본 기준 클립 시작
    clip_end_sec: Mapped[float | None] = mapped_column(Double)    # 원본 기준 클립 끝
    processing_ms: Mapped[int | None] = mapped_column(Integer)   # 클립 생성에 걸린 시간
    clip_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    video: Mapped["Video"] = relationship(back_populates="events")  # noqa: F821
