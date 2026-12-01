"""회원과 비밀번호 재설정 인증번호."""
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class Role:
    USER = "user"
    ADMIN = "admin"
    ALL = (USER, ADMIN)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 항상 소문자로 저장. 카카오 회원은 이메일 제공에 동의하지 않았으면 null
    email: Mapped[str | None] = mapped_column(String(255), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(50))
    password_hash: Mapped[str | None] = mapped_column(String(255))            # argon2 해시. 카카오로만 가입했으면 null
    role: Mapped[str] = mapped_column(String(20), default="user", server_default="user")  # user / admin
    kakao_id: Mapped[str | None] = mapped_column(String(64), unique=True)     # 카카오 회원번호
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    @property
    def is_admin(self) -> bool:
        return self.role == Role.ADMIN

    @property
    def login_type(self) -> str:
        return "kakao" if self.kakao_id and not self.password_hash else "email"


class PasswordReset(Base):
    """비밀번호 재설정 인증번호. 번호 자체는 저장하지 않고 해시만 둔다."""
    __tablename__ = "password_resets"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0)                 # 틀린 횟수
    used_at: Mapped[datetime | None] = mapped_column(DateTime)                # 비밀번호를 바꾼 시각 (null이면 아직 안 씀)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
