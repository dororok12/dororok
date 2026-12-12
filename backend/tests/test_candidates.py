"""0.9.0: AI 통합본(traffic_ai_v3 / violation_v5) 위반 후보 7종을 GPU 결과로 받기.

- 기존 v4 적색신호 결과(red_light_review)는 그대로 통과
- 새 후보는 kind별 type·reason·원본 type이 정해져 있고 status는 REVIEW_REQUIRED 또는 SUSPECTED만
- 저장·응답 status는 둘 다 SUSPECTED(위반 의심) (판정 상태를 기존 두 값으로 합침)
- /events, 관리자 /admin/events 에 한국어 라벨과 함께 나오고 type 필터가 된다
"""
import copy
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app.gpu_dispatch.result_schema import CANDIDATE_KINDS, canonical_result
from app.schemas.video import REASON_LABELS, STATUS_LABELS, TYPE_LABELS

BACKEND = Path(__file__).resolve().parent.parent
V4 = json.loads((BACKEND / "tests/fixtures/v4_red_light_result.json").read_text(encoding="utf-8"))
EXAMPLE = json.loads((BACKEND.parent / "docs/ai_v3/result_example_v5.json").read_text(encoding="utf-8"))


def _check(result):
    return canonical_result(result, result["video_id"], result["source_sha256"])


def _rejected(result):
    with pytest.raises(ValueError):
        _check(result)


def test_v4_red_light_result_unchanged():
    assert _check(V4)
    mixed = copy.deepcopy(V4)
    vid = mixed["video_id"]
    extra = copy.deepcopy(EXAMPLE["events"][1])
    extra["video_id"] = vid
    extra["start_sec"], extra["cross_sec"], extra["end_sec"], extra["frame_index"] = 10.0, 10.5, 11.0, 300
    mixed["events"].append(extra)
    assert _check(mixed)  # 기존 적색신호 + 새 후보가 한 결과에 같이 와도 된다


def test_doc_example_covers_every_kind_and_is_valid():
    assert _check(EXAMPLE)
    assert {e["kind"] for e in EXAMPLE["events"]} == set(CANDIDATE_KINDS)


def test_every_code_has_korean_label():
    for typ, _, reasons in CANDIDATE_KINDS.values():
        assert typ in TYPE_LABELS
        assert reasons <= REASON_LABELS.keys()
    assert set(STATUS_LABELS) == {"SUSPECTED", "UNDETERMINED"}  # 검토 필요는 따로 두지 않음
    assert all(len(t) <= 32 for t in TYPE_LABELS)        # events.type VARCHAR(32)
    assert all(len(r) <= 128 for r in REASON_LABELS)     # events.reason VARCHAR(128)


def test_admin_filter_lists_every_type():
    html = (BACKEND / "admin/index.html").read_text(encoding="utf-8")
    for typ, label in TYPE_LABELS.items():
        assert f'<option value="{typ}">{label}</option>' in html
    assert "REVIEW_REQUIRED" not in html


def _mutate(index, **changes):
    r = copy.deepcopy(EXAMPLE)
    for k, v in changes.items():
        if v is KeyError:
            del r["events"][index][k]
        else:
            r["events"][index][k] = v
    return r


@pytest.mark.parametrize("index,changes", [
    (1, {"status": "UNDETERMINED"}),                  # 후보는 REVIEW_REQUIRED/SUSPECTED만
    (1, {"status": "CONFIRMED"}),
    (1, {"type": "RED_LIGHT"}),                       # kind와 type이 안 맞음
    (1, {"reason": "crossed_solid_yellow_line"}),     # 다른 종류의 사유
    (1, {"source_type": "LANE_CHANGE_CANDIDATE"}),
    (1, {"kind": "lane_change_candidate"}),           # 점선 차로 변경은 위반 후보가 아님 → 보내지 않음
    (1, {"cross_sec": 14.0}),                         # start ≤ cross ≤ end 아님
    (1, {"end_sec": 1300.0}),
    (1, {"frame_index": 1800}),                       # frames 밖
    (1, {"bbox": [1, 2, 3]}),
    (1, {"track_id": 215}),                           # 문자열로 보내야 함
    (1, {"scene_id": 0}),
    (1, {"limitations": ["has space"]}),
    (1, {"details": {"blob": "x" * 40_000}}),
    (1, {"details": []}),
    (1, {"extra_field": 1}),
    (1, {"details": KeyError}),
    (1, {"video_id": "other"}),
    (7, {"end_sec": 60.5}),                           # last_frame_time_sec(59.967) 넘음
])
def test_invalid_candidates_rejected(index, changes):
    _rejected(_mutate(index, **changes))


