"""영상 업로드·분석·상태 조회·사건 등록·클립 재생 API. 로직은 services/에 있다."""
from datetime import timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import get_current_user, user_from_token
from app.analyzer import event_extras
from app.models import Event, User, Video
from app.models.event import ClipStatus
from app.models.video import VideoStatus
from app.schemas.video import (LEGACY_TYPES, REASON_LABELS, STATUS_LABELS, TYPE_LABELS, EventDetailOut,
                               EventOut, EventPage, EventsAdded, EventsIn, VideoOut)
from app.security import sign_clip, verify_clip_sig
from app.services import analysis_service, progress_service, retention_service, upload_limit, video_service

router = APIRouter(tags=["videos"])
_optional_bearer = HTTPBearer(auto_error=False)


def _video_or_404(db: Session, video_id: str, user: User) -> Video:
    """주소의 영상 ID는 서버 UUID 또는 팀 공통 영상 ID(external_id) 둘 다 받는다. 내 영상만 찾고, 남의 영상은 404."""
    video = db.get(Video, video_id.lower())
    if video is None or video.user_id != user.id:
        video = db.query(Video).filter_by(user_id=user.id, external_id=video_id).first()
    if video is None:
        raise HTTPException(404, f"영상 없음: {video_id}")
    return video


_UNSET = object()


def _video_out(v: Video, progress=_UNSET) -> VideoOut:
    """progress를 안 주면 이 영상 하나만 큐에서 읽는다. 목록은 progress_service.for_videos로 한 번에 읽어 넘긴다."""
    out = VideoOut.model_validate(v)
    out.progress = progress_service.for_videos([v])[v.id] if progress is _UNSET else progress
    out.event_count = len(v.events)
    out.clips_done = sum(e.clip_status == ClipStatus.DONE for e in v.events)
    out.clips_waiting = sum(e.clip_status == ClipStatus.WAITING for e in v.events)
    out.source_deleted = v.source_deleted_at is not None
    return out


def _source_or_409(video: Video) -> None:
    if video.source_deleted_at is not None:
        raise HTTPException(409, "분석이 끝나 원본 영상을 이미 지웠어요. 영상을 다시 올려 주세요.")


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
        "recorded_at": e.video.recorded_at,
        "original_filename": e.video.original_filename,
        "occurred_at": e.video.recorded_at + timedelta(seconds=e.start_sec) if e.video.recorded_at else None,
        **event_extras.plate(e.raw),
        "location": event_extras.location(e.raw),
    }
    if e.clip_status == ClipStatus.DONE:
        d["clip_url"] = f"{settings.public_base_url}{settings.api_prefix}/events/{e.id}/clip?sig={sign_clip(e.id)}"
        d["download_url"] = d["clip_url"] + "&download=1"
        d["clip_offset_sec"] = d["event_offset_in_clip_sec"] = round(e.start_sec - e.clip_start_sec, 3)
        d["clip_duration_sec"] = round(e.clip_end_sec - e.clip_start_sec, 3)
    return d


def _event_dict(e: Event) -> dict:
    columns = {c.name: getattr(e, c.name) for c in Event.__table__.columns}
    return {**columns, **_event_fields(e)}


def _event_out(e: Event) -> EventOut:
    return EventOut.model_validate(_event_dict(e))


