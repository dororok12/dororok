"""영상 업로드·분석·상태 조회·사건 등록·클립 재생 API. 로직은 services/에 있다."""
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import Event, Video
from app.models.event import ClipStatus
from app.models.video import VideoStatus
from app.schemas.video import (LEGACY_TYPES, REASON_LABELS, STATUS_LABELS, TYPE_LABELS, EventDetailOut,
                               EventOut, EventsAdded, EventsIn, VideoOut)
from app.services import analysis_service, video_service

router = APIRouter(tags=["videos"])


def _video_or_404(db: Session, video_id: str) -> Video:
    """주소의 영상 ID는 서버 UUID 또는 팀 공통 영상 ID(external_id) 둘 다 받는다."""
    video = db.get(Video, video_id.lower()) or db.query(Video).filter_by(external_id=video_id).first()
    if video is None:
        raise HTTPException(404, f"영상 없음: {video_id}")
    return video


def _video_out(v: Video) -> VideoOut:
    out = VideoOut.model_validate(v)
    out.event_count = len(v.events)
    out.clips_done = sum(e.clip_status == ClipStatus.DONE for e in v.events)
    return out


def _event_fields(e: Event) -> dict:
    """DB 값 + 화면용 한국어 이름 + 호환용 값."""
    reason_label = REASON_LABELS.get(e.reason or "", e.reason)
    d = {
        "type_label": TYPE_LABELS.get(e.type, e.type),
        "status_label": STATUS_LABELS.get(e.status, e.status),
        "reason_label": reason_label,
        "frame_range": [e.frame_start, e.frame_end] if e.frame_start is not None else None,
        "review_notes": (e.raw or {}).get("review_notes"),
        "violation_type": LEGACY_TYPES.get(e.type, e.type.lower()),
        "event_sec": e.start_sec,
        "vehicle_id": e.track_id,
        "rationale": reason_label,
    }
    if e.clip_status == ClipStatus.DONE:
        d["clip_url"] = f"{settings.public_base_url}{settings.api_prefix}/events/{e.id}/clip"
        d["event_offset_in_clip_sec"] = round(e.start_sec - e.clip_start_sec, 3)
    return d


def _event_dict(e: Event) -> dict:
    columns = {c.name: getattr(e, c.name) for c in Event.__table__.columns}
    return {**columns, **_event_fields(e)}


def _event_out(e: Event) -> EventOut:
    return EventOut.model_validate(_event_dict(e))


@router.post("/videos", response_model=VideoOut, status_code=201, summary="1. 영상 업로드 (→ 자동 분석 시작)")
def upload_video(
    file: UploadFile = File(..., description="블랙박스 영상 (AI 분석은 mp4만)"),
    external_id: str | None = Form(None, description="팀 공통 영상 ID (예: sample01). 있으면 이 ID로도 조회 가능"),
    db: Session = Depends(get_db),
):
    try:
        video = video_service.save_upload(db, file, external_id)
    except video_service.UploadError as e:
        raise HTTPException(400, str(e))
    if settings.auto_analyze:
        analysis_service.enqueue(db, video)
        db.refresh(video)
    return _video_out(video)


@router.get("/videos", response_model=list[VideoOut], summary="영상 목록")
def list_videos(db: Session = Depends(get_db)):
    return [_video_out(v) for v in db.query(Video).order_by(Video.created_at.desc()).all()]


@router.get("/videos/{video_id}", response_model=VideoOut, summary="2. 영상 상태 조회")
def get_video(video_id: str, db: Session = Depends(get_db)):
    """status: queued(분석 대기) → processing(분석·클립 생성 중) → done. 실패하면 failed + error."""
    return _video_out(_video_or_404(db, video_id))


@router.post("/videos/{video_id}/analyze", response_model=VideoOut, status_code=202, summary="분석 (다시) 시작")
def analyze_video(video_id: str, db: Session = Depends(get_db)):
    """AUTO_ANALYZE=false일 때나 실패한 영상을 다시 돌릴 때 쓴다. 이미 있던 사건은 중복 저장되지 않는다."""
    video = _video_or_404(db, video_id)
    if video.status in VideoStatus.BUSY:
        raise HTTPException(409, f"이미 분석 중 (status={video.status})")
    analysis_service.enqueue(db, video)
    db.refresh(video)
    return _video_out(video)


