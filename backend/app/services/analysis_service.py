"""AI 분석 → 사건 저장 → 클립 생성까지 한 흐름.

영상 상태(Video.status) 변화
    uploaded ─(분석 요청)→ queued ─(작업 시작)→ processing ─┬→ done   (사건 0건이어도 done)
                                │                           └→ failed (error에 사유 코드)
                                └─(사용자 취소: DELETE /videos/{id})→ 영상 삭제   (cancel_queued 참고)

queued → processing 은 _start_if_queued()의 조건부 UPDATE 한 번으로만 바뀐다. 취소도 같은 행을
조건부 UPDATE(queued일 때만)로 먼저 잡으므로, 작업 스레드와 취소 요청 중 하나만 이긴다.

분석은 무거워서 웹 요청 안에서 돌리지 않는다. 서버 안의 작업 스레드 1개가 대기열(queue)에서
하나씩 꺼내 처리한다. 그래서 여러 영상을 올려도 한 번에 하나씩만 분석된다.
(나중에 사용자가 많아지면 Celery·RQ 같은 별도 작업 프로세스로 옮기면 된다)

ANALYZER=real 이면 작업 스레드는 분석하지 않고 GPU 작업 큐에 넣기만 한다.
    queued(큐 대기) ─(GPU 워커가 가져감)→ processing ─(결과 도착: 사건 저장·클립)→ done
    큐에서 실패하면 failed (error에 워커 사유 코드: invalid_upload, analysis_failed 등)
결과 확인은 poll_gpu()가 GPU_POLL_SEC마다 한다.

클립은 사건 앞뒤 CLIP_PADDING_SEC(30초)씩. 영상 경계를 넘으면 같은 회원의 앞·뒤 1분 영상을 이어 붙여 자른다
(services/clip_plan.py). 필요한 앞·뒤 영상이 아직 안 올라왔으면 그 사건 clip_status=waiting, 영상은 processing으로
두고 기다린다. poll_waiting_clips()가 CLIP_WAIT_POLL_SEC마다 다시 확인해서, 영상이 올라오거나
CLIP_WAIT_SEC가 지나면 (있는 영상만으로) 자른다.
"""
import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.analyzer import AnalysisError, get_analyzer
from app.analyzer.linked_events import read_jsonl, to_columns
from app.config import results_root, settings
from app.db import SessionLocal
from app.models import Event, Video
from app.models.event import ClipStatus
from app.models.video import VideoStatus
from app.services import clip_plan, media
from app.services.video_service import clips_dir

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis")
_gpu_importing: set[str] = set()   # 결과 저장을 작업 스레드에 넘긴 영상 (두 번 넘기지 않게)
_gpu_lock = threading.Lock()
# 분석 시간 재기용: 영상 ID → (큐에 넣은 시각, GPU 워커가 가져간 시각). 서버를 다시 켜면 비어서 그 영상은 시간 없음
_gpu_started: dict[str, list[float | None]] = {}
_clip_scheduled: set[str] = set()  # 기다리는 클립을 다시 자르러 작업 스레드에 넘긴 영상 (두 번 넘기지 않게)


def _gpu_mode() -> bool:
    return settings.analyzer.lower() == "real"


# ---------- 대기열 ----------

def _submit(fn, video_id: str) -> None:
    """작업 스레드에 넘긴다. 작업 안에서 예상 못 한 오류가 나면 로그를 남기고 영상을 failed로 바꾼다.

    (ThreadPoolExecutor는 작업 안의 오류를 조용히 삼켜서, 그냥 두면 영상이 processing에 영원히 머문다)
    """
    def job():
        try:
            fn(video_id)
        except Exception:
            print(f"[analysis] {video_id} 작업 중 예상 못 한 오류:\n{traceback.format_exc()}")
            db = SessionLocal()
            try:
                v = db.get(Video, video_id)
                if v is not None and v.status in VideoStatus.BUSY:
                    v.status, v.error = VideoStatus.FAILED, "internal_error"
                    db.commit()
            finally:
                db.close()

    _executor.submit(job)


def enqueue(db: Session, video: Video) -> None:
    """영상을 queued로 바꾸고 AI 분석부터 다시 한다. 이미 queued/processing이면 호출하지 않는다."""
    video.status, video.error = VideoStatus.QUEUED, None
    if _gpu_mode():
        video.job_id = None  # 큐에 다시 넣을 때까지 폴러가 예전 작업 상태를 보지 않게
    db.commit()
    _submit(run_analysis, video.id)


