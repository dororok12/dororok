"""메일 발송 (SMTP). 지금은 비밀번호 재설정 인증번호에만 쓴다.

SMTP_HOST가 비어 있으면 보내지 않고 서버 로그에 내용을 찍는다 (개발용).
보내기는 별도 스레드에서 한다: 응답이 메일 서버를 기다리지 않고, 응답 시간으로 가입 여부를 알 수 없게 하려고.
"""
import smtplib
import ssl
import threading
from email.message import EmailMessage
from email.utils import formataddr

from app.config import settings


def enabled() -> bool:
    return bool(settings.smtp_host.strip())


def _build(to: str, subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    sender = (settings.smtp_from or settings.smtp_user).strip()
    msg["From"] = formataddr((settings.smtp_from_name, sender)) if settings.smtp_from_name else sender
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    return msg


def send_now(to: str, subject: str, body: str) -> None:
    """바로 보낸다 (실패하면 예외). 테스트·관리용."""
    msg = _build(to, subject, body)
    host, port, timeout = settings.smtp_host.strip(), settings.smtp_port, settings.smtp_timeout_sec
    security = settings.smtp_security.lower()
    if security == "ssl":
        server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(host, port, timeout=timeout)
    with server:
        if security == "starttls":
            server.starttls(context=ssl.create_default_context())
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


def send(to: str, subject: str, body: str, *, log_text: str) -> None:
    """메일을 보낸다(백그라운드). SMTP 설정이 없으면 log_text를 서버 로그에 찍는다."""
    if not enabled():
        print(f"[mail] SMTP 미설정, 메일 대신 로그: {log_text}", flush=True)
        return

    def run():
        try:
            send_now(to, subject, body)
            print(f"[mail] 보냄: {to} / {subject}", flush=True)
        except Exception as e:  # 메일 실패가 서버를 멈추게 하지 않는다 (인증번호는 로그에 남기지 않음)
            print(f"[mail] 보내기 실패: {to} / {e.__class__.__name__}: {e}", flush=True)

    threading.Thread(target=run, name="mail", daemon=True).start()
