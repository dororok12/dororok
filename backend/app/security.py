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


# ---------- 클립 서명 주소 ----------
# <video src>나 다운로드 링크는 Authorization 머리글을 못 보내므로, clip_url에 유효 시간이 있는 서명(?sig=)을 넣는다.
# 서명은 사건 ID에만 묶여 있고(누구 토큰인지는 담지 않음), 유효 시간이 지나면 못 쓴다.

def _clip_mac(event_id: int, exp: int) -> str:
    key = hashlib.sha256(b"clip-sign:" + settings.jwt_secret.encode()).digest()  # JWT 서명 키와 용도를 분리
    return hmac.new(key, f"clip:{event_id}:{exp}".encode(), hashlib.sha256).hexdigest()


def sign_clip(event_id: int, now: float | None = None) -> str:
    """?sig= 에 넣을 값: '<만료 unix초>.<HMAC>'"""
    import time
    exp = int((now if now is not None else time.time()) + settings.clip_url_ttl_sec)
    return f"{exp}.{_clip_mac(event_id, exp)}"


def verify_clip_sig(event_id: int, sig: str | None, now: float | None = None) -> bool:
    import time
    if not sig or "." not in sig:
        return False
    exp_s, mac = sig.split(".", 1)
    if not exp_s.isdigit():
        return False
    exp = int(exp_s)
    if exp < (now if now is not None else time.time()):
        return False
    return hmac.compare_digest(mac, _clip_mac(event_id, exp))
