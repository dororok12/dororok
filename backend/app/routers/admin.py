"""관리자 웹용 API (/admin/...). role=admin 회원만 쓸 수 있다.

관리자 만들기: .env의 ADMIN_EMAILS에 이메일을 적고 서버를 다시 켜거나 그 회원이 다시 로그인하면 된다.
이후에는 PATCH /admin/users/{id} 로 다른 회원의 role을 바꿀 수 있다.
"""
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import clips_root, settings, uploads_root
from app.db import get_db
from app.deps import get_admin_user
from app.models import Event, User, Video
from app.models.user import Role
from app.routers.auth import _user_out
from app.routers.videos import _event_out, _video_out
from app.schemas.auth import UserOut
from app.schemas.video import TYPE_LABELS, EventPage, VideoOut
from app.services import analysis_service, auth_service, progress_service, video_service
from app.services.auth_service import AuthError

router = APIRouter(prefix="/admin", tags=["admin (관리자)"])


class AdminUserOut(UserOut):
    video_count: int = Field(0, description="지금 남아 있는 영상 수")
    event_count: int = Field(0, description="지금 남아 있는 사건(클립) 수")


class UserPage(BaseModel):
    total: int
    items: list[AdminUserOut]


class AdminVideoOut(VideoOut):
    user_id: int | None = None
    user_email: str | None = None


class VideoPage(BaseModel):
    total: int
    items: list[AdminVideoOut]


class RoleIn(BaseModel):
    role: str = Field(description="user / admin", examples=["admin"])


class StatsOut(BaseModel):
    users: int
    admins: int
    videos_by_status: dict[str, int]
    events_by_type: dict[str, int]
    events_by_clip_status: dict[str, int]
    sources_kept: int = Field(description="원본이 아직 서버에 남아 있는 영상 수")
    storage_bytes: dict[str, int] = Field(description="uploads(원본)·clips(클립) 폴더 크기 (바이트)")


def _dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else 0


def _admin_user_out(db: Session, u: User) -> AdminUserOut:
    base = _user_out(u).model_dump()
    videos = db.query(func.count(Video.id)).filter(Video.user_id == u.id).scalar() or 0
    events = db.query(func.count(Event.id)).join(Video).filter(Video.user_id == u.id).scalar() or 0
    return AdminUserOut(**base, video_count=videos, event_count=events)


def _admin_videos(db: Session, rows: list[Video]) -> list[AdminVideoOut]:
    emails = {u.id: u.email for u in db.query(User).filter(User.id.in_({v.user_id for v in rows})).all()}
    progress = progress_service.for_videos(rows)
    return [AdminVideoOut(**_video_out(v, progress[v.id]).model_dump(), user_id=v.user_id, user_email=emails.get(v.user_id))
            for v in rows]


def _user_or_404(db: Session, user_id: int) -> User:
    u = db.get(User, user_id)
    if u is None:
        raise HTTPException(404, f"회원 없음: {user_id}")
    return u


