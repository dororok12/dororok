"""분석기 연결.

    mock  → mock.py : 워커 없이 가짜 사건을 만든다 (앱 연동·테스트용)
    real  → 분석기 객체 없음. services/gpu_service.py 작업 큐에 넣고 GPU PC 워커가 분석한다
            (analysis_service._send_to_gpu / poll_gpu)

mock은 결과를 storage/results/<job_id>/linked_events.jsonl 로 남기고, 서버는 그 파일을
linked_events.py 로 읽어 DB에 저장한다. real은 큐에서 받은 결과의 events를 같은 방식으로 저장한다.
"""
from app.analyzer.base import AnalysisError, AnalysisResult
from app.config import settings


def get_analyzer():
    """.env의 ANALYZER 값에 맞는 분석기를 돌려준다. (real은 작업 큐 방식이라 여기서 다루지 않는다)"""
    name = settings.analyzer.lower()
    if name == "mock":
        from app.analyzer.mock import MockAnalyzer
        return MockAnalyzer()
    if name == "real":
        raise AnalysisError("real_analyzer_is_queue_based")
    raise AnalysisError("analyzer_not_configured")


__all__ = ["AnalysisError", "AnalysisResult", "get_analyzer"]
