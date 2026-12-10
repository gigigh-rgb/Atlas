import asyncio
import logging
import time

from PlayerokAPI import Account, EventType, UnauthorizedError

from matching import pick_reply
from playerok_client import make_account

log = logging.getLogger("playerok_bot.engine")
COOLDOWN_SECONDS = 3.0
DEFAULT_GREETING = "Здравствуйте! Отвечу в ближайшее время."


def message_author_id(message):
    """ID автора сообщения. В PlayerokAPI автор лежит в message.user; author_id оставлен как запасной вариант."""
    author = getattr(message, "user", None)
    value = getattr(author, "id", None) if author is not None else None
    if value is None:
        value = getattr(message, "author_id", None)
    return "" if value is None else str(value)


def is_service_message(message):
    """Системные сообщения (событие сделки и т.п.) и автоответы самой площадки отвечать не нужно."""
    return bool(getattr(message, "is_system", False) or getattr(message, "event", None)
                or getattr(message, "is_auto_response", False))


class AutoReplyManager:
    """Держит по одному слушателю чатов Playerok на владельца и отвечает по правилам."""

    def __init__(self, bot, db, vault, deliverer=None):
        self.bot, self.db, self.vault, self.deliverer = bot, db, vault, deliverer
        self._tasks = {}
        self._accounts = {}
        self._last_reply = {}

    def is_running(self, owner_id):
        task = self._tasks.get(owner_id)
        return task is not None and not task.done()

    def enabled(self, owner_id):
        return self.db.get_setting(owner_id, "autoreply_enabled", "0") == "1"

    async def start(self, owner_id):
        await self.stop(owner_id)
        row = self.db.get_account(owner_id)
        token = self.vault.decrypt(row["token_enc"]) if row else None
        if not token:
            return False
        self._tasks[owner_id] = asyncio.create_task(self._run(owner_id, token))
        return True

    def delivery_enabled(self, owner_id):
        return self.db.get_setting(owner_id, "delivery_enabled", "0") == "1"

    def should_run(self, owner_id):
        return self.enabled(owner_id) or self.delivery_enabled(owner_id)

    async def start_if_enabled(self, owner_id):
        return await self.start(owner_id) if self.should_run(owner_id) else False

    async def refresh(self, owner_id):
        """Запускает слушатель, если включён автоответ или автовыдача, иначе останавливает."""
        if self.should_run(owner_id):
            return await self.start(owner_id)
        await self.stop(owner_id)
        return True

    async def retry_delivery(self, owner_id, row_id):
        acc = self._accounts.get(owner_id)
        if acc is None or self.deliverer is None:
            return None  # слушатель не запущен
        return await self.deliverer.retry(owner_id, acc, row_id)

    async def stop(self, owner_id):
        task = self._tasks.pop(owner_id, None)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def start_all_enabled(self):
        for row in self.db.all_accounts():
            await self.start_if_enabled(row["owner_id"])

    async def stop_all(self):
        for owner_id in list(self._tasks):
            await self.stop(owner_id)

    async def _run(self, owner_id, token):
        delay = 5
        while True:
            try:
                await self._listen(owner_id, token)
                delay = 5
            except asyncio.CancelledError:
                raise
            except UnauthorizedError:
                log.warning("Токен Playerok владельца %s больше не действует", owner_id)
                self.db.set_setting(owner_id, "autoreply_enabled", "0")
                self.db.set_setting(owner_id, "delivery_enabled", "0")
                try:
                    await self.bot.send_message(owner_id, "⚠️ Токен Playerok больше не действует, автоответ и автовыдача остановлены. Войди заново: /login")
                except Exception:
                    log.debug("Не удалось уведомить владельца %s", owner_id, exc_info=True)
                return
            except Exception:
                log.exception("Сбой слушателя чатов владельца %s, перезапуск через %s с", owner_id, delay)
                delay = min(delay * 2, 300)
            await asyncio.sleep(delay)

    async def _listen(self, owner_id, token):
        async with make_account(token) as acc:
            me = await acc.get_me()
            listener = acc.listener(events=[EventType.NEW_MESSAGE, EventType.NEW_DEAL])

            @listener.on(EventType.NEW_MESSAGE)
            async def on_message(event):
                await self.handle_message(owner_id, acc, me, event.message)

            @listener.on(EventType.NEW_DEAL)
            async def on_deal(event):
                if self.deliverer is not None:
                    await self.deliverer.handle_deal(owner_id, acc, event, str(getattr(me, "id", "")))

            self._accounts[owner_id] = acc
            try:
                await listener.run()
            finally:
                self._accounts.pop(owner_id, None)

    def choose_reply(self, owner_id, message):
        """Возвращает (текст ответа, нужно_ли_пометить_приветствие) или (None, False)."""
        reply = pick_reply(getattr(message, "text", ""), self.db.list_rules(owner_id))
        if reply is not None:
            return reply, False
        if self.db.get_setting(owner_id, "greeting_enabled", "0") == "1" and not self.db.was_greeted(owner_id, message.chat_id):
            return self.db.get_setting(owner_id, "greeting_text", DEFAULT_GREETING) or DEFAULT_GREETING, True
        return None, False

    async def handle_message(self, owner_id, acc, me, message):
        if is_service_message(message) or message_author_id(message) == str(getattr(me, "id", "")):
            return  # системные сообщения и свои собственные
        if not self.enabled(owner_id):
            return
        key = (owner_id, str(message.chat_id))
        now = time.monotonic()
        if now - self._last_reply.get(key, 0.0) < COOLDOWN_SECONDS:
            return
        reply, is_greeting = self.choose_reply(owner_id, message)
        if not reply:
            return
        self._last_reply[key] = now
        if is_greeting:
            self.db.mark_greeted(owner_id, message.chat_id)
        await acc.send_message(message.chat_id, reply)
