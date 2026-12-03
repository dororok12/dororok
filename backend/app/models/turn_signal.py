"""방향지시등 관측 결과 (GPU 워커의 dororok.turn_signal_observations.v1).

관측 1행 = 한 차량(scene_id + track_id)의 4초 창 하나에 대한 판정.
위반이 아니라 '관측'이다. INACTIVE(미점멸)도 events(위반 의심) 테이블에는 넣지 않는다.
차로 변경과 위반 여부는 AI 담당이 차량 궤적과 결합한 뒤 판단한다.

중복 방지 키: 업로드 UUID + 원본 SHA-256 + 장면 + 트랙 + 모델 버전 + 창 시작·끝(마이크로초 정수).
같은 값으로 다시 보내면 그대로 1행, 같은 키에 다른 값이 오면 409.
"""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, Double, ForeignKey, Integer, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

TURN_SIGNAL_SCHEMA = "dororok.turn_signal_observations.v1"
TURN_SIGNALS = ("LEFT_ACTIVE", "RIGHT_ACTIVE", "HAZARD_ACTIVE", "INACTIVE", "UNKNOWN")
MODEL_VERSIONS = ("indicator_15hz_v3", "indicator_fusion_v4")
DEFAULT_MODEL_VERSION = "indicator_15hz_v3"
# 워커 작업 오류 (관측으로 저장하지 않고 실패로 따로 남김)
FAILURE_CODES = ("source_mismatch", "input_missing", "incomplete_frames", "metadata_mismatch",
                 "model_load_failed", "analysis_failed")


class TurnSignalObservation(Base):
    __tablename__ = "turn_signal_observations"
    __table_args__ = (UniqueConstraint("video_id", "source_sha256", "scene_id", "track_id", "model_version",
                                       "start_us", "end_us", name="uq_turn_signal_window"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)  # 업로드 UUID
    job_id: Mapped[str] = mapped_column(String(32))            # 처음 저장한 GPU 작업
    source_sha256: Mapped[str] = mapped_column(String(64))
    scene_id: Mapped[int] = mapped_column(Integer)
    track_id: Mapped[str] = mapped_column(String(64))          # 예: s1-t2 (장면 안에서만 유효)
    model_version: Mapped[str] = mapped_column(String(32))     # indicator_15hz_v3 / indicator_fusion_v4
    start_us: Mapped[int] = mapped_column(BigInteger)          # 창 시작(마이크로초, 키용)
    end_us: Mapped[int] = mapped_column(BigInteger)            # 창 끝(마이크로초, 키용, 끝 제외)
    start_sec: Mapped[float] = mapped_column(Double)           # 원본 기준 초
    end_sec: Mapped[float] = mapped_column(Double)
    turn_signal: Mapped[str] = mapped_column(String(16))       # LEFT_ACTIVE / RIGHT_ACTIVE / HAZARD_ACTIVE / INACTIVE / UNKNOWN
    reason: Mapped[str] = mapped_column(String(128))
    samples: Mapped[int] = mapped_column(Integer)
    visible: Mapped[int] = mapped_column(Integer)              # 가시성 검사를 통과한 표본 수
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    video: Mapped["Video"] = relationship(back_populates="turn_signal_observations")  # noqa: F821


class TurnSignalFailure(Base):
    """워커가 이 차량의 램프 분석을 끝내지 못한 경우 (해시 불일치·입력 누락 등). 같은 키는 마지막 코드로 덮어쓴다."""
    __tablename__ = "turn_signal_failures"
    __table_args__ = (UniqueConstraint("video_id", "scene_id", "track_id", "model_version",
                                       name="uq_turn_signal_failure"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[str] = mapped_column(String(32))
    scene_id: Mapped[int] = mapped_column(Integer)
    track_id: Mapped[str] = mapped_column(String(64))
    model_version: Mapped[str] = mapped_column(String(32))
    code: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())

    video: Mapped["Video"] = relationship(back_populates="turn_signal_failures")  # noqa: F821
