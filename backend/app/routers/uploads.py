"""조각(청크) 업로드 API. 로직은 services/chunk_service.py에 있다.

순서: POST /uploads → PUT /uploads/{id}/chunks/{index} (여러 번) → POST /uploads/{id}/complete
끊겼을 때: GET /uploads/{id} 의 missing 에 있는 조각만 다시 PUT
"""
from fastapi import APIRouter, Depends, HTTPException, Path, Request
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.orm import Session

from app.db import SessionLocal, get_db
from app.deps import get_current_user
from app.models import ChunkUpload, User
from app.models.upload import UploadStatus
from app.models.video import VideoStatus
from app.routers.videos import _video_out
from app.schemas.upload import ChunkOut, UploadOut, UploadStartIn
from app.schemas.video import VideoOut
from app.config import settings
from app.services import analysis_service, chunk_service, upload_limit
from app.services.chunk_service import UploadConflict, UploadNotFound
from app.services.video_service import UploadError

router = APIRouter(prefix="/uploads", tags=["uploads (조각 업로드)"])


def _upload_or_404(db: Session, upload_id: str, user: User) -> ChunkUpload:
    """내 업로드만. 남의 업로드는 없는 것과 같게 404."""
    try:
        return chunk_service.get(db, upload_id, user.id)
    except UploadNotFound:
        raise HTTPException(404, f"업로드 없음 (만료됐거나 잘못된 ID): {upload_id}")


def _upload_out(up: ChunkUpload) -> UploadOut:
    got = chunk_service.received(up) if up.status == UploadStatus.UPLOADING else (
        list(range(up.total_chunks)) if up.status == UploadStatus.COMPLETED else [])
    got_set = set(got)
    return UploadOut(
        upload_id=up.id, status=up.status, error=up.error, filename=up.filename, external_id=up.external_id,
        total_size=up.total_size, chunk_size=up.chunk_size, total_chunks=up.total_chunks,
        received_count=len(got), received_bytes=sum(chunk_service.expected_size(up, i) for i in got),
        missing=[] if up.status != UploadStatus.UPLOADING else [i for i in range(up.total_chunks) if i not in got_set],
        video_id=up.id if up.status == UploadStatus.COMPLETED else None,
        expires_at=chunk_service.expires_at(up), created_at=up.created_at,
    )


@router.post("", response_model=UploadOut, status_code=201, summary="① 조각 업로드 시작")
def start_upload(body: UploadStartIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """upload_id와 조각 크기(chunk_size), 조각 수(total_chunks)를 돌려준다.

    올리는 중 + 분석 대기·분석 중인 영상이 이미 MAX_ACTIVE_UPLOADS(기본 60)개면 429."""
    upload_limit.check(db, user.id)
    try:
        up = chunk_service.start(db, body.filename, body.total_size, body.external_id, user.id)
    except UploadError as e:
        raise HTTPException(400, str(e))
    return _upload_out(up)


@router.get("/{upload_id}", response_model=UploadOut, summary="④ 업로드 상태 (이어 올리기용)")
def get_upload(upload_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _upload_out(_upload_or_404(db, upload_id, user))


@router.put("/{upload_id}/chunks/{index}", response_model=ChunkOut, summary="② 조각 올리기",
            openapi_extra={"requestBody": {"required": True, "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}})
async def put_chunk(request: Request, upload_id: str, index: int = Path(ge=0),
                    user: User = Depends(get_current_user)):
    """본문에 조각 바이트를 그대로 담는다 (Content-Type: application/octet-stream).

    같은 index를 다시 보내면 덮어쓴다. 실패한 조각은 그냥 다시 보내면 된다.
    """
    limit = await run_in_threadpool(_chunk_limit, upload_id, user)  # 이 업로드를 시작할 때 정한 조각 크기
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > limit:
            raise HTTPException(413, f"조각이 너무 큼 (최대 {limit}바이트)")
    # 파일 쓰기·DB 작업은 시간이 걸릴 수 있어 별도 스레드에서 한다 (다른 요청이 멈추지 않게)
    return await run_in_threadpool(_save_chunk, upload_id, index, bytes(data), user)


def _chunk_limit(upload_id: str, user: User) -> int:
    db = SessionLocal()
    try:
        return _upload_or_404(db, upload_id, user).chunk_size
    finally:
        db.close()


def _save_chunk(upload_id: str, index: int, data: bytes, user: User) -> ChunkOut:
    db = SessionLocal()
    try:
        up = _upload_or_404(db, upload_id, user)
        try:
            chunk_service.put_chunk(db, up, index, data)
        except UploadConflict as e:
            raise HTTPException(409, str(e))
        except UploadError as e:
            raise HTTPException(400, str(e))
        return ChunkOut(index=index, size=len(data), received_count=len(chunk_service.received(up)),
                        total_chunks=up.total_chunks)
    finally:
        db.close()


@router.post("/{upload_id}/complete", response_model=VideoOut, summary="③ 업로드 완료 → 영상 확정·분석 시작")
def complete_upload(upload_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """모든 조각이 있으면 합쳐서 영상으로 확정하고 분석 대기열(queued)에 넣는다.

    응답은 POST /videos 와 같은 영상 정보. 이미 완료된 업로드에 다시 요청하면 같은 영상을 돌려준다 (재시도 안전).
    """
    _upload_or_404(db, upload_id, user)
    try:
        video = chunk_service.complete(db, upload_id, user.id)
    except UploadConflict as e:
        raise HTTPException(409, str(e))
    except UploadError as e:
        raise HTTPException(400, str(e))
    if settings.auto_analyze and video.status == VideoStatus.UPLOADED:
        analysis_service.enqueue(db, video)
        db.refresh(video)
    return _video_out(video)


@router.delete("/{upload_id}", status_code=204, summary="업로드 취소")
def cancel_upload(upload_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    try:
        chunk_service.cancel(db, _upload_or_404(db, upload_id, user))
    except UploadConflict as e:
        raise HTTPException(409, str(e))
