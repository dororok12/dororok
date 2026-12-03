# 블랙박스 교통법규 신고 도우미 · 백엔드

FastAPI + MariaDB. 담당: 최규섭

## 폴더 구조

```
app/
├── main.py      서버 입구, 라우터 등록, /health
├── web.py       사용자 웹사이트(프론트 dist, WEB_DIST_DIR)를 / 에서, 관리자 웹을 /admin/ 에서 내보내기
├── config.py    .env 설정 읽기
├── db.py        MariaDB 연결 (EC2에서는 RDS MySQL)
├── security.py  비밀번호 해시, JWT, 클립 주소 서명
├── deps.py      로그인한 회원 꺼내기 (Authorization 헤더)
├── models/      DB 테이블 (users, password_resets, videos, chunk_uploads, events, turn_signal_observations, turn_signal_failures)
├── schemas/     요청·응답 JSON 형식
├── routers/     API 주소 (auth, videos, uploads, admin, gpu_turn_signals. 요청 받기만, 로직 없음)
├── services/    실제 처리
│   ├── auth_service.py      회원가입·로그인·비밀번호 변경·재설정·탈퇴·관리자 지정(ADMIN_EMAILS)
│   ├── kakao_service.py     카카오 로그인 (인가 코드·액세스 토큰 확인, 처음이면 가입)
│   ├── mail_service.py      비밀번호 재설정 인증번호 메일 (SMTP 미설정이면 서버 로그에 출력)
│   ├── retention_service.py 원본 자동 삭제(회원 영상이 전부 끝난 뒤)·클립 보관 기간(3일) 정리
│   ├── upload_limit.py      회원당 동시 업로드·분석 대기 영상 수 한도 (MAX_ACTIVE_UPLOADS)
│   ├── video_service.py     업로드 저장·삭제
│   ├── chunk_service.py     조각 업로드 (시작·조각 저장·합치기·24시간 정리)
│   ├── analysis_service.py  분석 대기열 → 사건 저장(중복 방지) → 클립 생성
│   ├── clip_plan.py         클립 구간 정하기 (앞·뒤 1분 영상 이어 붙이기, 기다리기)
│   ├── recording.py         블랙박스 파일명(OWD_날짜_시각_F)에서 촬영 시각 읽기
│   ├── gpu_service.py       GPU 작업 큐 연결 (ANALYZER=real)
│   ├── turn_signal_service.py  방향지시등 관측 검사·저장(중복 방지·충돌 409)·조회
│   └── media.py             ffmpeg/ffprobe 호출
├── gpu_dispatch/ GPU 워커용 작업 큐와 /gpu/jobs API (AI 담당이 준 코드, 수정하지 않음)
└── analyzer/    AI 분석기 연결
    ├── mock.py              가짜 분석기 (워커 없이 사건 1건 생성)
    ├── linked_events.py     linked_events.jsonl 읽기, 컬럼 변환, 중복 방지 키
    └── fixtures/            sample01 사건 JSON (mock이 사용)
admin/           관리자 웹 (index.html·admin.js·admin.css, 빌드 없음, git 포함) → /admin/
web/             사용자 웹사이트 빌드 결과 (git 제외, 서버에 직접 복사) → /
storage/         (git 제외)
├── uploads/<영상 UUID>/source.mp4   원본
├── chunks/<업로드 UUID>/<n>.part     조각 업로드 임시 (완료되면 지워짐)
├── results/<job_id>/                워커 결과 (linked_events.jsonl, manifest.json 등)
└── clips/<영상 UUID>/event_<n>.mp4  사건 클립
```

## 전체 흐름 (0.7.0)

