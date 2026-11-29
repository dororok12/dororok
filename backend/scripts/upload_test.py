"""조각(청크) 업로드 전체 흐름 테스트.

    python scripts/upload_test.py <영상.mp4> --email me@example.com --password <비밀번호> --base-url http://<서버IP>:8000/api/v1
    python scripts/upload_test.py <영상.mp4> --base-url ... --interrupt-at 2   # 2번째 조각 뒤 일부러 끊고 이어 올리기

순서
  0) POST /auth/login             → 로그인 (가입 안 된 이메일이면 POST /auth/signup 으로 가입한 뒤 로그인)
     이후 모든 요청에 Authorization: Bearer <토큰> 이 붙는다 (앱 없이 시험할 수 있게)
  1) POST /uploads                → upload_id, chunk_size, total_chunks
  2) PUT  /uploads/{id}/chunks/{n} → 서버가 알려 준 chunk_size로 잘라 하나씩 전송
     (--interrupt-at N 이면 N개 보낸 뒤 멈추고, GET /uploads/{id} 의 missing 으로 나머지만 이어 올림)
  3) POST /uploads/{id}/complete  → 영상 id (status=queued)
  4) GET  /videos/{id} 폴링       → queued → processing → done/failed
  5) GET  /videos/{id}/events     → 첫 사건의 clip_url

추가 설치 없이 파이썬 표준 라이브러리만 쓴다.
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# Windows 콘솔에서 한글이 깨지지 않게
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


TOKEN: str | None = None  # 로그인 뒤 채워진다. 모든 call()에 Authorization 머리글로 붙는다


def call(method: str, url: str, body: bytes | None = None, content_type: str | None = None,
         retries: int = 3, timeout: float = 120) -> dict:
    """HTTP 요청 후 JSON을 돌려준다. 네트워크 오류·5xx는 1초→2초→4초 쉬고 다시 시도한다."""
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, data=body, method=method)
        if content_type:
            req.add_header("Content-Type", content_type)
        if TOKEN:
            req.add_header("Authorization", f"Bearer {TOKEN}")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            if e.code < 500 or attempt == retries:
                raise SystemExit(f"\n[실패] {method} {url} → {e.code} {detail}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == retries:
                raise SystemExit(f"\n[실패] {method} {url} → 연결 오류: {e}")
        wait = 2 ** attempt
        print(f"  ! 오류, {wait}초 뒤 다시 시도 ({attempt + 1}/{retries})")
        time.sleep(wait)


def send_chunk(base: str, upload_id: str, path: Path, index: int, chunk_size: int) -> dict:
    with path.open("rb") as f:
        f.seek(index * chunk_size)
        data = f.read(chunk_size)
    return call("PUT", f"{base}/uploads/{upload_id}/chunks/{index}", data, "application/octet-stream")


def check_clip(url: str) -> bool:
    """클립 앞부분 1KB만 받아 재생 가능한 응답인지 본다 (Range 요청)."""
    try:
        req = urllib.request.Request(url, headers={"Range": "bytes=0-1023"})
        with urllib.request.urlopen(req, timeout=60) as resp:
            print(f"    클립 요청 확인: HTTP {resp.status}, {resp.headers.get('Content-Type')}, "
                  f"Content-Range={resp.headers.get('Content-Range')}")
            return resp.status in (200, 206)
    except Exception as ex:
        print(f"    클립 요청 실패: {ex}")
        return False


def login(base: str, email: str, password: str, name: str) -> None:
    """로그인해서 TOKEN을 채운다. 가입 안 된 이메일(401)이면 가입한 뒤 다시 로그인한다."""
    global TOKEN
    body = json.dumps({"email": email, "password": password}).encode()
    url = f"{base}/auth/login"
    for attempt in range(2):
        req = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read())
            TOKEN = data["access_token"]
            print(f"  로그인 성공: {data['user']['email']} (user_id={data['user']['user_id']}, 토큰 유효 {data['expires_in'] // 86400}일)")
            return
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")
            if e.code != 401 or attempt:
                raise SystemExit(f"\n[실패] 로그인 {e.code} {detail}")
        print("  로그인 실패 → 처음 쓰는 이메일로 보고 가입합니다")
        sign = urllib.request.Request(f"{base}/auth/signup", method="POST", headers={"Content-Type": "application/json"},
                                      data=json.dumps({"name": name, "email": email, "password": password}).encode())
        try:
            urllib.request.urlopen(sign, timeout=30).read()
        except urllib.error.HTTPError as e:
            raise SystemExit(f"\n[실패] 가입 {e.code} {e.read().decode('utf-8', 'replace')}"
                             "  (이미 가입된 이메일이면 비밀번호가 틀린 것입니다)")


def main():
    p = argparse.ArgumentParser(description="조각 업로드 → 분석 → 클립까지 한 번에 시험")
    p.add_argument("video", type=Path, help="올릴 mp4 파일")
    p.add_argument("--base-url", default="http://localhost:8000/api/v1", help="예: http://1.2.3.4:8000/api/v1")
    p.add_argument("--email", required=True, help="로그인 이메일 (없으면 자동 가입)")
    p.add_argument("--password", required=True, help="비밀번호 (가입할 땐 8자 이상)")
    p.add_argument("--name", default="업로드테스트", help="가입할 때 쓸 이름")
    p.add_argument("--external-id", default=None, help="팀 공통 영상 ID (선택)")
    p.add_argument("--interrupt-at", type=int, default=None,
                   help="N개 조각을 보낸 뒤 일부러 멈추고 이어 올리기를 시연")
    p.add_argument("--poll-sec", type=float, default=3.0, help="상태 조회 간격(초)")
    p.add_argument("--timeout-min", type=float, default=90, help="분석을 최대 몇 분 기다릴지")
    a = p.parse_args()

    base = a.base_url.rstrip("/")
    path = a.video
    if not path.is_file():
        raise SystemExit(f"파일 없음: {path}")
    total = path.stat().st_size

    health_url = base.rsplit("/api/", 1)[0] + "/health"
    print(f"서버 확인: {health_url}")
    print(f"  {call('GET', health_url)}")

    print("\n[0] 로그인")
    login(base, a.email, a.password, a.name)

    # 1) 시작
    body = {"filename": path.name, "total_size": total}
    if a.external_id:
        body["external_id"] = a.external_id
    up = call("POST", f"{base}/uploads", json.dumps(body).encode(), "application/json")
    uid, size, n = up["upload_id"], up["chunk_size"], up["total_chunks"]
    print(f"\n[1] 업로드 시작: upload_id={uid}")
    print(f"    파일 {total:,}바이트 → 조각 {n}개 (조각 크기 {size:,}바이트, 서버가 정한 값)")

    # 2) 조각 전송
    t0 = time.perf_counter()
    stop = a.interrupt_at if a.interrupt_at is not None else n
    print(f"\n[2] 조각 전송" + (f" (일부러 {stop}개 뒤 중단)" if stop < n else ""))
    for i in range(min(stop, n)):
        r = send_chunk(base, uid, path, i, size)
        print(f"    {i + 1:>4}/{n}  {r['size']:,}바이트  (서버가 받은 조각 {r['received_count']}/{n})")

    if stop < n:
        print(f"\n    -- 연결이 끊긴 상황이라고 가정 --")
        st = call("GET", f"{base}/uploads/{uid}")
        missing = st["missing"]
        print(f"    GET /uploads/{{id}}: status={st['status']}, 받은 조각 {st['received_count']}/{n}, "
              f"남은 조각 {len(missing)}개 → {missing[:10]}{' ...' if len(missing) > 10 else ''}")
        print(f"    남은 조각만 이어서 보냅니다")
        for i in missing:
            r = send_chunk(base, uid, path, i, size)
            print(f"    {i + 1:>4}/{n}  {r['size']:,}바이트  (서버가 받은 조각 {r['received_count']}/{n})")
    secs = time.perf_counter() - t0
    print(f"    전송 끝: {secs:.1f}초, 평균 {total / 1024 / 1024 / max(secs, 1e-6):.1f}MB/s")

    # 3) 완료
    video = call("POST", f"{base}/uploads/{uid}/complete")
    vid = video["id"]
    print(f"\n[3] 업로드 완료: 영상 id={vid} (upload_id와 같음: {vid == uid}), status={video['status']}, "
          f"길이 {video['duration_sec']}초")

    # 4) 상태 폴링
    print(f"\n[4] 분석·클립 진행 상황 ({a.poll_sec:g}초마다 조회)")
    t0, last = time.perf_counter(), None
    while True:
        v = call("GET", f"{base}/videos/{vid}")
        now = (v["status"], v["event_count"], v["clips_done"])
        if now != last:
            print(f"    {time.perf_counter() - t0:6.0f}초  status={v['status']:<10} "
                  f"event_count={v['event_count']}  clips_done={v['clips_done']}")
            last = now
        if v["status"] in ("done", "failed"):
            break
        if time.perf_counter() - t0 > a.timeout_min * 60:
            raise SystemExit(f"\n[실패] {a.timeout_min:g}분 안에 끝나지 않음 (status={v['status']})")
        time.sleep(a.poll_sec)
    if v["status"] == "failed":
        raise SystemExit(f"\n[실패] 분석 실패: error={v['error']}")
    ms = v.get("analysis_ms")
    took = f"{ms / 1000:.1f}초" if ms is not None else "기록 없음"
    print(f"    분석기={v['analyzer']}, 분석 시간={took}")

    # 5) 사건과 클립
    events = call("GET", f"{base}/videos/{vid}/events")
    print(f"\n[5] 사건 {len(events)}건")
    if not events:
        print("    사건이 없습니다 (real 분석에서는 0건일 수 있음)")
        return
    e = events[0]
    print(f"    첫 사건 id={e['id']}  {e['type_label']} / {e['status_label']}")
    print(f"    원본 시각 {e['start_sec']}~{e['end_sec']}초, 클립 {e['clip_start_sec']}~{e['clip_end_sec']}초, "
          f"클립 안 위치 {e['event_offset_in_clip_sec']}초, 클립 생성 {e['processing_ms']}ms")
    print(f"    clip_status={e['clip_status']}" + (f"  clip_error={e['clip_error']}" if e["clip_error"] else ""))
    print(f"    clip_url = {e['clip_url']}")
    if e["clip_url"]:
        ok = check_clip(e["clip_url"])
        if not ok:
            print("    ! clip_url로 열리지 않습니다. 서버 .env의 PUBLIC_BASE_URL이 --base-url과 같은 주소인지 확인하세요"
                  " (앱도 이 주소를 그대로 씁니다)")
            direct = f"{base}/events/{e['id']}/clip"
            print(f"    --base-url 기준 주소로 다시 확인: {direct}")
            if not check_clip(direct):
                raise SystemExit("\n[실패] 클립을 받을 수 없음")
            raise SystemExit("\n[주의] 클립은 있지만 clip_url 주소가 틀림 (PUBLIC_BASE_URL 고치기)")
    print("\n성공")


if __name__ == "__main__":
    main()