@router.post("/videos/{video_id}/clips", response_model=VideoOut, status_code=202,
             summary="클립만 다시 만들기 (AI 재분석 없음)")
def remake_clips(video_id: str, db: Session = Depends(get_db)):
    """이미 저장된 사건으로 클립만 만든다. 아직 안 만든(pending) 클립과 실패한(failed) 클립이 대상.

    AI 분석이 끝났는데 클립 단계에서 멈췄거나 실패했을 때 쓴다. 분석 중(queued/processing)이면 409.
    """
    video = _video_or_404(db, video_id)
    if video.status in VideoStatus.BUSY:
        raise HTTPException(409, f"작업 중 (status={video.status}). 끝난 뒤 다시 시도")
    if not video.events:
        raise HTTPException(400, "사건이 없어 만들 클립이 없음")
    analysis_service.enqueue_clips(db, video, retry_failed=True)
    db.refresh(video)
    return _video_out(video)


@router.delete("/videos/{video_id}", status_code=204, summary="영상과 클립 삭제")
def delete_video(video_id: str, db: Session = Depends(get_db)):
    video = _video_or_404(db, video_id)
    if video.status in VideoStatus.BUSY:
        raise HTTPException(409, "분석 중에는 지울 수 없음. 끝난 뒤 다시 시도")
    video_service.delete_video(db, video)


@router.post("/videos/{video_id}/events", response_model=EventsAdded, status_code=202,
             summary="3. 사건 직접 등록 (테스트용) → 클립 생성")
def add_events(video_id: str, body: EventsIn, db: Session = Depends(get_db)):
    """AI 워커 사건 JSON(linked_events.jsonl 한 줄과 같은 형식)을 그대로 넣는다.

    보통은 업로드 후 자동 분석이 사건을 저장하므로 앱에서는 쓰지 않는다.
    같은 사건(scene_id+track_id+kind+frame_range)은 다시 넣어도 건너뛴다.
    """
    video = _video_or_404(db, video_id)
    if video.status == VideoStatus.FAILED and video.duration_sec is None:
        raise HTTPException(409, f"읽을 수 없는 영상이라 사건을 붙일 수 없음: {video.error}")
    if video.status in VideoStatus.BUSY:
        raise HTTPException(409, f"분석 중이라 지금은 등록할 수 없음 (status={video.status})")
    if not body.events:
        raise HTTPException(400, "events가 비어 있음")
    rows = []
    for i, ev in enumerate(body.events):
        if ev.video_id and ev.video_id not in (video.id, video.external_id):
            raise HTTPException(400, f"events[{i}].video_id={ev.video_id}가 주소의 영상과 다름")
        if video.duration_sec is not None and ev.start_sec > video.duration_sec:
            raise HTTPException(400, f"events[{i}].start_sec={ev.start_sec}가 영상 길이 {video.duration_sec:.1f}초를 넘음")
        rows.append(ev.model_dump(mode="json", exclude_unset=True))
    created, skipped = analysis_service.save_events(db, video, rows, source=body.source)
    if created:
        analysis_service.enqueue_clips(db, video)
    return EventsAdded(created=[_event_out(e) for e in created], skipped_duplicates=skipped)


@router.get("/videos/{video_id}/events", response_model=list[EventOut], summary="4. 사건 목록")
def list_events(video_id: str, db: Session = Depends(get_db)):
    return [_event_out(e) for e in _video_or_404(db, video_id).events]


@router.get("/events/{event_id}", response_model=EventDetailOut, summary="4. 사건 상세 (원본 JSON 포함)")
def get_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, f"사건 없음: {event_id}")
    return EventDetailOut.model_validate(_event_dict(ev))


@router.get("/events/{event_id}/clip", summary="5. 사건 클립 재생(mp4)", response_class=FileResponse,
            responses={200: {"content": {"video/mp4": {}}}})
def get_clip(event_id: int, db: Session = Depends(get_db)):
    """ExoPlayer 등에서 바로 재생 가능 (Range 요청 지원)."""
    ev = db.get(Event, event_id)
    if ev is None or ev.clip_status != ClipStatus.DONE or not ev.clip_path or not Path(ev.clip_path).exists():
        raise HTTPException(404, "클립이 아직 없거나 생성에 실패함")
    return FileResponse(ev.clip_path, media_type="video/mp4", filename=f"event_{ev.id}.mp4")
