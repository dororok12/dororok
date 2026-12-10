"""로그인 필수 + 회원별 데이터 분리 + 클립 서명 주소 테스트 (mock 분석기, 실제 ffmpeg로 클립 생성)."""
import time

import pytest

from app.config import settings
from app.security import sign_clip, verify_clip_sig
from tests.conftest import API, wait_done


def _upload(client, headers, mp4, external_id=None):
    data = {"external_id": external_id} if external_id else None
    return client.post(f"{API}/videos", headers=headers, files={"file": ("a.mp4", mp4, "video/mp4")}, data=data)


@pytest.fixture()
def done_video(client, make_user, sample_mp4):
    """회원 A가 올려서 분석(mock)까지 끝난 영상. (A 머리글, A 정보, 영상, 사건 목록)"""
    headers, user, _ = make_user()
    r = _upload(client, headers, sample_mp4)
    assert r.status_code == 201
    vid = r.json()["id"]
    assert wait_done(client, headers, vid)["status"] == "done"
    events = client.get(f"{API}/videos/{vid}/events", headers=headers).json()
    assert events and events[0]["clip_status"] == "done"
    return headers, user, vid, events


def test_every_route_requires_login(client):
    calls = [
        ("get", "/videos"), ("post", "/videos"), ("get", "/videos/x"), ("post", "/videos/x/analyze"),
        ("post", "/videos/x/clips"), ("delete", "/videos/x"), ("post", "/videos/x/events"), ("get", "/videos/x/events"),
        ("get", "/events/1"), ("post", "/uploads"), ("get", "/uploads/x"), ("put", "/uploads/x/chunks/0"),
        ("post", "/uploads/x/complete"), ("delete", "/uploads/x"),
    ]
    for method, path in calls:
        r = getattr(client, method)(f"{API}{path}")
        assert r.status_code == 401, (method, path, r.status_code)
        assert isinstance(r.json()["detail"], str)


def test_other_users_data_is_404(client, make_user, done_video):
    headers_a, _, vid, events = done_video
    headers_b, _, _ = make_user()
    eid = events[0]["id"]
    assert client.get(f"{API}/videos", headers=headers_b).json() == []
    assert [v["id"] for v in client.get(f"{API}/videos", headers=headers_a).json()] == [vid]
    for method, path in [("get", f"/videos/{vid}"), ("get", f"/videos/{vid}/events"), ("post", f"/videos/{vid}/analyze"),
                         ("post", f"/videos/{vid}/clips"), ("delete", f"/videos/{vid}"), ("get", f"/events/{eid}")]:
        assert getattr(client, method)(f"{API}{path}", headers=headers_b).status_code == 404, path
    # 남의 토큰으로는 클립도 못 본다 (서명 없이)
    assert client.get(f"{API}/events/{eid}/clip", headers=headers_b).status_code == 404
    # 주인은 그대로 접근 가능
    assert client.get(f"{API}/events/{eid}", headers=headers_a).status_code == 200


def test_clip_url_is_signed_and_accepts_sig_or_owner_bearer(client, make_user, done_video):
    headers_a, _, _, events = done_video
    eid, url = events[0]["id"], events[0]["clip_url"]
    assert url.startswith(f"http://testserver{API}/events/{eid}/clip?sig=")
    sig = url.split("?sig=")[1]
    path = f"{API}/events/{eid}/clip"

    r = client.get(path, params={"sig": sig}, headers={"Range": "bytes=0-1023"})  # <video src>처럼 로그인 머리글 없이
    assert r.status_code == 206 and r.headers["content-type"] == "video/mp4"
    assert client.get(path, headers=headers_a).status_code == 200  # 주인의 Bearer
    assert client.get(path).status_code == 401  # 서명도 토큰도 없음
    exp, mac = sig.split(".")
    assert client.get(path, params={"sig": f"{exp}.{'0' * len(mac)}"}).status_code == 401  # 서명 변조
    assert client.get(path, params={"sig": f"{int(exp) + 999}.{mac}"}).status_code == 401  # 만료 시각 변조
    assert client.get(f"{API}/events/{eid + 1}/clip", params={"sig": sig}).status_code == 401  # 다른 사건에 재사용
    headers_b, _, _ = make_user()
    assert client.get(path, headers=headers_b).status_code == 404
    assert client.get(path, headers={"Authorization": "Bearer junk"}).status_code == 401


def test_clip_signature_expires():
    now = time.time()
    sig = sign_clip(7, now=now)
    assert verify_clip_sig(7, sig, now=now + settings.clip_url_ttl_sec - 5)
    assert not verify_clip_sig(7, sig, now=now + settings.clip_url_ttl_sec + 5)
    assert not verify_clip_sig(8, sig, now=now)
    assert settings.clip_url_ttl_sec == 3600


