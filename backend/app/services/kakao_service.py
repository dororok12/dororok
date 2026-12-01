"""카카오 로그인.

흐름: 앱이 카카오 SDK로 로그인 → 카카오 액세스 토큰을 POST /auth/kakao 로 보냄
     → 서버가 카카오에 (1) 우리 앱에서 발급된 토큰인지 (2) 누구인지 물어봄 → 우리 로그인 토큰(JWT) 발급

회원 찾기 순서
    1) 같은 카카오 회원번호(kakao_id)로 가입한 회원
    2) 카카오가 '확인된 이메일'이라고 알려 준 이메일로 이미 가입한 회원 → 그 회원에 카카오를 연결
    3) 없으면 새로 가입 (비밀번호 없음, 이메일은 확인된 것만 저장)
"""
import json
import urllib.error
import urllib.request

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.models import User
from app.models.user import Role
from app.services.auth_service import AuthError, apply_admin_emails, get_by_email

_TOKEN_INFO_URL = "https://kapi.kakao.com/v1/user/access_token_info"
_ME_URL = "https://kapi.kakao.com/v2/user/me"
BAD_TOKEN = "카카오 로그인 정보가 올바르지 않아요. 다시 로그인해 주세요."


def _get(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (400, 401):
            raise AuthError(BAD_TOKEN, 401) from None
        raise AuthError("카카오 서버에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.", 502) from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise AuthError("카카오 서버에 연결하지 못했어요. 잠시 뒤 다시 시도해 주세요.", 502) from None


def fetch_profile(access_token: str) -> dict:
    """카카오에 토큰을 확인하고 {kakao_id, email(확인된 것만, 없으면 None), nickname}을 돌려준다.

    테스트에서는 이 함수를 바꿔 끼운다.
    """
    info = _get(_TOKEN_INFO_URL, access_token)
    if str(info.get("app_id")) != settings.kakao_app_id.strip():
        raise AuthError(BAD_TOKEN, 401)  # 다른 앱에서 발급된 토큰
    me = _get(_ME_URL, access_token)
    if not me.get("id"):
        raise AuthError(BAD_TOKEN, 401)
    account = me.get("kakao_account") or {}
    email = account.get("email")
    if not (email and account.get("is_email_valid") and account.get("is_email_verified")):
        email = None
    nickname = ((account.get("profile") or {}).get("nickname")
                or (me.get("properties") or {}).get("nickname"))
    return {"kakao_id": str(me["id"]), "email": email.strip().lower() if email else None, "nickname": nickname}


def login(db: Session, access_token: str) -> tuple[User, bool]:
    """(회원, 새로 가입했는지)"""
    if not settings.kakao_app_id.strip():
        raise AuthError("카카오 로그인이 아직 설정되지 않았어요.", 503)
    p = fetch_profile(access_token)
    user = db.query(User).filter(User.kakao_id == p["kakao_id"]).first()
    created = False
    if user is None and p["email"]:
        user = get_by_email(db, p["email"])
        if user is not None:
            if user.kakao_id:  # 이미 다른 카카오 계정과 연결된 이메일
                raise AuthError("이 이메일은 다른 카카오 계정과 연결돼 있어요.", 409)
            user.kakao_id = p["kakao_id"]
            db.commit()
    if user is None:
        name = (p["nickname"] or "카카오 사용자").strip()[:50] or "카카오 사용자"
        user = User(name=name, email=p["email"], password_hash=None, kakao_id=p["kakao_id"], role=Role.USER)
        db.add(user)
        try:
            db.commit()
        except IntegrityError:  # 같은 카카오 계정으로 동시에 두 번 로그인
            db.rollback()
            user = db.query(User).filter(User.kakao_id == p["kakao_id"]).first()
            if user is None:
                raise AuthError(BAD_TOKEN, 409) from None
        else:
            created = True
        db.refresh(user)
    apply_admin_emails(db, user)
    return user, created
