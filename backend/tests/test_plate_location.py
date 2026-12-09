"""0.9.2: GPU 워커 v3.4가 details에 넣은 번호판·촬영 위치를 사건 응답에 꺼내 준다.

- plate_text는 확정(CONFIRMED)일 때만, location은 gps·address가 있을 때만 (없으면 null)
- 예전 결과(details 없음)·이상한 값도 오류 없이 null
- /videos/{id}/events, /events, /events/{id}, /admin/events 모두 같은 값
"""
import copy
import json
from pathlib import Path

from app.analyzer import event_extras
from app.config import settings
from app.gpu_dispatch.result_schema import canonical_result
from tests.conftest import API, wait_done

BACKEND = Path(__file__).resolve().parent.parent
EXAMPLE = json.loads((BACKEND.parent / "docs/ai_v3/result_example_v5.json").read_text(encoding="utf-8"))

# 워커 v3.4 (AI_patch/seungho_bridge.py) 가 details에 넣는 모양 그대로
GPS_OK = {"status": "ok", "latitude": 37.47236, "longitude": 127.12216,
          "evidence": {"reader": "261201-hud-glyphs-v1", "agreeing_frames": 5}}
ADDR_JIBUN = {"provider": "geocoder_kr_demo_parcel", "position_reference": "dashcam_gps", "road_address": None,
              "jibun_address": "서울특별시 송파구 장지동 704-3", "status": "ok"}
V34_CONFIRMED = {
    "plate_text": "12가3456",
    "plate_evidence": {"status": "CONFIRMED", "confidence": 0.9075, "evidence_count": 49, "reasons": []},
    "gps": GPS_OK, "address": ADDR_JIBUN,
    "position_reference": "dashcam_at_event_time", "incident_location_verified": False,
}
V34_UNKNOWN = {
    "plate_text": None,
    "plate_evidence": {"status": "UNKNOWN", "confidence": None, "evidence_count": 0,
                       "reasons": ["event_vehicle_not_confirmed_moving_on_road"]},
    "gps": {"status": "gps_unreadable", "evidence": {}},
    "address": {"status": "gps_unreadable", "provider": "offline", "road_address": None, "jibun_address": None},
    "position_reference": "dashcam_at_event_time", "incident_location_verified": False,
}


def test_confirmed_plate_and_location():
    raw = {"details": V34_CONFIRMED}
    assert event_extras.plate(raw) == {"plate_text": "12가3456", "plate_status": "CONFIRMED"}
    assert event_extras.location(raw) == {
        "latitude": 37.47236, "longitude": 127.12216, "address": "서울특별시 송파구 장지동 704-3",
        "road_address": None, "jibun_address": "서울특별시 송파구 장지동 704-3", "gps_status": "ok",
        "address_status": "ok", "position_reference": "dashcam_at_event_time", "verified": False}


def test_road_address_preferred():
    raw = {"details": dict(V34_CONFIRMED, address=dict(ADDR_JIBUN, road_address="서울특별시 송파구 송파대로 1"))}
    loc = event_extras.location(raw)
    assert loc["address"] == "서울특별시 송파구 송파대로 1" and loc["jibun_address"] == "서울특별시 송파구 장지동 704-3"


def test_unknown_plate_and_unreadable_gps():
    raw = {"details": V34_UNKNOWN}
    assert event_extras.plate(raw) == {"plate_text": None, "plate_status": "UNKNOWN"}
    loc = event_extras.location(raw)
    assert loc["latitude"] is None and loc["longitude"] is None and loc["address"] is None
    assert loc["gps_status"] == "gps_unreadable" and loc["verified"] is False


