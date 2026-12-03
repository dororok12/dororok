"""방향지시등 관측 저장·조회 (dororok.turn_signal_observations.v1).

- 서비스: 계약 검사, 같은 값 재전송은 1행 유지, 다른 값은 Conflict, 창 끝이 영상 길이를 넘으면 거절
- 앱 조회: 주인만, 다섯 값·reason·처리 실패 구분, INACTIVE가 사건으로 등록되지 않음
- GPU 워커 경로(ANALYZER=real): 워커 토큰·임대 확인, 업로드/해시 일치, 멱등 저장, 409 — 별도 프로세스
"""
import copy
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app.config import settings
from app.db import SessionLocal
from app.models import Event, TurnSignalObservation, Video
from app.services import turn_signal_service as ts
from tests.conftest import API, wait_done

SHA = "44d33d30f77dddde85fe44a62ff2125ffdb3cc105b81f7ccacb3e4116331a004"
JOB = "a" * 32


def observation(video_id, *, signal="HAZARD_ACTIVE", track="s1-t2", model="indicator_15hz_v3"):
    """examples/result_v3.json 과 같은 모양 (6.4초 영상, 4개 창)."""
    w = lambda s, e, sig=signal: {"start_sec": s, "end_sec": e, "turn_signal": sig,  # noqa: E731
                                  "reason": "learned_synchronized_pulses", "samples": 60, "visible": 60}
    return {"schema": "dororok.turn_signal_observations.v1", "video_id": video_id, "source_sha256": SHA,
            "scene_id": int(track[1:track.index("-")]), "track_id": track, "model_version": model,
            "window_sec": 4.0, "hop_sec": 1.0,
            "windows": [w(0.0, 4.0), w(1.0, 5.0), w(2.0, 6.0), w(2.4, 6.4)]}


@pytest.fixture(scope="module")
def mp4_7s(tmp_path_factory) -> bytes:
    if not shutil.which(settings.ffmpeg_path):
        pytest.skip("ffmpeg 없음")
    path = tmp_path_factory.mktemp("ts") / "v.mp4"
    subprocess.run([settings.ffmpeg_path, "-y", "-f", "lavfi", "-i", "testsrc=duration=7:size=160x120:rate=10",
                    "-pix_fmt", "yuv420p", str(path)], check=True, capture_output=True)
    return path.read_bytes()


@pytest.fixture()
def owned_video(client, make_user, mp4_7s):
    headers, user, _ = make_user()
    r = client.post(f"{API}/videos", headers=headers, files={"file": ("OWD_x.mp4", mp4_7s, "video/mp4")})
    assert r.status_code == 201, r.text
    vid = r.json()["id"]
    wait_done(client, headers, vid)
    return headers, vid


def _save(vid, result, duration=7.0):
    db = SessionLocal()
    try:
        return ts.save_observations(db, db.get(Video, vid), JOB, SHA, duration, result)
    finally:
        db.close()


def _rows(vid):
    db = SessionLocal()
    try:
        return db.query(TurnSignalObservation).filter_by(video_id=vid).count()
    finally:
        db.close()


def test_resend_same_result_keeps_rows_and_conflict_rejected(owned_video):
    _, vid = owned_video
    obs = observation(vid)
    assert _save(vid, obs) == {"window_count": 4, "inserted": 4, "unchanged": 0}
    assert _save(vid, copy.deepcopy(obs)) == {"window_count": 4, "inserted": 0, "unchanged": 4}
    assert _rows(vid) == 4
    # 같은 키(같은 창)에 다른 값 → 충돌, 아무 것도 바뀌지 않음
    changed = copy.deepcopy(obs)
    changed["windows"][3]["turn_signal"] = "LEFT_ACTIVE"
    with pytest.raises(ts.Conflict):
        _save(vid, changed)
    assert _rows(vid) == 4
    # 모델 버전이 다르면 다른 키
    assert _save(vid, observation(vid, model="indicator_fusion_v4"))["inserted"] == 4
    assert _rows(vid) == 8


