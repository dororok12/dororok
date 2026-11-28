"""AI 분석 → 사건 저장 → 클립 생성까지 한 흐름.

영상 상태(Video.status) 변화
    uploaded ─(분석 요청)→ queued ─(작업 시작)→ processing ─┬→ done   (사건 0건이어도 done)
                                                            └→ failed (error에 사유 코드)

분석은 무거워서 웹 요청 안에서 돌리지 않는다. 서버 안의 작업 스레드 1개가 대기열(queue)에서
하나씩 꺼내 처리한다. 그래서 여러 영상을 올려도 한 번에 하나씩만 분석된다.
(나중에 사용자가 많아지면 Celery·RQ 같은 별도 작업 프로세스로 옮기면 된다)
"""
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from sqlalchemy.orm import Session

from app.analyzer import AnalysisError, get_analyzer
from app.analyzer.linked_events import read_jsonl, to_columns
from app.config import settings
from app.db import SessionLocal
from app.models import Event, Video
from app.models.event import ClipStatus
from app.models.video import VideoStatus
from app.services import media
from app.services.video_service import clips_dir

_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="analysis")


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
    db.commit()
    _submit(run_analysis, video.id)


def enqueue_clips(db: Session, video: Video, retry_failed: bool = False) -> int:
    """AI 분석 없이 클립만 만든다 (사건 직접 등록 후, 또는 클립만 다시 만들 때).

    retry_failed=True면 실패했던 클립도 다시 만든다. 만들 클립 수를 돌려준다.
    """
    for e in video.events:
        if retry_failed and e.clip_status == ClipStatus.FAILED:
            e.clip_status, e.clip_error = ClipStatus.PENDING, None
    todo = sum(e.clip_status == ClipStatus.PENDING for e in video.events)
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

def run_analysis(video_id: str) -> None:
    db = SessionLocal()
    try:
        video = db.get(Video, video_id)
        if video is None:  # 대기 중에 삭제됨
            return
        video.status = VideoStatus.PROCESSING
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


def _clips_job(video_id: str) -> None:
    db = SessionLocal()
    try:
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
    """대기 중인 사건마다 [start_sec-30초, end_sec+30초] 클립을 만든다. 끝나면 영상은 done."""
    video.status = VideoStatus.PROCESSING
    db.commit()
    pending = [e for e in video.events if e.clip_status == ClipStatus.PENDING]
    for ev in pending:
        t0 = time.perf_counter()
        try:
            if video.duration_sec is None:
                raise media.MediaError("영상 길이를 알 수 없음")
            start, end = media.clip_window(ev.start_sec, ev.end_sec, video.duration_sec, settings.clip_padding_sec)
            if end <= start:
                raise media.MediaError("사건 시각이 영상 길이를 벗어남")
            dst = clips_dir(video.id) / f"event_{ev.id}.mp4"
            print(f"[clips] {video.id} 사건 {ev.id}: {start:.1f}~{end:.1f}초 자르는 중")
            media.cut_clip(Path(video.stored_path), dst, start, end)
            ev.clip_path, ev.clip_start_sec, ev.clip_end_sec = str(dst), start, end
            ev.clip_status, ev.clip_error = ClipStatus.DONE, None
        except Exception as e:
            if not isinstance(e, media.MediaError):
                print(f"[clips] {video.id} 사건 {ev.id} 예상 못 한 오류:\n{traceback.format_exc()}")
            ev.clip_status, ev.clip_error = ClipStatus.FAILED, str(e)[:500] or e.__class__.__name__
        ev.processing_ms = int((time.perf_counter() - t0) * 1000)
        print(f"[clips] {video.id} 사건 {ev.id}: {ev.clip_status} ({ev.processing_ms}ms)"
              + (f" - {ev.clip_error}" if ev.clip_error else ""))
        db.commit()
    video.status, video.error = VideoStatus.DONE, None
    db.commit()
