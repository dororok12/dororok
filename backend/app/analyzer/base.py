"""분석기 공통 형식."""
from dataclasses import dataclass


class AnalysisError(Exception):
    """앱에 보여 줘도 되는 실패 코드만 담는다 (파일 경로·내부 오류 내용은 넣지 않는다).

    예: invalid_upload(영상 거절), analysis_failed, analysis_timeout, worker_not_configured
    """

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class AnalysisResult:
    """워커의 analyze_upload 반환값과 같은 세 값."""
    job_id: str
    video_id: str
    linked_event_count: int
