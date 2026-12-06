"""GPU 분석 진행률 (AI 워커 V3.4 진행률 연동 규격).

워커가 POST /gpu/jobs/{job_id}/progress 로 약 2초마다 최신 진행률을 보내면 여기서 검사해 저장하고,
GET /api/v1/videos, /videos/{id} 응답의 progress 객체를 만든다.

저장 위치: GPU 작업 큐와 같은 SQLite 파일(storage/gpu_queue.db)의 gpu_progress 테이블.
MariaDB 컬럼을 늘리지 않으므로 마이그레이션이 필요 없다. 받은 큐 코드(app/gpu_dispatch/)는 고치지 않는다.

규칙
- 인증·임대 검사는 heartbeat와 같다 (워커 토큰 + X-Lease-Token, 임대 만료·끝난 작업이면 409).
- 같은 임대(lease) 안에서는 sequence가 지금보다 클 때만 저장한다. 작거나 같으면 무시(204).
  진행률(%)도 같은 임대 안에서는 줄어들지 않게 둔다.
- 새 임대(작업 재할당)의 첫 진행률은 sequence와 상관없이 처음부터 다시 저장한다.
  재할당된 뒤 새 진행률이 오기 전까지는 예전 임대의 값을 보여 주지 않는다 (progress=null).
- 진행률은 heartbeat를 대신하지 않는다 (임대 시간을 늘리지 않음).

화면에 보여 주는 값 (영상 상태별)
- uploaded / queued(워커가 아직 안 가져감) / failed : null
- processing, 워커 분석 중 : 워커가 보낸 마지막 값 (아직 안 보냈으면 null → 앱은 일반 스피너)
- processing, 결과 받은 뒤 서버 클립 생성 중 : stage=server_clips, 98
- done : stage=done, 100
"""
import math
import time
from datetime import datetime

from app.config import settings
from app.models.video import Video, VideoStatus

# 워커가 보내는 단계 → 화면 표시 (docs/API.md "2-1. 분석 진행률" 표와 같게 유지)
STAGE_LABELS = {
    "downloading": "영상 내려받는 중",
    "loading_models": "AI 모델 준비 중",
    "inference": "객체 인식 중",
    "indicator": "방향지시등 분석 중",
    "rules": "교통위반 판정 중",
    "plate": "번호판 인식 중",
    "taillamp": "후미등 분석 중",
    "clips": "로컬 증거 미리보기 생성 중",
    "submitting": "서버로 결과 전송 중",
    # 서버가 정하는 단계 (워커가 보내면 422)
    "server_clips": "증거 클립 만드는 중",
    "done": "분석 완료",
}
SERVER_STAGES = {"server_clips", "done"}
SERVER_CLIPS_PERCENT = 98
WORKER_MAX_PERCENT = 95
MAX_BODY = 1024
_FIELDS = ("processed_frames", "total_frames", "processing_fps", "eta_seconds")

CREATE_TABLE = """CREATE TABLE IF NOT EXISTS gpu_progress(
    job_id TEXT PRIMARY KEY, lease_hash TEXT NOT NULL, sequence INTEGER NOT NULL, stage TEXT NOT NULL,
    percent INTEGER NOT NULL, processed_frames INTEGER, total_frames INTEGER, processing_fps REAL,
    eta_seconds REAL, updated REAL NOT NULL)"""


# ---------- 워커 요청 검사·저장 ----------

def _int(value, lo, hi, name):
    if type(value) is not int or not lo <= value <= hi:
        raise ValueError(f"{name}: {lo}~{hi} 정수")
    return value


def _num(value, name, *, positive):
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError(f"{name}: {'양수' if positive else '0 이상'}")
    return float(value)


def parse(payload) -> dict:
    """워커 본문 검사. 모르는 키는 무시한다 (워커가 나중에 필드를 늘려도 진행률이 끊기지 않게). 틀리면 ValueError → 422."""
    if not isinstance(payload, dict):
        raise ValueError("JSON 객체")
    stage = payload.get("stage")
    if (not isinstance(stage, str) or stage in SERVER_STAGES or not 1 <= len(stage) <= 32
            or not stage.replace("_", "").isalpha() or not stage.isascii() or stage.lower() != stage):
        raise ValueError("stage")
    out = {
        "sequence": _int(payload.get("sequence"), 1, 2**62, "sequence"),
        "stage": stage,
        "percent": _int(payload.get("progress_percent"), 0, WORKER_MAX_PERCENT, "progress_percent"),
        "processed_frames": None, "total_frames": None, "processing_fps": None, "eta_seconds": None,
    }
    if payload.get("processed_frames") is not None:
        out["processed_frames"] = _int(payload["processed_frames"], 0, 2**62, "processed_frames")
    if payload.get("total_frames") is not None:
        out["total_frames"] = _int(payload["total_frames"], 1, 2**62, "total_frames")
    if payload.get("processing_fps") is not None:
        out["processing_fps"] = _num(payload["processing_fps"], "processing_fps", positive=True)
    if payload.get("eta_seconds") is not None:
        out["eta_seconds"] = _num(payload["eta_seconds"], "eta_seconds", positive=False)
    return out