def test_white_crossing_hatch_reason_accepted():
    # GPU 워커 V3.4.8: 백색 실선 후보가 빗금 영역으로 들어가면 region_source=white_crossing_hatch_heuristic
    # -> 안전지대 후보, reason=hatch_pattern_at_white_crossing
    r = _mutate(7, reason="hatch_pattern_at_white_crossing")
    assert _check(r)
    assert "hatch_pattern_at_white_crossing" in REASON_LABELS
    _rejected(_mutate(7, reason="hatch_pattern_at_blue_crossing"))   # 목록에 없는 사유는 여전히 거절
    _rejected(_mutate(1, reason="hatch_pattern_at_white_crossing"))  # 백색 실선 후보의 사유로는 안 됨


def test_suspected_status_also_accepted():
    assert _check(_mutate(1, status="SUSPECTED"))
    assert {e["status"] for e in EXAMPLE["events"]} == {"REVIEW_REQUIRED", "SUSPECTED"}


def test_review_required_stored_as_suspected():
    from app.analyzer.linked_events import to_columns
    assert to_columns(EXAMPLE["events"][1])["status"] == "SUSPECTED"
    assert to_columns(EXAMPLE["events"][5])["status"] == "SUSPECTED"
    assert to_columns(V4["events"][0])["status"] == V4["events"][0]["status"]  # 기존 v4는 그대로


def test_nullable_frame_and_box_only_null_or_valid():
    ok = _mutate(1, frame_index=None, bbox=None)
    assert _check(ok)


