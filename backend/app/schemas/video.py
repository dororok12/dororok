"""영상·사건 API의 요청·응답 형식. 예시 값은 /docs에 그대로 보인다."""
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

VideoStatusLit = Literal["uploaded", "queued", "processing", "done", "failed"]

# 앱 화면에 바로 쓸 수 있는 한국어 이름. 모두 "후보"이고 자동 신고하지 않는다 (docs/API.md "4-1" 표와 같게 유지).
TYPE_LABELS = {
    "RED_LIGHT": "신호위반",
    "NO_TURN_SIGNAL": "방향지시등 미점멸 차로 변경",
    "SOLID_LINE_LANE_CHANGE": "백색 실선 차로 변경",
    "YELLOW_LINE_CROSSING": "황색 실선 통과 (중앙선 의심)",
    "SAFETY_ZONE": "안전지대 진입",
    "BUS_LANE": "버스전용차로 통행",
    "BLUE_LINE_CROSSING": "청색 실선 통과",
    "TAIL_LIGHT_OFF": "야간 후미등 미점등",
    "ILLEGAL_UTURN": "불법 유턴",  # 예정 (아직 AI가 내지 않음)
}
STATUS_LABELS = {"SUSPECTED": "위반 의심", "UNDETERMINED": "판단 보류"}
REASON_LABELS = {
    # RED_LIGHT (기존 v4 red_light_review)
    "reviewer_mapped_red_at_box_proxy_crossing": "정지선 통과 시점에 이 차로의 신호가 적색",
    "governing_signal_unresolved": "이 차로를 제어하는 신호등을 확정하지 못함",
    "no_governing_red_observed_at_proxy_crossing": "정지선 통과 시점에 적색 신호가 확인되지 않음",
    # 0.9.0 AI 통합본(violation_v5) 후보
    "red_signal_at_stop_line_crossing": "정지선 통과 전후로 화면의 적색 신호가 이어서 보임 (이 차로 신호인지는 미확정)",
    "turn_signal_inactive_during_lane_change": "차로를 바꾸는 동안 방향지시등이 켜지지 않은 것으로 관측됨",
    "crossed_solid_white_line": "차량이 백색 실선을 넘어 차로를 바꾼 것으로 보임",
    "crossed_solid_yellow_line": "차량이 황색 실선을 넘은 것으로 보임 (중앙선인지는 미확정)",
    "inside_safety_zone_region": "차량이 안전지대(빗금) 영역 안에서 관측됨",
    "hatch_pattern_at_yellow_crossing": "황색 실선을 넘은 자리 주변에 안전지대 빗금 무늬가 반복해서 보임",
    "hatch_pattern_at_white_crossing": "백색 실선을 넘은 자리 주변에 빗금 무늬가 반복해서 보임 (진출로 분기점 등, 안전지대인지는 미확정)",
    "inside_bus_lane_region": "차량이 버스전용차로 영역 안에서 관측됨 (운영 시간·허용 차량 미확인)",
    "beside_blue_lane_boundary": "청색 차선 옆 차로에서 관측됨 (버스전용차로인지·운영 시간 미확인)",
    "crossed_solid_blue_line": "차량이 청색 실선을 넘은 것으로 보임",
    "no_red_tail_lamp_light_at_night": "야간에 앞차 후면에서 2초 이상 적색 후미등 빛이 보이지 않음",
}
# 예전 응답의 violation_type 값 (앱 호환용). 없는 값은 type 소문자
LEGACY_TYPES = {"RED_LIGHT": "red_light", "ILLEGAL_UTURN": "illegal_uturn", "NO_TURN_SIGNAL": "no_turn_signal"}


# ---------- 3번 사건 등록 (요청) ----------

