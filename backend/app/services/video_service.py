"""영상 업로드 저장과 사건별 클립 생성."""
import shutil
import time
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.config import settings
from app.db import SessionLocal
from app.models import Event, Video
from app.models.event import ClipStatus
from app.models.video import VideoStatus
from app.schemas.video import EventIn
from app.services import media

ALLOWED_EXT = {".mp4", ".avi", ".mov", ".mkv"}


class UploadError(Exception):
    pass


def videos_dir() -> Path:
    return settings.storage_dir / "videos"


def clips_dir(video_id: str) -> Path:
    return settings.storage_dir / "clips" / video_id


def save_upload(db: Session, file: UploadFile, external_id: str | None) -> Video:
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise UploadError(f"지원하지 않는 형식: {ext or '(확장자 없음)'} (허용: {', '.join(sorted(ALLOWED_EXT))})")
    if external_id and db.query(Video).filter_by(external_id=external_id).first():
        raise UploadError(f"이미 등록된 영상 ID: {external_id}")

    video = Video(original_filename=file.filename, stored_path="", size_bytes=0, external_id=external_id)
    db.add(video)
    db.flush()  # id 확정

    dst = videos_dir() / f"{video.id}{ext}"
    dst.parent.mkdir(parents=True, exist_ok=True)
    limit = settings.max_upload_mb * 1024 * 1024
    size = 0
    with dst.open("wb") as out:
        while chunk := file.file.read(1024 * 1024):
            size += len(chunk)
            if size > limit:
                out.close()
                dst.unlink(missing_ok=True)
                db.rollback()
                raise UploadError(f"파일이 너무 큼 (최대 {settings.max_upload_mb}MB)")
            out.write(chunk)

    video.stored_path = str(dst)
    video.size_bytes = size
    try:
        video.duration_sec = media.probe_duration(dst)
    except media.MediaError as e:
        dst.unlink(missing_ok=True)
        db.rollback()
        raise UploadError(str(e)) from e
    db.commit()
    db.refresh(video)
    return video


def add_events(db: Session, video: Video, items: list[EventIn], source: str) -> list[Event]:
    events = [
        Event(video_id=video.id, vehicle_id=i.vehicle_id, violation_type=i.violation_type,
              event_sec=i.event_sec, rationale=i.rationale, source=source)
        for i in items
    ]
    db.add_all(events)
    video.status = VideoStatus.PROCESSING
    db.commit()
    for e in events:
        db.refresh(e)
    return events


def make_clips(video_id: str) -> None:
    """백그라운드 작업: 대기 중인 사건마다 클립을 만든다. 요청과 별개 세션을 쓴다."""
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None:
            return
        pending = [e for e in video.events if e.clip_status == ClipStatus.PENDING]
        for ev in pending:
            t0 = time.perf_counter()
            try:
                start, end = media.clip_window(ev.event_sec, video.duration_sec, settings.clip_padding_sec)
                if end <= start:
                    raise media.MediaError("사건 시각이 영상 길이를 벗어남")
                dst = clips_dir(video.id) / f"event_{ev.id}.mp4"
                media.cut_clip(Path(video.stored_path), dst, start, end)
                ev.clip_path, ev.clip_start_sec, ev.clip_end_sec = str(dst), start, end
                ev.clip_status, ev.clip_error = ClipStatus.DONE, None
            except media.MediaError as e:
                ev.clip_status, ev.clip_error = ClipStatus.FAILED, str(e)
            ev.processing_ms = int((time.perf_counter() - t0) * 1000)
            db.commit()
        if all(e.clip_status != ClipStatus.PENDING for e in video.events):
            video.status = VideoStatus.DONE
        db.commit()
    finally:
        db.close()


def delete_video(db: Session, video: Video) -> None:
    Path(video.stored_path).unlink(missing_ok=True)
    shutil.rmtree(clips_dir(video.id), ignore_errors=True)
    for e in list(video.events):
        db.delete(e)
    db.delete(video)
    db.commit()
