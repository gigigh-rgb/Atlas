from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import KeyboardButton, Message, ReplyKeyboardMarkup

from db import Database
from engine import AutoReplyManager
from crypto import TokenVault
import h_auth as auth
import h_autoreply as autoreply
import h_delivery as delivery

router = Router()
BTN_AUTOREPLY, BTN_DELIVERY, BTN_ACCOUNT, BTN_LOGIN, BTN_HELP = "🤖 Автоответ", "📦 Автовыдача", "👤 Аккаунт", "🔑 Вход", "ℹ️ Помощь"
MENU_TEXTS = {BTN_AUTOREPLY, BTN_DELIVERY, BTN_ACCOUNT, BTN_LOGIN, BTN_HELP}

HELP = ("ℹ️ Что умеет бот\n\n"
        "🔑 Вход — подключить аккаунт Playerok (токен или код из почты)\n"
        "🤖 Автоответ — приветствие и ответы по ключевым словам\n"
        "📦 Автовыдача — товары и ключи, выдача после оплаты\n"
        "👤 Аккаунт — статус и баланс\n\n"
        "Команды: /login /account /autoreply /delivery /logout /cancel")


def main_menu():
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
        [KeyboardButton(text=BTN_AUTOREPLY), KeyboardButton(text=BTN_DELIVERY)],
        [KeyboardButton(text=BTN_ACCOUNT), KeyboardButton(text=BTN_LOGIN)],
        [KeyboardButton(text=BTN_HELP)]])


@router.message(Command("menu"))
async def show_menu(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Главное меню 👇", reply_markup=main_menu())


@router.message(StateFilter("*"), F.text.in_(MENU_TEXTS))
async def menu_buttons(message: Message, state: FSMContext, db: Database, vault: TokenVault, manager: AutoReplyManager):
    await state.clear()  # кнопка меню прерывает любой незавершённый ввод
    text = message.text
    if text == BTN_AUTOREPLY:
        await autoreply._show(message, db, manager, message.from_user.id)
    elif text == BTN_DELIVERY:
        await delivery.show_panel(message, db, message.from_user.id)
    elif text == BTN_ACCOUNT:
        await auth.account(message, db, vault)
    elif text == BTN_LOGIN:
        await auth.login(message, state)
    else:
        await message.answer(HELP)
