import re
from datetime import datetime, timedelta, timezone

import jwt

from app.config import settings
from app.db import SessionLocal
from app.models import PasswordReset
from tests.conftest import API


def _signup(client, email="a@example.com", password="password123", name="하늘"):
    return client.post(f"{API}/auth/signup", json={"name": name, "email": email, "password": password})


def test_signup_ok_and_email_lowercased(client):
    r = _signup(client, email="  Hello.Case@Example.COM ")
    assert r.status_code == 201
    body = r.json()
    assert body["email"] == "hello.case@example.com"
    assert set(body) == {"user_id", "name", "email", "role", "login_type", "created_at"}
    assert body["role"] == "user" and body["login_type"] == "email"
    assert "password" not in str(body)


def test_signup_duplicate_email_409_case_insensitive(client):
    assert _signup(client, email="dup@example.com").status_code == 201
    r = _signup(client, email="DUP@example.com")
    assert r.status_code == 409
    assert r.json()["detail"] == "이미 가입된 이메일이에요."


def test_signup_validation_messages_are_korean_strings(client):
    r = _signup(client, email="short@example.com", password="1234567")
    assert r.status_code == 422 and r.json()["detail"] == "비밀번호는 8자 이상이어야 해요."
    r = _signup(client, email="not-an-email")
    assert r.status_code == 422 and r.json()["detail"] == "이메일 형식이 맞지 않아요."
    r = _signup(client, email="n@example.com", name="")
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)
    r = client.post(f"{API}/auth/signup", json={})
    assert r.status_code == 422 and isinstance(r.json()["detail"], str)


def test_login_ok_returns_token_and_user(client):
    _signup(client, email="login@example.com")
    r = client.post(f"{API}/auth/login", json={"email": "LOGIN@example.com", "password": "password123"})
    assert r.status_code == 200
    body = r.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 7 * 24 * 3600
    assert body["user"]["email"] == "login@example.com"
    claims = jwt.decode(body["access_token"], settings.jwt_secret, algorithms=["HS256"])
    assert claims["sub"] == str(body["user"]["user_id"])
    assert claims["exp"] - claims["iat"] == 7 * 24 * 3600


def test_login_bad_credentials_same_message(client):
    _signup(client, email="bad@example.com")
    wrong_pw = client.post(f"{API}/auth/login", json={"email": "bad@example.com", "password": "nope-nope"})
    no_user = client.post(f"{API}/auth/login", json={"email": "ghost@example.com", "password": "password123"})
    for r in (wrong_pw, no_user):
        assert r.status_code == 401
        assert r.json() == {"detail": "이메일 또는 비밀번호가 맞지 않아요."}


def test_me_requires_valid_bearer(client, make_user):
    headers, user, _ = make_user()
    r = client.get(f"{API}/auth/me", headers=headers)
    assert r.status_code == 200 and r.json()["email"] == user["email"]

    r = client.get(f"{API}/auth/me")
    assert r.status_code == 401 and r.json()["detail"] == "로그인이 필요해요."
    r = client.get(f"{API}/auth/me", headers={"Authorization": "Bearer garbage"})
    assert r.status_code == 401 and isinstance(r.json()["detail"], str)


def test_me_rejects_expired_and_wrongly_signed_tokens(client, make_user):
    _, user, _ = make_user()
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    expired = jwt.encode({"sub": str(user["user_id"]), "exp": past}, settings.jwt_secret, algorithm="HS256")
    r = client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401 and "만료" in r.json()["detail"]
    forged = jwt.encode({"sub": str(user["user_id"]), "exp": datetime.now(timezone.utc) + timedelta(days=1)},
                        "x" * 40, algorithm="HS256")
    assert client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {forged}"}).status_code == 401
    unsigned = jwt.encode({"sub": str(user["user_id"]), "exp": datetime.now(timezone.utc) + timedelta(days=1)}, None, algorithm="none")
    assert client.get(f"{API}/auth/me", headers={"Authorization": f"Bearer {unsigned}"}).status_code == 401


