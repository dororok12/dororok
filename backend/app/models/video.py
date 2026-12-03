"""업로드된 주행 영상과 그 분석 상태."""
import uuid
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Double, ForeignKey, Index, Integer, String, Text, UniqueConstraint, func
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
    """AI 워커가 요구하는 형식: 소문자 + 하이픈이 있는 UUID (36자)."""
    return str(uuid.uuid4())


class Video(Base):
    __tablename__ = "videos"
    # 팀 공통 영상 ID는 회원마다 따로 쓴다 (다른 사람이 같은 이름을 써도 충돌하지 않음)
    __table_args__ = (UniqueConstraint("user_id", "external_id", name="uq_video_user_external"),
                      Index("ix_videos_user_recorded", "user_id", "recorded_at"))

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_video_id)
    # 영상 주인. 로그인 도입 전에 올린 옛 영상은 null이라 누구에게도 보이지 않는다.
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # 팀 공통 영상 ID (정답표·AI 워커 샘플의 video_id, 예: sample01). 없어도 된다. 같은 회원 안에서만 유일.
    external_id: Mapped[str | None] = mapped_column(String(64), index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    # 블랙박스 파일명(OWD_20261125_124116_F.mp4)에서 읽은 촬영 시작 시각. 형식이 다르면 null (앞뒤 영상 없이 단독 처리)
    recorded_at: Mapped[datetime | None] = mapped_column(DateTime)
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
    # 분석·클립이 끝나 원본 파일을 지운 시각 (용량 절약). 지운 뒤에는 다시 분석하거나 클립을 다시 만들 수 없다
    source_deleted_at: Mapped[datetime | None] = mapped_column(DateTime)

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    events: Mapped[list["Event"]] = relationship(  # noqa: F821
        back_populates="video", order_by="Event.start_sec", cascade="all, delete-orphan")
    # 방향지시등 관측 (위반 사건과 별개. 영상을 지우면 같이 지워진다)
    turn_signal_observations: Mapped[list["TurnSignalObservation"]] = relationship(  # noqa: F821
        back_populates="video", cascade="all, delete-orphan")
    turn_signal_failures: Mapped[list["TurnSignalFailure"]] = relationship(  # noqa: F821
        back_populates="video", cascade="all, delete-orphan")