@router.post("/videos", response_model=VideoOut, status_code=201, summary="1. 영상 업로드 [테스트용] - 앱은 1-B 조각 업로드(/uploads)만 사용")
def upload_video(
    file: UploadFile = File(..., description="블랙박스 영상 (AI 분석은 mp4만)"),
    external_id: str | None = Form(None, description="팀 공통 영상 ID (예: sample01). 있으면 이 ID로도 조회 가능"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """**테스트·관리용.** 파일 하나를 한 번에 올린다 (Swagger·스크립트에서 빠르게 확인할 때).

    앱에서는 쓰지 말고 **1-B 조각 업로드**(`POST /uploads` → `PUT /uploads/{id}/chunks/{n}` → `POST /uploads/{id}/complete`)만
    사용한다. 한 번에 올리기는 연결이 끊기면 처음부터 다시 올려야 한다. 응답 형식은 조각 업로드 완료 응답과 같다.
    """
    upload_limit.check(db, user.id)
    try:
        video = video_service.save_upload(db, file, external_id, user.id)
    except video_service.UploadError as e:
        raise HTTPException(400, str(e))
    if settings.auto_analyze:
        analysis_service.enqueue(db, video)
        db.refresh(video)
    return _video_out(video)


@router.get("/videos", response_model=list[VideoOut], summary="영상 목록")
def list_videos(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """내가 올린 영상만 최신순으로. 분석 중인 영상은 progress에 진행률이 들어 있다."""
    rows = db.query(Video).filter(Video.user_id == user.id).order_by(Video.created_at.desc()).all()
    progress = progress_service.for_videos(rows)
    return [_video_out(v, progress[v.id]) for v in rows]


@router.get("/videos/{video_id}", response_model=VideoOut, summary="2. 영상 상태 조회")
def get_video(video_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """status: queued(분석 대기) → processing(분석·클립 생성 중) → done. 실패하면 failed + error.

    앞·뒤 영상을 기다리는 클립(clips_waiting)이 있으면 그동안 processing에 머문다 (최대 CLIP_WAIT_SEC).

    progress: 분석 진행률 (없으면 null). 워커 단계 0~95 → 서버 클립 생성 중 server_clips 98 → done 100.
    분석 중에는 2~3초마다 이 API를 다시 불러 갱신한다."""
    return _video_out(_video_or_404(db, video_id, user))


@router.post("/videos/{video_id}/analyze", response_model=VideoOut, status_code=202, summary="분석 (다시) 시작")
def analyze_video(video_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """AUTO_ANALYZE=false일 때나 실패한 영상을 다시 돌릴 때 쓴다. 이미 있던 사건은 중복 저장되지 않는다."""
    video = _video_or_404(db, video_id, user)
    _source_or_409(video)
    if video.status in VideoStatus.BUSY:
        raise HTTPException(409, f"이미 분석 중 (status={video.status})")
    analysis_service.enqueue(db, video)
    db.refresh(video)
    return _video_out(video)


@router.post("/videos/{video_id}/clips", response_model=VideoOut, status_code=202,
             summary="클립만 다시 만들기 (AI 재분석 없음)")
def remake_clips(video_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """이미 저장된 사건으로 클립만 만든다. 아직 안 만든(pending) 클립과 실패한(failed) 클립이 대상.

    AI 분석이 끝났는데 클립 단계에서 멈췄거나 실패했을 때 쓴다. 분석 중(queued/processing)이면 409.
    """
    video = _video_or_404(db, video_id, user)
    _source_or_409(video)
    if video.status in VideoStatus.BUSY:
        raise HTTPException(409, f"작업 중 (status={video.status}). 끝난 뒤 다시 시도")
    if not video.events:
        raise HTTPException(400, "사건이 없어 만들 클립이 없음")
    analysis_service.enqueue_clips(db, video, retry_failed=True)
    db.refresh(video)
    return _video_out(video)


BUSY_DELETE_MESSAGE = "분석 중이라 지금은 지울 수 없어요. 분석이 끝난 뒤 삭제할 수 있어요."


@router.delete("/videos/{video_id}", status_code=204, summary="영상 삭제 / 분석 대기 중 영상 취소")
def delete_video(video_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """원본·클립·분석 결과·사건을 모두 지운다.

    - **분석 대기(`queued`)**: 분석을 취소하고 지운다 (대기열에서도 빠짐) → `204`
    - **분석 중(`processing`)**, 또는 취소 요청 직전에 분석이 시작됨 → `409`
    - 앞·뒤 영상이 이 영상으로 클립을 만드는 중 → `409`
    """
    video = _video_or_404(db, video_id, user)
    if video.status == VideoStatus.PROCESSING:
        raise HTTPException(409, BUSY_DELETE_MESSAGE)
    if analysis_service.clip_dependents_busy(db, video):
        raise HTTPException(409, "앞뒤 영상의 사건 클립을 만드는 데 이 영상이 필요해요. 클립이 다 만들어진 뒤 다시 시도해 주세요.")
    if video.status == VideoStatus.QUEUED:
        if not analysis_service.cancel_queued(db, video):
            raise HTTPException(409, BUSY_DELETE_MESSAGE)
        return
    video_service.delete_video(db, video)


@router.post("/videos/{video_id}/events", response_model=EventsAdded, status_code=202,
             summary="3. 사건 직접 등록 (테스트용) → 클립 생성")
def add_events(video_id: str, body: EventsIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """AI 워커 사건 JSON(linked_events.jsonl 한 줄과 같은 형식)을 그대로 넣는다.

    보통은 업로드 후 자동 분석이 사건을 저장하므로 앱에서는 쓰지 않는다.
    같은 사건(scene_id+track_id+kind+frame_range)은 다시 넣어도 건너뛴다.
    """
    if not settings.dev_mode:  # 가짜 사건을 넣을 수 있어 운영(prod)에서는 막는다
        raise HTTPException(403, "이 서버에서는 쓸 수 없는 기능이에요. (개발용 서버에서만 가능)")
    video = _video_or_404(db, video_id, user)
    _source_or_409(video)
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
def list_events(video_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [_event_out(e) for e in _video_or_404(db, video_id, user).events]


def _my_event_or_404(db: Session, event_id: int, user: User) -> Event:
    ev = db.get(Event, event_id)
    if ev is None or (ev.video.user_id != user.id and not user.is_admin):
        raise HTTPException(404, f"사건 없음: {event_id}")
    return ev


@router.get("/events", response_model=EventPage, summary="영상보관함: 내 사건·클립 전체 목록")
def list_my_events(
    clip_status: str | None = Query(None, description="done만 보려면 done. 비우면 전부 (만드는 중·실패 포함)"),
    type: str | None = Query(None, description="위반 유형 (예: RED_LIGHT, SOLID_LINE_LANE_CHANGE. docs/API.md 4-1 표)"),
    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
    db: Session = Depends(get_db), user: User = Depends(get_current_user),
):
    """내 모든 영상의 사건을 **사건이 일어난 시각 최신순**으로 (촬영 시각을 모르면 올린 순).

    각 항목에 clip_url(재생), download_url(내려받기), clip_expires_at(자동 삭제 시각), 신고 보고서에 필요한
    occurred_at·type_label·reason_label 등이 들어 있다. 클립은 만든 뒤 3일이 지나면 사건째 사라진다.
    """
    q = db.query(Event).join(Video).filter(Video.user_id == user.id)
    if clip_status:
        q = q.filter(Event.clip_status == clip_status)
    if type:
        q = q.filter(Event.type == type)
    total = q.count()
    rows = (q.order_by(Video.recorded_at.is_(None), Video.recorded_at.desc(), Video.created_at.desc(),
                       Event.start_sec.desc(), Event.id.desc())
            .offset(offset).limit(limit).all())
    return EventPage(total=total, items=[_event_out(e) for e in rows])


@router.get("/events/{event_id}", response_model=EventDetailOut, summary="4. 사건 상세 (원본 JSON 포함)")
def get_event(event_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return EventDetailOut.model_validate(_event_dict(_my_event_or_404(db, event_id, user)))


@router.delete("/events/{event_id}", status_code=204, summary="사건·클립 삭제")
def delete_event(event_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """클립 파일과 사건을 지운다. 클립을 아직 만드는 중(pending/waiting)이면 409.

    영상의 원본도 이미 지워졌고 남은 사건이 없으면 영상 기록까지 정리된다."""
    ev = db.get(Event, event_id)
    if ev is None or ev.video.user_id != user.id:
        raise HTTPException(404, f"사건 없음: {event_id}")
    if ev.clip_status in (ClipStatus.PENDING, ClipStatus.WAITING) and ev.video.status in VideoStatus.BUSY:
        raise HTTPException(409, "클립을 만드는 중이에요. 다 만들어진 뒤 다시 시도해 주세요.")
    retention_service.delete_event(db, ev)


@router.get("/events/{event_id}/clip", summary="5. 사건 클립 재생(mp4)", response_class=FileResponse,
            responses={200: {"content": {"video/mp4": {}}}})
def get_clip(event_id: int, sig: str | None = Query(None, description="clip_url에 들어 있는 서명 (1시간 유효)"),
             download: bool = Query(False, description="true면 재생 대신 파일 저장 창 (Content-Disposition: attachment)"),
             creds: HTTPAuthorizationCredentials | None = Depends(_optional_bearer),
             db: Session = Depends(get_db)):
    """`<video src>`처럼 머리글을 못 보내는 곳에서는 clip_url의 `?sig=`로, 코드에서는 주인의 Bearer 토큰으로 접근한다.
    Range 요청 지원. 서명이 틀리거나 만료되면 401, 남의 사건이면 404."""
    ev = db.get(Event, event_id)
    if creds is not None and creds.credentials:
        user = user_from_token(db, creds.credentials)  # 토큰이 틀리면 401
        if ev is None or (ev.video.user_id != user.id and not user.is_admin):
            raise HTTPException(404, "클립이 아직 없거나 생성에 실패함")
    elif not verify_clip_sig(event_id, sig):
        raise HTTPException(401, "클립 주소가 만료됐거나 올바르지 않아요. 사건 목록을 다시 불러와 주세요.")
    if ev is None or ev.clip_status != ClipStatus.DONE or not ev.clip_path or not Path(ev.clip_path).exists():
        raise HTTPException(404, "클립이 아직 없거나 생성에 실패함")
    clip_path, name = ev.clip_path, f"dororok_event_{ev.id}.mp4"
    # 파일을 보내는 동안 DB 연결을 붙잡지 않게 먼저 돌려준다. 휴대폰 재생기는 연결을 열어 둔 채 읽기를 멈추곤 해서,
    # 붙잡고 있으면 연결 풀(15개)이 바닥나 다른 요청까지 멈추고 서버 재시작도 걸린다.
    db.close()
    return FileResponse(clip_path, media_type="video/mp4", filename=name,
                        content_disposition_type="attachment" if download else "inline",
                        headers={"Cache-Control": "private, max-age=3600"})
