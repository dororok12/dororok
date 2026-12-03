"""설정은 전부 .env에서 읽는다. 코드에 값을 직접 쓰지 않는다."""
from pathlib import Path

from pydantic import model_validator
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
    # AI 워커 규칙: 원본 폴더와 결과 폴더는 서로 겹치면 안 된다.
    storage_dir: Path = Path("storage")
    clip_padding_sec: float = 30.0         # 사건 앞뒤로 자를 길이. 영상 경계를 넘으면 앞·뒤 1분 영상을 이어 붙여 자른다
    # 클립에 필요한 앞·뒤 영상이 아직 안 올라왔을 때 기다리는 시간(초). 지나면 있는 영상만으로 자른다.
    # (그 영상을 조각 업로드 중이면 업로드가 이어지는 동안은 더 기다린다)
    clip_wait_sec: float = 180.0
    clip_neighbor_tolerance_sec: float = 3.0  # 앞 영상 끝 시각과 다음 영상 시작 시각이 이만큼 어긋나도 이어진 영상으로 본다
    clip_wait_poll_sec: float = 5.0        # 기다리는 클립을 다시 확인하는 간격(초)
    max_upload_mb: int = 200               # 업로드 최대 크기. 블랙박스 1분 클립(약 75MB) 기준
    chunk_size_mb: int = 10                # 조각 업로드 한 조각 크기 (MB). 앱은 서버가 알려 준 chunk_size를 쓴다
    upload_expire_hours: int = 24          # 완료 안 된 조각 업로드를 지우기까지 시간 (마지막 조각 기준)
    ffmpeg_path: str = "ffmpeg"            # PATH에 없으면 ffmpeg.exe 전체 경로
    ffprobe_path: str = "ffprobe"

    # ===== 로그인(JWT) =====
    # 토큰 서명용 비밀 값. 공백 없는 ASCII 32자 이상 랜덤 값 (비어 있거나 짧으면 서버가 안 켜짐). 코드·git에 올리지 않는다.
    #   만들기: python -c "import secrets; print(secrets.token_urlsafe(48))"
    # 이 값을 바꾸면 이미 발급된 로그인 토큰과 클립 서명 주소가 전부 무효가 된다.
    jwt_secret: str = ""
    jwt_expire_days: int = 7               # 로그인 유지 기간. 앱에 refresh 토큰이 없어 길게 둔다
    # 앱(Capacitor 웹뷰)·웹 개발 서버가 부르는 주소 허용 목록. 쉼표로 구분
    # 사용자 웹사이트(프론트 npm run build 결과 dist 안의 파일)를 둘 폴더. 서버가 / 에서 내보낸다 (app/web.py).
    # 폴더나 index.html이 없으면 웹사이트 기능은 꺼진 것과 같다
    web_dist_dir: Path = Path("web")
    cors_origins: str = "https://localhost,http://localhost,capacitor://localhost,http://localhost:5173"
    # 비밀번호 재설정 인증번호: 유효 시간(초)과 틀려도 되는 횟수
    password_reset_expire_sec: int = 300
    password_reset_max_attempts: int = 5
    clip_url_ttl_sec: int = 3600           # 사건 clip_url 서명 주소의 유효 시간 (<video src>는 헤더를 못 보내서 주소에 서명을 넣는다)

    # ===== 보관 기간·용량 관리 =====
    # 분석이 끝난 원본 영상은 지우고 클립만 남긴다. 회원 단위로, 그 회원이 올린 영상이 전부
    # 분석·클립까지 끝나고(조각 업로드 중인 것도 없고) 마지막 영상이 끝난 지 SOURCE_KEEP_MIN분이 지나면 지운다.
    # false면 원본을 지우지 않는다.
    delete_source_after_analysis: bool = True
    source_keep_min: int = 10              # 마지막 결과가 준비된 뒤 원본을 남겨 두는 시간(분). 0이면 바로
    # 분석이 실패(failed)한 영상의 원본은 다시 분석할 수 있게 자동 삭제하지 않는다.
    # 0이면 무기한 보관 (회원이 DELETE /videos/{id}로, 관리자가 관리자 웹에서 지울 수 있다).
    # 1 이상이면 실패한 지 이만큼(일) 지난 원본은 위 조건을 지켜 지운다
    failed_source_keep_days: int = 0
    clip_retention_days: int = 3           # 클립 보관 기간(일). 지나면 클립 파일과 사건을 지운다. 0이면 지우지 않는다
    retention_poll_sec: int = 600          # 원본·클립 정리를 확인하는 간격(초)
    # 한 회원이 동시에 올리는 중(조각 업로드)이거나 분석을 기다리는(queued/processing) 영상 수 한도
    max_active_uploads: int = 60

    # ===== 메일 발송 (비밀번호 재설정 인증번호) =====
    # SMTP_HOST가 비어 있으면 메일을 보내지 않고 서버 로그에 인증번호를 찍는다 (개발용).
    # Gmail 예: SMTP_HOST=smtp.gmail.com, SMTP_PORT=587, SMTP_SECURITY=starttls,
    #           SMTP_USER=보내는 Gmail 주소, SMTP_PASSWORD=그 계정의 '앱 비밀번호'(16자, 2단계 인증 필요)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_security: str = "starttls"        # starttls(보통 587) / ssl(보통 465) / none
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""                    # 보내는 사람 주소. 비우면 SMTP_USER
    smtp_from_name: str = "도로록"          # 받는 사람에게 보이는 이름
    smtp_timeout_sec: float = 10.0

    # ===== 관리자 =====
    # 여기 적은 이메일(쉼표 구분)로 가입한 회원은 서버를 켤 때·가입·로그인할 때 관리자(admin)가 된다
    admin_emails: str = ""

    # ===== 카카오 로그인 =====
    # 카카오 개발자 콘솔 > 내 애플리케이션 > 앱 ID(숫자). 앱이 보낸 토큰이 우리 앱에서 발급된 것인지 확인한다.
    # 비어 있으면 POST /auth/kakao 가 503을 돌려준다.
    kakao_app_id: str = ""
    # 인가 코드 방식(앱이 카카오 JS SDK로 받은 code를 보냄)에 필요. 앱 키 화면의 "REST API 키".
    # 비어 있으면 {code, redirect_uri} 요청이 503
    kakao_rest_api_key: str = ""
    # 카카오 로그인 > 보안 > Client Secret을 "사용함"으로 켰을 때만 넣는다
    kakao_client_secret: str = ""
    # 앱이 보낼 수 있는 redirect_uri 목록 (쉼표 구분). 카카오 콘솔 > 카카오 로그인 > Redirect URI와 같아야 한다
    kakao_redirect_uris: str = ("http://localhost:5173/oauth/kakao,https://localhost/oauth/kakao,"
                                "http://15.165.92.55:8000/oauth/kakao")

    # 분석기 선택
    #   mock: 워커 없이 가짜 사건 1건을 만든다 (sample01 사건 JSON을 본뜬 것). 앱 연동·테스트용.
    #   real: 작업 큐에 넣고, GPU PC 워커(gpu_worker/review_worker.py)가 가져가 분석한 결과를 받는다.
    analyzer: str = "mock"
    auto_analyze: bool = True              # 업로드가 끝나면 바로 분석 대기열(queued)에 넣을지

    # ANALYZER=real 설정
    # GPU 워커와 같은 값을 쓰는 비밀 토큰 (공백 없는 ASCII 32자 이상). 비어 있으면 서버가 켜지지 않는다.
    dororok_worker_token: str = ""
    gpu_queue_db: Path | None = None       # 작업 큐 SQLite 파일. 비우면 storage/gpu_queue.db (uploads 밖이어야 함)
    gpu_poll_sec: float = 5.0              # 큐에서 완료·실패를 확인하는 간격(초)


    @model_validator(mode="after")
    def _check_secrets(self):
        secret = self.jwt_secret
        if len(secret) < 32 or not secret.isascii() or any(c.isspace() for c in secret):
            raise ValueError("JWT_SECRET이 비었거나 짧음: 공백 없는 ASCII 32자 이상 랜덤 값을 .env에 넣으세요 "
                             "(만들기: python -c \"import secrets; print(secrets.token_urlsafe(48))\")")
        if self.smtp_security.lower() not in ("starttls", "ssl", "none"):
            raise ValueError("SMTP_SECURITY는 starttls / ssl / none 중 하나여야 함")
        if self.jwt_expire_days < 1:
            raise ValueError("JWT_EXPIRE_DAYS는 1 이상이어야 함")
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]

    @property
    def kakao_redirect_uri_list(self) -> list[str]:
        return [u.strip() for u in self.kakao_redirect_uris.split(",") if u.strip()]

    @property
    def admin_email_list(self) -> list[str]:
        return [e.strip().lower() for e in self.admin_emails.split(",") if e.strip()]

    @property
    def dev_mode(self) -> bool:
        """local/dev 환경이면 True. 테스트용 API(사건 직접 등록)는 이때만 열린다."""
        return self.app_env.lower() in ("local", "dev")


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


def gpu_queue_db() -> Path:
    return settings.gpu_queue_db or settings.storage_dir / "gpu_queue.db"
