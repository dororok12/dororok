"""로그인·회원가입·비밀번호 재설정 요청/응답 형식. 오류 문구는 앱이 그대로 보여 주므로 전부 한국어."""
from datetime import datetime

from pydantic import BaseModel, Field, field_validator

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def _clean_email(v: str) -> str:
    return v.strip().lower()


class SignupIn(BaseModel):
    name: str = Field(min_length=1, max_length=50, examples=["하늘"])
    email: str = Field(max_length=255, pattern=EMAIL_PATTERN, examples=["user@example.com"])
    password: str = Field(min_length=8, max_length=128, description="8자 이상", examples=["password123"])

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, v):
        return _clean_email(v) if isinstance(v, str) else v

    @field_validator("name", mode="before")
    @classmethod
    def _name(cls, v):
        return v.strip() if isinstance(v, str) else v


class LoginIn(BaseModel):
    email: str = Field(max_length=255, examples=["user@example.com"])
    password: str = Field(max_length=128, examples=["password123"])

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, v):
        return _clean_email(v) if isinstance(v, str) else v


class UserOut(BaseModel):
    user_id: int = Field(examples=[1])
    name: str = Field(examples=["하늘"])
    email: str | None = Field(description="카카오로 가입하며 이메일 제공에 동의하지 않았으면 null",
                              examples=["user@example.com"])
    role: str = Field("user", description="user(일반) / admin(관리자)", examples=["user"])
    login_type: str = Field("email", description="email(이메일·비밀번호) / kakao(카카오로만 가입)", examples=["email"])
    created_at: datetime


class KakaoLoginIn(BaseModel):
    """둘 중 하나로 보낸다: {access_token} 또는 {code, redirect_uri}."""
    access_token: str | None = Field(None, max_length=2048, description="카카오 액세스 토큰 (네이티브 SDK 등)")
    code: str | None = Field(None, max_length=2048, description="카카오 JS SDK가 준 인가 코드",
                             examples=["kakao-authorization-code"])
    redirect_uri: str | None = Field(None, max_length=512, description="인가 코드를 받을 때 앱이 쓴 리다이렉트 주소",
                                     examples=["https://localhost/oauth/kakao"])


class WithdrawIn(BaseModel):
    password: str | None = Field(None, max_length=128,
                                 description="비밀번호로 가입한 회원은 필수. 카카오로만 가입한 회원은 생략")


class TokenOut(BaseModel):
    access_token: str
    token_type: str = Field("bearer", examples=["bearer"])
    expires_in: int = Field(description="토큰 유효 시간(초)", examples=[604800])
    user: UserOut
    is_new_user: bool = Field(False, description="카카오 로그인으로 방금 가입했으면 true (환영 화면 등에 사용)")


class ResetRequestIn(BaseModel):
    email: str = Field(max_length=255, examples=["user@example.com"])

    @field_validator("email", mode="before")
    @classmethod
    def _email(cls, v):
        return _clean_email(v) if isinstance(v, str) else v


class ResetRequestOut(BaseModel):
    expires_in: int = Field(description="인증번호 유효 시간(초)", examples=[300])


class ResetVerifyIn(ResetRequestIn):
    code: str = Field(min_length=1, max_length=16, description="메일로 받은 6자리 인증번호", examples=["123456"])

    @field_validator("code", mode="before")
    @classmethod
    def _code(cls, v):
        return v.strip() if isinstance(v, str) else v


class ResetVerifyOut(BaseModel):
    verified: bool = True


class ResetConfirmIn(ResetVerifyIn):
    new_password: str = Field(min_length=8, max_length=128, description="새 비밀번호 (8자 이상)")


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=128, description="지금 비밀번호", examples=["password123"])
    new_password: str = Field(min_length=8, max_length=128, description="새 비밀번호 (8자 이상)",
                              examples=["newpassword456"])


class MessageOut(BaseModel):
    message: str