def test_old_results_and_bad_values_are_null():
    for raw in (None, {}, {"details": {}}, {"details": None}, {"details": []}, {"details": {"plate_text": 5}}):
        assert event_extras.plate(raw) == {"plate_text": None, "plate_status": None}
        assert event_extras.location(raw) is None
    # 확정이 아닌데 번호가 오면 버린다. 범위 밖·NaN·한쪽만 있는 좌표도 버린다
    bad = {"details": {"plate_text": "12가3456", "plate_evidence": {"status": "UNKNOWN"},
                       "gps": {"status": "ok", "latitude": 91.0, "longitude": 127.0},
                       "address": {"status": "ok", "road_address": "  ", "jibun_address": "x" * 500}}}
    assert event_extras.plate(bad)["plate_text"] is None
    loc = event_extras.location(bad)
    assert (loc["latitude"], loc["longitude"], loc["address"]) == (None, None, None)
    for lat in (float("nan"), "37.4", True, None):
        loc = event_extras.location({"details": {"gps": {"latitude": lat, "longitude": 127.0}}})
        assert loc["latitude"] is None and loc["longitude"] is None
    # 3번 API로 넣은 JSON처럼 최상위에 있어도 읽는다
    top = {"plate_text": "12가3456", "gps": GPS_OK}
    assert event_extras.plate(top)["plate_text"] == "12가3456"
    assert event_extras.location(top)["latitude"] == 37.47236


def test_worker_result_with_v34_details_accepted():
    result = copy.deepcopy(EXAMPLE)
    result["events"][0]["details"].update(V34_CONFIRMED)
    result["events"][1]["details"].update(V34_UNKNOWN)
    assert canonical_result(result, result["video_id"], result["source_sha256"])


def test_event_responses(client, make_user, sample_mp4, monkeypatch):
    h, user, password = make_user()
    r = client.post(f"{API}/videos", headers=h, files={"file": ("a.mp4", sample_mp4, "video/mp4")})
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    wait_done(client, h, vid)
    base = {"kind": "solid_line_candidate", "type": "SOLID_LINE_LANE_CHANGE", "status": "SUSPECTED",
            "reason": "crossed_solid_white_line"}
    events = [
        dict(base, track_id="901", start_sec=0.5, end_sec=0.8, details=dict(V34_CONFIRMED)),
        dict(base, track_id="902", start_sec=1.0, end_sec=1.3, details=dict(V34_UNKNOWN)),
        dict(base, track_id="903", start_sec=1.5, end_sec=1.8),  # 예전 결과 (details 없음)
    ]
    r = client.post(f"{API}/videos/{vid}/events", headers=h, json={"source": "model", "events": events})
    assert r.status_code == 202, r.text
    wait_done(client, h, vid)

    items = {e["track_id"]: e for e in client.get(f"{API}/videos/{vid}/events", headers=h).json()}
    assert items["901"]["plate_text"] == "12가3456" and items["901"]["plate_status"] == "CONFIRMED"
    loc = items["901"]["location"]
    assert loc["address"] == "서울특별시 송파구 장지동 704-3" and loc["latitude"] == 37.47236 and loc["verified"] is False
    assert items["902"]["plate_text"] is None and items["902"]["plate_status"] == "UNKNOWN"
    assert items["902"]["location"]["gps_status"] == "gps_unreadable" and items["902"]["location"]["address"] is None
    assert items["903"]["plate_text"] is None and items["903"]["plate_status"] is None
    assert items["903"]["location"] is None

    page = client.get(f"{API}/events", headers=h, params={"limit": 50}).json()
    assert {e["track_id"]: e["plate_text"] for e in page["items"]}["901"] == "12가3456"
    detail = client.get(f"{API}/events/{items['901']['id']}", headers=h).json()
    assert detail["location"] == loc and detail["raw"]["details"]["plate_evidence"]["evidence_count"] == 49

    monkeypatch.setattr(settings, "admin_emails", user["email"])
    h_admin = {"Authorization": "Bearer " + client.post(
        f"{API}/auth/login", json={"email": user["email"], "password": password}).json()["access_token"]}
    admin = client.get(f"{API}/admin/events", headers=h_admin, params={"user_id": user["user_id"]}).json()
    by_track = {e["track_id"]: e for e in admin["items"]}
    assert by_track["901"]["plate_text"] == "12가3456" and by_track["901"]["location"]["address"]
