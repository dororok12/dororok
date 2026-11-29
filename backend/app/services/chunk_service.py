"""조각(청크) 업로드.

큰 영상을 10MB씩 나눠 올리고, 끊기면 빠진 조각만 다시 올릴 수 있게 한다.

    1) start     : 파일명·총 크기를 받아 upload_id(=나중의 영상 UUID)와 조각 크기를 알려 준다
    2) put_chunk : index번 조각 저장. 같은 index를 다시 보내면 덮어쓴다 (재시도 OK)
    3) complete  : 모든 조각이 있고 크기가 맞는지 검사 → 순서대로 합쳐 uploads/<UUID>/source.mp4 확정
                   → videos 행 생성 → 분석 대기열(queued)
    4) 상태 조회  : 받은 조각 / 빠진 조각 목록

조각은 storage/chunks/<upload_id>/<index>.part 에 두고, 합친 뒤 지운다.
"""
import shutil
import threading
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import chunks_root, settings
from app.db import SessionLocal
from app.models import ChunkUpload, Video
from app.models.upload import UploadStatus
from app.services import video_service
from app.services.video_service import UploadError

MP4_EXT = ".mp4"  # 워커가 MP4만 분석하므로 조각 업로드는 mp4만 받는다


class UploadNotFound(Exception):
    pass


class UploadConflict(Exception):
    """지금 상태에서는 할 수 없는 요청 (이미 완료됨, 합치는 중 등)."""


def chunk_bytes() -> int:
    return settings.chunk_size_mb * 1024 * 1024


def chunk_dir(upload_id: str) -> Path:
    return chunks_root() / upload_id


def expected_size(up: ChunkUpload, index: int) -> int:
    """index번 조각이 가져야 할 크기. 마지막 조각만 나머지 크기."""
    if index < up.total_chunks - 1:
        return up.chunk_size
    return up.total_size - up.chunk_size * (up.total_chunks - 1)


def received(up: ChunkUpload) -> list[int]:
    """크기까지 맞게 받은 조각 번호들."""
    folder = chunk_dir(up.id)
    out = []
    for i in range(up.total_chunks):
        p = folder / f"{i}.part"
        if p.is_file() and p.stat().st_size == expected_size(up, i):
            out.append(i)
    return out


def get(db: Session, upload_id: str, user_id: int) -> ChunkUpload:
    """내 업로드만 찾는다. 남의 업로드는 없는 것과 똑같이 UploadNotFound."""
    up = db.get(ChunkUpload, upload_id.lower())
    if up is None or up.user_id != user_id:
        raise UploadNotFound(upload_id)
    return up


def expires_at(up: ChunkUpload) -> datetime:
    return up.last_activity_at + timedelta(hours=settings.upload_expire_hours)


# ---------- 1) 시작 ----------

def start(db: Session, filename: str, total_size: int, external_id: str | None, user_id: int) -> ChunkUpload:
    video_service.check_filename(filename)  # 후방(_R) 영상은 조각을 받기 전에 거절
    if Path(filename).suffix.lower() != MP4_EXT:
        raise UploadError("조각 업로드는 mp4만 받습니다")
    limit = settings.max_upload_mb * 1024 * 1024
    if not 0 < total_size <= limit:
        raise UploadError(f"total_size가 0이거나 너무 큼 (최대 {settings.max_upload_mb}MB)")
    if external_id:
        if db.query(Video).filter_by(user_id=user_id, external_id=external_id).first():
            raise UploadError(f"이미 등록된 영상 ID: {external_id}")
        busy = db.query(ChunkUpload).filter(ChunkUpload.user_id == user_id, ChunkUpload.external_id == external_id,
                                            ChunkUpload.status.in_([UploadStatus.UPLOADING, UploadStatus.COMPLETING]))
        if busy.first():
            raise UploadError(f"같은 영상 ID로 이미 진행 중인 업로드가 있음: {external_id}")
    size = chunk_bytes()
    up = ChunkUpload(filename=filename, total_size=total_size, chunk_size=size,
                     total_chunks=(total_size + size - 1) // size, external_id=external_id, user_id=user_id,
                     last_activity_at=datetime.now())
    db.add(up)
    db.commit()
    db.refresh(up)
    chunk_dir(up.id).mkdir(parents=True, exist_ok=True)
    return up


# ---------- 2) 조각 저장 ----------

def put_chunk(db: Session, up: ChunkUpload, index: int, data: bytes) -> None:
    if up.status != UploadStatus.UPLOADING:
        raise UploadConflict(f"조각을 받을 수 없는 상태: {up.status}")
    if not 0 <= index < up.total_chunks:
        raise UploadError(f"index는 0~{up.total_chunks - 1} 사이여야 함")
    want = expected_size(up, index)
    if len(data) != want:
        raise UploadError(f"{index}번 조각 크기가 {len(data)}바이트. {want}바이트여야 함")
    if index == 0 and data[4:8] != b"ftyp":
        raise UploadError("mp4 파일이 아님 (첫 조각에 ftyp 헤더가 없음)")
    folder = chunk_dir(up.id)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"{index}.tmp"
    tmp.write_bytes(data)
    tmp.replace(folder / f"{index}.part")  # 다 쓴 뒤에 이름을 바꿔서, 반쯤 쓴 조각이 남지 않게
    up.last_activity_at = datetime.now()
    db.commit()


# ---------- 3) 완료 ----------

