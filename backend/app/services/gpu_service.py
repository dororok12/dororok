"""GPU PC 워커 연결 (ANALYZER=gpu).

받은 코드 app/gpu_dispatch/ 는 수정하지 않고 여기서 감싸서 쓴다.

흐름
    업로드 확정 → queue.enqueue(영상 UUID)  (작업 큐: storage/gpu_queue.db, MariaDB와 별도)
    GPU PC 워커가 /gpu/jobs/claim 으로 작업을 가져가 원본을 내려받고 분석
    워커가 /gpu/jobs/<job>/result 로 결과를 보냄 → 큐 상태 completed
    이 파일의 폴러가 몇 초마다 큐 상태를 보고 사건 저장·클립 생성을 작업 스레드에 넘긴다
"""
import threading
from functools import lru_cache

from app.config import gpu_queue_db, settings, uploads_root
from app.gpu_dispatch.server import create_app
from app.gpu_dispatch.store import Conflict, Queue

__all__ = ["Conflict", "leased_job", "queue", "worker_app", "start_poll_loop"]


@lru_cache(maxsize=1)
def queue() -> Queue:
    uploads_root().mkdir(parents=True, exist_ok=True)
    return Queue(gpu_queue_db(), uploads_root())


def worker_app():
    """/gpu 에 마운트할 워커 전용 ASGI 앱. 토큰이 32자 미만이면 ValueError."""
    return create_app(queue(), settings.dororok_worker_token)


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
