"""방향지시등 관측 저장·조회.

GPU 워커가 보낸 dororok.turn_signal_observations.v1 JSON을 검사해 창(window)마다 1행으로 저장한다.
검사 규칙은 AI 담당 전달본 result_store.py의 validate()와 같다.

- 저장 전에 라우터(gpu_turn_signals.py)가 작업 임대(lease)와 업로드 소유권을 확인한다.
- 같은 키를 같은 값으로 다시 보내면 그대로 둔다 (멱등). 같은 키에 다른 값이면 Conflict → 409.
  한 요청 안의 창 하나라도 충돌하면 그 요청 전체를 저장하지 않는다.
- INACTIVE를 포함해 어떤 값도 events(위반 의심)로 옮기지 않는다.
"""
import math
import re

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import TurnSignalFailure, TurnSignalObservation, Video
from app.models.turn_signal import (DEFAULT_MODEL_VERSION, FAILURE_CODES, MODEL_VERSIONS, TURN_SIGNAL_SCHEMA,
                                    TURN_SIGNALS)

TOP_KEYS = {"schema", "video_id", "source_sha256", "scene_id", "track_id", "model_version",
            "window_sec", "hop_sec", "windows"}
WINDOW_KEYS = {"start_sec", "end_sec", "samples", "visible", "turn_signal", "reason"}
FAILURE_KEYS = {"scene_id", "track_id", "model_version", "code"}
VALUE_FIELDS = ("turn_signal", "reason", "samples", "visible")


class Invalid(ValueError):
    """형식이 맞지 않음 → 422. args[0]은 사유 코드."""


class Mismatch(ValueError):
    """임대한 업로드(video_id/source_sha256)와 다름 → 422 upload_mismatch."""


class Conflict(Exception):
    """같은 키에 다른 값 → 409."""


def _require(ok, code="invalid_observation"):
    if not ok:
        raise Invalid(code)


def _finite(v) -> bool:
    return type(v) in (int, float) and math.isfinite(v)


def _micro(v) -> bool:
    return math.isclose(v * 1e6, round(v * 1e6), abs_tol=0.01, rel_tol=0)


def _scene_track(scene, track) -> None:
    _require(type(scene) is int and scene > 0 and isinstance(track, str) and len(track) <= 64
             and re.fullmatch(rf"s{scene}-t(0|[1-9]\d*)", track) is not None, "invalid_scene_or_track")


def validate(result, *, video_id: str, source_sha256: str, duration: float) -> None:
    """result_store.validate()와 같은 규칙. 통과하지 못하면 Invalid / Mismatch."""
    _require(isinstance(result, dict) and set(result) == TOP_KEYS, "invalid_keys")
    _require(result["schema"] == TURN_SIGNAL_SCHEMA, "invalid_schema")
    if result["video_id"] != video_id or result["source_sha256"] != source_sha256:
        raise Mismatch("upload_mismatch")
    _require(re.fullmatch("[a-f0-9]{64}", source_sha256) is not None and _finite(duration) and duration > 0,
             "duration_unknown")
    _scene_track(result["scene_id"], result["track_id"])
    _require(result["model_version"] in MODEL_VERSIONS, "invalid_model_version")
    _require(result["window_sec"] == 4 and result["hop_sec"] == 1, "invalid_window")
    ws = result["windows"]
    _require(isinstance(ws, list) and 0 < len(ws) <= math.ceil(duration) + 1, "invalid_window_count")
    previous = -1
    for w in ws:
        _require(isinstance(w, dict) and set(w) == WINDOW_KEYS, "invalid_window_keys")
        s, e = w["start_sec"], w["end_sec"]
        _require(_finite(s) and _finite(e) and s >= 0 and previous < s < e and e - s <= 4.00001
                 and _micro(s) and _micro(e), "invalid_window_range")
        _require(e <= duration + .002, "window_beyond_video")
        _require(w["turn_signal"] in TURN_SIGNALS, "invalid_turn_signal")
        _require(isinstance(w["reason"], str) and re.fullmatch(r"[a-z0-9_]{1,128}", w["reason"]) is not None,
                 "invalid_reason")
        _require(type(w["samples"]) is int and type(w["visible"]) is int
                 and 0 <= w["visible"] <= w["samples"] <= 62, "invalid_samples")
        _require(w["turn_signal"] == "UNKNOWN" or (e - s >= 3.99999 and w["visible"] > 0), "invalid_decision")
        previous = s


def save_observations(db: Session, video: Video, job_id: str, source_sha256: str, duration: float,
                      result: dict) -> dict:
    """검사 후 창마다 저장. 돌려주는 값: {"window_count", "inserted", "unchanged"}."""
    validate(result, video_id=video.id, source_sha256=source_sha256, duration=duration)
    for attempt in range(2):  # 같은 결과가 동시에 두 번 와서 유일 키가 겹치면 한 번 더 비교
        try:
            return _save(db, video, job_id, source_sha256, result)
        except IntegrityError:
            db.rollback()
            if attempt:
                raise Conflict("observation_conflict") from None
    raise AssertionError("unreachable")


