"""Отправка писем с кодом подтверждения. Два способа:
  smtp  — обычный SMTP (например Gmail с паролем приложения). На Railway он работает только на тарифе Pro и выше.
  brevo — HTTPS API сервиса Brevo (бесплатный тариф), работает на любых тарифах хостинга.
Выбор: переменная MAIL_BACKEND (smtp или brevo). Если не задана, берётся тот способ, для которого заданы данные."""
import asyncio
import json
import logging
import os
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage

log = logging.getLogger("playerok_bot.mailer")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


class MailError(Exception):
    """Письмо не отправлено. Текст безопасен для логов: без паролей и ключей."""


def _subject():
    return "Код подтверждения для бота"


def _body(code, ttl_minutes):
    return (f"Ваш код подтверждения: {code}\n\n"
            f"Код действует {ttl_minutes} минут. Никому его не сообщайте.\n"
            "Если вы не запрашивали код, просто проигнорируйте это письмо.")


class Mailer:
    def __init__(self, env=None):
        env = os.environ if env is None else env
        g = lambda key, default="": (env.get(key) or default).strip()
        self.smtp_host = g("SMTP_HOST", "smtp.gmail.com")
        self.smtp_port = int(g("SMTP_PORT", "587") or 587)
        self.smtp_user, self.smtp_password = g("SMTP_USER"), g("SMTP_PASSWORD")
        self.smtp_from = g("SMTP_FROM") or self.smtp_user
        self.smtp_security = g("SMTP_SECURITY", "ssl" if self.smtp_port == 465 else "starttls").lower()
        self.from_name = g("MAIL_FROM_NAME", "Бот-помощник")
        self.brevo_key, self.brevo_sender = g("BREVO_API_KEY"), g("BREVO_SENDER_EMAIL")
        self.brevo_url = g("BREVO_API_URL", BREVO_URL)
        backend = g("MAIL_BACKEND").lower()
        if backend not in ("smtp", "brevo"):
            backend = "smtp" if (self.smtp_user and self.smtp_password) else ("brevo" if self.brevo_key and self.brevo_sender else "")
        self.backend = backend

    @property
    def configured(self):
        if self.backend == "smtp":
            return bool(self.smtp_host and self.smtp_from and (self.smtp_security == "none" or (self.smtp_user and self.smtp_password)))
        if self.backend == "brevo":
            return bool(self.brevo_key and self.brevo_sender)
        return False

    def describe(self):
        return {"smtp": "SMTP", "brevo": "Brevo (HTTPS API)"}.get(self.backend, "не настроена") if self.configured else "не настроена"

    async def send_code(self, to_email, code, ttl_minutes=10):
        if not self.configured:
            raise MailError("отправка почты не настроена")
        if self.backend == "smtp":
            await asyncio.to_thread(self._send_smtp, to_email, code, ttl_minutes)
        else:
            await asyncio.to_thread(self._send_brevo, to_email, code, ttl_minutes)

    def _send_smtp(self, to_email, code, ttl_minutes):
        msg = EmailMessage()
        msg["Subject"], msg["To"] = _subject(), to_email
        msg["From"] = f"{self.from_name} <{self.smtp_from}>"
        msg.set_content(_body(code, ttl_minutes))
        try:
            if self.smtp_security == "ssl":
                server = smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=15, context=ssl.create_default_context())
            else:
                server = smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=15)
            with server:
                if self.smtp_security == "starttls":
                    server.starttls(context=ssl.create_default_context())
                if self.smtp_user and self.smtp_password:
                    server.login(self.smtp_user, self.smtp_password)
                server.send_message(msg)
        except (smtplib.SMTPException, OSError) as exc:
            raise MailError(f"SMTP: {type(exc).__name__}") from exc

    def _send_brevo(self, to_email, code, ttl_minutes):
        payload = {"sender": {"name": self.from_name, "email": self.brevo_sender}, "to": [{"email": to_email}],
                   "subject": _subject(), "textContent": _body(code, ttl_minutes)}
        request = urllib.request.Request(self.brevo_url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                         headers={"api-key": self.brevo_key, "content-type": "application/json", "accept": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                if response.status >= 300:
                    raise MailError(f"Brevo: статус {response.status}")
        except urllib.error.HTTPError as exc:
            raise MailError(f"Brevo: статус {exc.code}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise MailError(f"Brevo: {type(exc).__name__}") from exc