class LinkedEventIn(BaseModel):
    """AI 워커 사건 JSON 한 건 (linked_events.jsonl 한 줄과 같은 형식).

    아래 필드만 검사하고, 나머지 필드(crossing 세부값, v4_evidence, observed_signals, review_notes 등)는
    검사 없이 그대로 받아 원본으로 보관한다.
    """
    model_config = ConfigDict(extra="allow")

    video_id: str | None = Field(None, description="영상 UUID 또는 팀 공통 영상 ID. 주소의 영상과 다르면 400",
                                 examples=["sample01"])
    scene_id: int | None = Field(None, examples=[1])
    track_id: str | None = Field(None, description="차량 추적 ID", examples=["s1-t2"])
    kind: str = Field(examples=["red_light_review"])
    type: str = Field(description="RED_LIGHT 등", examples=["RED_LIGHT"])
    status: str = Field(description="SUSPECTED(위반 의심) / UNDETERMINED(판단 보류). AI 통합본 후보의 REVIEW_REQUIRED는 SUSPECTED로 저장",
                        examples=["UNDETERMINED"])
    start_sec: float = Field(ge=0, description="원본 기준 통과 시작(초)", examples=[16.566667])
    end_sec: float = Field(ge=0, description="원본 기준 통과 끝(초)", examples=[16.833333])
    reason: str | None = Field(None, examples=["governing_signal_unresolved"])
    crossing: dict[str, Any] | None = Field(None, description="frame_range=[시작 프레임, 끝 프레임] 등",
                                            examples=[{"frame_range": [497, 505]}])


class EventsIn(BaseModel):
    source: Literal["model", "manual"] = Field("manual", description="model=모델 결과 파일, manual=직접 만든 테스트값")
    events: list[LinkedEventIn]


# ---------- 4번 사건 목록·상세 (응답) ----------