def enqueue_clips(db: Session, video: Video, retry_failed: bool = False) -> int:
    """AI 분석 없이 클립만 만든다 (사건 직접 등록 후, 또는 클립만 다시 만들 때).

    retry_failed=True면 실패했던 클립도 다시 만든다. 만들 클립 수를 돌려준다.
    """
    for e in video.events:
        if retry_failed and e.clip_status == ClipStatus.FAILED:
            e.clip_status, e.clip_error = ClipStatus.PENDING, None
    todo = sum(e.clip_status in (ClipStatus.PENDING, ClipStatus.WAITING) for e in video.events)
    video.status, video.error = VideoStatus.QUEUED, None
    db.commit()
    _submit(_clips_job, video.id)
    return todo


def resume_unfinished() -> None:
    """서버가 작업 도중 꺼졌다면, 다시 켤 때 이어서 처리한다.

    - 분석이 이미 끝난 영상(analyzed_at 있음, 클립 단계에서 멈춤) → 클립만 이어서 만든다
    - 그 밖의 queued/processing 영상 → 분석부터 다시
    """
    db = SessionLocal()
    try:
        for v in db.query(Video).filter(Video.status.in_(VideoStatus.BUSY)).all():
            if v.status == VideoStatus.PROCESSING and v.analyzed_at is not None:
                print(f"[analysis] 클립만 이어서 처리: {v.id}")
                enqueue_clips(db, v)
            else:
                print(f"[analysis] 분석부터 다시: {v.id}")
                enqueue(db, v)
    finally:
        db.close()


# ---------- 작업 ----------

def _start_if_queued(db: Session, video_id: str) -> bool:
    """queued → processing 을 조건부 UPDATE로 바꾼다. 그사이 취소됐으면(행 없음·상태 바뀜) False."""
    n = (db.query(Video).filter(Video.id == video_id, Video.status == VideoStatus.QUEUED)
         .update({Video.status: VideoStatus.PROCESSING}, synchronize_session=False))
    db.commit()
    return n == 1


def run_analysis(video_id: str) -> None:
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None or video.status != VideoStatus.QUEUED:  # 대기 중에 취소·삭제됨
            return
        if _gpu_mode():
            _send_to_gpu(db, video)
            return
        if not _start_if_queued(db, video_id):  # 바로 직전에 취소됨
            return
        db.refresh(video)
        video.analyzed_at = None  # 분석이 끝나야 채워진다. 재시작 때 '분석 끝남' 표시로 쓴다
        db.commit()
        print(f"[analysis] {video_id} 분석 시작 ({settings.analyzer})")

        t0 = time.perf_counter()
        try:
            analyzer = get_analyzer()
            video.analyzer = analyzer.name
            snapshot = SimpleNamespace(id=video.id, stored_path=video.stored_path, duration_sec=video.duration_sec)
            db.commit()  # 수십 분 걸리는 분석 동안 DB 트랜잭션을 붙잡지 않는다
            result = analyzer.analyze(snapshot)
            if result.video_id != video.id:
                raise AnalysisError("analysis_failed")
            rows = read_jsonl(result.job_id)
        except AnalysisError as e:
            print(f"[analysis] {video_id} 실패: {e.code}")
            _fail(db, video, e.code)
            return
        except Exception:  # 예상 못 한 오류도 영상을 processing에 묶어 두지 않는다
            print(f"[analysis] {video_id} 실패:\n{traceback.format_exc()}")
            _fail(db, video, "analysis_failed")
            return

        video.job_id = result.job_id
        video.linked_event_count = result.linked_event_count
        video.analysis_ms = int((time.perf_counter() - t0) * 1000)
        video.analyzed_at = datetime.now()
        save_events(db, video, rows, source=analyzer.name if analyzer.name == "mock" else "model",
                    job_id=result.job_id)
        print(f"[analysis] {video_id} 분석 끝 ({video.analysis_ms / 1000:.0f}초, 사건 {len(rows)}건) → 클립 생성")
        make_clips(db, video)
    finally:
        db.close()


# ---------- GPU 작업 큐 (ANALYZER=real) ----------

