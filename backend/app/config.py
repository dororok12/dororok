"""설정은 전부 .env에서 읽는다. 코드에 값을 직접 쓰지 않는다."""
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    app_env: str = "local"                 # local / prod
    api_prefix: str = "/api/v1"

    # 로컬: docker-compose의 MariaDB, 배포: RDS 주소로만 바꾸면 된다.
    database_url: str = "mysql+pymysql://dororok:dororok@localhost:3306/dororok?charset=utf8mb4"

    # 앱에 돌려줄 클립 URL 앞부분. 휴대폰에서 접속할 땐 PC의 IP로 바꾼다 (예: http://192.168.0.10:8000)
    public_base_url: str = "http://localhost:8000"

    # 저장 위치. storage/ 아래에 uploads(원본), results(분석 결과), clips(클립)가 생긴다.
    # 유빈 님 워커 규칙: 원본 폴더와 결과 폴더는 서로 겹치면 안 된다.
    storage_dir: Path = Path("storage")
    clip_padding_sec: float = 30.0         # 사건 앞뒤로 자를 길이
    max_upload_mb: int = 4096              # 업로드 최대 크기 (워커 한도 4GB)
    chunk_size_mb: int = 10                # 조각 업로드 한 조각 크기 (MB). 앱은 서버가 알려 준 chunk_size를 쓴다
    upload_expire_hours: int = 24          # 완료 안 된 조각 업로드를 지우기까지 시간 (마지막 조각 기준)
    ffmpeg_path: str = "ffmpeg"            # PATH에 없으면 ffmpeg.exe 전체 경로
    ffprobe_path: str = "ffprobe"

    # 분석기 선택
    #   mock: 워커 없이 가짜 사건 1건을 만든다 (유빈 님 sample01 JSON을 본뜬 것). 앱 연동·테스트용.
    #   real: 유빈 님 워커(dororok)의 analyze_upload를 호출한다. WORKER_DIR가 필요하다.
    analyzer: str = "mock"
    # 워커 폴더 (dororok/ 와 weights/ 가 들어 있는 폴더). 예: ./worker (backend/worker)
    worker_dir: Path | None = Path("worker")
    auto_analyze: bool = True              # 업로드가 끝나면 바로 분석 대기열(queued)에 넣을지


settings = Settings()


def uploads_root() -> Path:
    return settings.storage_dir / "uploads"


def results_root() -> Path:
    return settings.storage_dir / "results"


def chunks_root() -> Path:
    """조각 업로드 임시 폴더. 워커가 덜 받은 파일을 보지 않도록 uploads와 따로 둔다."""
    return settings.storage_dir / "chunks"


def clips_root() -> Path:
    return settings.storage_dir / "clips"
