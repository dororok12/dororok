"""라우터에서 Depends로 받아 쓰는 공통 의존성."""
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import TokenError, decode_access_token

_bearer = HTTPBearer(auto_error=False)
_AUTH_HEADER = {"WWW-Authenticate": "Bearer"}


def user_from_token(db: Session, token: str) -> User:
    """토큰으로 회원을 찾는다. 잘못됐거나 만료됐거나 탈퇴한 회원이면 401."""
    try:
        user_id = decode_access_token(token)
    except TokenError as e:
        raise HTTPException(401, str(e), headers=_AUTH_HEADER) from None
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(401, "로그인 정보가 올바르지 않아요. 다시 로그인해 주세요.", headers=_AUTH_HEADER)
    return user


def get_current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                     db: Session = Depends(get_db)) -> User:
    """Authorization: Bearer <access_token> 으로 로그인한 회원. 없거나 틀리면 401."""
    if creds is None or not creds.credentials:
        raise HTTPException(401, "로그인이 필요해요.", headers=_AUTH_HEADER)
    return user_from_token(db, creds.credentials)


def get_admin_user(user: User = Depends(get_current_user)) -> User:
    """관리자(role=admin)만. 일반 회원이면 403."""
    if not user.is_admin:
        raise HTTPException(403, "관리자만 쓸 수 있어요.")
    return user
