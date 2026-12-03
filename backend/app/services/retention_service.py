"""용량 관리: 분석이 끝난 원본 영상 자동 삭제 + 클립 보관 기간(기본 3일) 지나면 자동 삭제.

원본 삭제는 회원 단위로 한다. 한 회원이 올린 영상이 전부 끝나 결과(사건·클립)가 다 준비된 뒤에만
그 회원의 원본을 지운다. 조건 (모두 만족해야 지운다)
    1) 그 회원의 영상 중 분석 대기·분석 중(queued/processing)인 것이 없다
    2) 그 회원의 사건 중 클립을 만드는 중(pending/waiting)인 것이 없다
    3) 그 회원이 지금 조각 업로드 중인 영상이 없다 (곧 올라올 다음 영상이 앞 영상의 원본을 쓸 수 있음)
    4) 그 회원의 마지막 영상이 끝난 지 SOURCE_KEEP_MIN(기본 10분)이 지났다 (앱이 결과를 받아 갈 여유)
    5) 분석이 실패(failed)한 영상은 다시 분석할 수 있게 원본을 남긴다.
       FAILED_SOURCE_KEEP_DAYS가 1 이상이면 실패한 지 그만큼 지난 뒤에만 지운다 (기본 0 = 무기한 보관)
    → 원본 폴더(uploads/<id>)만 지우고 videos 행과 클립은 남긴다 (source_deleted_at 기록)
    (분석 요청 전(uploaded) 영상은 '진행 중'으로 보지 않고 그대로 둔다. 분석 전이라 지우지도 않는다)

클립 삭제: clip_expires_at이 지난 사건은 클립 파일과 사건 행을 지운다.
영상 행 정리: 원본도 지웠고 남은 사건도 방향지시등 관측도 없으면 영상 행과 분석 결과 폴더까지 지운다.

정리는 분석 작업 스레드(analysis_service._executor)에서 돌려, 클립을 자르는 도중에 원본이 지워지는 일이 없게 한다.
"""
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models import ChunkUpload, Event, Video
from app.models.event import ClipStatus
from app.models.upload import UploadStatus
from app.models.video import VideoStatus
from app.services import analysis_service, clip_plan, upload_limit, video_service



def _clip_busy(v: Video) -> bool:
    return any(e.clip_status in (ClipStatus.PENDING, ClipStatus.WAITING) for e in v.events)


def _uploading_users(db: Session) -> set[int]:
    alive = datetime.now() - timedelta(seconds=upload_limit.ACTIVE_UPLOAD_SEC)
    rows = (db.query(ChunkUpload.user_id)
            .filter(ChunkUpload.status.in_([UploadStatus.UPLOADING, UploadStatus.COMPLETING]),
                    ChunkUpload.last_activity_at >= alive).distinct().all())
    return {uid for (uid,) in rows if uid is not None}


def user_finished_at(db: Session, user_id: int | None, now: datetime, uploading: set[int]) -> datetime | None:
    """그 회원의 영상이 전부 끝났으면(분석·클립·업로드 모두) 마지막으로 끝난 시각, 아직 진행 중이면 None."""
    if user_id in uploading:
        return None
    videos = db.query(Video).filter(Video.user_id == user_id).all()
    last = None
    for v in videos:
        if v.status in VideoStatus.BUSY or _clip_busy(v):
            return None
        if v.source_deleted_at is None and v.status in (VideoStatus.DONE, VideoStatus.FAILED):
            t = v.updated_at or v.analyzed_at or v.created_at
            if t is not None and (last is None or t > last):
                last = t
    return last


def _failed_source_expired(video: Video, now: datetime) -> bool:
    """실패한 영상의 원본 보관 기간(FAILED_SOURCE_KEEP_DAYS)이 지났는지. 0 이하면 무기한 보관이라 늘 False."""
    days = settings.failed_source_keep_days
    failed_at = video.updated_at or video.created_at
    return days > 0 and failed_at is not None and now - failed_at >= timedelta(days=days)


