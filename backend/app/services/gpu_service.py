"""GPU PC 워커 연결 (ANALYZER=gpu).

받은 코드 app/gpu_dispatch/ 는 수정하지 않고 여기서 감싸서 쓴다.

흐름
    업로드 확정 → queue.enqueue(영상 UUID)  (작업 큐: storage/gpu_queue.db, MariaDB와 별도)
    GPU PC 워커가 /gpu/jobs/claim 으로 작업을 가져가 원본을 내려받고 분석
    워커가 /gpu/jobs/<job>/result 로 결과를 보냄 → 큐 상태 completed
    이 파일의 폴러가 몇 초마다 큐 상태를 보고 사건 저장·클립 생성을 작업 스레드에 넘긴다
"""
import threading
import time
from functools import lru_cache

from app.config import gpu_queue_db, settings, uploads_root
from app.gpu_dispatch.server import create_app
from app.gpu_dispatch.store import Conflict, Queue

__all__ = ["Conflict", "cancel_queued", "leased_job", "queue", "worker_app", "start_poll_loop", "worker_last_seen",
           "job_counts"]

# GPU 워커가 마지막으로 /gpu 에 접속한 시각 (time.time()). 토큰이 맞은 요청만 센다.
# 서버 프로세스 메모리에만 두므로 서버를 다시 켜면 워커가 다시 접속할 때까지 None (워커는 몇 초마다 작업을 확인한다)
_last_seen: float | None = None


@lru_cache(maxsize=1)
def queue() -> Queue:
    uploads_root().mkdir(parents=True, exist_ok=True)
    return Queue(gpu_queue_db(), uploads_root())


def worker_app():
    """/gpu 에 마운트할 워커 전용 ASGI 앱. 토큰이 32자 미만이면 ValueError.

    받은 앱은 고치지 않고 감싸서, 토큰이 맞은 요청(응답이 401이 아닌 것)마다 접속 시각을 적는다 (관리자 대기열 화면용).
    """
    inner = create_app(queue(), settings.dororok_worker_token)

    async def app(scope, receive, send):
        if scope["type"] != "http":
            return await inner(scope, receive, send)

        async def send_and_mark(message):
            global _last_seen
            if message["type"] == "http.response.start" and message["status"] != 401:
                _last_seen = time.time()
            await send(message)

        return await inner(scope, receive, send_and_mark)

    return app


def worker_last_seen() -> float | None:
    """GPU 워커가 마지막으로 접속한 시각 (time.time()). 서버를 켠 뒤 한 번도 안 왔으면 None."""
    return _last_seen


def job_counts() -> dict[str, int]:
    """GPU 작업 큐의 상태별 작업 수 (queued / running / completed / failed)."""
    with queue()._db() as db:
        return {r["state"]: r["n"] for r in db.execute("SELECT state, COUNT(*) AS n FROM gpu_jobs GROUP BY state")}


def start_poll_loop(poll_once, every_sec: float) -> threading.Event:
    """poll_once를 every_sec마다 부르는 스레드. 돌려준 Event를 set()하면 멈춘다."""
    stop = threading.Event()

    def loop():
        while not stop.wait(every_sec):
            try:
                poll_once()
            except Exception as e:
                print(f"[gpu] 큐 확인 실패: {e.__class__.__name__}: {e}")

    threading.Thread(target=loop, name="gpu-poll", daemon=True).start()
    return stop


def leased_job(job_id: str, lease_token: str) -> dict:
    """작업 임대 확인 (/gpu/jobs/<job>/result 와 같은 규칙). 큐 코드는 고치지 않고 그 검사를 그대로 쓴다.

    - 분석 중(running)이면 임대가 만료되지 않았어야 한다.
    - 결과를 이미 낸(completed) 작업은 같은 lease_token으로 다시 보낼 수 있다.
    - failed 작업, 다른 작업의 토큰, 만료된 임대는 Conflict.
    돌려주는 값: job_id, upload_id, digest(원본 SHA-256), state, result(완료 결과 JSON 또는 None)
    """
    import json

    q = queue()
    with q._db() as db:
        row = Queue._leased(db, job_id, lease_token, replay_state="completed")
        out = {k: row[k] for k in ("job_id", "upload_id", "digest", "state")}
        out["result"] = json.loads(row["result"]) if row["state"] == "completed" and row["result"] else None
        return out


def cancel_queued(upload_id: str) -> str | None:
    """워커가 아직 안 가져간 작업을 큐에서 지운다 (영상 취소용).

    claim()과 같은 BEGIN IMMEDIATE 쓰기 잠금 안에서 보고 지우므로, 워커가 동시에 가져가려 해도 둘 중 하나만 된다.
    돌려주는 값
        None        큐에 작업 없음 (아직 안 넣었거나 이미 지움)
        "removed"   queued(또는 다시 넣기 전 failed) 작업을 지움
        "running"/"completed"  워커가 이미 가져갔거나 결과를 냄 → 지우지 않음
    """
    q = queue()
    with q._db(write=True) as db:
        row = db.execute("SELECT state FROM gpu_jobs WHERE upload_id=?", (upload_id,)).fetchone()
        if row is None:
            return None
        if row["state"] in ("queued", "failed"):
            db.execute("DELETE FROM gpu_jobs WHERE upload_id=? AND state=?", (upload_id, row["state"]))
            return "removed"
        return row["state"]
