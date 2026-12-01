"""한 번에 올릴 수 있는 영상 수 제한 (기본 60개).

서버는 앱의 '한 번에'(같은 묶음)를 따로 알 수 없으므로, 한 회원이 지금
    조각 업로드 중(uploading/completing, 최근 1시간 안에 조각을 받은 것) + 분석을 기다리거나 분석 중(queued/processing)
인 영상 수가 MAX_ACTIVE_UPLOADS 이상이면 새 업로드를 429로 막는다. 앞 묶음의 분석이 끝나면 다시 올릴 수 있다.
"""
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ChunkUpload, Video
from app.models.upload import UploadStatus
from app.models.video import VideoStatus

ACTIVE_UPLOAD_SEC = 3600  # 마지막 조각을 받은 지 이 시간 안이면 '업로드 중'으로 본다 (원본 자동 삭제도 같은 기준)


def active_count(db: Session, user_id: int) -> int:
    alive = datetime.now() - timedelta(seconds=ACTIVE_UPLOAD_SEC)
    uploading = (db.query(ChunkUpload)
                 .filter(ChunkUpload.user_id == user_id,
                         ChunkUpload.status.in_([UploadStatus.UPLOADING, UploadStatus.COMPLETING]),
                         ChunkUpload.last_activity_at >= alive).count())
    busy = db.query(Video).filter(Video.user_id == user_id, Video.status.in_(VideoStatus.BUSY)).count()
    return uploading + busy


def check(db: Session, user_id: int) -> None:
    limit = settings.max_active_uploads
    if limit > 0 and active_count(db, user_id) >= limit:
        raise HTTPException(429, f"한 번에 {limit}개까지 올릴 수 있어요. 올린 영상의 분석이 끝난 뒤 이어서 올려 주세요.")
