# 블랙박스 교통법규 신고 도우미 · 백엔드

FastAPI + MariaDB. 담당: 최규섭

## 폴더 구조

```
app/
├── main.py      서버 입구, 라우터 등록, /health
├── config.py    .env 설정 읽기
├── db.py        MariaDB 연결
├── models/      DB 테이블 (videos, events)
├── schemas/     요청·응답 JSON 형식
├── routers/     API 주소 (요청 받기만, 로직 없음)
├── services/    실제 처리
│   ├── video_service.py     업로드 저장·삭제
│   ├── chunk_service.py     조각 업로드 (시작·조각 저장·합치기·24시간 정리)
│   ├── analysis_service.py  분석 대기열 → 사건 저장(중복 방지) → 클립 생성
│   └── media.py             ffmpeg/ffprobe 호출
└── analyzer/    AI 분석기 연결
    ├── mock.py              가짜 분석기 (워커 없이 사건 1건 생성)
    ├── real.py              AI 워커(dororok) 호출
    ├── linked_events.py     linked_events.jsonl 읽기, 컬럼 변환, 중복 방지 키
    └── fixtures/            sample01 사건 JSON (mock이 사용)
storage/         (git 제외)
├── uploads/<영상 UUID>/source.mp4   원본
├── chunks/<업로드 UUID>/<n>.part     조각 업로드 임시 (완료되면 지워짐)
├── results/<job_id>/                워커 결과 (linked_events.jsonl, manifest.json 등)
└── clips/<영상 UUID>/event_<n>.mp4  사건 클립
```

## 전체 흐름 (0.4.0)

```
앱 업로드 (한 번에 POST /videos, 또는 10MB 조각 POST /uploads → PUT 조각들 → complete)
          ─→ storage/uploads/<UUID>/source.mp4 확정 ─→ status=queued
          ─→ 작업 스레드가 분석기 호출 (status=processing)
               mock: 가짜 사건 1건   /   real: dororok.upload_worker.analyze_upload(...)
          ─→ results/<job_id>/linked_events.jsonl 을 한 줄씩 읽어 events 테이블에 저장
               (같은 영상에서 scene_id+track_id+kind+frame_range가 같으면 건너뜀)
          ─→ 사건마다 [start_sec-30초, end_sec+30초] 클립 생성 ─→ status=done
          (영상 거절·분석 실패면 status=failed, error에 사유 코드)
```

- 분석은 서버 안의 작업 스레드 **1개**가 순서대로 처리합니다. 여러 개 올리면 앞의 것이 끝날 때까지 `queued`로 기다립니다.
- 서버를 분석 도중 껐다 켜면, `queued`/`processing`이던 영상을 다시 처리합니다. 이미 저장된 사건은 중복 방지 키 덕분에 두 번 저장되지 않습니다.
- 조각 업로드는 mp4만, 최대 4GB. 마지막 조각 이후 24시간 동안 완료가 없으면 서버 시작 시와 1시간마다 지웁니다.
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
2. 가상환경과 패키지 (가상환경은 **프로젝트 루트의 `.venv` 하나**만 씁니다. real 분석용 워커 패키지도 여기에 설치합니다)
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

## 진짜 AI 분석(real) 켜기

mock은 앱 연동 확인용이고, 실제 분석은 AI 워커를 씁니다.

1. AI 담당이 준 워커 압축본을 `backend/worker/`에 풉니다. (`backend/worker/dororok/`, `backend/worker/weights/`가 보이면 됨)
   워커 폴더는 git에 올리지 않습니다 (.gitignore에 등록됨). 사건 샘플은 `docs/samples/`에 있습니다.
2. 서버를 돌리는 가상환경을 켠 상태에서 워커 패키지를 추가로 설치합니다. (torch 등이라 몇 분, 1~2GB 받음)
   ```
   cd backend
   ..\.venv\Scripts\activate
   python -m pip install -r worker\requirements.txt
   ```
   설치가 됐는지 확인 (오류 없이 `ok`가 나오면 성공):
   ```
   python -c "import sys; sys.path.insert(0, 'worker'); from dororok import upload_worker; print('ok')"
   ```
3. `.env`를 고칩니다.
   ```
   ANALYZER=real
   WORKER_DIR=./worker
   AUTO_ANALYZE=true
   ```
4. **real 분석을 돌릴 때는 `--reload` 없이 서버를 켜세요.**
   ```
   python -m uvicorn app.main:app
   ```
   `--reload`는 .py 파일이 바뀔 때마다 서버를 다시 켜는데, 그러면 진행 중인 분석(수십 분)이 끊기고 처음부터 다시 돌게 됩니다.
   다시 켜질 때 서버는 이렇게 이어서 처리합니다: 분석이 이미 끝난 영상은 **클립만** 이어서 만들고, 분석 도중이던 영상은 분석부터 다시 합니다.
   서버가 꺼질 때 돌던 워커 프로세스(`python -m dororok.upload_worker`)는 혼자 끝까지 돌 수 있으니, 필요하면 작업 관리자에서 끝내세요.
5. 분석은 끝났는데 클립만 다시 만들고 싶으면: `POST /api/v1/videos/{id}/clips` (/docs에서 눌러도 됨). AI 분석은 다시 하지 않습니다.
6. 서버 콘솔에 `[analysis]`, `[clips]`로 시작하는 진행 로그가 찍힙니다. 문제가 생기면 이 줄들을 확인하세요.
7. 서버를 다시 켜면 `/health`에 `"analyzer": "real"`이 보입니다.

주의
- 워커는 **MP4만** 분석합니다. avi/mov/mkv는 업로드는 되지만 분석에서 `failed`(`unsupported_format`)가 됩니다.
- CPU로 돌리면 느립니다. 6초짜리 영상이 약 40초 걸렸으니 5분 영상은 수십 분 걸릴 수 있습니다. 그동안 상태는 `processing`입니다.
- 워커 제한: 4GB, 20분, 60fps, 3840×2160 이하.

## 실패 사유 코드 (`error`)

| 코드 | 뜻 |
|---|---|
| `invalid_upload` | 워커가 영상을 거절함 (MP4 아님, 손상, 길이·해상도 초과 등) |
| `unsupported_format` | MP4가 아니라 real 분석기가 분석하지 않음 |
| `analysis_failed` | 분석 도중 오류 |
| `analysis_timeout` | 4시간 넘게 걸려 중단 |
| `worker_not_configured` | `WORKER_DIR`가 비었거나 그 폴더에 워커가 없음 |
| `worker_not_installed` | 워커 패키지(torch 등) 설치 안 됨 |
| `storage_configuration_invalid` | 원본·결과 폴더 설정이 워커 규칙에 맞지 않음 |

앱 연동 방법과 예시 응답은 [docs/API.md](../docs/API.md)에 있습니다.

macOS/Linux는 2번에서 `source .venv/bin/activate`, 3번에서 `cp`를 사용.
