"""회원가입·로그인·비밀번호 재설정 로직. 라우터(routers/auth.py)가 부른다.

오류 문구(AuthError.args[0])는 앱이 detail을 그대로 화면에 보여 주므로 한국어 문장으로 쓴다.
"""
import hmac
import secrets
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import PasswordReset, User
from app.security import hash_password, hash_reset_code, verify_password

RESET_RESEND_MIN_SEC = 30  # 이 시간 안에 다시 요청하면 새 번호를 만들지 않는다 (메일 폭탄 방지)

BAD_LOGIN = "이메일 또는 비밀번호가 맞지 않아요."
BAD_RESET_CODE = "인증번호가 맞지 않거나 만료됐어요. 인증번호를 다시 요청해 주세요."


class AuthError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def get_by_email(db: Session, email: str) -> User | None:
    return db.query(User).filter(User.email == email.strip().lower()).first()


def signup(db: Session, name: str, email: str, password: str) -> User:
    if get_by_email(db, email):
        raise AuthError("이미 가입된 이메일이에요.", 409)
    user = User(name=name, email=email, password_hash=hash_password(password))
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # 동시에 같은 이메일로 가입한 경우
        db.rollback()
        raise AuthError("이미 가입된 이메일이에요.", 409) from None
    db.refresh(user)
    return user


def login(db: Session, email: str, password: str) -> User:
    user = get_by_email(db, email)
    if not verify_password(password, user.password_hash if user else None) or user is None:
        raise AuthError(BAD_LOGIN, 401)
    return user


# ---------- 비밀번호 재설정 ----------

def send_reset_code(email: str, code: str) -> None:
    """인증번호를 보낸다. 아직 메일(SMTP) 발송이 없어서 서버 로그에만 남긴다 (개발용).

    SMTP를 붙일 때는 이 함수만 바꾸면 된다. 운영 서버 로그에 인증번호가 남으므로 로그 접근을 제한할 것.
    """
    print(f"[auth] 비밀번호 재설정 인증번호 (메일 발송 미구현, 로그로 대체): {email} → {code}", flush=True)


def request_reset(db: Session, email: str) -> None:
    """인증번호를 만들어 보낸다. 가입 여부는 응답으로 알 수 없게, 없는 이메일이어도 조용히 끝낸다."""
    user = get_by_email(db, email)
    if user is None:
        return
    now = datetime.now()
    latest = (db.query(PasswordReset).filter(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
              .order_by(PasswordReset.id.desc()).first())
    if latest and latest.created_at and now - latest.created_at < timedelta(seconds=RESET_RESEND_MIN_SEC) \
            and latest.expires_at > now:
        return
    db.execute(update(PasswordReset).where(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
               .values(used_at=now))  # 이전 번호는 무효
    code = f"{secrets.randbelow(10 ** 6):06d}"
    db.add(PasswordReset(user_id=user.id, code_hash=hash_reset_code(user.id, code), created_at=now,
                         expires_at=now + timedelta(seconds=settings.password_reset_expire_sec)))
    db.commit()
    send_reset_code(user.email, code)


def check_reset_code(db: Session, email: str, code: str) -> tuple[User, PasswordReset]:
    """번호가 맞으면 (회원, 재설정 기록). 틀리면 시도 횟수를 올리고 AuthError(400)."""
    user = get_by_email(db, email)
    now = datetime.now()
    reset = None
    if user is not None:
        reset = (db.query(PasswordReset).filter(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
                 .order_by(PasswordReset.id.desc()).first())
    if (user is None or reset is None or reset.expires_at <= now
            or reset.attempts >= settings.password_reset_max_attempts):
        raise AuthError(BAD_RESET_CODE, 400)
    if not hmac.compare_digest(reset.code_hash, hash_reset_code(user.id, code)):
        db.execute(update(PasswordReset).where(PasswordReset.id == reset.id)
                   .values(attempts=PasswordReset.attempts + 1))
        db.commit()
        raise AuthError(BAD_RESET_CODE, 400)
    return user, reset


def confirm_reset(db: Session, email: str, code: str, new_password: str) -> None:
    user, reset = check_reset_code(db, email, code)
    user.password_hash = hash_password(new_password)
    db.execute(update(PasswordReset).where(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
               .values(used_at=datetime.now()))
    db.commit()