def test_contract_validation(owned_video):
    _, vid = owned_video
    good = observation(vid)
    with pytest.raises(ts.Mismatch):
        _save(vid, {**good, "source_sha256": "0" * 64})
    with pytest.raises(ts.Mismatch):
        _save(vid, {**good, "video_id": "00000000-0000-0000-0000-000000000000"})
    with pytest.raises(ts.Invalid, match="window_beyond_video"):
        _save(vid, good, duration=6.0)  # 창 끝 6.4초 > 영상 6초
    cases = [
        {**good, "extra": 1},
        {**good, "schema": "dororok.turn_signal_observations.v2"},
        {**good, "track_id": "s2-t2"},  # 장면 번호와 트랙 접두가 다름
        {**good, "model_version": "indicator_x"},
        {**good, "window_sec": 3},
        {**good, "windows": []},
        {**good, "windows": [{**good["windows"][0], "turn_signal": "BLINKING"}]},
        {**good, "windows": [{**good["windows"][0], "visible": 61}]},
        {**good, "windows": [{**good["windows"][0], "end_sec": 2.0}]},  # 4초 미만인데 UNKNOWN이 아님
        {**good, "windows": [good["windows"][1], good["windows"][0]]},  # 시작 순서 거꾸로
    ]
    for bad in cases:
        with pytest.raises(ts.Invalid):
            _save(vid, bad)
    assert _rows(vid) == 0


def test_app_query_owner_only_and_states(client, make_user, owned_video):
    headers, vid = owned_video
    r = client.get(f"{API}/videos/{vid}/turn-signals", headers=headers)
    assert r.status_code == 200 and r.json()["state"] == "none" and r.json()["tracks"] == []

    events_before = client.get(f"{API}/videos/{vid}/events", headers=headers).json()
    inactive = observation(vid, signal="INACTIVE", track="s1-t3")
    short = observation(vid, track="s2-t0")
    short["windows"] = [{"start_sec": 1.0, "end_sec": 1.8, "turn_signal": "UNKNOWN",
                         "reason": "requested_range_shorter_than_four_seconds", "samples": 0, "visible": 0}]
    _save(vid, inactive)
    _save(vid, short)
    db = SessionLocal()
    try:
        ts.record_failure(db, db.get(Video, vid), JOB, {"scene_id": 3, "track_id": "s3-t1",
                                                        "model_version": "indicator_15hz_v3", "code": "source_mismatch"})
        # 같은 차량 실패를 다시 보내도 1건 (마지막 코드)
        ts.record_failure(db, db.get(Video, vid), JOB, {"scene_id": 3, "track_id": "s3-t1",
                                                        "model_version": "indicator_15hz_v3", "code": "incomplete_frames"})
        with pytest.raises(ts.Invalid):
            ts.record_failure(db, db.get(Video, vid), JOB, {"scene_id": 3, "track_id": "s3-t1",
                                                            "model_version": "indicator_15hz_v3", "code": "oops"})
    finally:
        db.close()

    body = client.get(f"{API}/videos/{vid}/turn-signals", headers=headers).json()
    assert body["state"] == "partial" and body["track_count"] == 3 and body["failed_track_count"] == 1
    assert body["window_count"] == 5
    by_track = {t["track_id"]: t for t in body["tracks"]}
    assert [w["turn_signal"] for w in by_track["s1-t3"]["windows"]] == ["INACTIVE"] * 4
    assert by_track["s1-t3"]["windows"][0]["turn_signal_label"] == "관측 구간 미점멸"
    unk = by_track["s2-t0"]["windows"][0]
    assert unk["turn_signal"] == "UNKNOWN" and unk["reason"] == "requested_range_shorter_than_four_seconds"
    assert unk["reason_label"] and unk["start_sec"] == 1.0
    failed = by_track["s3-t1"]
    assert failed["state"] == "failed" and failed["windows"] == [] and failed["failure"]["code"] == "incomplete_frames"
    # v4는 따로 조회
    assert client.get(f"{API}/videos/{vid}/turn-signals?model_version=indicator_fusion_v4",
                      headers=headers).json()["state"] == "none"
    assert client.get(f"{API}/videos/{vid}/turn-signals?model_version=x", headers=headers).status_code == 422

    # INACTIVE를 포함해 아무것도 사건(위반 의심)으로 등록되지 않음
    assert client.get(f"{API}/videos/{vid}/events", headers=headers).json() == events_before
    db = SessionLocal()
    try:
        assert db.query(Event).filter_by(video_id=vid, type="NO_TURN_SIGNAL").count() == 0
    finally:
        db.close()

    # 남의 영상·로그인 없음
    other, _, _ = make_user()
    assert client.get(f"{API}/videos/{vid}/turn-signals", headers=other).status_code == 404
    assert client.get(f"{API}/videos/{vid}/turn-signals").status_code == 401

    # 영상을 지우면 관측도 같이 지워진다
    assert client.delete(f"{API}/videos/{vid}", headers=headers).status_code == 204
    assert _rows(vid) == 0


