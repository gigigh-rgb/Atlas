"""Логика регистрации по почте без aiogram (чтобы её можно было проверять тестами).
Коды хранятся только в виде HMAC-хэша, срок жизни ограничен, есть защита от частых запросов и подбора."""
import hashlib
import hmac
import re
import secrets
import sqlite3
import time

CODE_TTL = 600           # срок жизни кода, секунд
MAX_ATTEMPTS = 5         # неверных попыток на один код
LOCK_SECONDS = 900       # блокировка после исчерпания попыток
RESEND_COOLDOWN = 60     # пауза между отправками
MAX_PER_HOUR_USER = 5    # писем в час на один Telegram-аккаунт
MAX_PER_HOUR_EMAIL = 5   # писем в час на один адрес (защита от «заваливания» чужой почты)
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]{1,64}@[A-Za-z0-9.\-]{1,190}\.[A-Za-z]{2,24}$")


def normalize_email(raw):
    value = (raw or "").strip().lower()
    return value if len(value) <= 254 and EMAIL_RE.match(value) and ".." not in value else None


def email_key(email):
    """Ключ уникальности: у Gmail точки и часть после «+» не меняют адрес, поэтому их убираем."""
    local, domain = email.strip().lower().rsplit("@", 1)
    if domain in ("gmail.com", "googlemail.com"):
        local = local.split("+", 1)[0].replace(".", "")
        domain = "gmail.com"
    else:
        local = local.split("+", 1)[0]
    return f"{local}@{domain}"


def mask_email(email):
    local, domain = email.rsplit("@", 1)
    return f"{local[:1]}{'*' * max(2, min(len(local) - 1, 6))}@{domain}"


class Registration:
    def __init__(self, db, secret_key, mailer, clock=time.time):
        self.db, self.mailer, self.clock = db, mailer, clock
        self._key = hashlib.sha256(("regcode|" + secret_key).encode("utf-8")).digest()

    def _hash(self, telegram_id, key, code):
        return hmac.new(self._key, f"{telegram_id}|{key}|{code}".encode("utf-8"), hashlib.sha256).hexdigest()

    def is_registered(self, telegram_id):
        return self.db.get_user(telegram_id) is not None

    async def request_code(self, telegram_id, raw_email):
        """Возвращает (статус, число). Статусы: sent, invalid, taken, locked, cooldown, limit, unavailable, failed."""
        email = normalize_email(raw_email)
        if not email:
            return "invalid", 0
        key, now = email_key(email), int(self.clock())
        if self.db.user_by_email_key(key) is not None:
            return "taken", 0  # адрес уже зарегистрирован: письмо не отправляем
        code_row = self.db.get_code(telegram_id)
        if code_row and code_row["locked_until"] > now:
            return "locked", code_row["locked_until"] - now
        wait = RESEND_COOLDOWN - (now - self.db.last_email_request(telegram_id))
        if wait > 0:
            return "cooldown", wait
        hour_ago = now - 3600
        if (self.db.count_email_requests(hour_ago, telegram_id=telegram_id) >= MAX_PER_HOUR_USER
                or self.db.count_email_requests(hour_ago, email_key=key) >= MAX_PER_HOUR_EMAIL):
            return "limit", 0
        if not self.mailer.configured:
            return "unavailable", 0
        code = f"{secrets.randbelow(1000000):06d}"
        self.db.log_email_request(telegram_id, key, now)  # считаем запрос до отправки, чтобы нельзя было долбить сбоями
        self.db.put_code(telegram_id, email, key, self._hash(telegram_id, key, code), now + CODE_TTL)
        try:
            await self.mailer.send_code(email, code, CODE_TTL // 60)
        except Exception:
            self.db.clear_code(telegram_id)
            return "failed", 0
        return "sent", 0

    def verify(self, telegram_id, raw_code):
        """Возвращает (статус, число). Статусы: ok, wrong, expired, none, locked, taken."""
        now = int(self.clock())
        row = self.db.get_code(telegram_id)
        if not row:
            return "none", 0
        if row["locked_until"] > now:
            return "locked", row["locked_until"] - now
        if not row["code_hash"]:
            return "none", 0
        if now > row["expires_at"]:
            self.db.clear_code(telegram_id)
            return "expired", 0
        code = re.sub(r"\s+", "", raw_code or "")
        if not (code.isdigit() and len(code) == 6) or not hmac.compare_digest(
                self._hash(telegram_id, row["email_key"], code), row["code_hash"]):
            attempts = self.db.bump_attempts(telegram_id)
            if attempts >= MAX_ATTEMPTS:
                self.db.clear_code(telegram_id, lock_until=now + LOCK_SECONDS)
                return "locked", LOCK_SECONDS
            return "wrong", MAX_ATTEMPTS - attempts
        try:
            self.db.create_user(telegram_id, row["email"], row["email_key"])
        except sqlite3.IntegrityError:
            self.db.clear_code(telegram_id)
            return "taken", 0
        self.db.clear_code(telegram_id)
        return "ok", 0
