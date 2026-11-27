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

    storage_dir: Path = Path("storage")    # 업로드 영상·클립 저장 위치
    clip_padding_sec: float = 30.0         # 사건 앞뒤로 자를 길이
    max_upload_mb: int = 2048              # 업로드 최대 크기
    ffmpeg_path: str = "ffmpeg"            # PATH에 없으면 ffmpeg.exe 전체 경로
    ffprobe_path: str = "ffprobe"
    analyzer: str = "mock"                 # mock / real / remote


settings = Settings()
