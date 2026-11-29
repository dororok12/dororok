"""1분 블랙박스 영상 3개(A→B→C)로 경계 사건 클립 테스트.

- 파일명 OWD_날짜_시각_F.mp4 → recorded_at, _R(후방)은 업로드 시작 때 400
- 사건 앞뒤 30초가 영상 경계를 넘으면 앞·뒤 영상을 이어 붙여 자른다 (같은 회원 영상만)
- 앞·뒤 영상이 아직 없으면 clip_status=waiting, 올라오면 자르고, 마감(CLIP_WAIT_SEC)이 지나면 있는 만큼만
- 클립 안 사건 위치 clip_offset_sec

영상 색으로 이어 붙인 순서를 확인한다: A=빨강, B=초록, C=파랑 (각 60초).
"""
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import settings
from app.services import clip_plan, recording
from tests.conftest import API, _TMP

MOCK_START, MOCK_END = 16.566667, 16.833333  # mock 분석기가 만드는 사건 시각 (60초 영상 기준)
NAMES = {"A": "OWD_20261125_124016_F.mp4", "B": "OWD_20261125_124116_F.mp4", "C": "OWD_20261125_124216_F.mp4"}
COLORS = {"A": "red", "B": "green", "C": "blue"}


# ---------- 파일명·구간 계산 (DB 없이) ----------

def test_filename_parsing():
    assert recording.recorded_at("OWD_20261125_124116_F.mp4").isoformat() == "2026-11-25T12:41:16"
    assert recording.recorded_at("owd_20261125_124116_f.MP4").isoformat() == "2026-11-25T12:41:16"
    assert recording.recorded_at(r"C:\\DCIM\\OWD_20261125_124116_F.mp4") is not None
    assert recording.recorded_at("OWD_20261125_124116_R.mp4") is None
    assert recording.recorded_at("20261127_0930.mp4") is None
    assert recording.recorded_at("OWD_20261399_124116_F.mp4") is None  # 없는 날짜
    assert recording.is_rear("OWD_20261125_124116_R.mp4") and recording.is_rear("x_r.mp4")
    assert not recording.is_rear("OWD_20261125_124116_F.mp4") and not recording.is_rear("CAR.mp4")


def _v(name, dur):
    return SimpleNamespace(id=name, duration_sec=dur)


def test_plan_spans_three_videos():
    a, b, c = _v("A", 60.0), _v("B", 60.0), _v("C", 60.0)
    p = clip_plan.plan(b, 30.0, 30.5, [a], [c], padding=65)
    assert (p.start, p.end) == (-35.0, 95.5) and not p.missing
    assert [(v.id, s, e) for v, s, e in p.pieces] == [("A", 25.0, 60.0), ("B", 0.0, 60.0), ("C", 0.0, 35.5)]
    # 앞뒤 영상이 없으면 있는 만큼 + 빠졌다고 표시
    p = clip_plan.plan(b, 10.0, 10.0, [], [], padding=30)
    assert (p.start, p.end, p.missing_prev, p.missing_next) == (0.0, 40.0, True, False)
    p = clip_plan.plan(b, 50.0, 51.0, [], [], padding=30)
    assert (p.start, p.end, p.missing_prev, p.missing_next) == (20.0, 60.0, False, True)
    # 경계를 안 넘으면 이 영상만
    p = clip_plan.plan(b, 30.0, 30.0, [a], [c], padding=30)
    assert [(v.id, s, e) for v, s, e in p.pieces] == [("B", 0.0, 60.0)]


# ---------- 업로드부터 클립까지 ----------

def _make_mp4(color: str) -> bytes:
    path = _TMP / f"{color}.mp4"
    if not path.exists():
        subprocess.run([settings.ffmpeg_path, "-y", "-v", "error",
                        "-f", "lavfi", "-i", f"color=c={color}:s=160x120:r=10:d=60",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=60",
                        "-pix_fmt", "yuv420p", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                        str(path)], check=True, capture_output=True)
    return path.read_bytes()


@pytest.fixture(scope="module")
def videos(sample_mp4):  # sample_mp4: ffmpeg가 없으면 건너뜀
    return {k: _make_mp4(c) for k, c in COLORS.items()}


