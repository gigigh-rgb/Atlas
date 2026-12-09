import logging

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message, ReplyKeyboardRemove

import playerok_client as pc
from crypto import TokenVault
from db import Database
from engine import AutoReplyManager

log = logging.getLogger("playerok_bot.auth")
router = Router()

TOKEN_HELP = (
    "🔑 Вход по токену\n\n"
    "1. Открой playerok.com и войди в аккаунт.\n"
    "2. DevTools (F12) → Application → Cookies → https://playerok.com.\n"
    "3. Скопируй значение cookie token и отправь его сюда.\n\n"
    "Я сразу удалю твоё сообщение с токеном и сохраню его в зашифрованном виде. Отмена: /cancel"
)


class Login(StatesGroup):
    token = State()
    email = State()
    otp = State()
    second = State()


def _menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔑 По токену (cookie)", callback_data="login:token")],
        [InlineKeyboardButton(text="📧 По коду из почты", callback_data="login:email")],
    ])


async def _delete_quietly(message: Message):
    try:
        await message.delete()
    except Exception:
        pass  # нет прав на удаление — токен останется в истории чата, предупреждаем ниже


def _money(value):
    return "—" if value is None else str(value)


async def _save(db: Database, vault: TokenVault, owner_id, token, info):
    db.save_account(owner_id, vault.encrypt(token), info["id"], info["username"])
    db.set_setting(owner_id, "last_balance", str(info.get("balance")))


@router.message(Command("start"))
async def start(message: Message, db: Database, manager: AutoReplyManager):
    from h_home import send_banner, show_home  # импорт внутри функции: h_home импортирует этот модуль
    try:  # убираем клавиатуру прошлой версии бота
        cleanup = await message.answer("🔄", reply_markup=ReplyKeyboardRemove())
        await cleanup.delete()
    except Exception:
        pass
    await send_banner(message)
    await show_home(message, db, manager, message.from_user.id)