def record(queue, job_id: str, lease_token: str, payload) -> bool:
    """진행률 저장. 저장했으면 True, 오래된 sequence라 무시했으면 False.

    임대가 틀리거나 만료됐거나 이미 끝난(completed/failed) 작업이면 store.Conflict (→ 409).
    """
    from app.gpu_dispatch.store import Queue

    value = parse(payload)
    with queue._db(write=True) as db:
        job = Queue._leased(db, job_id, lease_token)  # heartbeat와 같은 검사 (running + 임대 유효)
        lease_hash = job["lease_hash"]
        prev = db.execute("SELECT lease_hash, sequence, percent FROM gpu_progress WHERE job_id=?", (job_id,)).fetchone()
        if prev is not None and prev["lease_hash"] == lease_hash:
            if value["sequence"] <= prev["sequence"]:
                return False
            value["percent"] = max(value["percent"], prev["percent"])
        db.execute("""INSERT OR REPLACE INTO gpu_progress(job_id, lease_hash, sequence, stage, percent,
                      processed_frames, total_frames, processing_fps, eta_seconds, updated)
                      VALUES (?,?,?,?,?,?,?,?,?,?)""",
                   (job_id, lease_hash, value["sequence"], value["stage"], value["percent"],
                    value["processed_frames"], value["total_frames"], value["processing_fps"],
                    value["eta_seconds"], time.time()))
        return True


def prune(queue) -> None:
    """더 이상 분석 중이 아닌 작업의 진행률 행을 지운다 (poll_gpu에서 주기적으로 부름)."""
    with queue._db(write=True) as db:
        db.execute("""DELETE FROM gpu_progress WHERE job_id NOT IN
                      (SELECT job_id FROM gpu_jobs WHERE state='running')""")


# ---------- 영상 응답용 ----------

def _obj(stage: str, percent: int, row=None, updated: datetime | None = None) -> dict:
    d = {"stage": stage, "stage_label": STAGE_LABELS.get(stage, "분석 중"), "progress_percent": percent,
         "processed_frames": None, "total_frames": None, "processing_fps": None, "eta_seconds": None,
         "updated_at": updated}
    if row is not None:
        d.update({k: row[k] for k in _FIELDS})
        if d["eta_seconds"] is not None:
            d["eta_seconds"] = round(d["eta_seconds"], 1)
        if d["processing_fps"] is not None:
            d["processing_fps"] = round(d["processing_fps"], 2)
    return d


def _worker_rows(videos: list[Video]) -> dict[str, dict]:
    """GPU 큐에서 영상별 (작업 상태, 현재 임대의 진행률 행) 을 한 번에 읽는다."""
    jobs = {v.job_id: v.id for v in videos
            if v.analyzer == "real" and v.job_id and v.status in VideoStatus.BUSY and v.analyzed_at is None}
    if not jobs or settings.analyzer.lower() != "real":
        return {}
    from app.services import gpu_service
    marks = ",".join("?" * len(jobs))
    try:
        with gpu_service.queue()._db() as db:
            rows = db.execute(f"""SELECT j.job_id, j.upload_id, j.state, j.expires, j.lease_hash AS job_lease,
                                  p.lease_hash, p.stage, p.percent, p.processed_frames, p.total_frames,
                                  p.processing_fps, p.eta_seconds, p.updated
                                  FROM gpu_jobs j LEFT JOIN gpu_progress p ON p.job_id = j.job_id
                                  WHERE j.job_id IN ({marks})""", list(jobs)).fetchall()
    except Exception as e:  # 진행률을 못 읽어도 영상 조회는 된다
        print(f"[progress] 큐 읽기 실패: {e.__class__.__name__}: {e}")
        return {}
    return {r["upload_id"]: r for r in rows if jobs.get(r["job_id"]) == r["upload_id"]}


def for_videos(videos: list[Video]) -> dict[str, dict | None]:
    """영상 ID → progress 객체(없으면 None)."""
    rows = _worker_rows(videos)
    now = time.time()
    out: dict[str, dict | None] = {}
    for v in videos:
        p = None
        if v.status == VideoStatus.DONE:
            p = _obj("done", 100)
        elif v.status == VideoStatus.PROCESSING and v.analyzed_at is not None:
            p = _obj("server_clips", SERVER_CLIPS_PERCENT)  # 결과 받음 → 서버 클립 생성 (앞뒤 영상 대기 포함)
        elif v.status in VideoStatus.BUSY and (r := rows.get(v.id)) is not None:
            if r["state"] == "completed":
                p = _obj("server_clips", SERVER_CLIPS_PERCENT)  # 결과 도착, 서버가 가져가 저장하는 중
            elif (r["state"] == "running" and r["stage"] is not None and r["lease_hash"] == r["job_lease"]
                  and (r["expires"] or 0) > now):
                p = _obj(r["stage"], r["percent"], r, datetime.fromtimestamp(r["updated"]))
        out[v.id] = p
    return out