class EventLocationOut(BaseModel):
    """촬영 위치 (0.9.2, GPU 워커 v3.4 이상). **촬영 차량** 블랙박스 화면의 GPS와 그 주소. 사건 차량 위치로 확인된 값이 아님."""
    latitude: float | None = Field(None, description="위도. 블랙박스 화면 좌표를 못 읽었으면 null", examples=[37.47236])
    longitude: float | None = Field(None, description="경도. 블랙박스 화면 좌표를 못 읽었으면 null", examples=[127.12216])
    address: str | None = Field(None, description="화면·신고서용 주소: 도로명 주소, 없으면 지번 주소, 둘 다 없으면 null",
                                examples=["서울특별시 송파구 장지동 704-3"])
    road_address: str | None = Field(None, description="도로명 주소", examples=[None])
    jibun_address: str | None = Field(None, description="지번 주소", examples=["서울특별시 송파구 장지동 704-3"])
    gps_status: str | None = Field(None, description="ok = 좌표 읽음. 그 밖의 값은 못 읽은 이유 (AI 워커 코드 그대로)",
                                   examples=["ok"])
    address_status: str | None = Field(None, description="ok = 주소 찾음. near_parcel_boundary·no_address·"
                                       "gps_unreadable 등은 주소 없음 (AI 워커 코드 그대로)", examples=["ok"])
    position_reference: str | None = Field(None, description="위치 기준 (dashcam_at_event_time = 사건 시각의 촬영 차량 위치)",
                                           examples=["dashcam_at_event_time"])
    verified: bool = Field(False, description="항상 false. 신고 전에 사용자가 위치를 확인·수정하게 하세요")


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(examples=[1])
    video_id: str = Field(examples=["3f2a9c0e-5b7d-4e1f-8a6b-2c3d4e5f6a7b"])
    source: str = Field(description="model / mock / manual", examples=["model"])

    # AI 워커 JSON의 주요 값
    scene_id: int | None = Field(examples=[1])
    track_id: str | None = Field(description="차량 추적 ID", examples=["s1-t2"])
    kind: str = Field(examples=["red_light_review"])
    type: str = Field(description="RED_LIGHT, NO_TURN_SIGNAL, SOLID_LINE_LANE_CHANGE, YELLOW_LINE_CROSSING, SAFETY_ZONE, "
                                  "BUS_LANE, BLUE_LINE_CROSSING, TAIL_LIGHT_OFF (docs/API.md 4-1 표)",
                      examples=["RED_LIGHT"])
    type_label: str = Field(description="화면 표시용 위반 유형", examples=["신호위반"])
    status: str = Field(description="AI 판정: SUSPECTED / UNDETERMINED (0.9.0 새 후보는 모두 SUSPECTED)", examples=["UNDETERMINED"])
    status_label: str = Field(examples=["판단 보류"])
    reason: str | None = Field(examples=["governing_signal_unresolved"])
    reason_label: str | None = Field(examples=["이 차로를 제어하는 신호등을 확정하지 못함"])
    start_sec: float = Field(description="원본 기준 통과 시작(초)", examples=[16.566667])
    end_sec: float = Field(description="원본 기준 통과 끝(초)", examples=[16.833333])
    frame_range: list[int] | None = Field(None, examples=[[497, 505]])
    lane: str | None = Field(examples=["unknown"])
    signal_state: str | None = Field(description="이 차로 신호 색 (확정 못 하면 null)", examples=[None])
    review_notes: dict[str, Any] | None = Field(None, description="사람이 손으로 붙인 한국어 설명 (있을 때만)")

    # 번호판·촬영 위치 (0.9.2, GPU 워커 v3.4 이상. 예전 결과는 null)
    plate_text: str | None = Field(None, description="번호판 번호. AI가 확정(CONFIRMED)했을 때만 있고 아니면 null",
                                   examples=["12가3456"])
    plate_status: str | None = Field(None, description="CONFIRMED(확정) / UNKNOWN(못 읽음) / null(번호판 판독 안 함)",
                                     examples=["CONFIRMED"])
    location: EventLocationOut | None = Field(None, description="촬영 위치(촬영 차량 GPS·주소). 위치 정보가 없는 결과면 null")

    # 촬영 시각
    recorded_at: datetime | None = Field(None, description="이 영상 촬영 시작 시각 (파일명에서 읽음, 형식이 다르면 null)",
                                         examples=["2026-11-25T12:41:16"])
    occurred_at: datetime | None = Field(None, description="사건 시각 = recorded_at + start_sec (신고서 위반 일시)",
                                         examples=["2026-11-25T12:41:32.566667"])

    # 클립
    clip_status: Literal["pending", "waiting", "done", "failed"] = Field(
        description="pending(만들 차례 기다림) / waiting(앞·뒤 영상이 올라오길 기다림) / done / failed", examples=["done"])
    clip_url: str | None = Field(None, description="클립 재생 주소 (clip_status=done일 때)",
                                 examples=["http://localhost:8000/api/v1/events/1/clip?sig=..."])
    clip_start_sec: float | None = Field(
        description="이 영상 시작=0초 기준 클립 시작. 앞 영상까지 이어 붙였으면 음수", examples=[-13.433])
    clip_end_sec: float | None = Field(
        description="이 영상 시작=0초 기준 클립 끝. 뒤 영상까지 이어 붙였으면 영상 길이보다 큼", examples=[46.833])
    clip_duration_sec: float | None = Field(None, description="클립 길이(초). 보통 약 60초, 앞뒤 영상이 없으면 짧아짐",
                                            examples=[60.267])
    clip_offset_sec: float | None = Field(None, description="클립 안에서 사건이 나오는 위치(초). '위반 장면 이동'에 쓴다",
                                          examples=[30.0])
    event_offset_in_clip_sec: float | None = Field(None, description="[호환용] = clip_offset_sec", examples=[30.0])
    clip_sources: list[dict[str, Any]] | None = Field(
        None, description="클립을 만든 원본 조각 [{video_id, from_sec, to_sec}] (시간 순)",
        examples=[[{"video_id": "앞 영상 UUID", "from_sec": 46.567, "to_sec": 60.0},
                   {"video_id": "이 영상 UUID", "from_sec": 0.0, "to_sec": 46.833}]])
    processing_ms: int | None = Field(description="클립 생성 시간(ms)", examples=[2140])
    clip_error: str | None = Field(None, examples=[None])
    clip_expires_at: datetime | None = Field(
        None, description="이 시각이 지나면 클립과 사건이 서버에서 자동 삭제됨 (클립을 만든 뒤 3일)",
        examples=["2026-12-04T12:45:10"])
    download_url: str | None = Field(None, description="클립 내려받기 주소 (저장 창이 뜸, clip_status=done일 때)",
                                     examples=["http://localhost:8000/api/v1/events/1/clip?sig=...&download=1"])
    original_filename: str | None = Field(None, description="이 사건이 나온 영상 파일 이름",
                                          examples=["OWD_20261125_124116_F.mp4"])

    # 예전 앱 코드가 깨지지 않게 남겨 둔 값 (새 코드에서는 위 필드를 쓰세요)
    violation_type: str = Field(description="[호환용] type을 소문자로 (red_light)", examples=["red_light"])
    event_sec: float = Field(description="[호환용] = start_sec", examples=[16.566667])
    vehicle_id: str | None = Field(description="[호환용] = track_id", examples=["s1-t2"])
    rationale: str | None = Field(description="[호환용] = reason_label", examples=["이 차로를 제어하는 신호등을 확정하지 못함"])


