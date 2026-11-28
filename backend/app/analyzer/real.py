"""유빈 님 워커 호출.

워커는 storage/uploads/<영상 UUID>/source.mp4 를 읽고, 결과를 storage/results/<job_id>/ 에 만든다.
워커는 내부에서 별도 프로세스를 띄워 분석하므로 여기서는 결과만 기다린다.

준비물 (README 참고)
- .env 의 WORKER_DIR 에 워커 폴더 경로 (dororok/ 와 weights/ 가 있는 곳)
- 서버 가상환경에 워커 패키지 설치: pip install -r <WORKER_DIR>/requirements.txt
"""
import sys

from app.analyzer.base import AnalysisError, AnalysisResult
from app.config import results_root, settings, uploads_root
from app.models import Video


def _load_worker():
    worker_dir = settings.worker_dir
    if worker_dir is None or not (worker_dir / "dororok" / "upload_worker.py").is_file():
        raise AnalysisError("worker_not_configured")
    path = str(worker_dir.resolve())
    if path not in sys.path:
        sys.path.insert(0, path)
    try:
        from dororok import upload_worker
    except ImportError as e:  # torch, opencv 등 워커 패키지가 설치되지 않음
        print(f"[analyzer.real] 워커 import 실패: {e}")
        raise AnalysisError("worker_not_installed") from None
    return upload_worker


class RealAnalyzer:
    name = "real"

    def analyze(self, video: Video) -> AnalysisResult:
        if not video.stored_path.lower().endswith(".mp4"):
            raise AnalysisError("unsupported_format")  # 워커는 MP4만 받는다
        w = _load_worker()
        try:
            out = w.analyze_upload(video.id, uploads_root=uploads_root().resolve(),
                                   results_root=results_root().resolve())
        except (w.UploadRejected, w.WorkerFailure) as e:
            raise AnalysisError(str(e) or "analysis_failed") from None
        return AnalysisResult(job_id=out["job_id"], video_id=out["video_id"],
                              linked_event_count=out["linked_event_count"])
