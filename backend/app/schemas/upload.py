"""조각 업로드 API의 요청·응답 형식."""
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class UploadStartIn(BaseModel):
    filename: str = Field(max_length=255, description="원래 파일명 (.mp4만). 블랙박스 이름 그대로 (OWD_날짜_시각_F.mp4). _R(후방)은 400", examples=["OWD_20261125_124116_F.mp4"])
    total_size: int = Field(gt=0, description="파일 전체 크기(바이트)", examples=[312456789])
    external_id: str | None = Field(None, max_length=64, description="팀 공통 영상 ID", examples=["sample01"])


class UploadOut(BaseModel):
    upload_id: str = Field(description="업로드 ID. 완료되면 이 값이 그대로 영상 id가 된다",
                           examples=["3f2a9c0e-5b7d-4e1f-8a6b-2c3d4e5f6a7b"])
    status: Literal["uploading", "completing", "completed", "failed"] = Field(examples=["uploading"])
    error: str | None = Field(None, examples=[None])
    filename: str = Field(examples=["OWD_20261125_124116_F.mp4"])
    external_id: str | None = Field(examples=["sample01"])
    total_size: int = Field(examples=[312456789])
    chunk_size: int = Field(description="한 조각 크기(바이트). 마지막 조각만 더 작다", examples=[10485760])
    total_chunks: int = Field(description="조각 개수. index는 0 ~ total_chunks-1", examples=[60])
    received_count: int = Field(examples=[12])
    received_bytes: int = Field(examples=[62914560])
    missing: list[int] = Field(description="아직 안 받은 조각 번호 (이어 올리기용)", examples=[[12, 13, 14]])
    video_id: str | None = Field(None, description="status=completed일 때 영상 id (= upload_id)")
    expires_at: datetime = Field(description="이때까지 완료하지 않으면 지워짐 (조각을 올릴 때마다 연장)")
    created_at: datetime


class ChunkOut(BaseModel):
    index: int = Field(examples=[0])
    size: int = Field(examples=[10485760])
    received_count: int = Field(examples=[1])
    total_chunks: int = Field(examples=[60])
