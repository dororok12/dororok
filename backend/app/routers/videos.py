"""영상 업로드·상태 조회·사건 등록·클립 재생 API. 로직은 services/에 있다."""
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import Event, Video
from app.models.event import ClipStatus
from app.models.video import VideoStatus
from app.schemas.video import EventOut, EventsIn, VideoOut
from app.services import video_service

router = APIRouter(tags=["videos"])


def _video_or_404(db: Session, video_id: str) -> Video:
    """주소의 영상 ID는 서버 id 또는 팀 공통 영상 ID(external_id) 둘 다 받는다."""
    video = db.get(Video, video_id) or db.query(Video).filter_by(external_id=video_id).first()
    if video is None:
        raise HTTPException(404, f"영상 없음: {video_id}")
    return video


def _video_out(v: Video) -> VideoOut:
    out = VideoOut.model_validate(v)
    out.event_count = len(v.events)
    out.clips_done = sum(e.clip_status == ClipStatus.DONE for e in v.events)
    return out


def _event_out(e: Event) -> EventOut:
    out = EventOut.model_validate(e)
    if e.clip_status == ClipStatus.DONE:
        out.clip_url = f"{settings.public_base_url}{settings.api_prefix}/events/{e.id}/clip"
        out.event_offset_in_clip_sec = round(e.event_sec - e.clip_start_sec, 3)
    return out


@router.post("/videos", response_model=VideoOut, status_code=201, summary="영상 업로드")
def upload_video(
    file: UploadFile = File(..., description="블랙박스 영상 (mp4/avi/mov/mkv)"),
    external_id: str | None = Form(None, description="팀 공통 영상 ID (예: drive_001). 있으면 이 ID로도 조회 가능"),
    db: Session = Depends(get_db),
):
    try:
        video = video_service.save_upload(db, file, external_id)
    except video_service.UploadError as e:
        raise HTTPException(400, str(e))
    return _video_out(video)


@router.get("/videos", response_model=list[VideoOut], summary="영상 목록")
def list_videos(db: Session = Depends(get_db)):
    return [_video_out(v) for v in db.query(Video).order_by(Video.created_at.desc()).all()]


@router.get("/videos/{video_id}", response_model=VideoOut, summary="영상 상태 조회")
def get_video(video_id: str, db: Session = Depends(get_db)):
    """status: uploaded(사건 대기) → processing(클립 생성 중) → done. 읽기 실패 시 failed."""
    return _video_out(_video_or_404(db, video_id))


@router.delete("/videos/{video_id}", status_code=204, summary="영상과 클립 삭제")
def delete_video(video_id: str, db: Session = Depends(get_db)):
    video_service.delete_video(db, _video_or_404(db, video_id))


@router.post("/videos/{video_id}/events", response_model=list[EventOut], status_code=202,
             summary="사건 등록 → 클립 생성 시작")
def add_events(video_id: str, body: EventsIn, background: BackgroundTasks, db: Session = Depends(get_db)):
    """유빈 님 사건 JSON(또는 승아 님 예시 시각)을 받아 사건마다 앞뒤 최대 30초 클립을 만든다.

    응답은 바로 오고(clip_status=pending), 클립이 끝나면 GET /videos/{id}/events에서 done과 clip_url이 보인다.
    """
    video = _video_or_404(db, video_id)
    if video.status == VideoStatus.FAILED:
        raise HTTPException(409, f"읽을 수 없는 영상이라 사건을 붙일 수 없음: {video.error}")
    if not body.events:
        raise HTTPException(400, "events가 비어 있음")
    for i, ev in enumerate(body.events):
        if ev.video_id and ev.video_id not in (video.id, video.external_id):
            raise HTTPException(400, f"events[{i}].video_id={ev.video_id}가 주소의 영상과 다름")
        if video.duration_sec is not None and ev.event_sec > video.duration_sec:
            raise HTTPException(400, f"events[{i}].event_sec={ev.event_sec}가 영상 길이 {video.duration_sec:.1f}초를 넘음")
    events = video_service.add_events(db, video, body.events, body.source)
    background.add_task(video_service.make_clips, video.id)
    return [_event_out(e) for e in events]


@router.get("/videos/{video_id}/events", response_model=list[EventOut], summary="사건 목록")
def list_events(video_id: str, db: Session = Depends(get_db)):
    return [_event_out(e) for e in _video_or_404(db, video_id).events]


@router.get("/events/{event_id}", response_model=EventOut, summary="사건 상세")
def get_event(event_id: int, db: Session = Depends(get_db)):
    ev = db.get(Event, event_id)
    if ev is None:
        raise HTTPException(404, f"사건 없음: {event_id}")
    return _event_out(ev)


@router.get("/events/{event_id}/clip", summary="사건 클립 재생(mp4)", response_class=FileResponse,
            responses={200: {"content": {"video/mp4": {}}}})
def get_clip(event_id: int, db: Session = Depends(get_db)):
    """ExoPlayer 등에서 바로 재생 가능 (Range 요청 지원)."""
    ev = db.get(Event, event_id)
    if ev is None or ev.clip_status != ClipStatus.DONE or not ev.clip_path or not Path(ev.clip_path).exists():
        raise HTTPException(404, "클립이 아직 없거나 생성에 실패함")
    return FileResponse(ev.clip_path, media_type="video/mp4", filename=f"event_{ev.id}.mp4")
