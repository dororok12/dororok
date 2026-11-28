"""AI 분석기 연결.

    mock  → mock.py : 워커 없이 가짜 사건을 만든다 (앱 연동·테스트용)
    real  → real.py : 유빈 님 워커(dororok.upload_worker.analyze_upload)를 부른다

두 분석기 모두 결과를 storage/results/<job_id>/linked_events.jsonl 로 남기고,
서버는 그 파일을 linked_events.py 로 읽어 DB에 저장한다. 그래서 mock과 real의 저장 과정이 똑같다.
"""
from app.analyzer.base import AnalysisError, AnalysisResult
from app.config import settings


def get_analyzer():
    """.env의 ANALYZER 값에 맞는 분석기를 돌려준다."""
    name = settings.analyzer.lower()
    if name == "mock":
        from app.analyzer.mock import MockAnalyzer
        return MockAnalyzer()
    if name == "real":
        from app.analyzer.real import RealAnalyzer
        return RealAnalyzer()
    raise AnalysisError("analyzer_not_configured")


__all__ = ["AnalysisError", "AnalysisResult", "get_analyzer"]
