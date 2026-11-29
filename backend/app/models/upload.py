"""조각(청크) 업로드 진행 상황. 완료되면 같은 id로 videos 행이 생긴다."""
from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.models.video import new_video_id


class UploadStatus:
    UPLOADING = "uploading"    # 조각 받는 중
    COMPLETING = "completing"  # 완료 요청을 받아 조각을 합치는 중 (중복 완료 방지용)
    COMPLETED = "completed"    # 영상으로 확정됨 → video_id 로 조회
    FAILED = "failed"          # 합친 파일이 영상이 아님 등. error에 사유


class ChunkUpload(Base):
    __tablename__ = "chunk_uploads"

    # 완료되면 이 값이 그대로 영상 UUID가 된다.
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_video_id)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str | None] = mapped_column(String(64), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    total_size: Mapped[int] = mapped_column(BigInteger)
    chunk_size: Mapped[int] = mapped_column(Integer)
    total_chunks: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default=UploadStatus.UPLOADING)
    error: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    # 마지막으로 조각을 받은 시각. 여기서 24시간 지나면 정리한다.
    last_activity_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
