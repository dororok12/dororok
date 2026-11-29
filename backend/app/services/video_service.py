"""영상 업로드 저장과 삭제.

저장 위치는 AI 워커 규칙을 따른다: storage/uploads/<소문자 하이픈 UUID>/source.mp4
업로드 중에는 source.part 로 받다가, 크기·길이 검사가 끝나면 이름을 바꿔 확정한다.
(워커가 덜 받은 파일을 읽는 일이 없게 하려는 것)
"""
import shutil
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy.orm import Session

from app.config import clips_root, results_root, settings, uploads_root
from app.models import Video
from app.models.video import new_video_id
from app.services import media, recording

ALLOWED_EXT = {".mp4", ".avi", ".mov", ".mkv"}  # real(GPU 워커)은 .mp4만 분석한다


class UploadError(Exception):
    pass


def upload_dir(video_id: str) -> Path:
    return uploads_root() / video_id


def clips_dir(video_id: str) -> Path:
    return clips_root() / video_id


def check_filename(filename: str) -> None:
    """업로드 시작 때 파일명 검사. 후방 카메라(_R) 영상은 받지 않는다."""
    if recording.is_rear(filename):
        raise UploadError(recording.REAR_REJECT_MESSAGE)


def save_upload(db: Session, file: UploadFile, external_id: str | None, user_id: int) -> Video:
    check_filename(file.filename or "")
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXT:
        raise UploadError(f"지원하지 않는 형식: {ext or '(확장자 없음)'} (허용: {', '.join(sorted(ALLOWED_EXT))})")
    if external_id and db.query(Video).filter_by(user_id=user_id, external_id=external_id).first():
        raise UploadError(f"이미 등록된 영상 ID: {external_id}")

    video_id = new_video_id()
    folder = upload_dir(video_id)
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / "source.part"

    limit = settings.max_upload_mb * 1024 * 1024
    size = 0
    try:
        with part.open("wb") as out:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise UploadError(f"파일이 너무 큼 (최대 {settings.max_upload_mb}MB)")
                out.write(chunk)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return finalize(db, video_id, part, ext, file.filename, size, external_id, user_id)


def finalize(db: Session, video_id: str, part: Path, ext: str, filename: str, size: int,
             external_id: str | None, user_id: int) -> Video:
    """다 받은 임시 파일(part)을 검사하고 source<ext>로 확정한 뒤 videos 행을 만든다.

    한 번에 올리기(POST /videos)와 조각 업로드 완료(POST /uploads/{id}/complete)가 같이 쓴다.
    실패하면 업로드 폴더를 지우고 UploadError.
    """
    folder = upload_dir(video_id)
    final = folder / f"source{ext}"
    try:
        try:
            duration = media.probe_duration(part)
        except media.MediaError as e:
            raise UploadError(str(e)) from e
        part.rename(final)  # 여기서 업로드 확정
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise

    video = Video(id=video_id, original_filename=filename, stored_path=str(final), size_bytes=size,
                  duration_sec=duration, external_id=external_id, user_id=user_id,
                  recorded_at=recording.recorded_at(filename))
    db.add(video)
    db.commit()
    db.refresh(video)
    return video


def delete_video(db: Session, video: Video) -> None:
    shutil.rmtree(upload_dir(video.id), ignore_errors=True)
    shutil.rmtree(clips_dir(video.id), ignore_errors=True)
    for job_id in {video.job_id, *(e.job_id for e in video.events)} - {None}:
        shutil.rmtree(results_root() / job_id, ignore_errors=True)
    db.delete(video)  # 사건은 cascade로 같이 지워진다
    db.commit()