```
로그인 (POST /auth/login → access_token, 이후 모든 요청에 Authorization: Bearer)
앱 업로드 (한 번에 POST /videos, 또는 10MB 조각 POST /uploads → PUT 조각들 → complete)
          ─→ storage/uploads/<UUID>/source.mp4 확정 ─→ status=queued
          ─→ mock: 작업 스레드가 가짜 사건 1건 생성
             real: GPU 작업 큐에 넣음 → GPU 워커가 가져가 분석(status=processing) → 결과 도착
          ─→ 사건 JSON을 events 테이블에 저장
               (같은 영상에서 scene_id+track_id+kind+frame_range가 같으면 건너뜀)
          ─→ 사건마다 [start_sec-30초, end_sec+30초] 클립 생성
               구간이 영상 앞·뒤를 넘으면 같은 회원의 바로 앞·뒤 1분 전방 영상을 이어 붙여 자름
               앞·뒤 영상이 아직 없으면 clip_status=waiting으로 최대 CLIP_WAIT_SEC(기본 180초) 기다림
               (그동안 영상 status는 processing). 지나면 있는 영상만으로 자름
          ─→ status=done
          (영상 거절·분석 실패면 status=failed, error에 사유 코드)
```

- 사건 저장·클립 생성은 서버 안의 작업 스레드 **1개**가 순서대로 처리합니다. real 분석은 GPU 워커가 한 번에 하나씩 가져갑니다. 여러 개 올리면 앞의 것이 끝날 때까지 `queued`로 기다립니다.
- 서버를 분석 도중 껐다 켜면, `queued`/`processing`이던 영상을 다시 처리합니다. 이미 저장된 사건은 중복 방지 키 덕분에 두 번 저장되지 않습니다.
- 업로드 최대 크기는 `MAX_UPLOAD_MB`(기본 200MB). 조각 업로드는 mp4만. 마지막 조각 이후 24시간 동안 완료가 없으면 서버 시작 시와 1시간마다 지웁니다.
- 사건 원본 JSON은 `events.raw` 컬럼에 통째로 보관하고, 자주 쓰는 값(type, status, start_sec, frame_range 등)만 컬럼으로 뺐습니다.

## 실행 (Windows)

0. ffmpeg 설치 (클립 자르기에 필요)
   ```
   winget install Gyan.FFmpeg
   ```
   설치 후 새 터미널에서 `ffmpeg -version`이 나오면 됩니다. PATH에 안 잡히면 `.env`의 `FFMPEG_PATH`, `FFPROBE_PATH`에 전체 경로를 넣습니다.
1. MariaDB 실행 (Docker Desktop 필요, wsl에서 도커 깔고 실행함)
   ```
   cd <프로젝트 폴더>/backend
   docker compose up -d
   ```
   **0.3.0 이하에서 올라온 경우 꼭 한 번 DB를 지웠다 다시 띄우세요.** 영상 ID·사건 컬럼·파일 크기 컬럼이 바뀌었고 조각 업로드 테이블이 생겼습니다.
   ```
   docker compose down -v
   docker compose up -d
   ```
   예전 `storage/videos`, `storage/clips` 폴더도 지워도 됩니다.
   **0.5.0(로그인 도입)에서 올라온 경우**: 개발용 DB는 위처럼 지우고 다시 띄우는 게 가장 쉽습니다. 지우기 싫으면 서버를 한 번 켠 뒤 `migrations/001_add_user_id.sql`을 실행합니다. `.env`에 `JWT_SECRET`(32자 이상, `.env.example` 참고)을 꼭 넣어야 서버가 켜집니다.
   **0.5.x에서 올라온 경우(0.6.0, 앞뒤 영상 이어 자르기)**: 마찬가지로 DB를 지우거나, `migrations/002_linked_clips.sql`을 실행합니다.
   **0.8.0에서 올라온 경우(0.8.1, 실패한 영상의 원본 남기기)**: DB 변경 없음. 실패한 영상의 원본을 기한 두고 지우려면 `.env`에 `FAILED_SOURCE_KEEP_DAYS`(일, 기본 0 = 무기한 보관)를 넣습니다.
   **0.7.x에서 올라온 경우(0.8.0, 관리자 웹 `/admin/`)**: DB·`.env` 변경 없음. 코드만 바꾸고 서버를 다시 켜면 됩니다. 관리자 웹은 `http://localhost:8000/admin/` (docs/API.md "7").
   **0.7.x에서 올라온 경우(0.7.3, 분석 대기 영상 취소)**: DB·`.env` 변경 없음. 코드만 바꾸고 서버를 다시 켜면 됩니다.
   **0.7.0에서 올라온 경우(0.7.1, 방향지시등 관측)**: 서버를 켜면 새 테이블 2개가 자동으로 생깁니다. 직접 만들려면 `migrations/004_turn_signal_observations.sql`을 실행합니다 (아래 "방향지시등 관측" 참고).
   **0.6.x에서 올라온 경우(0.7.0, 탈퇴·카카오·관리자·자동 삭제)**: DB를 지우거나, `migrations/003_retention_admin_kakao.sql`을 실행합니다 (RDS도 같은 파일). `.env`에 `ADMIN_EMAILS`, `KAKAO_APP_ID`, `SMTP_*`(인증번호 메일) 등 새 설정은 `.env.example` 아래쪽을 보고 추가합니다.