def _send_to_gpu(db: Session, video: Video) -> None:
    """GPU 작업 큐에 넣는다. 같은 영상은 한 번만 들어가고, 실패했던 작업은 다시 대기시킨다."""
    from app.services import gpu_service

    video.analyzer, video.analyzed_at = "real", None
    if not video.stored_path.lower().endswith(".mp4"):
        _fail(db, video, "unsupported_format")  # 워커는 MP4만 받는다
        return
    q = gpu_service.queue()
    try:
        state = q.status(video.id)
        if state and state["state"] == "failed":
            q.retry_failed(video.id)
            job_id = state["job_id"]
        else:
            job_id = q.enqueue(video.id)  # 이미 있으면 기존 작업 ID (완료됐으면 결과를 다시 가져온다)
    except gpu_service.Conflict:
        _fail(db, video, "source_changed")  # 큐에 넣은 뒤 원본 파일이 바뀜
        return
    except (ValueError, OSError) as e:
        print(f"[gpu] {video.id} 큐 등록 실패: {e.__class__.__name__}: {e}")
        _fail(db, video, "invalid_upload")
        return
    video.job_id, video.status = job_id, VideoStatus.QUEUED
    db.commit()
    with _gpu_lock:
        _gpu_started[video.id] = [time.monotonic(), None]
    print(f"[gpu] {video.id} 작업 큐 등록 (job {job_id})")


def poll_gpu() -> None:
    """큐 상태를 보고 영상 상태를 맞춘다. 완료된 것은 사건 저장·클립 생성을 작업 스레드에 넘긴다."""
    from app.services import gpu_service

    q = gpu_service.queue()
    db = SessionLocal()
    try:
        waiting = (db.query(Video)
                   .filter(Video.analyzer == "real", Video.status.in_(VideoStatus.BUSY),
                           Video.analyzed_at.is_(None), Video.job_id.is_not(None))
                   .all())
        for v in waiting:
            state = q.status(v.id)
            if state is None or state["job_id"] != v.job_id:
                continue
            if state["state"] == "running" and v.status == VideoStatus.QUEUED:
                with _gpu_lock:
                    _gpu_started.setdefault(v.id, [None, None])[1] = time.monotonic()
                v.status = VideoStatus.PROCESSING
                db.commit()
                print(f"[gpu] {v.id} GPU 워커가 분석 시작")
            elif state["state"] == "completed":
                with _gpu_lock:
                    if v.id in _gpu_importing:
                        continue
                    _gpu_importing.add(v.id)
                _submit(_import_gpu_result, v.id)
            elif state["state"] == "failed":
                print(f"[gpu] {v.id} 실패: {state['error_code']}")
                _fail(db, v, state["error_code"] or "analysis_failed")
    finally:
        db.close()
    from app.services import progress_service
    progress_service.prune(q)  # 끝난 작업의 진행률 행 정리


def _import_gpu_result(video_id: str) -> None:
    from app.services import gpu_service

    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None or video.analyzed_at is not None or video.job_id is None:
            return
        result = gpu_service.queue().result(video.id)
        if result is None or result.get("video_id") != video.id:
            return
        # 받은 결과 전체를 기록용으로 남긴다 (영상 삭제 때 같이 지워진다)
        folder = results_root() / video.job_id
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        rows = result["events"]
        with _gpu_lock:
            queued_at, claimed_at = _gpu_started.pop(video.id, [None, None])
        start = claimed_at or queued_at  # 워커가 가져간 뒤(원본 받기 + 분석)부터. 폴링 간격만큼 오차
        video.analysis_ms = int((time.monotonic() - start) * 1000) if start else None
        video.linked_event_count = len(rows)
        video.analyzed_at = datetime.now()
        save_events(db, video, rows, source="model", job_id=video.job_id)
        took = f"{video.analysis_ms / 1000:.0f}초" if video.analysis_ms is not None else "시간 모름"
        print(f"[gpu] {video_id} 결과 받음 ({took}, 사건 {len(rows)}건, {result.get('device')}) → 클립 생성")
        make_clips(db, video)
    finally:
        with _gpu_lock:
            _gpu_importing.discard(video_id)
        db.close()


def _clips_job(video_id: str) -> None:
    db = SessionLocal()
    try:
        if not _start_if_queued(db, video_id):  # 대기 중에 취소·삭제됨
            return
        video = db.get(Video, video_id)
        if video is not None:
            make_clips(db, video)
    finally:
        db.close()


def _fail(db: Session, video: Video, code: str) -> None:
    video.status, video.error = VideoStatus.FAILED, code
    db.commit()


# ---------- 사건 저장 (분석 결과와 3번 API가 같이 쓴다) ----------