def test_external_id_is_unique_per_user(client, make_user, sample_mp4):
    headers_a, _, _ = make_user()
    headers_b, _, _ = make_user()
    assert _upload(client, headers_a, sample_mp4, "sample01").status_code == 201
    assert _upload(client, headers_a, sample_mp4, "sample01").status_code == 400  # 내 안에서는 중복 불가
    rb = _upload(client, headers_b, sample_mp4, "sample01")  # 다른 사람은 같은 이름 가능
    assert rb.status_code == 201
    ida = client.get(f"{API}/videos/sample01", headers=headers_a).json()["id"]
    idb = client.get(f"{API}/videos/sample01", headers=headers_b).json()["id"]
    assert ida != idb == rb.json()["id"]
    # 남의 UUID로는 조회되지 않는다
    assert client.get(f"{API}/videos/{idb}", headers=headers_a).status_code == 404
    for h, v in ((headers_a, ida), (headers_b, idb)):
        wait_done(client, h, v)


def test_chunk_upload_end_to_end_and_scoping(client, make_user, sample_mp4):
    headers, _, _ = make_user()
    other, _, _ = make_user()
    start = client.post(f"{API}/uploads", headers=headers,
                        json={"filename": "c.mp4", "total_size": len(sample_mp4), "external_id": "chunky"})
    assert start.status_code == 201
    up = start.json()
    uid, size, n = up["upload_id"], up["chunk_size"], up["total_chunks"]
    # 남은 보지도, 올리지도, 완료하지도, 지우지도 못한다
    assert client.get(f"{API}/uploads/{uid}", headers=other).status_code == 404
    first = sample_mp4[:size]
    assert client.put(f"{API}/uploads/{uid}/chunks/0", headers={**other, "Content-Type": "application/octet-stream"},
                      content=first).status_code == 404
    assert client.post(f"{API}/uploads/{uid}/complete", headers=other).status_code == 404
    assert client.delete(f"{API}/uploads/{uid}", headers=other).status_code == 404
    for i in range(n):
        r = client.put(f"{API}/uploads/{uid}/chunks/{i}", headers={**headers, "Content-Type": "application/octet-stream"},
                       content=sample_mp4[i * size:(i + 1) * size])
        assert r.status_code == 200, r.text
    done = client.post(f"{API}/uploads/{uid}/complete", headers=headers)
    assert done.status_code == 200 and done.json()["id"] == uid
    assert client.post(f"{API}/uploads/{uid}/complete", headers=headers).status_code == 200  # 재시도 안전
    assert wait_done(client, headers, uid)["status"] == "done"
    assert client.get(f"{API}/videos/chunky/events", headers=headers).json()
    assert client.get(f"{API}/videos/{uid}", headers=other).status_code == 404


def test_manual_event_registration_blocked_outside_dev(client, done_video, monkeypatch):
    headers, _, vid, _ = done_video
    body = {"events": []}
    monkeypatch.setattr(settings, "app_env", "prod")
    r = client.post(f"{API}/videos/{vid}/events", headers=headers, json=body)
    assert r.status_code == 403 and "개발용" in r.json()["detail"]
    monkeypatch.setattr(settings, "app_env", "local")
    assert client.post(f"{API}/videos/{vid}/events", headers=headers, json=body).status_code == 400  # 열려 있고 입력 검사로 넘어감


def test_delete_own_video(client, done_video):
    headers, _, vid, _ = done_video
    assert client.delete(f"{API}/videos/{vid}", headers=headers).status_code == 204
    assert client.get(f"{API}/videos/{vid}", headers=headers).status_code == 404


def test_clip_range_sends_whole_requested_part_and_frees_db(client, done_video):
    """휴대폰 재생기처럼 큰 Range·여러 번 요청해도 끝까지 오고, 요청마다 DB 연결을 붙잡지 않는다."""
    from app.db import engine
    _, _, _, events = done_video
    eid, url = events[0]["id"], events[0]["clip_url"]
    path, sig = f"{API}/events/{eid}/clip", url.split("?sig=")[1]
    full = client.get(path, params={"sig": sig}).content
    size = len(full)
    assert size > 2048
    r = client.get(path, params={"sig": sig}, headers={"Range": "bytes=1024-"})
    assert r.status_code == 206
    assert r.headers["content-range"] == f"bytes 1024-{size - 1}/{size}"
    assert int(r.headers["content-length"]) == size - 1024 and r.content == full[1024:]
    for _ in range(30):  # 연결 풀(기본 15)보다 많이
        assert client.get(path, params={"sig": sig}, headers={"Range": "bytes=0-"}).status_code == 206
    assert engine.pool.checkedout() == 0