2. 가상환경과 패키지 (서버는 **프로젝트 루트의 `.venv` 하나**만 씁니다. GPU 워커는 `gpu_worker/.venv`를 따로 씁니다)
   ```
   cd <프로젝트 폴더>          (backend 폴더의 한 단계 위)
   python -m venv .venv
   .venv\Scripts\activate
   cd backend
   python -m pip install -r requirements.txt
   ```
   예전에 `backend\.venv`를 만들었다면 이제 쓰지 않으니 지워도 됩니다.
3. 설정 파일
   ```
   copy .env.example .env
   ```
4. 서버 실행
   ```
   python -m uvicorn app.main:app --reload
   ```
5. 확인
   - http://localhost:8000/health → `"db": "ok"`, `"analyzer": "mock"`
   - http://localhost:8000/docs → API 문서. 여기서 영상을 올리면 몇 초 뒤 가짜 사건 1건과 클립이 생깁니다.

## 진짜 AI 분석 켜기 (ANALYZER=real, GPU 워커)

서버(EC2 또는 내 PC)는 영상 보관과 작업 큐만 맡고, 분석은 GPU PC의 워커가 서버에 접속해 작업을 가져가서 합니다.
서버에는 torch가 필요 없습니다.

```
업로드 확정 → 작업 큐 등록(storage/gpu_queue.db) → status=queued
GPU 워커가 /gpu/jobs/claim 으로 가져가 원본을 내려받음 → status=processing
워커가 결과를 보냄 → 서버가 GPU_POLL_SEC마다 확인 → 사건 저장·클립 생성 → status=done
워커가 실패를 보내면 → status=failed, error에 사유 코드
```

1. `.env`
   ```
   ANALYZER=real
   DOROROK_WORKER_TOKEN=<32자 이상 랜덤 값>   # python -c "import secrets; print(secrets.token_urlsafe(32))"
   ```
2. 서버 실행 (`--reload` 없이): `python -m uvicorn app.main:app`
3. GPU PC: 프로젝트의 `gpu_worker/` 폴더(AI 담당이 준 GPU_PC 폴더, git 제외)에서 `PC_GPU_사용법.md`대로 설치하고, 같은 토큰으로 실행
   ```powershell
   $env:DOROROK_WORKER_TOKEN="<같은 값>"
   .\.venv\Scripts\python.exe .\review_worker.py --server http://127.0.0.1:8000 --device cuda:0
   ```
   워커는 https나 `http://127.0.0.1`만 받습니다. EC2(http)에 붙일 때는 SSH 터널을 씁니다 (`docs/DEPLOY_EC2.md` 11번).

참고
- 결과에는 신호위반(RED_LIGHT) 후보만 옵니다. 신호 매핑이 없으면 `UNDETERMINED`(판단 보류)이고, 사건 0건이면 "검토 후보 없음"입니다.
- 같은 영상을 다시 분석 요청하면, 완료된 작업은 GPU로 다시 돌리지 않고 기존 결과를 다시 가져옵니다. 실패했던 작업만 다시 대기시킵니다.
- 작업 큐에는 취소 기능이 없습니다. queued/processing 영상은 삭제할 수 없게 막혀 있습니다(409).
- 받은 결과 전체는 `storage/results/<job_id>/result.json`에 남깁니다.
- 큐 동작과 여러 클립을 한 주행으로 묶는 방법(Trips)은 `docs/ai_v4/EC2_연동.md` 참고.