def save_events(db: Session, video: Video, rows: list[dict], *, source: str,
                job_id: str | None = None) -> tuple[list[Event], int]:
    """사건 JSON 목록을 저장한다. 이미 있는 사건(같은 중복 방지 키)은 건너뛴다.

    돌려주는 값: (새로 저장한 사건들, 건너뛴 개수)
    """
    existing = {e.dedup_key for e in video.events}
    created, skipped = [], 0
    for raw in rows:
        cols = to_columns(raw)
        if cols["dedup_key"] in existing:
            skipped += 1
            continue
        existing.add(cols["dedup_key"])
        created.append(Event(video_id=video.id, job_id=job_id, source=source, **cols))
    db.add_all(created)
    db.commit()
    for e in created:
        db.refresh(e)
    return created, skipped


# ---------- 클립 ----------

def make_clips(db: Session, video: Video) -> None:
    """대기 중인 사건마다 [start_sec-30초, end_sec+30초] 클립을 만든다 (앞·뒤 영상까지 이어서).

    앞·뒤 영상이 아직 없어 기다려야 하는 사건은 waiting으로 두고, 그런 사건이 있으면 영상은 processing에 머문다.
    나머지가 다 끝나면 영상은 done.
    """
    video.status = VideoStatus.PROCESSING
    db.commit()
    todo = [e for e in video.events if e.clip_status in (ClipStatus.PENDING, ClipStatus.WAITING)]
    waiting, newly_waiting = 0, 0
    for ev in todo:
        t0 = time.perf_counter()
        try:
            if video.duration_sec is None:
                raise media.MediaError("영상 길이를 알 수 없음")
            if ev.start_sec > video.duration_sec:
                raise media.MediaError("사건 시각이 영상 길이를 벗어남")
            p = clip_plan.plan_for(db, video, ev.start_sec, ev.end_sec)
            was_waiting = ev.clip_status == ClipStatus.WAITING
            if p.missing and _keep_waiting(db, video, ev, p):
                waiting += 1
                newly_waiting += not was_waiting
                db.commit()
                continue
            if p.end <= p.start or not p.pieces:
                raise media.MediaError("사건 시각이 영상 길이를 벗어남")
            dst = clips_dir(video.id) / f"event_{ev.id}.mp4"
            names = " + ".join(f"{v.original_filename}[{s:.1f}~{e:.1f}]" for v, s, e in p.pieces)
            print(f"[clips] {video.id} 사건 {ev.id}: {p.start:.1f}~{p.end:.1f}초 자르는 중 ({names})")
            media.cut_pieces([(Path(v.stored_path), s, e) for v, s, e in p.pieces], dst)
            ev.clip_path, ev.clip_start_sec, ev.clip_end_sec = str(dst), p.start, p.end
            ev.clip_sources = [{"video_id": v.id, "from_sec": s, "to_sec": e} for v, s, e in p.pieces]
            ev.clip_status, ev.clip_error, ev.clip_wait_until = ClipStatus.DONE, None, None
            if settings.clip_retention_days > 0:  # 클립은 만든 뒤 CLIP_RETENTION_DAYS일만 보관
                ev.clip_expires_at = datetime.now() + timedelta(days=settings.clip_retention_days)
        except Exception as e:
            if not isinstance(e, media.MediaError):
                print(f"[clips] {video.id} 사건 {ev.id} 예상 못 한 오류:\n{traceback.format_exc()}")
            ev.clip_status, ev.clip_error = ClipStatus.FAILED, str(e)[:500] or e.__class__.__name__
            ev.clip_wait_until = None
        ev.processing_ms = int((time.perf_counter() - t0) * 1000)
        print(f"[clips] {video.id} 사건 {ev.id}: {ev.clip_status} ({ev.processing_ms}ms)"
              + (f" - {ev.clip_error}" if ev.clip_error else ""))
        db.commit()
    if waiting:
        if newly_waiting:
            print(f"[clips] {video.id} 앞뒤 영상을 기다리는 클립 {waiting}건 (최대 {settings.clip_wait_sec:.0f}초)")
        return  # processing 유지. poll_waiting_clips가 다시 부른다
    video.status, video.error = VideoStatus.DONE, None
    db.commit()


def _keep_waiting(db: Session, video: Video, ev: Event, p: clip_plan.Plan) -> bool:
    """앞·뒤 영상을 더 기다릴지. 처음이면 CLIP_WAIT_SEC 뒤를 마감으로 정한다."""
    now = datetime.now()
    if ev.clip_status != ClipStatus.WAITING or ev.clip_wait_until is None:
        ev.clip_wait_until = now + timedelta(seconds=settings.clip_wait_sec)
    ev.clip_status = ClipStatus.WAITING
    if now < ev.clip_wait_until or clip_plan.neighbor_upload_in_progress(db, video, p):
        return True
    side = "앞" if p.missing_prev else "뒤"
    print(f"[clips] {video.id} 사건 {ev.id}: {side} 영상을 기다리다 마감 → 있는 영상만으로 자름")
    return False


