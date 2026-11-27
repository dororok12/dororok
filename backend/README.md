# 블랙박스 교통법규 신고 도우미 · 백엔드

FastAPI + MariaDB. 담당: 최규섭

## 폴더 구조

```
app/
├── main.py      서버 입구, 라우터 등록, /health
├── config.py    .env 설정 읽기
├── db.py        MariaDB 연결
├── models/      DB 테이블
├── schemas/     요청·응답 JSON 형식
├── routers/     API 주소 (요청 받기만, 로직 없음)
├── services/    실제 처리 (업로드 저장, 클립 생성 등)
└── analyzer/    AI 분석기 연결 자리 (mock / real / remote)
storage/         업로드 영상·클립 (git 제외)
```

## 실행 (Windows)

0. ffmpeg 설치 (클립 자르기에 필요)
   ```
   winget install Gyan.FFmpeg
   ```
   설치 후 새 터미널에서 `ffmpeg -version`이 나오면 됩니다. PATH에 안 잡히면 `.env`의 `FFMPEG_PATH`, `FFPROBE_PATH`에 전체 경로를 넣습니다.
1. MariaDB 실행 (Docker Desktop 필요, wsl에서 도커 깔고 실행함)
   ```
   cd "/mnt/c/Users/gsc09/OneDrive/Desktop/도로록-p실무프로젝트/backend"
   docker compose up -d
   ```
2. 가상환경과 패키지
   ```
   cd backend
   python -m venv .venv
   .venv\Scripts\activate
   python -m pip install -r requirements.txt
   ```
3. 설정 파일
   ```
   cd backend
   copy .env.example .env
   ```
4. 서버 실행
   ```
   python -m uvicorn app.main:app --reload
   ```
5. 확인
   - http://localhost:8000/health → `"db": "ok"`
   - http://localhost:8000/docs → API 문서

앱 연동 방법과 예시 응답은 [docs/API.md](../docs/API.md)에 있습니다.

## 지금 되는 것 (0.2.0)

- 영상 업로드·상태 조회 (`/api/v1/videos`)
- 사건 등록 → 사건 시각 앞뒤 최대 30초 클립 자동 생성 (영상 시작·끝에 걸리면 남은 구간만)
- 사건 목록·상세, 클립 재생 URL, 클립별 처리시간 기록
- 테이블은 서버 시작 시 자동 생성. 컬럼을 바꾸면 로컬 DB는 `docker compose down -v`로 지우고 다시 띄웁니다.

macOS/Linux는 2번에서 `source .venv/bin/activate`, 3번에서 `cp`를 사용.