def _save(db: Session, video: Video, job_id: str, sha: str, result: dict) -> dict:
    scene, track, model = result["scene_id"], result["track_id"], result["model_version"]
    inserted = unchanged = 0
    try:
        for w in result["windows"]:
            start_us, end_us = round(w["start_sec"] * 1e6), round(w["end_sec"] * 1e6)
            row = (db.query(TurnSignalObservation)
                   .filter_by(video_id=video.id, source_sha256=sha, scene_id=scene, track_id=track,
                              model_version=model, start_us=start_us, end_us=end_us).first())
            if row is not None:
                if tuple(getattr(row, f) for f in VALUE_FIELDS) != tuple(w[f] for f in VALUE_FIELDS):
                    raise Conflict("observation_conflict")
                unchanged += 1
                continue
            db.add(TurnSignalObservation(
                video_id=video.id, job_id=job_id, source_sha256=sha, scene_id=scene, track_id=track,
                model_version=model, start_us=start_us, end_us=end_us,
                start_sec=start_us / 1e6, end_sec=end_us / 1e6, **{f: w[f] for f in VALUE_FIELDS}))
            db.flush()
            inserted += 1
        db.commit()
    except Conflict:
        db.rollback()
        raise
    return {"window_count": len(result["windows"]), "inserted": inserted, "unchanged": unchanged}


def record_failure(db: Session, video: Video, job_id: str, body) -> dict:
    """워커 작업 오류 기록. 관측 행은 만들지 않는다. 같은 차량·모델이면 마지막 코드로 갱신."""
    _require(isinstance(body, dict) and set(body) == FAILURE_KEYS, "invalid_keys")
    _scene_track(body["scene_id"], body["track_id"])
    _require(body["model_version"] in MODEL_VERSIONS, "invalid_model_version")
    _require(body["code"] in FAILURE_CODES, "invalid_failure_code")
    key = dict(video_id=video.id, scene_id=body["scene_id"], track_id=body["track_id"],
               model_version=body["model_version"])
    for attempt in range(2):
        row = db.query(TurnSignalFailure).filter_by(**key).first()
        if row is None:
            db.add(TurnSignalFailure(**key, job_id=job_id, code=body["code"]))
        else:
            row.code, row.job_id = body["code"], job_id
        try:
            db.commit()
            break
        except IntegrityError:
            db.rollback()
            if attempt:
                raise
    return {"state": "failed", "code": body["code"]}


# ---------- 앱 조회 ----------

TURN_SIGNAL_LABELS = {
    "LEFT_ACTIVE": "좌측 점멸",
    "RIGHT_ACTIVE": "우측 점멸",
    "HAZARD_ACTIVE": "비상등 점멸",
    "INACTIVE": "관측 구간 미점멸",
    "UNKNOWN": "판정 불가",
}
REASON_LABELS = {
    "no_matching_track": "대상 차량을 찾지 못함",
    "no_tracking_samples": "이 구간에 차량 추적 정보가 없음",
    "requested_range_shorter_than_four_seconds": "구간이 4초보다 짧아 판정할 수 없음",
}
FAILURE_LABELS = {
    "source_mismatch": "원본 영상이 서버의 영상과 달라 분석하지 않음",
    "input_missing": "분석에 필요한 입력 파일이 없음",
    "incomplete_frames": "영상 프레임 정보가 불완전함",
    "metadata_mismatch": "해상도·시간 정보가 원본과 맞지 않음",
    "model_load_failed": "분석 모델을 불러오지 못함",
    "analysis_failed": "방향지시등 분석 중 오류",
}


def for_video(db: Session, video: Video, model_version: str = DEFAULT_MODEL_VERSION) -> dict:
    obs = (db.query(TurnSignalObservation)
           .filter_by(video_id=video.id, model_version=model_version)
           .order_by(TurnSignalObservation.scene_id, TurnSignalObservation.track_id,
                     TurnSignalObservation.start_us, TurnSignalObservation.end_us).all())
    fails = db.query(TurnSignalFailure).filter_by(video_id=video.id, model_version=model_version).all()
    tracks: dict[tuple, dict] = {}

    def track(scene, tid):
        return tracks.setdefault((scene, tid), {"scene_id": scene, "track_id": tid, "state": "observed",
                                                "windows": [], "failure": None})

    for o in obs:
        track(o.scene_id, o.track_id)["windows"].append({
            "start_sec": o.start_sec, "end_sec": o.end_sec,
            "turn_signal": o.turn_signal, "turn_signal_label": TURN_SIGNAL_LABELS.get(o.turn_signal, o.turn_signal),
            "reason": o.reason, "reason_label": REASON_LABELS.get(o.reason),
            "samples": o.samples, "visible": o.visible,
        })
    for f in fails:
        t = track(f.scene_id, f.track_id)
        t["failure"] = {"code": f.code, "label": FAILURE_LABELS.get(f.code, f.code), "failed_at": f.updated_at}
        if not t["windows"]:
            t["state"] = "failed"
    items = sorted(tracks.values(), key=lambda t: (t["scene_id"], t["track_id"]))
    observed = sum(t["state"] == "observed" for t in items)
    failed = len(items) - observed
    state = "none" if not items else "failed" if not observed else "partial" if failed else "observed"
    return {"video_id": video.id, "model_version": model_version, "state": state,
            "track_count": len(items), "window_count": len(obs), "failed_track_count": failed,
            "tracks": items}