@router.get("/stats", response_model=StatsOut, summary="전체 현황 (대시보드)")
def stats(db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    def group(col):
        return {k or "": n for k, n in db.query(col, func.count()).group_by(col).all()}
    return StatsOut(
        users=db.query(func.count(User.id)).scalar() or 0,
        admins=db.query(func.count(User.id)).filter(User.role == Role.ADMIN).scalar() or 0,
        videos_by_status=group(Video.status),
        events_by_type=group(Event.type),
        events_by_clip_status=group(Event.clip_status),
        sources_kept=db.query(func.count(Video.id)).filter(Video.source_deleted_at.is_(None)).scalar() or 0,
        storage_bytes={"uploads": _dir_size(uploads_root()), "clips": _dir_size(clips_root())},
    )


@router.get("/users", response_model=UserPage, summary="회원 목록")
def list_users(q: str | None = Query(None, description="이름·이메일 검색"), role: str | None = None,
               limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
               db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    query = db.query(User)
    if q:
        like = f"%{q.strip()}%"
        query = query.filter(or_(User.name.like(like), User.email.like(like)))
    if role:
        query = query.filter(User.role == role)
    total = query.count()
    rows = query.order_by(User.id.desc()).offset(offset).limit(limit).all()
    return UserPage(total=total, items=[_admin_user_out(db, u) for u in rows])


# ---------- 회원별 업로드 목록 (0.9.3) ----------

# 영상 status → 화면용 한국어. 대기 취소는 처리 중에만 잠깐 failed + error="cancelled"로 남고 곧 행이 지워진다.
VIDEO_STATUS_LABELS = {"uploaded": "업로드됨", "queued": "분석 대기", "processing": "분석 중",
                       "done": "완료", "failed": "실패", "cancelled": "취소"}


def _video_status(v: Video) -> str:
    return "cancelled" if v.status == "failed" and v.error == analysis_service.CANCELLING else v.status


class UserUploadItem(BaseModel):
    id: str = Field(description="영상 ID (UUID)")
    name: str = Field(description="화면 표시용 영상 이름 = 올린 파일명. 파일명이 비어 있으면 영상 ID",
                      examples=["OWD_20261125_124116_F.mp4"])
    original_filename: str | None = Field(None, description="올린 파일명 (DB 값 그대로)")
    external_id: str | None = Field(None, description="팀 공통 영상 ID (없으면 null)")
    created_at: datetime = Field(description="업로드 시각. 다른 서버 시각처럼 시간대 표시 없는 UTC (한국 시간 = +9시간)")
    status: str = Field(description="uploaded / queued / processing / done / failed / cancelled",
                        examples=["done"])
    status_label: str = Field(description="화면 표시용 분석 상태", examples=["완료"])
    error: str | None = Field(None, description="실패 사유 코드 (failed일 때)")
    event_count: int = Field(description="이 영상의 사건 수")


class TypeCount(BaseModel):
    type: str = Field(examples=["RED_LIGHT"])
    type_label: str = Field(examples=["신호위반"])
    count: int


class UserUploadsOut(BaseModel):
    user_id: int
    video_count: int = Field(description="이 회원의 지금 남아 있는 영상 수")
    event_count: int = Field(description="이 회원 영상의 사건 수 합계")
    videos_by_status: dict[str, int] = Field(description="분석 상태별 영상 수 (status 값 → 개수)")
    events_by_type: list[TypeCount] = Field(description="위반 종류별 사건 수 (많은 순)")
    total: int = Field(description="items 전체 개수 (= video_count)")
    items: list[UserUploadItem] = Field(description="올린 영상 목록 (최근에 올린 순)")


@router.get("/users/{user_id}/uploads", response_model=UserUploadsOut,
            summary="회원별 업로드 영상 목록 + 위반 종류별 사건 수")
def user_uploads(user_id: int, limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                 db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    """관리자 웹 회원 목록에서 회원을 눌렀을 때 펼치는 목록. 기존 데이터만 읽고 아무것도 바꾸지 않는다."""
    _user_or_404(db, user_id)
    mine = db.query(Video).filter(Video.user_id == user_id)
    total = mine.count()
    rows = mine.order_by(Video.created_at.desc(), Video.id).offset(offset).limit(limit).all()
    per_video = dict(db.query(Event.video_id, func.count(Event.id))
                     .filter(Event.video_id.in_([v.id for v in rows])).group_by(Event.video_id).all()) if rows else {}
    by_status: dict[str, int] = {}
    for st, err, n in (db.query(Video.status, Video.error, func.count(Video.id)).filter(Video.user_id == user_id)
                       .group_by(Video.status, Video.error).all()):
        key = "cancelled" if st == "failed" and err == analysis_service.CANCELLING else st
        by_status[key] = by_status.get(key, 0) + n
    by_type = (db.query(Event.type, func.count(Event.id)).join(Video).filter(Video.user_id == user_id)
               .group_by(Event.type).all())
    by_type = sorted(by_type, key=lambda t: (-t[1], t[0]))
    items = []
    for v in rows:
        st = _video_status(v)
        items.append(UserUploadItem(
            id=v.id, name=(v.original_filename or "").strip() or v.id, original_filename=v.original_filename,
            external_id=v.external_id, created_at=v.created_at, status=st,
            status_label=VIDEO_STATUS_LABELS.get(st, st), error=v.error, event_count=per_video.get(v.id, 0)))
    return UserUploadsOut(
        user_id=user_id, video_count=total, event_count=sum(n for _, n in by_type), videos_by_status=by_status,
        events_by_type=[TypeCount(type=t, type_label=TYPE_LABELS.get(t, t), count=n) for t, n in by_type],
        total=total, items=items)


@router.get("/users/{user_id}", response_model=AdminUserOut, summary="회원 상세")
def get_user(user_id: int, db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    return _admin_user_out(db, _user_or_404(db, user_id))


@router.patch("/users/{user_id}", response_model=AdminUserOut, summary="회원 역할 바꾸기 (user ↔ admin)")
def set_role(user_id: int, body: RoleIn, db: Session = Depends(get_db), admin: User = Depends(get_admin_user)):
    if body.role not in Role.ALL:
        raise HTTPException(400, f"role은 {', '.join(Role.ALL)} 중 하나여야 해요.")
    u = _user_or_404(db, user_id)
    if u.id == admin.id and body.role != Role.ADMIN:
        raise HTTPException(400, "자기 자신의 관리자 권한은 뺄 수 없어요.")
    u.role = body.role
    db.commit()
    return _admin_user_out(db, u)


@router.delete("/users/{user_id}", status_code=204, summary="회원 강제 탈퇴 (영상·클립 전부 삭제)")
def delete_user(user_id: int, db: Session = Depends(get_db), admin: User = Depends(get_admin_user)):
    u = _user_or_404(db, user_id)
    if u.id == admin.id:
        raise HTTPException(400, "자기 자신은 여기서 지울 수 없어요. 회원 탈퇴(DELETE /auth/me)를 쓰세요.")
    try:
        auth_service.withdraw(db, u, None, check_password=False)
    except AuthError as e:
        raise HTTPException(e.status_code, str(e)) from None


@router.get("/videos", response_model=VideoPage, summary="전체 영상 목록")
def list_videos(status: str | None = None, user_id: int | None = None,
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    query = db.query(Video)
    if status:
        query = query.filter(Video.status == status)
    if user_id is not None:
        query = query.filter(Video.user_id == user_id)
    total = query.count()
    rows = query.order_by(Video.created_at.desc()).offset(offset).limit(limit).all()
    return VideoPage(total=total, items=_admin_videos(db, rows))


@router.delete("/videos/{video_id}", status_code=204, summary="영상 강제 삭제 (클립 포함)")
def delete_video(video_id: str, db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    from app.models.video import VideoStatus
    v = db.get(Video, video_id.lower())
    if v is None:
        raise HTTPException(404, f"영상 없음: {video_id}")
    if v.status in VideoStatus.BUSY:
        raise HTTPException(409, "분석 중에는 지울 수 없음. 끝난 뒤 다시 시도")
    video_service.delete_video(db, v)


@router.get("/events", response_model=EventPage, summary="전체 사건(클립) 목록")
def list_events(type: str | None = None, status: str | None = Query(None, description="SUSPECTED / UNDETERMINED"),
                clip_status: str | None = None, user_id: int | None = None,
                limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    """클립 재생은 각 항목의 clip_url을 그대로 쓰면 된다 (관리자 토큰으로 /events/{id}/clip 도 가능)."""
    query = db.query(Event).join(Video)
    for col, val in ((Event.type, type), (Event.status, status), (Event.clip_status, clip_status),
                     (Video.user_id, user_id)):
        if val is not None:
            query = query.filter(col == val)
    total = query.count()
    rows = query.order_by(Event.id.desc()).offset(offset).limit(limit).all()
    return EventPage(total=total, items=[_event_out(e) for e in rows])


# ---------- 분석 대기열 (0.8.0) ----------

GPU_ONLINE_SEC = 120  # 워커가 이 시간(초) 안에 접속했으면 "접속 중"으로 본다 (워커는 기본 8초마다 작업 확인)


class GpuWorkerOut(BaseModel):
    mode: str = Field(description="mock(서버 안 가짜 분석, GPU 워커 없음) / real(GPU PC 워커)", examples=["real"])
    last_seen_at: datetime | None = Field(
        None, description="워커가 마지막으로 /gpu 에 접속한 시각. 서버를 다시 켠 뒤 아직 안 왔으면 null")
    seconds_ago: float | None = Field(None, description="마지막 접속이 몇 초 전인지", examples=[5.2])
    online: bool | None = Field(None, description=f"{GPU_ONLINE_SEC}초 안에 접속했으면 true. mock이면 null")
    jobs_by_state: dict[str, int] = Field(default_factory=dict,
                                          description="GPU 작업 큐의 상태별 작업 수 (real일 때만)")


class QueueOut(BaseModel):
    counts: dict[str, int] = Field(description="queued(대기) / processing(분석·클립 중) / failed(실패) 영상 수",
                                   examples=[{"queued": 3, "processing": 1, "failed": 0}])
    queued: list[AdminVideoOut] = Field(description="분석 대기 영상 (먼저 올린 순서 = 분석 순서)")
    processing: list[AdminVideoOut] = Field(description="분석·클립 생성 중 영상")
    failed: list[AdminVideoOut] = Field(description="실패한 영상 (최근 순)")
    gpu: GpuWorkerOut


class CancelSkipped(BaseModel):
    id: str
    reason: str


class CancelQueuedOut(BaseModel):
    cancelled: list[str] = Field(description="취소하고 지운 영상 ID")
    skipped: list[CancelSkipped] = Field(description="취소하지 못한 영상과 이유 (그사이 분석이 시작됨 등)")


def _gpu_worker() -> GpuWorkerOut:
    if settings.analyzer.lower() != "real":
        return GpuWorkerOut(mode=settings.analyzer.lower())
    from app.services import gpu_service
    seen = gpu_service.worker_last_seen()
    ago = None if seen is None else round(max(0.0, time.time() - seen), 1)
    try:
        jobs = gpu_service.job_counts()
    except Exception:  # 큐 파일을 못 읽어도 화면은 뜨게
        jobs = {}
    return GpuWorkerOut(mode="real", last_seen_at=None if seen is None else datetime.fromtimestamp(seen, tz=timezone.utc),
                        seconds_ago=ago, online=ago is not None and ago <= GPU_ONLINE_SEC, jobs_by_state=jobs)


@router.get("/queue", response_model=QueueOut, summary="분석 대기열 (대기·분석 중·실패 + GPU 워커 접속)")
def analysis_queue(limit: int = Query(100, ge=1, le=500, description="목록마다 최대 개수 (개수 counts는 전체)"),
                   db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    from app.models.video import VideoStatus

    def rows(status, order):
        return _admin_videos(db, db.query(Video).filter(Video.status == status).order_by(order).limit(limit).all())

    counts = {s: db.query(func.count(Video.id)).filter(Video.status == s).scalar() or 0
              for s in (VideoStatus.QUEUED, VideoStatus.PROCESSING, VideoStatus.FAILED)}
    return QueueOut(counts=counts,
                    queued=rows(VideoStatus.QUEUED, Video.created_at.asc()),
                    processing=rows(VideoStatus.PROCESSING, Video.updated_at.desc()),
                    failed=rows(VideoStatus.FAILED, Video.updated_at.desc()),
                    gpu=_gpu_worker())


@router.post("/queue/cancel-queued", response_model=CancelQueuedOut, summary="분석 대기 영상 일괄 취소")
def cancel_all_queued(db: Session = Depends(get_db), _: User = Depends(get_admin_user)):
    """지금 분석 대기(`queued`)인 영상을 모두 취소하고 원본·영상 행을 지운다 (회원의 `DELETE /videos/{id}`와 같은 처리).

    - 그사이 작업 스레드나 GPU 워커가 가져간 영상은 건너뛴다 (`skipped`, 분석은 그대로 진행)
    - 앞·뒤 영상의 클립을 만드는 데 필요한 영상도 건너뛴다
    - 분석 중(`processing`) 영상은 건드리지 않는다
    """
    from app.models.video import VideoStatus
    ids = [vid for (vid,) in db.query(Video.id).filter(Video.status == VideoStatus.QUEUED)
           .order_by(Video.created_at.asc()).all()]
    cancelled, skipped = [], []
    for vid in ids:
        video = db.get(Video, vid)
        if video is None or video.status != VideoStatus.QUEUED:
            skipped.append(CancelSkipped(id=vid, reason="이미 분석이 시작됐거나 지워졌어요."))
            continue
        if analysis_service.clip_dependents_busy(db, video):
            skipped.append(CancelSkipped(id=vid, reason="앞뒤 영상의 클립을 만드는 데 필요한 영상이에요."))
            continue
        try:
            ok = analysis_service.cancel_queued(db, video)
        except Exception as e:  # 한 건이 실패해도 나머지는 계속
            db.rollback()
            skipped.append(CancelSkipped(id=vid, reason=f"취소 실패: {e.__class__.__name__}"))
            continue
        if ok:
            cancelled.append(vid)
        else:
            skipped.append(CancelSkipped(id=vid, reason="취소 직전에 분석이 시작됐어요."))
    return CancelQueuedOut(cancelled=cancelled, skipped=skipped)
