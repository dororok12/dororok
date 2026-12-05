"""AI 워커 사건 JSON(linked_events.jsonl 한 줄) 읽기와 DB 컬럼으로 바꾸기."""
import json
from pathlib import Path

from app.config import results_root
from app.gpu_dispatch.result_schema import CANDIDATE_KINDS


def read_jsonl(job_id: str) -> list[dict]:
    """storage/results/<job_id>/linked_events.jsonl 을 한 줄씩 읽는다. 빈 줄은 건너뛴다."""
    path = results_root() / job_id / "linked_events.jsonl"
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                rows.append(json.loads(line))
    return rows


def frame_range(raw: dict) -> tuple[int | None, int | None]:
    fr = (raw.get("crossing") or {}).get("frame_range")
    if isinstance(fr, (list, tuple)) and len(fr) == 2:
        return int(fr[0]), int(fr[1])
    return None, None


def dedup_key(raw: dict) -> str:
    """중복 방지 키. AI 워커 안내: video_id + scene_id + track_id + kind + crossing.frame_range.

    video_id는 DB의 (video_id, dedup_key) 묶음 제약으로 따로 들어가므로 여기선 나머지만 이어 붙인다.
    frame_range가 없으면 대신 start_sec~end_sec를 쓴다.
    """
    f0, f1 = frame_range(raw)
    span = f"f{f0}-{f1}" if f0 is not None else f"s{raw.get('start_sec')}-{raw.get('end_sec')}"
    return f"{raw.get('scene_id')}|{raw.get('track_id')}|{raw.get('kind')}|{span}"


def to_columns(raw: dict) -> dict:
    """JSON에서 컬럼으로 뺄 값만 꺼낸다. 원본은 raw 컬럼에 그대로 둔다.

    0.9.0: AI 통합본 후보(kind가 CANDIDATE_KINDS)의 REVIEW_REQUIRED는 SUSPECTED(위반 의심)로 바꿔 저장한다
    (판정 상태를 기존 두 값으로 합침). raw에는 받은 값이 그대로 남는다.
    """
    status = raw["status"]
    if status == "REVIEW_REQUIRED" and raw.get("kind") in CANDIDATE_KINDS:
        status = "SUSPECTED"
    f0, f1 = frame_range(raw)
    signal = raw.get("governing_signal") or {}
    scene = raw.get("scene_id")
    return {
        "scene_id": int(scene) if scene is not None else None,
        "track_id": None if raw.get("track_id") is None else str(raw["track_id"]),
        "kind": raw["kind"],
        "type": raw["type"],
        "status": status,
        "reason": raw.get("reason"),
        "start_sec": float(raw["start_sec"]),
        "end_sec": float(raw["end_sec"]),
        "frame_start": f0,
        "frame_end": f1,
        "lane": raw.get("lane"),
        "signal_state": signal.get("state"),
        "dedup_key": dedup_key(raw),
        "raw": raw,
    }


def write_result(job_id: str, video_id: str, events: list[dict], extra_manifest: dict | None = None) -> Path:
    """mock 분석기가 워커와 같은 모양의 결과 폴더를 만들 때 쓴다."""
    folder = results_root() / job_id
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "linked_events.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for ev in events:
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
    manifest = {"job_id": job_id, "video_id": video_id, "linked_events_enabled": True,
                "linked_events_count": len(events), "linked_events_file": "linked_events.jsonl",
                **(extra_manifest or {})}
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return folder
