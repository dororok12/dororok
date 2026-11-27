# 백엔드 API 안내 (앱 연동용)

서버를 띄운 뒤 **http://<서버주소>:8000/docs** 에서 모든 API를 직접 눌러볼 수 있습니다.
모든 주소 앞에 `/api/v1`이 붙습니다.

## 흐름

1. `POST /videos` 영상 업로드 → `id` 받기
2. 사건 등록 (지금은 승아 님 예시 시각, 이후 유빈 님 모델 결과): `POST /videos/{id}/events`
3. `GET /videos/{id}` 를 2~3초마다 조회 → `status`가 `done`이 될 때까지
4. `GET /videos/{id}/events` 사건 목록 → 각 사건의 `clip_url`을 플레이어에 넣어 재생

`{id}` 자리에는 서버 id(32자) 또는 업로드할 때 넣은 팀 공통 영상 ID(`drive_001(임의로)` 등) 둘 다 쓸 수 있습니다.

## 1. 영상 업로드

`POST /api/v1/videos` (multipart/form-data)

| 필드 | 필수 | 설명 |
|---|---|---|
| `file` | O | mp4 / avi / mov / mkv |
| `external_id` | | 팀 공통 영상 ID (예: `drive_001`) |

응답 `201`
```json
{
  "id": "613f1c2120084d24921095d9a8c3b344",
  "external_id": "drive_001",
  "original_filename": "test5min.mp4",
  "size_bytes": 10221223,
  "duration_sec": 300.0,
  "status": "uploaded",
  "error": null,
  "event_count": 0,
  "clips_done": 0,
  "created_at": "2026-11-27T01:10:14",
  "updated_at": "2026-11-27T01:10:14"
}
```
오류 `400`: 지원하지 않는 형식, 읽을 수 없는 영상, 이미 있는 `external_id`, 크기 초과. 본문은 `{"detail": "사유"}`.

## 2. 영상 상태 조회

`GET /api/v1/videos/{id}` → 위와 같은 형식.

| status | 의미 |
|---|---|
| `uploaded` | 저장 완료, 사건 대기 |
| `processing` | 클립 만드는 중 (`clips_done` / `event_count`로 진행률 표시 가능) |
| `done` | 모든 사건 클립 완료 |

## 3. 사건 등록 (분석 결과 넣기)

`POST /api/v1/videos/{id}/events` (JSON). 앱이 아니라 분석 쪽(유빈 님 결과)이나 테스트용으로 씁니다.

```json
{
  "source": "model",
  "events": [
    {
      "video_id": "drive_001",
      "vehicle_id": "12",
      "violation_type": "red_light",
      "event_sec": 142.5,
      "rationale": "적색 점등 0.8초 후 정지선 통과"
    }
  ]
}
```
- `violation_type`: `red_light`(적색 신호 직진) / `illegal_uturn`(불법 유턴) / `no_turn_signal`(방향지시등 미점멸)
- `event_sec`: 원본 영상 기준 경과 초
- `source`: `example`(정답표 예시) / `model`(모델 결과)

응답 `202`: 사건 목록 (`clip_status: "pending"`). 클립은 뒤에서 만들어집니다 (1분 클립당 약 3초).

## 4. 사건 목록 / 상세

`GET /api/v1/videos/{id}/events` (원본 시각 순), `GET /api/v1/events/{event_id}`

```json
{
  "id": 1,
  "video_id": "613f1c2120084d24921095d9a8c3b344",
  "vehicle_id": "12",
  "violation_type": "red_light",
  "event_sec": 142.5,
  "rationale": "적색 점등 0.8초 후 정지선 통과",
  "source": "model",
  "clip_status": "done",
  "clip_url": "http://localhost:8000/api/v1/events/1/clip",
  "clip_start_sec": 112.5,
  "clip_end_sec": 172.5,
  "event_offset_in_clip_sec": 30.0,
  "processing_ms": 2999,
  "clip_error": null
}
```
- `event_sec`: 원본 발생 시각 (상세 화면 표시용, 예: 142.5초 → 02:22)
- `clip_start_sec` / `clip_end_sec`: 클립이 원본의 어디부터 어디까지인지
- `event_offset_in_clip_sec`: 클립 안에서 사건이 나오는 위치. 보통 30초지만 영상 시작·끝에 걸리면 달라집니다 (예: 원본 10초 사건 → 클립 0~40초, 사건은 클립 10초 지점)
- `clip_url`: `clip_status`가 `done`일 때만 있음. `failed`면 `clip_error`에 사유

## 5. 클립 재생

`GET /api/v1/events/{event_id}/clip` → `video/mp4` (H.264/AAC). Range 요청을 지원해서 ExoPlayer에 URL을 그대로 넣으면 됩니다.

## 휴대폰에서 접속할 때

- 서버: `uvicorn app.main:app --host 0.0.0.0 --port 8000`
- `.env`의 `PUBLIC_BASE_URL`을 PC 내부 IP로 (예: `http://192.168.0.10:8000`). 그래야 `clip_url`이 휴대폰에서 열립니다.
- Android 9 이상은 http 주소를 막으므로 앱의 `network_security_config`에서 개발용으로 허용해야 합니다.
- Windows 방화벽에서 8000 포트 허용이 필요할 수 있습니다.
