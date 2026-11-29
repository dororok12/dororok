"""회원가입·로그인·내 정보·비밀번호 재설정 API. 로직은 services/auth_service.py에 있다."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas.auth import (LoginIn, MessageOut, ResetConfirmIn, ResetRequestIn, ResetRequestOut, ResetVerifyIn,
                              ResetVerifyOut, SignupIn, TokenOut, UserOut)
from app.security import create_access_token, token_expires_in
from app.services import auth_service
from app.services.auth_service import AuthError

router = APIRouter(prefix="/auth", tags=["auth (로그인)"])


def _user_out(u: User) -> UserOut:
    return UserOut(user_id=u.id, name=u.name, email=u.email, created_at=u.created_at)


def _raise(e: AuthError):
    raise HTTPException(e.status_code, str(e)) from None


@router.post("/signup", response_model=UserOut, status_code=201, summary="회원가입")
def signup(body: SignupIn, db: Session = Depends(get_db)):
    """이메일은 소문자로 저장된다. 이미 가입된 이메일이면 409."""
    try:
        return _user_out(auth_service.signup(db, body.name, body.email, body.password))
    except AuthError as e:
        _raise(e)


@router.post("/login", response_model=TokenOut, summary="로그인 → access_token")
def login(body: LoginIn, db: Session = Depends(get_db)):
    """이메일·비밀번호가 맞지 않으면 401. 이후 모든 요청에 `Authorization: Bearer <access_token>`을 붙인다."""
    try:
        user = auth_service.login(db, body.email, body.password)
    except AuthError as e:
        _raise(e)
    return TokenOut(access_token=create_access_token(user.id), token_type="bearer",
                    expires_in=token_expires_in(), user=_user_out(user))


@router.get("/me", response_model=UserOut, summary="내 정보")
def me(user: User = Depends(get_current_user)):
    return _user_out(user)


@router.post("/password-reset/request", response_model=ResetRequestOut, summary="비밀번호 재설정 ① 인증번호 요청")
def password_reset_request(body: ResetRequestIn, db: Session = Depends(get_db)):
    """가입된 이메일이면 6자리 인증번호를 만든다 (지금은 메일 대신 서버 로그에 출력).
    가입 여부를 알 수 없게 없는 이메일이어도 똑같이 응답한다."""
    auth_service.request_reset(db, body.email)
    return ResetRequestOut(expires_in=settings.password_reset_expire_sec)


@router.post("/password-reset/verify", response_model=ResetVerifyOut, summary="비밀번호 재설정 ② 인증번호 확인")
def password_reset_verify(body: ResetVerifyIn, db: Session = Depends(get_db)):
    """번호가 맞으면 200, 틀리거나 만료되면 400. 번호는 이 요청으로 소모되지 않는다 (③에서 다시 보낸다)."""
    try:
        auth_service.check_reset_code(db, body.email, body.code)
    except AuthError as e:
        _raise(e)
    return ResetVerifyOut(verified=True)


@router.post("/password-reset/confirm", response_model=MessageOut, summary="비밀번호 재설정 ③ 새 비밀번호 저장")
def password_reset_confirm(body: ResetConfirmIn, db: Session = Depends(get_db)):
    try:
        auth_service.confirm_reset(db, body.email, body.code, body.new_password)
    except AuthError as e:
        _raise(e)
    return MessageOut(message="비밀번호를 바꿨어요. 새 비밀번호로 로그인해 주세요.")
