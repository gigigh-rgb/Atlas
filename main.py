import asyncio
import logging

from aiogram import BaseMiddleware, Bot, Dispatcher
from aiogram.types import BotCommand, MenuButtonCommands
from aiogram.fsm.storage.memory import MemoryStorage

from config import load_config
from crypto import TokenVault
from db import Database
from delivery import Deliverer
from engine import AutoReplyManager
import h_auth as auth
import h_autoreply as autoreply
import h_delivery as delivery_ui
import h_home as home


class OwnerOnly(BaseMiddleware):
    """Бот отвечает только владельцам из OWNER_IDS."""

    def __init__(self, owner_ids):
        self.owner_ids = owner_ids

    async def __call__(self, handler, event, data):
        user = data.get("event_from_user")
        if user is None or user.id not in self.owner_ids:
            return None
        return await handler(event, data)


async def run():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    cfg = load_config()
    bot = Bot(cfg.bot_token)
    dp = Dispatcher(storage=MemoryStorage())
    dp["db"] = Database(cfg.db_path)
    dp["vault"] = TokenVault(cfg.secret_key)
    manager = AutoReplyManager(bot, dp["db"], dp["vault"], Deliverer(bot, dp["db"]))
    dp["manager"] = manager
    dp.message.outer_middleware(OwnerOnly(cfg.owner_ids))
    dp.callback_query.outer_middleware(OwnerOnly(cfg.owner_ids))
    dp.include_router(home.router)  # первым: кнопки панели прерывают любой ввод
    dp.include_router(auth.router)
    dp.include_router(autoreply.router)
    dp.include_router(delivery_ui.router)
    await bot.delete_webhook(drop_pending_updates=True)
    try:  # кнопка «Меню» со списком команд внизу экрана
        await bot.set_my_commands([
            BotCommand(command="menu", description="Главное меню"),
            BotCommand(command="autoreply", description="Автоответ"),
            BotCommand(command="delivery", description="Автовыдача"),
            BotCommand(command="account", description="Профиль и баланс"),
            BotCommand(command="login", description="Вход в аккаунт"),
            BotCommand(command="diag", description="Диагностика"),
            BotCommand(command="cancel", description="Отмена"),
        ])
        await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    except Exception:
        logging.getLogger("playerok_bot").warning("Не удалось настроить кнопку меню", exc_info=True)
    await manager.start_all_enabled()
    try:
        await dp.start_polling(bot)
    finally:
        await manager.stop_all()


if __name__ == "__main__":
    asyncio.run(run())