주의
- 워커는 **MP4만** 분석합니다. avi/mov/mkv는 업로드는 되지만 분석에서 `failed`(`unsupported_format`)가 됩니다.
- 1분 영상 분석에 GPU로 2~3분 정도 걸립니다. 그동안 상태는 `processing`입니다.
- 워커 제한: 20분, 60fps 이하.

## 방향지시등 관측 (0.7.1, ANALYZER=real)

GPU 워커의 방향지시등 모듈(AI 담당 최규섭 전달본, `dororok.turn_signal_observations.v1`) 결과를 저장·조회합니다.
**관측만 저장하고 위반으로 등록하지 않습니다.** `INACTIVE`(관측 구간 미점멸)도 `events`에 넣지 않습니다.

```
GPU 워커 ─ POST /gpu/jobs/<job>/turn-signals          관측 JSON (차량·모델 하나당 한 번)
         └ POST /gpu/jobs/<job>/turn-signals/failure  분석 못 함 (해시 불일치·입력 누락 등)
           인증: 워커 토큰 + X-Lease-Token (기존 /gpu/jobs/<job>/result 와 같은 임대 확인)
           → 업로드 UUID·원본 해시가 임대한 작업과 같은지, 영상 주인이 있는지 확인 → 창마다 1행
앱       ─ GET /api/v1/videos/<id>/turn-signals         영상 주인만
```

- 기존 `POST /gpu/jobs/<job>/result`(적색신호)와 `app/gpu_dispatch/`는 바꾸지 않았습니다. 새 주소는 `app/routers/gpu_turn_signals.py`이고 `/gpu` 마운트보다 먼저 등록됩니다.
- 저장 키: 업로드 UUID + 원본 해시 + 장면 + 트랙 + 모델 버전 + 창 시작·끝. 같은 값 재전송은 행 수 그대로, 같은 키에 다른 값은 `409`(요청 전체 취소).
- 창 끝이 영상 길이(적색신호 결과의 `frames/fps`, 없으면 업로드 때 잰 길이)를 넘으면 `422`.
- 테이블: `turn_signal_observations`, `turn_signal_failures` (영상을 지우면 같이 지워짐). 원본을 자동 삭제한 뒤에도 관측이 있는 영상 행은 남깁니다.
- 기존 DB에 적용: `mysql -h <호스트> -u <사용자> -p <DB이름> < migrations/004_turn_signal_observations.sql` (EC2는 `docs/DEPLOY_EC2.md` 15번)
- 요청·응답 형식은 `docs/API.md` 8번(앱), 9번(워커).

## 실패 사유 코드 (`error`)

| 코드 | 뜻 |
|---|---|
| `invalid_upload` | 워커가 영상을 거절함 (MP4 아님, 손상, 길이·해상도 초과 등) |
| `unsupported_format` | MP4가 아니라 real 분석기가 분석하지 않음 |
| `analysis_failed` | 분석 도중 오류 |
| `analysis_timeout` | 4시간 넘게 걸려 중단 |
| `source_mismatch` | 워커가 받은 원본이 서버의 해시와 다름 |
| `device_unavailable` | 워커 PC에서 GPU를 쓸 수 없음 |
| `source_changed` | 큐에 넣은 뒤 원본 파일이 바뀜 |

앱 연동 방법과 예시 응답은 [docs/API.md](../docs/API.md)에 있습니다.

macOS/Linux는 2번에서 `source .venv/bin/activate`, 3번에서 `cp`를 사용.

## 테스트

```
python -m pip install -r requirements-dev.txt
python -m pytest -q
```
임시 SQLite DB와 mock 분석기로 돌아서 `.env`·MariaDB는 건드리지 않습니다. 클립 테스트에는 ffmpeg가 필요합니다 (없으면 건너뜀).
영상 처리를 앱 없이 시험하려면 `python scripts/upload_test.py <영상.mp4> --email <이메일> --password <비밀번호>` (없는 이메일이면 자동 가입).