SCRIPT = textwrap.dedent('''
    import hashlib, json, os, subprocess, sys, tempfile, time
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp(prefix="dororok-cand-"))
    os.environ.update({"APP_ENV": "local", "DATABASE_URL": f"sqlite:///{tmp / 't.db'}", "STORAGE_DIR": str(tmp / "s"),
        "JWT_SECRET": "j" * 40, "ANALYZER": "real", "DOROROK_WORKER_TOKEN": "w" * 40, "GPU_POLL_SEC": "0.3",
        "PUBLIC_BASE_URL": "http://testserver", "ADMIN_EMAILS": "a@example.com", "SMTP_HOST": ""})
    from fastapi.testclient import TestClient
    from app.main import app
    mp4 = tmp / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=160x120:rate=10", "-pix_fmt", "yuv420p",
                    str(mp4)], check=True, capture_output=True)
    example = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    API = "/api/v1"
    W = {"Authorization": "Bearer " + "w" * 40}
    with TestClient(app) as c:
        assert c.post(f"{API}/auth/signup", json={"name": "a", "email": "a@example.com", "password": "password123"}).status_code == 201
        tok = c.post(f"{API}/auth/login", json={"email": "a@example.com", "password": "password123"}).json()["access_token"]
        H = {"Authorization": f"Bearer {tok}"}
        vid = c.post(f"{API}/videos", headers=H, files={"file": ("a.mp4", mp4.read_bytes(), "video/mp4")}).json()["id"]
        job = None
        for _ in range(50):
            r = c.post("/gpu/jobs/claim", headers={**W, "Content-Type": "application/json"}, content=b"{}")
            if r.status_code == 200:
                job = r.json(); break
            time.sleep(0.2)
        assert job and job["upload_id"] == vid, job
        L = {**W, "X-Lease-Token": job["lease_token"]}
        # 3초 영상(30프레임)에 맞게 예시 후보 8건의 시각을 줄인다
        events = []
        for i, e in enumerate(example["events"]):
            e = dict(e, video_id=vid, start_sec=0.2 * i, cross_sec=0.2 * i + 0.1, end_sec=0.2 * i + 0.3)
            if e["frame_index"] is not None:
                e["frame_index"] = 2 * i
            events.append(e)
        res = {"video_id": vid, "source_sha256": job["sha256"], "frames": 30, "fps": 10, "device": "cuda:0",
               "events": events}
        bad = dict(res, events=[dict(events[0], status="UNDETERMINED")])
        r = c.post(f"/gpu/jobs/{job['job_id']}/result", headers={**L, "Content-Type": "application/json"}, json=bad)
        assert r.status_code == 422, r.text
        r = c.post(f"/gpu/jobs/{job['job_id']}/result", headers={**L, "Content-Type": "application/json"}, json=res)
        assert r.status_code == 200, r.text
        for _ in range(100):
            v = c.get(f"{API}/videos/{vid}", headers=H).json()
            if v["status"] in ("done", "failed"):
                break
            time.sleep(0.3)
        assert v["status"] == "done" and v["event_count"] == 8, v
        page = c.get(f"{API}/events", headers=H, params={"limit": 50}).json()
        assert page["total"] == 8
        by_type = {}
        for it in page["items"]:
            by_type.setdefault(it["type"], []).append(it)
            assert it["status"] == "SUSPECTED" and it["status_label"] == "위반 의심", it
            assert it["type_label"] != it["type"] and it["reason_label"] != it["reason"], it
            assert it["clip_status"] == "done" and it["clip_url"], it
        assert set(by_type) == {"RED_LIGHT", "SOLID_LINE_LANE_CHANGE", "NO_TURN_SIGNAL", "BUS_LANE", "BLUE_LINE_CROSSING",
                                "TAIL_LIGHT_OFF", "YELLOW_LINE_CROSSING", "SAFETY_ZONE"}, by_type
        assert by_type["YELLOW_LINE_CROSSING"][0]["type_label"] == "황색 실선 통과 (중앙선 의심)"
        assert by_type["NO_TURN_SIGNAL"][0]["violation_type"] == "no_turn_signal"
        assert by_type["SAFETY_ZONE"][0]["violation_type"] == "safety_zone"
        # 같은 차량·같은 시각의 실선 차로 변경과 방향지시등 미점멸은 둘 다 남는다 (kind가 달라 중복으로 안 봄)
        assert len(by_type["NO_TURN_SIGNAL"]) == 1 and len(by_type["SOLID_LINE_LANE_CHANGE"]) == 1
        f = c.get(f"{API}/events", headers=H, params={"type": "TAIL_LIGHT_OFF"}).json()
        assert f["total"] == 1 and f["items"][0]["track_id"] == "142", f
        d = c.get(f"{API}/events/{f['items'][0]['id']}", headers=H).json()
        assert d["status"] == "SUSPECTED" and d["raw"]["status"] == "SUSPECTED"  # 예시에서 SUSPECTED로 보낸 건
        assert d["raw"]["details"]["rear_view_verified"] is False and d["raw"]["source_type"] == "TAIL_LIGHT_OFF_SUSPECT"
        # 관리자 사건 탭 필터
        a = c.get(f"{API}/admin/events", headers=H, params={"type": "SAFETY_ZONE", "status": "SUSPECTED"}).json()
        assert a["total"] == 1 and a["items"][0]["type_label"] == "안전지대 진입", a
        stats = c.get(f"{API}/admin/stats", headers=H).json()
        assert stats["events_by_type"]["RED_LIGHT"] == 1 and stats["events_by_type"]["BUS_LANE"] == 1, stats
    print("CANDIDATES_OK")
''')


def test_candidates_end_to_end_through_gpu_queue(sample_mp4):  # sample_mp4: ffmpeg가 없으면 건너뜀
    r = subprocess.run([sys.executable, "-c", SCRIPT, str(BACKEND.parent / "docs/ai_v3/result_example_v5.json")],
                       cwd=BACKEND, capture_output=True, text=True, timeout=180,
                       env={**__import__("os").environ, "PYTHONPATH": str(BACKEND)})
    assert "CANDIDATES_OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
