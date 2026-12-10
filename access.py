from aiogram import BaseMiddleware
from aiogram.types import CallbackQuery, Message


class AccessGate(BaseMiddleware):
    """Пускает к боту только владельцев (OWNER_IDS) и зарегистрированных по почте пользователей.
    Остальным доступен только сценарий регистрации: /start, кнопки reg:* и шаги состояния Reg."""

    def __init__(self, owner_ids, db):
        self.owner_ids, self.db = owner_ids, db

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user is None:
            return None
        if user.id in self.owner_ids or self.db.get_user(user.id) is not None:
            return await handler(event, data)
        state = data.get("state")
        current = (await state.get_state()) if state is not None else None
        text = getattr(event, "text", None) or ""
        callback_data = getattr(event, "data", None) or ""
        if callback_data.startswith("reg:") or (current or "").startswith("Reg:") or text.startswith(("/start", "/cancel")):
            return await handler(event, data)
        if isinstance(event, Message):
            await event.answer("🔒 Сначала нужна регистрация. Нажми /start.")
        elif isinstance(event, CallbackQuery):
            await event.answer("🔒 Сначала нужна регистрация: /start", show_alert=True)
        return None
