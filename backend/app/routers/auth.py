"""회원가입·로그인·내 정보·비밀번호 재설정 API. 로직은 services/auth_service.py에 있다."""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.deps import get_current_user
from app.models import User
from app.schemas.auth import (KakaoLoginIn, LoginIn, MessageOut, PasswordChangeIn, WithdrawIn, ResetConfirmIn, ResetRequestIn, ResetRequestOut, ResetVerifyIn,
                              ResetVerifyOut, SignupIn, TokenOut, UserOut)
from app.security import create_access_token, token_expires_in
from app.services import auth_service, kakao_service
from app.services.auth_service import AuthError

router = APIRouter(prefix="/auth", tags=["auth (로그인)"])


def _user_out(u: User) -> UserOut:
    return UserOut(user_id=u.id, name=u.name, email=u.email, role=u.role or "user", login_type=u.login_type,
                   created_at=u.created_at)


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


@router.post("/kakao", response_model=TokenOut, summary="카카오 로그인 (처음이면 자동 가입)")
def kakao_login(body: KakaoLoginIn, db: Session = Depends(get_db)):
    """두 가지 형식 중 하나로 보낸다.

    - **인가 코드** `{code, redirect_uri}` (카카오 JS SDK, 웹뷰 앱): 서버가 REST API 키로 코드를 토큰으로 바꾼다.
      redirect_uri는 KAKAO_REDIRECT_URIS 목록에 있어야 한다 (없으면 400). 코드는 한 번만 쓸 수 있다.
    - **액세스 토큰** `{access_token}`: 서버가 우리 앱(KAKAO_APP_ID)에서 발급된 토큰인지 확인한다.

    응답은 /auth/login과 같다 (+ is_new_user). 둘 다 없거나 둘 다 있으면 422, 코드·토큰이 틀리거나 만료되면 401,
    카카오 서버 오류면 502, 서버에 필요한 설정(KAKAO_REST_API_KEY / KAKAO_APP_ID)이 없으면 503.
    """
    has_token, has_code = bool(body.access_token), bool(body.code)
    if has_token == has_code:
        raise HTTPException(422, "카카오 로그인 정보가 없어요. code와 redirect_uri(또는 access_token) 중 하나만 보내 주세요.")
    try:
        if has_code:
            if not body.redirect_uri:
                raise HTTPException(422, "redirect_uri를 같이 보내 주세요.")
            user, created = kakao_service.login_with_code(db, body.code, body.redirect_uri)
        else:
            user, created = kakao_service.login(db, body.access_token)
    except AuthError as e:
        _raise(e)
    return TokenOut(access_token=create_access_token(user.id), token_type="bearer",
                    expires_in=token_expires_in(), user=_user_out(user), is_new_user=created)


@router.get("/me", response_model=UserOut, summary="내 정보")
def me(user: User = Depends(get_current_user)):
    return _user_out(user)


@router.patch("/me/password", response_model=MessageOut, summary="비밀번호 변경 (로그인한 상태)")
def change_password(body: PasswordChangeIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """지금 비밀번호를 확인하고 새 비밀번호(8자 이상)로 바꾼다.

    지금 비밀번호가 틀리면 401, 새 비밀번호가 지금과 같으면 400, 카카오로만 가입한 회원은 400.
    지금 쓰는 로그인 토큰은 그대로 쓸 수 있다.
    """
    try:
        auth_service.change_password(db, user, body.current_password, body.new_password)
    except AuthError as e:
        _raise(e)
    return MessageOut(message="비밀번호를 바꿨어요.")


@router.delete("/me", status_code=204, summary="회원 탈퇴")
def withdraw(body: WithdrawIn | None = None, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """내 계정과 내가 올린 영상·클립·분석 결과를 **전부 지운다** (되돌릴 수 없음).

    본문 `{"password": "..."}`: 비밀번호로 가입한 회원은 필수(틀리면 401). 카카오로만 가입한 회원은 본문 없이 보낸다.
    분석 중인 영상이 있으면 409. 탈퇴 후 그 토큰은 401이 된다.
    """
    try:
        auth_service.withdraw(db, user, body.password if body else None)
    except AuthError as e:
        _raise(e)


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