def poll_waiting_clips() -> None:
    """waiting 클립이 있는 영상을 작업 스레드에 넘겨 다시 확인하게 한다 (CLIP_WAIT_POLL_SEC마다)."""
    db = SessionLocal()
    try:
        ids = [vid for (vid,) in db.query(Event.video_id).filter(Event.clip_status == ClipStatus.WAITING)
               .distinct().all()]
    finally:
        db.close()
    for vid in ids:
        with _gpu_lock:
            if vid in _clip_scheduled:
                continue
            _clip_scheduled.add(vid)
        _submit(_waiting_clips_job, vid)


def _waiting_clips_job(video_id: str) -> None:
    try:
        db = SessionLocal()
        try:
            video = db.get(Video, video_id)
            # 기다리는 동안 다시 분석을 요청한 경우 등은 그쪽 작업이 클립을 만든다
            if video is not None and video.status == VideoStatus.PROCESSING:
                make_clips(db, video)
        finally:
            db.close()
    finally:
        with _gpu_lock:
            _clip_scheduled.discard(video_id)


# ---------- 대기 중 취소 ----------

CANCELLING = "cancelled"  # 취소 처리 중 잠깐 쓰는 error 값 (삭제가 끝나면 행이 사라진다)


def cancel_queued(db: Session, video: Video) -> bool:
    """분석 대기(queued) 영상을 취소하고 원본·클립·결과·영상 행을 지운다.

    작업 스레드나 GPU 워커가 먼저 가져갔으면(processing 또는 GPU 큐 running/completed) 아무것도 바꾸지 않고 False.
    1) videos 행을 queued일 때만 failed/cancelled로 조건부 UPDATE → 작업 스레드의 _start_if_queued와 경쟁해도 하나만 이김
    2) (ANALYZER=real) GPU 큐에서 queued 작업 제거. claim()과 같은 쓰기 잠금이라 워커와 경쟁해도 하나만 이김.
       워커가 이미 가져갔으면 1)을 되돌리고 False
    3) 파일과 행 삭제 → 업로드 한도(MAX_ACTIVE_UPLOADS) 계산에서 바로 빠진다
    4) (real) 2)와 3) 사이에 작업 스레드가 큐에 넣었을 수 있어 한 번 더 지운다
    """
    vid = video.id
    gpu = _gpu_mode() and video.analyzed_at is None  # 클립만 다시 만드는 대기는 GPU 큐와 상관없음
    n = (db.query(Video).filter(Video.id == vid, Video.status == VideoStatus.QUEUED)
         .update({Video.status: VideoStatus.FAILED, Video.error: CANCELLING}, synchronize_session=False))
    db.commit()
    if n != 1:
        db.expire(video)
        return False
    if gpu:
        from app.services import gpu_service
        if gpu_service.cancel_queued(vid) in ("running", "completed"):
            (db.query(Video).filter(Video.id == vid, Video.error == CANCELLING)
             .update({Video.status: VideoStatus.QUEUED, Video.error: None}, synchronize_session=False))
            db.commit()
            db.refresh(video)
            return False
    db.refresh(video)
    from app.services import video_service
    video_service.delete_video(db, video)
    if gpu:
        gpu_service.cancel_queued(vid)
        with _gpu_lock:
            _gpu_started.pop(vid, None)
    print(f"[analysis] {vid} 대기 중 취소 → 삭제")
    return True


def clip_dependents_busy(db: Session, video: Video) -> bool:
    """이 영상을 재료로 클립을 만들 앞·뒤 영상이 아직 클립 작업 중인가 (그동안 원본을 지우면 안 됨)."""
    for v in clip_plan.dependents(db, video):
        if any(e.clip_status in (ClipStatus.PENDING, ClipStatus.WAITING) for e in v.events) \
                and v.status in VideoStatus.BUSY:
            return True
    return False


def start_clip_wait_loop() -> threading.Event:
    stop = threading.Event()

    def loop():
        while not stop.wait(settings.clip_wait_poll_sec):
            try:
                poll_waiting_clips()
            except Exception as e:
                print(f"[clips] 기다리는 클립 확인 실패: {e.__class__.__name__}: {e}")

    threading.Thread(target=loop, name="clip-wait", daemon=True).start()
    return stop
