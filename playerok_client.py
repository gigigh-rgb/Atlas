"""Тонкая обёртка над PlayerokAPI. Всё общение с площадкой идёт через этот модуль,
чтобы при смене библиотеки правки были только здесь."""
import logging
import os

from PlayerokAPI import Account, PlayerokError, UnauthorizedError  # noqa: F401  (реэкспорт для обработчиков)

log = logging.getLogger("playerok_bot.client")

# Незавершённые входы по коду из почты: telegram_id -> Account
_PENDING = {}


def make_account(token=None):
    """Создаёт Account. Если задана переменная PROXY_URL (например http://user:pass@host:port),
    пробует передать её библиотеке. Если библиотека не принимает параметр proxy, работает без прокси."""
    kwargs = {"token": token} if token else {}
    proxy = os.environ.get("PROXY_URL", "").strip()
    if proxy:
        try:
            return Account(proxy=proxy, **kwargs)
        except TypeError:
            log.warning("Библиотека не принимает параметр proxy: PROXY_URL игнорируется")
    return Account(**kwargs)


def describe_error(exc):
    """Короткое понятное сообщение вместо страницы с HTML (например, от защиты DDoS-Guard)."""
    text = str(exc)
    low = text.lower()
    if "ddos-guard" in low or "<!doctype html" in low or low.lstrip().startswith("403"):
        return ("Playerok блокирует запросы с этого сервера (защита DDoS-Guard, ответ 403). "
                "Попробуй вход по токену: /login → «По токену». Если и так не получится, "
                "значит, с этого сервера бот не сможет работать с Playerok.")
    return text[:300]


def _describe(me):
    balance = getattr(getattr(me, "balance", None), "available", None)
    return {"id": str(getattr(me, "id", "")), "username": getattr(me, "username", "") or "", "balance": balance}


async def verify_token(token):
    """Проверяет токен запросом профиля. UnauthorizedError — токен недействителен."""
    async with make_account(token) as acc:
        return _describe(await acc.get_me())


async def _close_pending(user_id):
    acc = _PENDING.pop(user_id, None)
    if acc is not None:
        try:
            await acc.__aexit__(None, None, None)
        except Exception:
            log.debug("Не удалось закрыть незавершённый вход %s", user_id, exc_info=True)


async def cancel_email_login(user_id):
    await _close_pending(user_id)


async def start_email_login(user_id, email):
    """Шаг 1: отправляет код на почту."""
    await _close_pending(user_id)
    acc = make_account()
    await acc.__aenter__()
    try:
        await acc.auth.send_otp(email)
    except Exception:
        await acc.__aexit__(None, None, None)
        raise
    _PENDING[user_id] = acc


async def confirm_email_code(user_id, email, code):
    """Шаг 2: подтверждает код. Возвращает токен или None, если нужен код второго фактора (2FA)."""
    acc = _PENDING.get(user_id)
    if acc is None:
        raise RuntimeError("Вход не начат или устарел. Начни заново: /login")
    await acc.auth.confirm_otp(email, code)
    return getattr(acc, "token", None) or None


async def confirm_second_factor(user_id, code):
    """Шаг 3 (только при включённой 2FA). ВНИМАНИЕ: сигнатуру confirm_second_factor
    библиотека в описании не показывает — сверить с playerok-api.readthedocs.io."""
    acc = _PENDING.get(user_id)
    if acc is None:
        raise RuntimeError("Вход не начат или устарел. Начни заново: /login")
    await acc.auth.confirm_second_factor(code)
    return getattr(acc, "token", None) or None


async def finish_email_login(user_id):
    """Закрывает временную сессию после получения токена."""
    await _close_pending(user_id)
