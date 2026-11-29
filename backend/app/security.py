"""비밀번호 해시, 로그인 토큰(JWT), 인증번호 해시.

GPU 워커 API(/gpu)는 이 파일을 쓰지 않는다. 워커는 DOROROK_WORKER_TOKEN으로 따로 인증한다.
"""
import hashlib
import hmac
from datetime import datetime, timedelta, timezone

import jwt
from pwdlib import PasswordHash

from app.config import settings

_hasher = PasswordHash.recommended()  # argon2id
# 없는 이메일로 로그인할 때도 해시 검사를 한 번 해서, 응답 시간으로 가입 여부를 알 수 없게 한다
_DUMMY_HASH = _hasher.hash("dororok-dummy-password")

ALGORITHM = "HS256"


class TokenError(Exception):
    """토큰이 잘못됐거나 만료됨. args[0]은 앱에 보여 줄 한국어 문장."""


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """password_hash가 None(가입 안 된 이메일)이어도 같은 시간만큼 쓰고 False를 돌려준다."""
    if password_hash is None:
        _hasher.verify(password, _DUMMY_HASH)
        return False
    try:
        return _hasher.verify(password, password_hash)
    except Exception:
        return False


def token_expires_in() -> int:
    return settings.jwt_expire_days * 24 * 3600


def create_access_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    payload = {"sub": str(user_id), "iat": now, "exp": now + timedelta(seconds=token_expires_in())}
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def decode_access_token(token: str) -> int:
    """토큰이 맞으면 user_id, 아니면 TokenError."""
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM], options={"require": ["sub", "exp"]})
        return int(data["sub"])
    except jwt.ExpiredSignatureError:
        raise TokenError("로그인이 만료됐어요. 다시 로그인해 주세요.") from None
    except (jwt.PyJWTError, ValueError, KeyError):
        raise TokenError("로그인 정보가 올바르지 않아요. 다시 로그인해 주세요.") from None


def hash_reset_code(user_id: int, code: str) -> str:
    """인증번호는 6자리 숫자라 DB가 새도 쉽게 풀리지 않게 서버 비밀 값을 섞어 해시한다."""
    msg = f"password-reset:{user_id}:{code}".encode()
    return hmac.new(settings.jwt_secret.encode(), msg, hashlib.sha256).hexdigest()
