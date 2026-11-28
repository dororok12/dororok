"""가짜 분석기. 워커(torch, YOLO 등)가 설치되지 않은 PC에서도 앱 연동을 해 볼 수 있게 한다.

유빈 님 sample01 사건 JSON(fixtures/sample01_linked_event.json)을 복사해 video_id만 바꾸고,
영상이 샘플(약 16.6초 지점)보다 짧으면 사건 시각을 영상 가운데로 옮긴다.
샘플의 한국어 설명(review_notes, "모닝" 등)은 다른 영상에는 맞지 않으므로 빼고(null),
대신 "mock": true 를 붙여 가짜 사건임을 표시한다. (실제 워커 결과에도 review_notes는 없다)
"""
import copy
import json
import uuid
from pathlib import Path

from app.analyzer.base import AnalysisResult
from app.analyzer.linked_events import write_result
from app.models import Video

SAMPLE = Path(__file__).parent / "fixtures" / "sample01_linked_event.json"


def make_mock_event(video: Video) -> dict:
    ev = copy.deepcopy(json.loads(SAMPLE.read_text(encoding="utf-8")))
    ev["video_id"] = video.id
    duration = video.duration_sec
    if duration is not None and duration < ev["end_sec"]:
        shift = round(duration * 0.5 - ev["start_sec"], 6)
        fps = (ev.get("review_notes") or {}).get("source_fps") or 30.0
        ev["start_sec"] = round(ev["start_sec"] + shift, 6)
        ev["end_sec"] = round(min(duration, ev["end_sec"] + shift), 6)
        cr = ev.get("crossing") or {}
        if cr.get("time_range_sec"):
            cr["time_range_sec"] = [ev["start_sec"], ev["end_sec"]]
        if cr.get("frame_range"):
            cr["frame_range"] = [max(0, round(ev["start_sec"] * fps)), max(0, round(ev["end_sec"] * fps))]
    ev.pop("review_notes", None)
    ev["mock"] = True
    return ev


class MockAnalyzer:
    name = "mock"

    def analyze(self, video: Video) -> AnalysisResult:
        job_id = uuid.uuid4().hex
        events = [make_mock_event(video)]
        write_result(job_id, video.id, events, {"analyzer": "mock"})
        return AnalysisResult(job_id=job_id, video_id=video.id, linked_event_count=len(events))
