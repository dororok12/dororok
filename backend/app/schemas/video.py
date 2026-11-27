"""영상·사건 API의 요청·응답 형식. 예시 값은 /docs에 그대로 보인다."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ViolationTypeLit = Literal["red_light", "illegal_uturn", "no_turn_signal"]


class EventIn(BaseModel):
    """유빈 님 사건 JSON 한 건 (승아 님 예시 시각도 같은 형식)."""
    video_id: str | None = Field(None, description="팀 공통 영상 ID. 주소의 영상과 다르면 400", examples=["drive_001"])
    vehicle_id: str | None = Field(None, examples=["12"])
    violation_type: ViolationTypeLit = Field(examples=["red_light"])
    event_sec: float = Field(ge=0, description="원본 영상 기준 경과 초", examples=[142.5])
    rationale: str | None = Field(None, description="판정 근거", examples=["적색 점등 0.8초 후 정지선 통과"])


class EventsIn(BaseModel):
    source: Literal["example", "model"] = Field("model", description="example=정답표 예시, model=모델 결과")
    events: list[EventIn]


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(examples=[1])
    video_id: str = Field(examples=["3f2a9c0e5b7d4e1f8a6b2c3d4e5f6a7b"])
    vehicle_id: str | None = Field(examples=["12"])
    violation_type: ViolationTypeLit = Field(examples=["red_light"])
    event_sec: float = Field(description="원본 사건 시각(초)", examples=[142.5])
    rationale: str | None = Field(examples=["적색 점등 0.8초 후 정지선 통과"])
    source: str = Field(examples=["model"])
    clip_status: Literal["pending", "done", "failed"] = Field(examples=["done"])
    clip_url: str | None = Field(None, description="클립 재생 주소 (clip_status=done일 때)",
                                 examples=["http://localhost:8000/api/v1/events/1/clip"])
    clip_start_sec: float | None = Field(description="원본 기준 클립 시작(초)", examples=[112.5])
    clip_end_sec: float | None = Field(description="원본 기준 클립 끝(초)", examples=[172.5])
    event_offset_in_clip_sec: float | None = Field(None, description="클립 안에서 사건이 나오는 위치(초). 앱 탐색바 표시용",
                                                   examples=[30.0])
    processing_ms: int | None = Field(description="클립 생성 시간(ms)", examples=[2140])
    clip_error: str | None = Field(None, examples=[None])


class VideoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str = Field(examples=["3f2a9c0e5b7d4e1f8a6b2c3d4e5f6a7b"])
    external_id: str | None = Field(examples=["drive_001"])
    original_filename: str = Field(examples=["20261127_0930.mp4"])
    size_bytes: int = Field(examples=[312456789])
    duration_sec: float | None = Field(examples=[300.0])
    status: Literal["uploaded", "processing", "done", "failed"] = Field(examples=["done"])
    error: str | None = Field(examples=[None])
    event_count: int = Field(0, examples=[3])
    clips_done: int = Field(0, examples=[3])
    created_at: datetime
    updated_at: datetime
