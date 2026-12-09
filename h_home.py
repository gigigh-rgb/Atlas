import logging
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message

import h_auth as auth
import h_autoreply as autoreply
import h_delivery as delivery_ui
import playerok_client as pc
import diag
import view
from crypto import TokenVault
from db import Database
from engine import AutoReplyManager

log = logging.getLogger("playerok_bot.home")
router = Router()
BANNER = Path(__file__).resolve().with_name("banner.png")


def _b(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def _back(extra=None):
    rows = list(extra or [])
    rows.append([_b("⬅️ В меню", "home:main")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def main_markup(connected):
    rows = []
    if connected:
        rows += [[_b("🤖 Автоответ", "home:ar"), _b("📦 Автовыдача", "home:dl")],
                 [_b("🛍 Товары", "home:dl"), _b("📈 Статистика", "home:stats")],
                 [_b("👤 Профиль", "home:profile"), _b("⚙️ Настройки", "home:settings")]]
    else:
        rows.append([_b("🔑 Войти", "home:login")])
    rows.append([_b("🆘 Помощь", "home:help"), _b("🚧 Скоро", "home:soon")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _render(target, text, markup, edit):
    if edit:
        try:
            await target.edit_text(text, reply_markup=markup)
            return
        except Exception:
            pass  # текст не изменился или сообщение устарело — отправим новое
    await target.answer(text, reply_markup=markup)


async def send_banner(message):
    """Картинка-баннер над панелью (показывается при /start). Нет файла или ошибка отправки: просто пропускаем."""
    if BANNER.is_file():
        try:
            await message.answer_photo(FSInputFile(BANNER))
        except Exception:
            log.warning("Не удалось отправить баннер", exc_info=True)


async def show_home(target, db, manager, owner_id, edit=False):
    text = view.dashboard_text(db, manager, owner_id)
    await _render(target, text, main_markup(db.get_account(owner_id) is not None), edit)


@router.message(Command("menu"))
async def menu_command(message: Message, state: FSMContext, db: Database, manager: AutoReplyManager):
    await state.clear()
    await show_home(message, db, manager, message.from_user.id)


@router.callback_query(F.data == "home:main")
async def go_main(callback: CallbackQuery, state: FSMContext, db: Database, manager: AutoReplyManager):
    await state.clear()
    await show_home(callback.message, db, manager, callback.from_user.id, edit=True)
    await callback.answer()


def _need_account(db, owner_id):
    return db.get_account(owner_id) is None


@router.callback_query(F.data == "home:ar")
async def go_autoreply(callback: CallbackQuery, db: Database, manager: AutoReplyManager):
    if _need_account(db, callback.from_user.id):
        await callback.answer("Сначала войди в аккаунт.", show_alert=True)
        return
    await autoreply._show(callback.message, db, manager, callback.from_user.id, edit=True)
    await callback.answer()


@router.callback_query(F.data == "home:dl")
async def go_delivery(callback: CallbackQuery, db: Database):
    if _need_account(db, callback.from_user.id):
        await callback.answer("Сначала войди в аккаунт.", show_alert=True)
        return
    await delivery_ui.show_panel(callback.message, db, callback.from_user.id, edit=True)
    await callback.answer()


@router.callback_query(F.data == "home:stats")
async def go_stats(callback: CallbackQuery, db: Database):
    await _render(callback.message, view.stats_text(db, callback.from_user.id), _back(), True)
    await callback.answer()


@router.callback_query(F.data == "home:profile")
async def go_profile(callback: CallbackQuery, db: Database, vault: TokenVault):
    owner_id = callback.from_user.id
    row = db.get_account(owner_id)
    if not row:
        await callback.answer("Аккаунт не подключён.", show_alert=True)
        return
    info, error = None, ""
    token = vault.decrypt(row["token_enc"])
    if not token:
        error = "Сохранённый токен не расшифровать (сменился SECRET_KEY). Войди заново."
    else:
        try:
            info = await pc.verify_token(token)
            db.set_setting(owner_id, "last_balance", str(info["balance"]))
        except pc.UnauthorizedError:
            error = "Токен больше не действует. Войди заново."
        except Exception as exc:
            log.warning("Профиль: не удалось обновить данные", exc_info=True)
            error = "Не удалось обновить данные: " + pc.describe_error(exc)
    markup = _back([[_b("🔄 Обновить", "home:profile")], [_b("🔑 Сменить аккаунт", "home:login"), _b("🚪 Выйти", "home:logout")]])
    await _render(callback.message, view.profile_text(db, owner_id, info, error), markup, True)
    await callback.answer()


@router.callback_query(F.data == "home:login")
async def go_login(callback: CallbackQuery, state: FSMContext):
    await auth.login(callback.message, state)
    await callback.answer()


@router.callback_query(F.data == "home:logout")
async def go_logout(callback: CallbackQuery, db: Database, manager: AutoReplyManager):
    owner_id = callback.from_user.id
    await manager.stop(owner_id)
    db.set_setting(owner_id, "autoreply_enabled", "0")
    db.set_setting(owner_id, "delivery_enabled", "0")
    db.delete_account(owner_id)
    await show_home(callback.message, db, manager, owner_id, edit=True)
    await callback.answer("Аккаунт отключён, токен удалён.")


def _settings_markup(db, owner_id):
    notify = db.get_setting(owner_id, "notify_done", "1") == "1"
    return _back([[_b("🔔 Уведомления о выдаче: " + ("выкл" if notify else "вкл"), "home:set:notify")],
                  [_b("♻️ Сбросить приветствия", "home:set:greet")],
                  [_b("🔄 Перезапустить", "home:set:restart")],
                  [_b("🛠 Диагностика", "home:diag")]])


@router.callback_query(F.data == "home:settings")
async def go_settings(callback: CallbackQuery, db: Database):
    owner_id = callback.from_user.id
    await _render(callback.message, view.settings_text(db, owner_id), _settings_markup(db, owner_id), True)
    await callback.answer()


@router.callback_query(F.data.startswith("home:set:"))
async def do_setting(callback: CallbackQuery, db: Database, manager: AutoReplyManager):
    owner_id, action = callback.from_user.id, callback.data.split(":")[2]
    note = ""
    if action == "notify":
        now_on = db.get_setting(owner_id, "notify_done", "1") == "1"
        db.set_setting(owner_id, "notify_done", "0" if now_on else "1")
    elif action == "greet":
        note = f"Сброшено приветствий: {db.reset_greeted(owner_id)}"
    elif action == "restart":
        ok = await manager.refresh(owner_id)
        note = "Слушатель перезапущен." if ok else "Не удалось запустить: проверь вход в аккаунт."
    await _render(callback.message, view.settings_text(db, owner_id), _settings_markup(db, owner_id), True)
    await callback.answer(note or None)


async def _send_diag(message, db, owner_id):
    report = diag.library_report()
    shape = db.get_setting(owner_id, "last_event_shape", "")
    text = ("🛠 Диагностика\n\n" + report + "\n\nПоследняя новая сделка (поля события): "
            + (shape or "ещё не было сделок"))
    for part in diag.chunks(text):
        await message.answer(part)


@router.message(Command("diag"))
async def diag_command(message: Message, db: Database):
    await _send_diag(message, db, message.from_user.id)


@router.callback_query(F.data == "home:diag")
async def go_diag(callback: CallbackQuery, db: Database):
    await _send_diag(callback.message, db, callback.from_user.id)
    await callback.answer()


@router.callback_query(F.data == "home:help")
async def go_help(callback: CallbackQuery):
    await _render(callback.message, view.HELP_TEXT, _back(), True)
    await callback.answer()


@router.callback_query(F.data == "home:soon")
async def go_soon(callback: CallbackQuery):
    await _render(callback.message, view.SOON_TEXT, _back(), True)
    await callback.answer()
