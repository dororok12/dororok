"""회원가입·로그인·비밀번호 재설정 로직. 라우터(routers/auth.py)가 부른다.

오류 문구(AuthError.args[0])는 앱이 detail을 그대로 화면에 보여 주므로 한국어 문장으로 쓴다.
"""
import hmac
import shutil
import secrets
from datetime import datetime, timedelta

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import ChunkUpload, PasswordReset, User, Video
from app.models.user import Role
from app.models.video import VideoStatus
from app.security import hash_password, hash_reset_code, verify_password
from app.services import mail_service

RESET_RESEND_MIN_SEC = 30  # 이 시간 안에 다시 요청하면 새 번호를 만들지 않는다 (메일 폭탄 방지)

BAD_LOGIN = "이메일 또는 비밀번호가 맞지 않아요."
BAD_RESET_CODE = "인증번호가 맞지 않거나 만료됐어요. 인증번호를 다시 요청해 주세요."


class AuthError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


def get_by_email(db: Session, email: str) -> User | None:
    return db.query(User).filter(User.email == email.strip().lower()).first()


def apply_admin_emails(db: Session, user: User | None = None) -> None:
    """ADMIN_EMAILS에 있는 이메일의 회원을 관리자로 만든다. user를 주면 그 회원만 확인한다."""
    emails = settings.admin_email_list
    if not emails:
        return
    users = [user] if user is not None else db.query(User).filter(User.email.in_(emails)).all()
    changed = False
    for u in users:
        if u.email in emails and u.role != Role.ADMIN:
            u.role, changed = Role.ADMIN, True
    if changed:
        db.commit()


def signup(db: Session, name: str, email: str, password: str) -> User:
    if get_by_email(db, email):
        raise AuthError("이미 가입된 이메일이에요.", 409)
    user = User(name=name, email=email, password_hash=hash_password(password), role=Role.USER)
    db.add(user)
    try:
        db.commit()
    except IntegrityError:  # 동시에 같은 이메일로 가입한 경우
        db.rollback()
        raise AuthError("이미 가입된 이메일이에요.", 409) from None
    db.refresh(user)
    apply_admin_emails(db, user)
    return user


def login(db: Session, email: str, password: str) -> User:
    user = get_by_email(db, email)
    if not verify_password(password, user.password_hash if user else None) or user is None:
        raise AuthError(BAD_LOGIN, 401)
    apply_admin_emails(db, user)
    return user


def change_password(db: Session, user: User, current_password: str, new_password: str) -> None:
    """로그인한 회원이 지금 비밀번호를 확인하고 새 비밀번호로 바꾼다. 카카오로만 가입한 회원은 비밀번호가 없어 400."""
    if not user.password_hash:
        raise AuthError("카카오로 가입한 계정은 비밀번호가 없어요. 카카오 로그인을 이용해 주세요.", 400)
    if not verify_password(current_password, user.password_hash):
        raise AuthError("지금 비밀번호가 맞지 않아요.", 401)
    if current_password == new_password:
        raise AuthError("지금 비밀번호와 다른 비밀번호를 입력해 주세요.", 400)
    user.password_hash = hash_password(new_password)
    db.execute(update(PasswordReset).where(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
               .values(used_at=datetime.now()))  # 받아 둔 재설정 인증번호는 무효
    db.commit()


# ---------- 회원 탈퇴 ----------

def withdraw(db: Session, user: User, password: str | None, *, check_password: bool = True) -> None:
    """회원과 그 회원의 영상·클립·분석 결과·업로드 중인 조각을 전부 지운다. 되돌릴 수 없다.

    비밀번호로 가입한 회원은 비밀번호를 다시 확인한다 (카카오로만 가입한 회원은 확인 없이).
    분석 중인 영상이 있으면 GPU 작업과 엇갈리지 않게 409 (끝난 뒤 다시).
    """
    from app.services import chunk_service, video_service  # 순환 import 방지

    if check_password and user.password_hash and not verify_password(password or "", user.password_hash):
        raise AuthError("비밀번호가 맞지 않아요.", 401)
    busy = db.query(Video).filter(Video.user_id == user.id, Video.status.in_(VideoStatus.BUSY)).count()
    if busy:
        raise AuthError(f"분석 중인 영상이 {busy}개 있어요. 분석이 끝난 뒤 다시 시도해 주세요.", 409)
    for v in db.query(Video).filter(Video.user_id == user.id).all():
        video_service.delete_video(db, v)
    for up in db.query(ChunkUpload).filter(ChunkUpload.user_id == user.id).all():
        shutil.rmtree(chunk_service.chunk_dir(up.id), ignore_errors=True)
        db.delete(up)
    db.query(PasswordReset).filter(PasswordReset.user_id == user.id).delete()
    db.delete(user)
    db.commit()
    print(f"[auth] 회원 탈퇴: user_id={user.id}", flush=True)


# ---------- 비밀번호 재설정 ----------

def send_reset_code(email: str, code: str) -> None:
    """인증번호를 메일로 보낸다. SMTP_HOST가 비어 있으면 서버 로그에만 남긴다 (개발용)."""
    minutes = max(1, settings.password_reset_expire_sec // 60)
    body = (f"도로록 비밀번호 재설정 인증번호입니다.\n\n"
            f"    {code}\n\n"
            f"앱의 비밀번호 찾기 화면에 이 번호를 입력해 주세요. {minutes}분 동안 쓸 수 있어요.\n"
            f"직접 요청하지 않았다면 이 메일은 무시하셔도 됩니다. 비밀번호는 바뀌지 않아요.\n")
    mail_service.send(email, "[도로록] 비밀번호 재설정 인증번호", body,
                      log_text=f"비밀번호 재설정 인증번호 {email} → {code}")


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
