"""관리자 웹용 API (/admin/...). role=admin 회원만 쓸 수 있다.

관리자 만들기: .env의 ADMIN_EMAILS에 이메일을 적고 서버를 다시 켜거나 그 회원이 다시 로그인하면 된다.
이후에는 PATCH /admin/users/{id} 로 다른 회원의 role을 바꿀 수 있다.
"""
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.config import clips_root, uploads_root
from app.db import get_db
from app.deps import get_admin_user
from app.models import Event, User, Video
from app.models.user import Role
from app.routers.auth import _user_out
from app.routers.videos import _event_out, _video_out
from app.schemas.auth import UserOut
from app.schemas.video import EventPage, VideoOut
from app.services import auth_service, video_service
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
    emails = {u.id: u.email for u in db.query(User).filter(User.id.in_({v.user_id for v in rows})).all()}
    items = [AdminVideoOut(**_video_out(v).model_dump(), user_id=v.user_id, user_email=emails.get(v.user_id))
             for v in rows]
    return VideoPage(total=total, items=items)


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