def source_deletable(db: Session, video: Video, now: datetime, uploading: set[int],
                     finished: dict | None = None) -> bool:
    """이 영상의 원본을 지워도 되는지. finished는 회원별 user_finished_at 결과를 담아 두는 곳(한 번 정리 동안 재사용)."""
    if video.source_deleted_at is not None or video.status not in (VideoStatus.DONE, VideoStatus.FAILED):
        return False
    if video.status == VideoStatus.FAILED and not _failed_source_expired(video, now):
        return False  # 실패한 영상은 다시 분석할 수 있게 원본을 남긴다
    if finished is None:
        finished = {}
    if video.user_id not in finished:
        finished[video.user_id] = user_finished_at(db, video.user_id, now, uploading)
    last = finished[video.user_id]
    if last is None or now - last < timedelta(minutes=settings.source_keep_min):
        return False
    for dep in clip_plan.dependents(db, video):  # 이 영상을 클립 재료로 쓸 앞뒤 영상도 한 번 더 확인
        if dep.status in VideoStatus.BUSY or _clip_busy(dep):
            return False
    return True


def delete_source(db: Session, video: Video) -> None:
    """원본 파일만 지운다. 클립(clips/<id>)과 사건은 그대로."""
    shutil.rmtree(video_service.upload_dir(video.id), ignore_errors=True)
    video.source_deleted_at = datetime.now()
    db.commit()


def delete_event(db: Session, ev: Event) -> None:
    """사건 하나와 그 클립 파일을 지운다. 영상에 남은 것이 없으면 영상 행도 정리한다."""
    video = ev.video
    if ev.clip_path:
        Path(ev.clip_path).unlink(missing_ok=True)
    db.delete(ev)
    db.commit()
    db.refresh(video)
    drop_empty_video(db, video)


def drop_empty_video(db: Session, video: Video) -> bool:
    """원본을 이미 지웠고 사건도 방향지시등 관측도 없으면 영상 행까지 지운다 (더 볼 것이 없음)."""
    if (video.source_deleted_at is None or video.events
            or video.turn_signal_observations or video.turn_signal_failures):
        return False
    video_service.delete_video(db, video)
    return True


def run_once() -> dict:
    """한 번 정리. 지운 개수를 돌려준다 (로그·테스트용)."""
    if not settings.delete_source_after_analysis and settings.clip_retention_days <= 0:
        return {"sources": 0, "clips": 0, "videos": 0}
    db = SessionLocal()
    stats = {"sources": 0, "clips": 0, "videos": 0}
    try:
        now = datetime.now()
        # 1) 보관 기간이 지난 클립
        if settings.clip_retention_days > 0:
            for ev in db.query(Event).filter(Event.clip_expires_at.is_not(None), Event.clip_expires_at <= now).all():
                video = ev.video
                if ev.clip_path:
                    Path(ev.clip_path).unlink(missing_ok=True)
                db.delete(ev)
                db.commit()
                stats["clips"] += 1
                db.refresh(video)
                stats["videos"] += drop_empty_video(db, video)
        # 2) 분석이 끝난 원본
        if settings.delete_source_after_analysis:
            uploading = _uploading_users(db)
            finished: dict = {}
            cands = (db.query(Video).filter(Video.source_deleted_at.is_(None),
                                            Video.status.in_([VideoStatus.DONE, VideoStatus.FAILED])).all())
            for v in cands:
                if source_deletable(db, v, now, uploading, finished):
                    delete_source(db, v)
                    stats["sources"] += 1
                    stats["videos"] += drop_empty_video(db, v)
    finally:
        db.close()
    if any(stats.values()):
        print(f"[retention] 원본 {stats['sources']}개, 만료 클립 {stats['clips']}개, 빈 영상 {stats['videos']}개 정리")
    return stats


def _safe_run() -> None:
    try:
        run_once()
    except Exception as e:
        print(f"[retention] 정리 실패: {e.__class__.__name__}: {e}")


def schedule() -> None:
    """분석 작업 스레드 대기열 뒤에 정리 작업을 넣는다 (클립 자르기와 겹치지 않게)."""
    analysis_service._executor.submit(_safe_run)


def start_loop() -> threading.Event:
    stop = threading.Event()

    def loop():
        schedule()
        while not stop.wait(settings.retention_poll_sec):
            schedule()

    threading.Thread(target=loop, name="retention", daemon=True).start()
    return stop