class EventDetailOut(EventOut):
    raw: dict[str, Any] = Field(description="AI 워커 원본 JSON 전체")


class EventsAdded(BaseModel):
    created: list[EventOut]
    skipped_duplicates: int = Field(description="이미 있는 사건이라 건너뛴 수", examples=[0])


# ---------- 1·2번 영상 (응답) ----------

class AnalysisProgressOut(BaseModel):
    """분석 진행률 (GPU 워커 V3.4 이상). 영상이 분석 중이 아니거나 워커가 아직 안 보냈으면 VideoOut.progress=null."""
    stage: str = Field(description="downloading / loading_models / inference / indicator / rules / plate / taillamp / "
                                   "clips / submitting (워커) · server_clips / done (서버)", examples=["inference"])
    stage_label: str = Field(description="화면 표시용 한국어 단계 이름", examples=["객체 인식 중"])
    progress_percent: int = Field(description="전체 진행률 근사값 0~100. 워커 단계는 최대 95, 서버 클립 생성 중 98, done 100",
                                  examples=[41])
    processed_frames: int | None = Field(None, description="객체 인식한 프레임 수 (inference 단계)", examples=[900])
    total_frames: int | None = Field(None, description="전체 프레임 수", examples=[1800])
    processing_fps: float | None = Field(None, description="초당 처리 프레임 (inference 단계만)", examples=[6.94])
    eta_seconds: float | None = Field(None, description="객체 인식 단계의 남은 시간 추정(초). 전체 분석 남은 시간이 아님",
                                      examples=[129.7])
    updated_at: datetime | None = Field(None, description="워커가 마지막으로 보낸 시각 (서버 단계는 null)")


class VideoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str = Field(description="영상 UUID (36자, 하이픈 포함)", examples=["3f2a9c0e-5b7d-4e1f-8a6b-2c3d4e5f6a7b"])
    external_id: str | None = Field(examples=["sample01"])
    original_filename: str = Field(examples=["OWD_20261125_124116_F.mp4"])
    recorded_at: datetime | None = Field(None, description="파일명에서 읽은 촬영 시작 시각. 형식이 다르면 null",
                                         examples=["2026-11-25T12:41:16"])
    size_bytes: int = Field(examples=[312456789])
    duration_sec: float | None = Field(examples=[40.0])
    status: VideoStatusLit = Field(examples=["done"])
    error: str | None = Field(description="실패 사유 코드 (status=failed일 때)", examples=[None])
    analyzer: str | None = Field(description="mock / real", examples=["real"])
    analysis_ms: int | None = Field(description="AI 분석에 걸린 시간(ms)", examples=[95000])
    analyzed_at: datetime | None = None
    event_count: int = Field(0, examples=[1])
    clips_done: int = Field(0, examples=[1])
    clips_waiting: int = Field(0, description="앞·뒤 영상을 기다리는 클립 수 (있으면 status는 processing)", examples=[0])
    source_deleted: bool = Field(False, description="분석이 끝나 원본 영상을 지웠으면 true (클립은 남아 있음). "
                                                    "이후 다시 분석·클립 다시 만들기는 안 됨")
    progress: AnalysisProgressOut | None = Field(
        None, description="분석 진행률. 분석 중이 아니거나 워커가 아직 진행률을 안 보냈으면 null (앱은 일반 스피너)")
    created_at: datetime
    updated_at: datetime


class EventPage(BaseModel):
    """GET /events 응답 (영상보관함)."""
    total: int = Field(description="조건에 맞는 전체 사건 수", examples=[12])
    items: list[EventOut]
