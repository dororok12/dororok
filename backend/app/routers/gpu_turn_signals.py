"""GPU 워커 전용: 방향지시등 관측 저장 (ANALYZER=real일 때만 등록).

기존 POST /gpu/jobs/{job_id}/result(적색신호 전용)와 따로 둔다. 인증은 기존 /gpu 와 같다.
    Authorization: Bearer <DOROROK_WORKER_TOKEN>   (앱 로그인 토큰으로는 안 열림)
    X-Lease-Token: <claim 때 받은 lease_token>

    POST /gpu/jobs/{job_id}/turn-signals          관측 JSON(dororok.turn_signal_observations.v1) 저장
    POST /gpu/jobs/{job_id}/turn-signals/failure  워커 작업 오류 기록 (관측으로 저장하지 않음)

오류 응답은 기존 /gpu 와 같은 짧은 코드: {"detail": "..."}
"""
import hmac
import json
import re

from fastapi import APIRouter, Depends, Path, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models import Video
from app.services import gpu_service, turn_signal_service as ts

router = APIRouter(prefix="/gpu/jobs", tags=["gpu-worker"], include_in_schema=False)
MAX_BODY = 256 * 1024
JOB_ID = Path(pattern=r"^[a-f0-9]{32}$")


class _Reject(Exception):
    def __init__(self, status: int, detail: str):
        self.status, self.detail = status, detail


def _one_header(request: Request, name: bytes) -> bytes | None:
    values = [v for k, v in request.scope["headers"] if k.lower() == name]
    return values[0] if len(values) == 1 else None


async def _body(request: Request):
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype != "application/json":
        raise _Reject(422, "invalid_request")
    size = request.headers.get("content-length")
    if size is not None and (not size.isdigit() or int(size) > MAX_BODY):
        raise _Reject(413, "body_too_large")
    raw = b""
    async for block in request.stream():
        raw += block
        if len(raw) > MAX_BODY:
            raise _Reject(413, "body_too_large")
    try:
        return json.loads(raw)
    except (ValueError, RecursionError):
        raise _Reject(422, "invalid_request") from None


def _job_and_video(request: Request, db: Session, job_id: str) -> tuple[dict, Video]:
    """워커 토큰 → 작업 임대 → 업로드(영상) 소유권 순서로 확인."""
    expected = b"Bearer " + settings.dororok_worker_token.encode("ascii")
    auth = _one_header(request, b"authorization")
    if auth is None or not hmac.compare_digest(auth, expected):
        raise _Reject(401, "unauthorized")
    lease = _one_header(request, b"x-lease-token")
    if lease is None or not re.fullmatch(rb"[A-Za-z0-9_-]{1,256}", lease):
        raise _Reject(409, "lease_conflict")
    try:
        job = gpu_service.leased_job(job_id, lease.decode("ascii"))
    except gpu_service.Conflict:
        raise _Reject(409, "lease_conflict") from None
    video = db.get(Video, job["upload_id"])
    # 업로드가 지워졌거나, 주인이 없거나(로그인 전 옛 영상), 이 작업으로 분석 중인 영상이 아니면 저장하지 않는다
    if video is None:
        raise _Reject(404, "upload_not_found")
    if video.user_id is None or (video.job_id is not None and video.job_id != job_id):
        raise _Reject(409, "upload_not_owned")
    return job, video


def _duration(job: dict, video: Video) -> float | None:
    """창 끝 검사용 영상 길이. 워커 결과의 frames/fps가 있으면 그것, 없으면 업로드 때 ffprobe로 잰 길이."""
    r = job.get("result") or {}
    frames, fps = r.get("frames"), r.get("fps")
    if type(frames) is int and type(fps) in (int, float) and frames > 0 and fps > 0:
        return frames / fps
    return video.duration_sec


def _json(data, status=200):
    return JSONResponse(data, status_code=status, headers={"cache-control": "no-store"})


def _respond(fn):
    async def wrapper(request: Request, job_id: str = JOB_ID, db: Session = Depends(get_db)):
        try:
            return _json(await fn(job_id, request, db))
        except _Reject as e:
            return _json({"detail": e.detail}, e.status)
        except ts.Mismatch:
            return _json({"detail": "upload_mismatch"}, 422)
        except ts.Invalid as e:
            return _json({"detail": e.args[0]}, 422)
        except ts.Conflict:
            return _json({"detail": "observation_conflict"}, 409)
    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


@router.post("/{job_id}/turn-signals")
@_respond
async def save_turn_signals(job_id: str, request: Request, db: Session):
    """관측 JSON 저장. 같은 내용 재전송은 200(행 수 그대로), 같은 창에 다른 값이면 409."""
    job, video = _job_and_video(request, db, job_id)
    body = await _body(request)
    duration = _duration(job, video)
    if not duration:
        raise _Reject(422, "duration_unknown")
    saved = ts.save_observations(db, video, job_id, job["digest"], duration, body)
    return {"video_id": video.id, "scene_id": body["scene_id"], "track_id": body["track_id"],
            "model_version": body["model_version"], **saved}


@router.post("/{job_id}/turn-signals/failure")
@_respond
async def turn_signal_failure(job_id: str, request: Request, db: Session):
    """워커 작업 오류 기록 (원본 해시 불일치·입력 누락·프레임 불완전·해상도/시각 불일치·가중치 로딩 실패 등)."""
    job, video = _job_and_video(request, db, job_id)
    body = await _body(request)
    return ts.record_failure(db, video, job_id, body)
