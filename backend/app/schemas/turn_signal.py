"""방향지시등 관측 조회 API 응답 형식 (GET /videos/{video_id}/turn-signals)."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

TurnSignalLit = Literal["LEFT_ACTIVE", "RIGHT_ACTIVE", "HAZARD_ACTIVE", "INACTIVE", "UNKNOWN"]


class TurnSignalWindowOut(BaseModel):
    start_sec: float = Field(description="원본 영상 기준 창 시작(초, 포함). 재생 위치로 그대로 사용", examples=[0.0])
    end_sec: float = Field(description="원본 영상 기준 창 끝(초, 제외)", examples=[4.0])
    turn_signal: TurnSignalLit = Field(examples=["HAZARD_ACTIVE"])
    turn_signal_label: str = Field(description="화면 표시용 (좌측 점멸/우측 점멸/비상등 점멸/관측 구간 미점멸/판정 불가)",
                                   examples=["비상등 점멸"])
    reason: str = Field(description="판정 근거 코드", examples=["learned_synchronized_pulses"])
    reason_label: str | None = Field(None, description="UNKNOWN 사유의 한국어 설명. 없으면 null",
                                     examples=[None])
    samples: int = Field(description="창 안의 추적 표본 수", examples=[60])
    visible: int = Field(description="가시성 검사를 통과한 표본 수", examples=[60])


class TurnSignalFailureOut(BaseModel):
    code: str = Field(examples=["source_mismatch"])
    label: str = Field(examples=["원본 영상이 서버의 영상과 달라 분석하지 않음"])
    failed_at: datetime


class TurnSignalTrackOut(BaseModel):
    scene_id: int = Field(examples=[1])
    track_id: str = Field(description="차량 추적 ID (장면 안에서만 유효)", examples=["s1-t2"])
    state: Literal["observed", "failed"] = Field(
        description="observed: 창 결과 있음 / failed: 처리 실패만 있음 (windows 빈 배열)")
    windows: list[TurnSignalWindowOut]
    failure: TurnSignalFailureOut | None = Field(None, description="이 차량의 마지막 처리 실패. 없으면 null")


class TurnSignalsOut(BaseModel):
    video_id: str
    model_version: str = Field(examples=["indicator_15hz_v3"])
    state: Literal["none", "observed", "partial", "failed"] = Field(
        description="none: 아직 결과 없음 / observed: 결과 있음 / partial: 일부 차량 처리 실패 / failed: 모두 처리 실패")
    track_count: int
    window_count: int
    failed_track_count: int
    tracks: list[TurnSignalTrackOut]
