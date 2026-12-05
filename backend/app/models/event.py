"""위반 의심 사건(AI 워커 linked_events.jsonl 한 줄 = 사건 1건)과 그 클립.

원본 JSON은 raw 컬럼에 통째로 보관하고, 목록·검색에 쓰는 값만 따로 컬럼으로 뺐다.
"""
from datetime import datetime

from sqlalchemy import JSON, DateTime, Double, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class EventType:
    """AI 워커 JSON의 type. 0.9.0부터 AI 통합본(violation_v5) 후보 7종을 받는다. 모두 후보이고 자동 신고 없음.

    kind·원본 type과의 대응은 app/gpu_dispatch/result_schema.py CANDIDATE_KINDS, 한국어는 app/schemas/video.py.
    """
    RED_LIGHT = "RED_LIGHT"                            # 신호위반 (기존 v4 red_light_review + v5 후보)
    NO_TURN_SIGNAL = "NO_TURN_SIGNAL"                  # 방향지시등 미점멸 차로 변경
    SOLID_LINE_LANE_CHANGE = "SOLID_LINE_LANE_CHANGE"  # 백색 실선 차로 변경
    YELLOW_LINE_CROSSING = "YELLOW_LINE_CROSSING"      # 황색 실선 통과 (중앙선 의심, 확정 아님)
    SAFETY_ZONE = "SAFETY_ZONE"                        # 안전지대(빗금) 진입
    BUS_LANE = "BUS_LANE"                              # 버스전용차로(청색) 통행
    BLUE_LINE_CROSSING = "BLUE_LINE_CROSSING"          # 청색 실선 통과
    TAIL_LIGHT_OFF = "TAIL_LIGHT_OFF"                  # 야간 후미등 미점등
    ILLEGAL_UTURN = "ILLEGAL_UTURN"                    # 불법 유턴 (예정)


class EventStatus:
    """AI 워커 JSON의 status = AI 판정 결과."""
    SUSPECTED = "SUSPECTED"        # 위반 의심 → 검수 대상 (0.9.0 AI 통합본 후보는 전부 이 값, 자동 신고 없음)
    UNDETERMINED = "UNDETERMINED"  # 판단 보류 (근거 부족)


class ClipStatus:
    PENDING = "pending"
    WAITING = "waiting"   # 클립에 필요한 앞·뒤 영상이 아직 안 올라와서 기다리는 중 (CLIP_WAIT_SEC 지나면 있는 만큼 자름)
    DONE = "done"
    FAILED = "failed"


class Event(Base):
    __tablename__ = "events"
    # 같은 영상에 같은 사건이 두 번 저장되지 않게 막는다 (재시도·중복 등록 방지).
    __table_args__ = (UniqueConstraint("video_id", "dedup_key", name="uq_event_video_dedup"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"), index=True)
    job_id: Mapped[str | None] = mapped_column(String(32))           # 어떤 분석 작업에서 나왔는지
    source: Mapped[str] = mapped_column(String(20), default="model")  # model(워커) / mock / manual(직접 등록)

    # ---- AI 워커 JSON에서 꺼낸 주요 값 ----
    scene_id: Mapped[int | None] = mapped_column(Integer)
    track_id: Mapped[str | None] = mapped_column(String(64))         # 차량 추적 ID (예: s1-t2)
    kind: Mapped[str] = mapped_column(String(64))                    # 예: red_light_review
    type: Mapped[str] = mapped_column(String(32))                    # 예: RED_LIGHT, SOLID_LINE_LANE_CHANGE (최대 32자)
    status: Mapped[str] = mapped_column(String(20))                  # SUSPECTED / UNDETERMINED
    reason: Mapped[str | None] = mapped_column(String(128))          # 예: governing_signal_unresolved
    start_sec: Mapped[float] = mapped_column(Double)                 # 원본 기준 통과 시작(초)
    end_sec: Mapped[float] = mapped_column(Double)                   # 원본 기준 통과 끝(초)
    frame_start: Mapped[int | None] = mapped_column(Integer)         # crossing.frame_range[0]
    frame_end: Mapped[int | None] = mapped_column(Integer)           # crossing.frame_range[1]
    lane: Mapped[str | None] = mapped_column(String(32))
    signal_state: Mapped[str | None] = mapped_column(String(16))     # governing_signal.state (red/green/null)
    dedup_key: Mapped[str] = mapped_column(String(255))              # scene|track|kind|프레임구간
    raw: Mapped[dict] = mapped_column(JSON)                          # 원본 JSON 전체

    # ---- 클립 ----
    clip_status: Mapped[str] = mapped_column(String(20), default=ClipStatus.PENDING)
    clip_path: Mapped[str | None] = mapped_column(String(512))
    # 이 영상 시작을 0초로 본 클립 구간. 앞 영상까지 이어 붙이면 음수(-20 = 이 영상 시작 20초 전),
    # 뒤 영상까지 이어 붙이면 영상 길이보다 크다.
    clip_start_sec: Mapped[float | None] = mapped_column(Double)
    clip_end_sec: Mapped[float | None] = mapped_column(Double)
    # 클립을 만든 원본 조각들: [{"video_id", "from_sec", "to_sec"}, ...] (각 원본 안의 초, 시간 순)
    clip_sources: Mapped[list | None] = mapped_column(JSON)
    clip_wait_until: Mapped[datetime | None] = mapped_column(DateTime)  # waiting일 때 이 시각까지 앞뒤 영상을 기다림
    processing_ms: Mapped[int | None] = mapped_column(Integer)   # 클립 생성에 걸린 시간
    clip_error: Mapped[str | None] = mapped_column(Text)
    clip_expires_at: Mapped[datetime | None] = mapped_column(DateTime, index=True)  # 클립이 자동 삭제되는 시각 (만든 뒤 3일)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    video: Mapped["Video"] = relationship(back_populates="events")  # noqa: F821