def _color_at(clip: Path, t: float) -> str:
    rgb = subprocess.run([settings.ffmpeg_path, "-v", "error", "-ss", f"{t}", "-i", str(clip), "-frames:v", "1",
                          "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    return ("red", "green", "blue")[max(range(3), key=lambda i: rgb[i])]


def _clip_duration(clip: Path) -> float:
    from app.services import media
    return media.probe_duration(clip)


def _upload(client, headers, name, data):
    return client.post(f"{API}/videos", headers=headers, files={"file": (name, data, "video/mp4")})


def _chunk_upload(client, headers, name, data):
    up = client.post(f"{API}/uploads", headers=headers, json={"filename": name, "total_size": len(data)}).json()
    size = up["chunk_size"]
    for i in range(up["total_chunks"]):
        r = client.put(f"{API}/uploads/{up['upload_id']}/chunks/{i}",
                       headers={**headers, "Content-Type": "application/octet-stream"},
                       content=data[i * size:(i + 1) * size])
        assert r.status_code == 200, r.text
    r = client.post(f"{API}/uploads/{up['upload_id']}/complete", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _wait(client, headers, vid, cond, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        v = client.get(f"{API}/videos/{vid}", headers=headers).json()
        evs = client.get(f"{API}/videos/{vid}/events", headers=headers).json()
        if cond(v, evs):
            return v, evs
        time.sleep(0.2)
    raise AssertionError(f"조건을 만족하지 못함: {v} {evs}")


def _expire_wait(video_id):
    """CLIP_WAIT_SEC가 다 지난 것으로 만든다."""
    from datetime import datetime, timedelta

    from app.db import SessionLocal
    from app.models import Event
    db = SessionLocal()
    try:
        for e in db.query(Event).filter(Event.video_id == video_id).all():
            e.clip_wait_until = datetime.now() - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()


def _waiting(v, evs):
    return v["status"] == "processing" and evs and all(e["clip_status"] == "waiting" for e in evs)


def _done(v, evs):
    return v["status"] == "done" and evs and all(e["clip_status"] == "done" for e in evs)


def _clip_file(client, headers, event) -> Path:
    detail = client.get(f"{API}/events/{event['id']}", headers=headers)
    assert detail.status_code == 200
    r = client.get(event["clip_url"])
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    path = _TMP / f"clip_{event['id']}.mp4"
    path.write_bytes(r.content)
    return path


def test_rear_camera_rejected_at_upload_start(client, make_user, sample_mp4):
    headers, _, _ = make_user()
    r = client.post(f"{API}/uploads", headers=headers,
                    json={"filename": "OWD_20261125_124116_R.mp4", "total_size": 1000})
    assert r.status_code == 400 and r.json()["detail"] == recording.REAR_REJECT_MESSAGE
    r = _upload(client, headers, "OWD_20261125_124116_R.mp4", sample_mp4)
    assert r.status_code == 400 and "_F" in r.json()["detail"]
    assert client.get(f"{API}/videos", headers=headers).json() == []
    # 파일명 형식이 다르면 받아서 단독으로 처리 (recorded_at 없음, 기다리지 않음)
    r = _upload(client, headers, "my_drive.mp4", sample_mp4)
    assert r.status_code == 201 and r.json()["recorded_at"] is None
    v, evs = _wait(client, headers, r.json()["id"], _done)
    assert evs[0]["recorded_at"] is None and evs[0]["occurred_at"] is None and evs[0]["clip_sources"][0]["from_sec"] == 0


def test_boundary_events_across_three_one_minute_videos(client, make_user, videos, monkeypatch):
    monkeypatch.setattr(settings, "clip_wait_sec", 120)
    monkeypatch.setattr(settings, "clip_padding_sec", 30.0)
    headers, _, _ = make_user()
    other, _, _ = make_user()

    # 다른 회원의 A 시각 영상은 이어 붙이지 않는다
    other_a = _upload(client, other, NAMES["A"], videos["A"]).json()["id"]

    # 1) B 먼저: 사건(16.6초)의 앞 30초에 A가 필요한데 아직 없음 → waiting, 영상은 processing
    rb = _upload(client, headers, NAMES["B"], videos["B"])
    assert rb.status_code == 201, rb.text
    b = rb.json()["id"]
    assert rb.json()["recorded_at"] == "2026-11-25T12:41:16"
    _, evs = _wait(client, headers, b, _waiting)
    assert evs[0]["clip_url"] is None
    assert client.get(f"{API}/videos/{b}", headers=headers).json()["clips_waiting"] == 1
    time.sleep(1.0)  # 남의 A가 있어도 계속 기다린다
    assert _waiting(*_wait(client, headers, b, lambda v, e: True))

    # 2) A 올림(조각 업로드) → B 클립이 A 끝 13.4초 + B 앞 46.8초로 만들어진다
    a = _chunk_upload(client, headers, NAMES["A"], videos["A"])["id"]
    _, evs = _wait(client, headers, b, _done)
    ev = evs[0]
    assert ev["occurred_at"].startswith("2026-11-25T12:41:32.5")
    assert ev["clip_start_sec"] == pytest.approx(MOCK_START - 30, abs=0.01)
    assert ev["clip_end_sec"] == pytest.approx(MOCK_END + 30, abs=0.01)
    assert ev["clip_offset_sec"] == ev["event_offset_in_clip_sec"] == pytest.approx(30.0, abs=0.01)
    assert [s["video_id"] for s in ev["clip_sources"]] == [a, b]
    clip = _clip_file(client, headers, ev)
    assert _clip_duration(clip) == pytest.approx(60.27, abs=0.3)
    assert _color_at(clip, 5) == "red" and _color_at(clip, 20) == "green" and _color_at(clip, 55) == "green"

    # A의 사건은 A 앞 영상(12:39:16)을 기다린다. 그동안 A의 재료인 B는 지울 수 없다
    _wait(client, headers, a, _waiting)
    r = client.delete(f"{API}/videos/{b}", headers=headers)
    assert r.status_code == 409 and "앞뒤 영상" in r.json()["detail"]

    # 3) C 올림: C 사건은 앞 영상 B가 이미 있어 바로 done (B 끝 + C 앞)
    c = _upload(client, headers, NAMES["C"], videos["C"]).json()["id"]
    _, evs = _wait(client, headers, c, _done)
    clip = _clip_file(client, headers, evs[0])
    assert [s["video_id"] for s in evs[0]["clip_sources"]] == [b, c]
    assert _color_at(clip, 5) == "green" and _color_at(clip, 40) == "blue"

    # 4) B 끝쪽 사건(50초) → B 뒤 40초 + C 앞 20초
    body = {"events": [{"kind": "red_light_review", "type": "RED_LIGHT", "status": "SUSPECTED",
                        "start_sec": 50.0, "end_sec": 50.2, "scene_id": 9, "track_id": "t-end"}]}
    assert client.post(f"{API}/videos/{b}/events", headers=headers, json=body).status_code == 202
    _, evs = _wait(client, headers, b, _done)
    ev = next(e for e in evs if e["track_id"] == "t-end")
    assert (ev["clip_start_sec"], ev["clip_end_sec"]) == (20.0, 80.2)
    assert ev["clip_offset_sec"] == 30.0 and ev["clip_duration_sec"] == pytest.approx(60.2)
    assert [(s["video_id"], s["from_sec"], s["to_sec"]) for s in ev["clip_sources"]] == [(b, 20.0, 60.0), (c, 0.0, 20.2)]
    clip = _clip_file(client, headers, ev)
    assert _clip_duration(clip) == pytest.approx(60.2, abs=0.3)
    assert _color_at(clip, 10) == "green" and _color_at(clip, 35) == "green" and _color_at(clip, 50) == "blue"

    # 5) 앞뒤 길이를 65초로 늘리면 A·B·C 세 영상에 걸친다
    monkeypatch.setattr(settings, "clip_padding_sec", 65.0)
    body["events"][0].update(start_sec=30.0, end_sec=30.5, track_id="t-all")
    assert client.post(f"{API}/videos/{b}/events", headers=headers, json=body).status_code == 202
    _, evs = _wait(client, headers, b, _done)
    ev = next(e for e in evs if e["track_id"] == "t-all")
    assert [s["video_id"] for s in ev["clip_sources"]] == [a, b, c]
    assert (ev["clip_start_sec"], ev["clip_end_sec"], ev["clip_offset_sec"]) == (-35.0, 95.5, 65.0)
    clip = _clip_file(client, headers, ev)
    assert _clip_duration(clip) == pytest.approx(130.5, abs=0.3)
    assert [_color_at(clip, t) for t in (5, 50, 120)] == ["red", "green", "blue"]
    monkeypatch.setattr(settings, "clip_padding_sec", 30.0)

    # 6) A 앞 영상을 조각 업로드 중이면 마감이 지나도 기다리고, 업로드를 취소하면 A만으로 자른다
    up = client.post(f"{API}/uploads", headers=headers,
                     json={"filename": "OWD_20261125_123916_F.mp4", "total_size": 1000}).json()
    _expire_wait(a)
    time.sleep(1.0)
    assert _waiting(*_wait(client, headers, a, lambda v, e: True))
    assert client.delete(f"{API}/uploads/{up['upload_id']}", headers=headers).status_code == 204
    _, evs = _wait(client, headers, a, _done)
    ev = evs[0]
    assert ev["clip_start_sec"] == 0.0 and ev["clip_offset_sec"] == pytest.approx(MOCK_START, abs=0.01)
    assert [s["video_id"] for s in ev["clip_sources"]] == [a]
    assert _color_at(_clip_file(client, headers, ev), 1) == "red"

    # 다른 회원 영상도 마감 뒤 혼자 잘림, 끝나면 B를 지울 수 있다
    _expire_wait(other_a)
    _wait(client, other, other_a, _done)
    assert client.delete(f"{API}/videos/{b}", headers=headers).status_code == 204