def complete(db: Session, upload_id: str, user_id: int) -> Video:
    """조각을 합쳐 영상으로 확정한다. 이미 완료된 업로드면 만들어진 영상을 그대로 돌려준다."""
    up = get(db, upload_id, user_id)
    if up.status == UploadStatus.COMPLETED:
        video = db.get(Video, up.id)
        if video is not None:
            return video
    if up.status == UploadStatus.FAILED:
        raise UploadConflict(f"실패한 업로드: {up.error}. 처음부터 다시 시작하세요")

    missing = sorted(set(range(up.total_chunks)) - set(received(up)))
    if missing:
        raise UploadError(f"빠진 조각이 있음: {_short(missing)}")
    if up.external_id and db.query(Video).filter_by(user_id=up.user_id, external_id=up.external_id).first():
        raise UploadError(f"이미 등록된 영상 ID: {up.external_id}")

    # 동시에 완료 요청이 두 번 와도 한 번만 합치도록, uploading → completing 을 DB에서 한 번에 바꾼다.
    claimed = db.execute(update(ChunkUpload).where(ChunkUpload.id == up.id,
                                                   ChunkUpload.status == UploadStatus.UPLOADING)
                         .values(status=UploadStatus.COMPLETING)).rowcount
    db.commit()
    if not claimed:
        raise UploadConflict("이미 완료 처리 중")
    db.refresh(up)

    try:
        folder = video_service.upload_dir(up.id)
        folder.mkdir(parents=True, exist_ok=True)
        part = folder / "source.part"
        with part.open("wb") as out:
            for i in range(up.total_chunks):
                with (chunk_dir(up.id) / f"{i}.part").open("rb") as src:
                    shutil.copyfileobj(src, out, 1024 * 1024)
        if part.stat().st_size != up.total_size:
            raise UploadError("합친 파일 크기가 total_size와 다름")
        video = video_service.finalize(db, up.id, part, MP4_EXT, up.filename, up.total_size, up.external_id, up.user_id)
    except UploadError as e:
        shutil.rmtree(video_service.upload_dir(up.id), ignore_errors=True)
        up.status, up.error = UploadStatus.FAILED, str(e)[:255]
        db.commit()
        shutil.rmtree(chunk_dir(up.id), ignore_errors=True)
        raise
    except Exception:
        # 디스크 오류 등: 조각은 남겨 두고 다시 완료 요청할 수 있게 되돌린다
        shutil.rmtree(video_service.upload_dir(up.id), ignore_errors=True)
        db.rollback()
        up.status = UploadStatus.UPLOADING
        db.commit()
        raise

    up.status = UploadStatus.COMPLETED
    db.commit()
    shutil.rmtree(chunk_dir(up.id), ignore_errors=True)
    return video


def cancel(db: Session, up: ChunkUpload) -> None:
    if up.status == UploadStatus.COMPLETING:
        raise UploadConflict("합치는 중이라 취소할 수 없음")
    shutil.rmtree(chunk_dir(up.id), ignore_errors=True)
    db.delete(up)
    db.commit()


def _short(nums: list[int]) -> str:
    return ", ".join(map(str, nums[:20])) + (f" 외 {len(nums) - 20}개" if len(nums) > 20 else "")


# ---------- 오래된 업로드 정리 ----------

def cleanup_expired() -> int:
    """마지막 조각 이후 UPLOAD_EXPIRE_HOURS(기본 24시간)가 지난 미완료 업로드를 지운다.

    완료·실패한 기록도 같은 기준으로 DB에서 지운다 (영상 자체는 videos에 남는다).
    합치는 중(completing)이던 것은 서버가 그 도중 꺼졌다는 뜻이므로 uploading으로 되돌려 다시 완료할 수 있게 한다.
    """
    db = SessionLocal()
    removed = 0
    try:
        limit = datetime.now() - timedelta(hours=settings.upload_expire_hours)
        for up in db.query(ChunkUpload).filter(ChunkUpload.last_activity_at < limit).all():
            if up.status == UploadStatus.COMPLETING:
                continue
            shutil.rmtree(chunk_dir(up.id), ignore_errors=True)
            db.delete(up)
            removed += 1
        db.commit()
        # DB에 기록이 없는 조각 폴더(예: DB를 초기화한 경우)도 지운다
        root = chunks_root()
        if root.is_dir():
            known = {u.id for u in db.query(ChunkUpload.id).all()}
            for d in root.iterdir():
                if d.is_dir() and d.name not in known:
                    shutil.rmtree(d, ignore_errors=True)
    finally:
        db.close()
    return removed


def reset_interrupted() -> None:
    """서버 시작 시: 합치는 도중 꺼진 업로드를 uploading으로 되돌린다."""
    db = SessionLocal()
    try:
        db.execute(update(ChunkUpload).where(ChunkUpload.status == UploadStatus.COMPLETING)
                   .values(status=UploadStatus.UPLOADING))
        db.commit()
    finally:
        db.close()


def start_cleanup_loop(every_sec: int = 3600) -> threading.Event:
    """1시간마다 cleanup_expired를 부르는 백그라운드 스레드. 돌려준 Event를 set()하면 멈춘다."""
    stop = threading.Event()

    def loop():
        while not stop.wait(every_sec):
            try:
                n = cleanup_expired()
                if n:
                    print(f"[uploads] 만료된 조각 업로드 {n}건 정리")
            except Exception as e:
                print(f"[uploads] 정리 실패: {e.__class__.__name__}: {e}")

    threading.Thread(target=loop, name="upload-cleanup", daemon=True).start()
    return stop