@router.message(Command("login"))
async def login(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Как войти в Playerok?", reply_markup=_menu())


@router.message(Command("cancel"), StateFilter("*"))
async def cancel(message: Message, state: FSMContext):
    await pc.cancel_email_login(message.from_user.id)
    await state.clear()
    await message.answer("Отменено.")


@router.callback_query(F.data == "login:token")
async def login_token_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(Login.token)
    await callback.message.answer(TOKEN_HELP)
    await callback.answer()


@router.message(Login.token, F.text)
async def login_token_receive(message: Message, state: FSMContext, db: Database, vault: TokenVault, manager: AutoReplyManager):
    token = message.text.strip()
    await _delete_quietly(message)
    if len(token) < 20 or any(ch.isspace() for ch in token):
        await message.answer("Это не похоже на токен. Скопируй значение cookie token целиком или /cancel.")
        return
    try:
        info = await pc.verify_token(token)
    except pc.UnauthorizedError:
        await message.answer("Токен недействителен или устарел. Возьми свежий из cookie или /cancel.")
        return
    except pc.PlayerokError as exc:
        await message.answer(f"Playerok вернул ошибку: {pc.describe_error(exc)}. Попробуй позже.")
        return
    except Exception:
        log.exception("Ошибка проверки токена")
        await message.answer("Не удалось проверить токен (проблема сети или библиотеки). Попробуй позже.")
        return
    await _save(db, vault, message.from_user.id, token, info)
    await manager.start_if_enabled(message.from_user.id)
    await state.clear()
    await message.answer(f"✅ Вход выполнен: {info['username']}\nБаланс: {_money(info['balance'])}\n"
                         "Если сообщение с токеном не удалилось, удали его вручную.")


@router.callback_query(F.data == "login:email")
async def login_email_start(callback: CallbackQuery, state: FSMContext):
    await state.set_state(Login.email)
    await callback.message.answer("📧 Отправь email аккаунта Playerok — пришлю код. Отмена: /cancel")
    await callback.answer()


@router.message(Login.email, F.text)
async def login_email_receive(message: Message, state: FSMContext):
    email = message.text.strip()
    if "@" not in email or " " in email:
        await message.answer("Похоже, это не email. Попробуй ещё раз или /cancel.")
        return
    try:
        await pc.start_email_login(message.from_user.id, email)
    except pc.PlayerokError as exc:
        await message.answer(f"Не удалось отправить код: {pc.describe_error(exc)}")
        return
    except Exception:
        log.exception("Ошибка отправки кода")
        await message.answer("Не удалось отправить код. Войди по токену (/login) или попробуй позже.")
        return
    await state.update_data(email=email)
    await state.set_state(Login.otp)
    await message.answer("Код отправлен на почту. Введи его сюда.")


async def _complete(message: Message, state: FSMContext, db: Database, vault: TokenVault, manager: AutoReplyManager, token):
    try:
        info = await pc.verify_token(token)
    except Exception:
        log.exception("Токен после входа не прошёл проверку")
        await message.answer("Вход прошёл, но проверить аккаунт не удалось. Попробуй /login ещё раз.")
        return
    await _save(db, vault, message.from_user.id, token, info)
    await pc.finish_email_login(message.from_user.id)
    await manager.start_if_enabled(message.from_user.id)
    await state.clear()
    await message.answer(f"✅ Вход выполнен: {info['username']}\nБаланс: {_money(info['balance'])}")


@router.message(Login.otp, F.text)
async def login_otp_receive(message: Message, state: FSMContext, db: Database, vault: TokenVault, manager: AutoReplyManager):
    code = message.text.strip()
    await _delete_quietly(message)
    email = (await state.get_data()).get("email", "")
    try:
        token = await pc.confirm_email_code(message.from_user.id, email, code)
    except pc.PlayerokError as exc:
        await message.answer(f"Код не подошёл: {pc.describe_error(exc)}. Введи ещё раз или /cancel.")
        return
    except Exception:
        log.exception("Ошибка подтверждения кода")
        await message.answer("Не удалось подтвердить код. Начни заново: /login")
        await state.clear()
        return
    if token:
        await _complete(message, state, db, vault, manager, token)
    else:
        await state.set_state(Login.second)
        await message.answer("🔐 Включена двухфакторная защита. Введи код второго фактора.")


@router.message(Login.second, F.text)
async def login_second_receive(message: Message, state: FSMContext, db: Database, vault: TokenVault, manager: AutoReplyManager):
    code = message.text.strip()
    await _delete_quietly(message)
    try:
        token = await pc.confirm_second_factor(message.from_user.id, code)
    except pc.PlayerokError as exc:
        await message.answer(f"Код не подошёл: {pc.describe_error(exc)}. Введи ещё раз или /cancel.")
        return
    except Exception:
        log.exception("Ошибка второго фактора")
        await message.answer("Вход с 2FA не удался. Войди по токену: /login → «По токену».")
        await state.clear()
        return
    if not token:
        await message.answer("Токен не получен. Войди по токену: /login → «По токену».")
        await state.clear()
        return
    await _complete(message, state, db, vault, manager, token)


@router.message(Command("account"))
async def account(message: Message, db: Database, vault: TokenVault):
    row = db.get_account(message.from_user.id)
    if not row:
        await message.answer("Аккаунт не подключён. Войти: /login")
        return
    token = vault.decrypt(row["token_enc"])
    if not token:
        await message.answer("Сохранённый токен не расшифровать (сменился SECRET_KEY). Войди заново: /login")
        return
    try:
        info = await pc.verify_token(token)
    except pc.UnauthorizedError:
        await message.answer(f"⚠️ Аккаунт {row['username']}: токен больше не действует. Войди заново: /login")
        return
    except Exception:
        log.exception("Ошибка проверки аккаунта")
        await message.answer(f"Аккаунт {row['username']} сохранён, но Playerok сейчас недоступен. Попробуй позже.")
        return
    await message.answer(f"✅ {info['username']}\nБаланс: {_money(info['balance'])}\nПодключён: {row['created_at']}")


@router.message(Command("logout"))
async def logout(message: Message, db: Database, manager: AutoReplyManager):
    await manager.stop(message.from_user.id)
    db.set_setting(message.from_user.id, "autoreply_enabled", "0")
    db.set_setting(message.from_user.id, "delivery_enabled", "0")
    await message.answer("Аккаунт отключён, токен удалён." if db.delete_account(message.from_user.id)
                         else "Аккаунт и не был подключён.")