def test_cors_preflight_for_capacitor_origin(client):
    r = client.options(f"{API}/auth/login", headers={
        "Origin": "https://localhost", "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "authorization,content-type"})
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "https://localhost"
    assert "authorization" in r.headers["access-control-allow-headers"].lower()
    r = client.options(f"{API}/auth/login", headers={
        "Origin": "https://evil.example", "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in r.headers


# ---------- 비밀번호 재설정 ----------

def _grab_code(capsys, email):
    out = capsys.readouterr().out
    found = re.findall(re.escape(email) + r" → (\d{6})", out)
    return found[-1] if found else None


def test_password_reset_flow(client, capsys):
    _signup(client, email="reset@example.com", password="oldpassword1")
    r = client.post(f"{API}/auth/password-reset/request", json={"email": "Reset@example.com"})
    assert r.status_code == 200 and r.json() == {"expires_in": 300}
    code = _grab_code(capsys, "reset@example.com")
    assert code and len(code) == 6

    bad = "000000" if code != "000000" else "111111"
    r = client.post(f"{API}/auth/password-reset/verify", json={"email": "reset@example.com", "code": bad})
    assert r.status_code == 400 and r.json()["detail"].startswith("인증번호가 맞지 않거나 만료됐어요")
    r = client.post(f"{API}/auth/password-reset/verify", json={"email": "reset@example.com", "code": code})
    assert r.status_code == 200 and r.json() == {"verified": True}

    r = client.post(f"{API}/auth/password-reset/confirm",
                    json={"email": "reset@example.com", "code": code, "new_password": "short"})
    assert r.status_code == 422 and r.json()["detail"] == "비밀번호는 8자 이상이어야 해요."
    r = client.post(f"{API}/auth/password-reset/confirm",
                    json={"email": "reset@example.com", "code": code, "new_password": "newpassword1"})
    assert r.status_code == 200

    # 번호는 한 번만 쓸 수 있고, 비밀번호가 바뀐다
    r = client.post(f"{API}/auth/password-reset/confirm",
                    json={"email": "reset@example.com", "code": code, "new_password": "another-pass1"})
    assert r.status_code == 400
    assert client.post(f"{API}/auth/login", json={"email": "reset@example.com", "password": "oldpassword1"}).status_code == 401
    assert client.post(f"{API}/auth/login", json={"email": "reset@example.com", "password": "newpassword1"}).status_code == 200


def test_password_reset_does_not_reveal_unknown_email(client, capsys):
    r = client.post(f"{API}/auth/password-reset/request", json={"email": "nobody@example.com"})
    assert r.status_code == 200 and r.json() == {"expires_in": 300}
    assert _grab_code(capsys, "nobody@example.com") is None
    r = client.post(f"{API}/auth/password-reset/verify", json={"email": "nobody@example.com", "code": "123456"})
    _signup(client, email="known@example.com")
    r2 = client.post(f"{API}/auth/password-reset/verify", json={"email": "known@example.com", "code": "123456"})
    assert r.status_code == r2.status_code == 400 and r.json() == r2.json()


def test_password_reset_locks_after_max_attempts(client, capsys):
    _signup(client, email="lock@example.com")
    client.post(f"{API}/auth/password-reset/request", json={"email": "lock@example.com"})
    code = _grab_code(capsys, "lock@example.com")
    bad = "000000" if code != "000000" else "111111"
    for _ in range(settings.password_reset_max_attempts):
        assert client.post(f"{API}/auth/password-reset/verify", json={"email": "lock@example.com", "code": bad}).status_code == 400
    # 맞는 번호여도 이미 잠김
    r = client.post(f"{API}/auth/password-reset/verify", json={"email": "lock@example.com", "code": code})
    assert r.status_code == 400


def test_password_reset_expired_code_rejected(client, capsys):
    _signup(client, email="expire@example.com")
    client.post(f"{API}/auth/password-reset/request", json={"email": "expire@example.com"})
    code = _grab_code(capsys, "expire@example.com")
    db = SessionLocal()
    try:
        for pr in db.query(PasswordReset).all():
            pr.expires_at = datetime.now() - timedelta(seconds=1)
        db.commit()
    finally:
        db.close()
    r = client.post(f"{API}/auth/password-reset/verify", json={"email": "expire@example.com", "code": code})
    assert r.status_code == 400


def test_password_reset_new_request_invalidates_old_code(client, capsys, monkeypatch):
    import app.services.auth_service as svc
    monkeypatch.setattr(svc, "RESET_RESEND_MIN_SEC", 0)
    _signup(client, email="twice@example.com")
    client.post(f"{API}/auth/password-reset/request", json={"email": "twice@example.com"})
    first = _grab_code(capsys, "twice@example.com")
    client.post(f"{API}/auth/password-reset/request", json={"email": "twice@example.com"})
    second = _grab_code(capsys, "twice@example.com")
    if first != second:
        r = client.post(f"{API}/auth/password-reset/verify", json={"email": "twice@example.com", "code": first})
        assert r.status_code == 400
    r = client.post(f"{API}/auth/password-reset/verify", json={"email": "twice@example.com", "code": second})
    assert r.status_code == 200


def test_health_and_existing_routes_still_work(client):
    assert client.get("/health").json()["status"] == "ok"


def test_password_reset_code_sent_by_mail(client, monkeypatch):
    """SMTP_HOST가 있으면 인증번호를 메일로 보낸다 (로그에는 번호를 남기지 않음)."""
    import threading
    from app.config import settings
    from app.services import mail_service

    sent = []
    done = threading.Event()

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            sent.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context=None):
            sent.append(("starttls",))

        def login(self, user, password):
            sent.append(("login", user))

        def send_message(self, msg):
            sent.append(("send", msg["To"], msg["Subject"], msg.get_content()))
            done.set()

    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_user", "bot@example.com")
    monkeypatch.setattr(settings, "smtp_password", "app-password")
    monkeypatch.setattr(mail_service.smtplib, "SMTP", FakeSMTP)

    _signup(client, email="mail@example.com", password="oldpassword1")
    r = client.post(f"{API}/auth/password-reset/request", json={"email": "mail@example.com"})
    assert r.status_code == 200
    assert done.wait(5)
    assert ("connect", "smtp.example.com", 587) in sent and ("starttls",) in sent and ("login", "bot@example.com") in sent
    _, to, subject, body = [s for s in sent if s[0] == "send"][0]
    assert to == "mail@example.com" and "인증번호" in subject
    code = re.search(r"\b(\d{6})\b", body).group(1)
    r = client.post(f"{API}/auth/password-reset/verify", json={"email": "mail@example.com", "code": code})
    assert r.status_code == 200


def test_change_password(client):
    _signup(client, email="change@example.com", password="oldpassword1")
    token = client.post(f"{API}/auth/login", json={"email": "change@example.com", "password": "oldpassword1"}).json()["access_token"]
    h = {"Authorization": f"Bearer {token}"}
    url = f"{API}/auth/me/password"

    assert client.patch(url, json={"current_password": "x", "new_password": "newpassword2"}).status_code == 401  # 로그인 필요
    r = client.patch(url, headers=h, json={"current_password": "wrongpass1", "new_password": "newpassword2"})
    assert r.status_code == 401 and r.json()["detail"] == "지금 비밀번호가 맞지 않아요."
    r = client.patch(url, headers=h, json={"current_password": "oldpassword1", "new_password": "short"})
    assert r.status_code == 422 and "8자" in r.json()["detail"]
    r = client.patch(url, headers=h, json={"current_password": "oldpassword1", "new_password": "oldpassword1"})
    assert r.status_code == 400

    r = client.patch(url, headers=h, json={"current_password": "oldpassword1", "new_password": "newpassword2"})
    assert r.status_code == 200, r.text
    assert client.post(f"{API}/auth/login", json={"email": "change@example.com", "password": "oldpassword1"}).status_code == 401
    assert client.post(f"{API}/auth/login", json={"email": "change@example.com", "password": "newpassword2"}).status_code == 200
    assert client.get(f"{API}/auth/me", headers=h).status_code == 200  # 쓰던 토큰은 그대로


def test_change_password_kakao_only_user(client, monkeypatch):
    from app.config import settings
    from app.services import kakao_service
    monkeypatch.setattr(settings, "kakao_app_id", "12345")
    monkeypatch.setattr(kakao_service, "fetch_profile",
                        lambda t: {"kakao_id": "pw-change-1", "email": None, "nickname": "카카오"})
    token = client.post(f"{API}/auth/kakao", json={"access_token": "t"}).json()["access_token"]
    r = client.patch(f"{API}/auth/me/password", headers={"Authorization": f"Bearer {token}"},
                     json={"current_password": "anything1", "new_password": "newpassword2"})
    assert r.status_code == 400 and "카카오" in r.json()["detail"]