SCRIPT = textwrap.dedent('''
    import copy, hashlib, os, subprocess, tempfile, time
    from pathlib import Path
    tmp = Path(tempfile.mkdtemp(prefix="dororok-ts-"))
    os.environ.update({"APP_ENV": "local", "DATABASE_URL": f"sqlite:///{tmp / 't.db'}", "STORAGE_DIR": str(tmp / "s"),
        "JWT_SECRET": "j" * 40, "ANALYZER": "real", "DOROROK_WORKER_TOKEN": "w" * 40, "GPU_POLL_SEC": "0.3",
        "PUBLIC_BASE_URL": "http://testserver", "DELETE_SOURCE_AFTER_ANALYSIS": "false"})
    from fastapi.testclient import TestClient
    from app.main import app
    mp4 = tmp / "v.mp4"
    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "testsrc=duration=7:size=160x120:rate=10", "-pix_fmt", "yuv420p",
                    str(mp4)], check=True, capture_output=True)
    API = "/api/v1"
    W = {"Authorization": "Bearer " + "w" * 40}
    def user(c, n):
        email = f"t{n}@example.com"
        assert c.post(f"{API}/auth/signup", json={"name": "t", "email": email, "password": "password123"}).status_code == 201
        return {"Authorization": "Bearer " + c.post(f"{API}/auth/login", json={"email": email, "password": "password123"}).json()["access_token"]}
    with TestClient(app) as c:
        H, H2 = user(c, 1), user(c, 2)
        vid = c.post(f"{API}/videos", headers=H, files={"file": ("a.mp4", mp4.read_bytes(), "video/mp4")}).json()["id"]
        job = None
        for _ in range(50):
            r = c.post("/gpu/jobs/claim", headers={**W, "Content-Type": "application/json"}, content=b"{}")
            if r.status_code == 200:
                job = r.json(); break
            time.sleep(0.2)
        assert job and job["upload_id"] == vid, job
        L = {**W, "X-Lease-Token": job["lease_token"]}
        url = f"/gpu/jobs/{job['job_id']}/turn-signals"
        w = lambda s, e: {"start_sec": s, "end_sec": e, "turn_signal": "LEFT_ACTIVE", "reason": "learned_left_pulses", "samples": 60, "visible": 58}
        obs = {"schema": "dororok.turn_signal_observations.v1", "video_id": vid, "source_sha256": job["sha256"],
               "scene_id": 1, "track_id": "s1-t2", "model_version": "indicator_15hz_v3", "window_sec": 4, "hop_sec": 1,
               "windows": [w(0.0, 4.0), w(1.0, 5.0), w(2.0, 6.0), w(3.0, 7.0)]}

        # 인증: 워커 토큰 없음/앱 토큰 → 401, 임대 토큰 없음/틀림 → 409
        assert c.post(url, json=obs).status_code == 401
        assert c.post(url, headers={**H, "X-Lease-Token": job["lease_token"]}, json=obs).status_code == 401
        assert c.post(url, headers=W, json=obs).status_code == 409
        assert c.post(url, headers={**W, "X-Lease-Token": "nope"}, json=obs).status_code == 409
        assert c.post(f"/gpu/jobs/{'0' * 32}/turn-signals", headers=L, json=obs).status_code == 409
        # 업로드·해시가 임대한 작업과 다르면 422
        r = c.post(url, headers=L, json={**obs, "source_sha256": "0" * 64})
        assert r.status_code == 422 and r.json()["detail"] == "upload_mismatch", r.text
        # 7초 영상인데 창 끝 8초 → 거절
        bad = copy.deepcopy(obs); bad["windows"][-1] = w(4.0, 8.0)
        assert c.post(url, headers=L, json=bad).json()["detail"] == "window_beyond_video"

        # 분석 중(running)에 저장 → 4행, 재전송 → 그대로 4행
        r = c.post(url, headers=L, json=obs)
        assert r.status_code == 200 and r.json()["inserted"] == 4, r.text
        r = c.post(url, headers=L, json=obs)
        assert r.status_code == 200 and r.json()["unchanged"] == 4 and r.json()["inserted"] == 0, r.text
        # 같은 창 다른 값 → 409
        diff = copy.deepcopy(obs); diff["windows"][0]["turn_signal"] = "HAZARD_ACTIVE"
        r = c.post(url, headers=L, json=diff)
        assert r.status_code == 409 and r.json()["detail"] == "observation_conflict", r.text

        # 처리 실패 기록 (관측으로 저장하지 않음)
        f = {"scene_id": 2, "track_id": "s2-t5", "model_version": "indicator_15hz_v3", "code": "metadata_mismatch"}
        assert c.post(url + "/failure", headers=L, json=f).status_code == 200
        assert c.post(url + "/failure", headers=L, json={**f, "code": "bad"}).status_code == 422

        # 기존 적색신호 결과 제출은 그대로 동작
        res = {"video_id": vid, "source_sha256": job["sha256"], "frames": 70, "fps": 10, "device": "cpu", "events": []}
        assert c.post(f"/gpu/jobs/{job['job_id']}/result", headers=L, json=res).status_code == 200
        # 결과를 낸(completed) 뒤에도 같은 임대로 재전송 가능, 행 수 그대로
        r = c.post(url, headers=L, json=obs)
        assert r.status_code == 200 and r.json()["unchanged"] == 4, r.text

        for _ in range(60):
            v = c.get(f"{API}/videos/{vid}", headers=H).json()
            if v["status"] in ("done", "failed"):
                break
            time.sleep(0.3)
        assert v["status"] == "done", v
        body = c.get(f"{API}/videos/{vid}/turn-signals", headers=H).json()
        assert body["state"] == "partial" and body["window_count"] == 4, body
        assert [t["state"] for t in body["tracks"]] == ["observed", "failed"], body
        assert c.get(f"{API}/videos/{vid}/turn-signals", headers=H2).status_code == 404
        assert c.get(f"{API}/videos/{vid}/events", headers=H).json() == []
    print("TS_REAL_OK")
''')


def test_gpu_worker_turn_signal_route():
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg 없음")
    backend = Path(__file__).resolve().parent.parent
    r = subprocess.run([sys.executable, "-c", SCRIPT], cwd=backend, capture_output=True, text=True, timeout=120,
                       env={**os.environ, "PYTHONPATH": str(backend)})
    assert "TS_REAL_OK" in r.stdout, r.stdout[-2000:] + r.stderr[-3000:]
