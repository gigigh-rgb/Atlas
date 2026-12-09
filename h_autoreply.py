import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from db import Database
from engine import DEFAULT_GREETING, AutoReplyManager

log = logging.getLogger("playerok_bot.autoreply")
router = Router()
MAX_RULES, MAX_TRIGGER, MAX_REPLY = 50, 100, 2000


class AR(StatesGroup):
    greeting = State()
    trigger = State()
    reply = State()


def _panel(db: Database, manager: AutoReplyManager, owner_id: int):
    on = db.get_setting(owner_id, "autoreply_enabled", "0") == "1"
    greet_on = db.get_setting(owner_id, "greeting_enabled", "0") == "1"
    greeting = db.get_setting(owner_id, "greeting_text", DEFAULT_GREETING) or DEFAULT_GREETING
    rules = db.list_rules(owner_id)
    lines = [
        "🤖 Автоответ: " + ("включён ✅" if on else "выключен ⛔") + (" (работает)" if manager.is_running(owner_id) else ""),
        "👋 Приветствие новому покупателю: " + ("включено" if greet_on else "выключено"),
        f"Текст приветствия: {greeting[:200]}",
        "",
        f"Правила ({len(rules)}):",
    ]
    lines += [f"{r['id']}. «{r['trigger'][:40]}» → {r['reply'][:60]}" for r in rules[:20]] or ["пока нет"]
    keyboard = [
        [InlineKeyboardButton(text="⛔ Выключить" if on else "✅ Включить", callback_data="ar:toggle")],
        [InlineKeyboardButton(text="👋 Приветствие: " + ("выкл" if greet_on else "вкл"), callback_data="ar:greet_toggle"),
         InlineKeyboardButton(text="✏️ Текст", callback_data="ar:greet_edit")],
        [InlineKeyboardButton(text="➕ Добавить правило", callback_data="ar:add")],
    ]
    keyboard += [[InlineKeyboardButton(text=f"🗑 Удалить №{r['id']}", callback_data=f"ar:del:{r['id']}")] for r in rules[:20]]
    keyboard.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="home:main")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=keyboard)


async def _show(target, db, manager, owner_id, edit=False):
    text, markup = _panel(db, manager, owner_id)
    if edit:
        try:
            await target.edit_text(text, reply_markup=markup)
            return
        except Exception:
            pass  # сообщение не изменилось или устарело — отправим новое
    await target.answer(text, reply_markup=markup)


@router.message(Command("autoreply"))
async def autoreply_menu(message: Message, state: FSMContext, db: Database, manager: AutoReplyManager):
    await state.clear()
    await _show(message, db, manager, message.from_user.id)


@router.callback_query(F.data == "ar:toggle")
async def toggle(callback: CallbackQuery, db: Database, manager: AutoReplyManager):
    owner_id = callback.from_user.id
    if db.get_setting(owner_id, "autoreply_enabled", "0") == "1":
        db.set_setting(owner_id, "autoreply_enabled", "0")
        await manager.refresh(owner_id)
    else:
        if not db.get_account(owner_id):
            await callback.answer("Сначала войди в аккаунт: /login", show_alert=True)
            return
        db.set_setting(owner_id, "autoreply_enabled", "1")
        if not await manager.refresh(owner_id):
            db.set_setting(owner_id, "autoreply_enabled", "0")
            await callback.answer("Не удалось запустить: токен не читается. Войди заново: /login", show_alert=True)
            return
    await _show(callback.message, db, manager, owner_id, edit=True)
    await callback.answer()


@router.callback_query(F.data == "ar:greet_toggle")
async def greet_toggle(callback: CallbackQuery, db: Database, manager: AutoReplyManager):
    owner_id = callback.from_user.id
    now_on = db.get_setting(owner_id, "greeting_enabled", "0") == "1"
    db.set_setting(owner_id, "greeting_enabled", "0" if now_on else "1")
    await _show(callback.message, db, manager, owner_id, edit=True)
    await callback.answer()


@router.callback_query(F.data == "ar:greet_edit")
async def greet_edit(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AR.greeting)
    await callback.message.answer("Отправь новый текст приветствия (до 2000 символов). Отмена: /cancel")
    await callback.answer()


@router.message(AR.greeting, F.text)
async def greet_save(message: Message, state: FSMContext, db: Database, manager: AutoReplyManager):
    text = message.text.strip()
    if not text or len(text) > MAX_REPLY:
        await message.answer(f"Нужен текст до {MAX_REPLY} символов.")
        return
    db.set_setting(message.from_user.id, "greeting_text", text)
    await state.clear()
    await _show(message, db, manager, message.from_user.id)


@router.callback_query(F.data == "ar:add")
async def rule_add(callback: CallbackQuery, state: FSMContext, db: Database):
    if len(db.list_rules(callback.from_user.id)) >= MAX_RULES:
        await callback.answer(f"Максимум {MAX_RULES} правил. Удали ненужные.", show_alert=True)
        return
    await state.set_state(AR.trigger)
    await callback.message.answer("Напиши слово или фразу, на которую отвечать. Несколько вариантов через «|», "
                                  "например: цена|сколько стоит. Регистр не важен. Отмена: /cancel")
    await callback.answer()


@router.message(AR.trigger, F.text)
async def rule_trigger(message: Message, state: FSMContext):
    trigger = message.text.strip()
    if not trigger.replace("|", "").strip() or len(trigger) > MAX_TRIGGER:
        await message.answer(f"Нужна фраза до {MAX_TRIGGER} символов.")
        return
    await state.update_data(trigger=trigger)
    await state.set_state(AR.reply)
    await message.answer("Теперь текст ответа (до 2000 символов).")


@router.message(AR.reply, F.text)
async def rule_reply(message: Message, state: FSMContext, db: Database, manager: AutoReplyManager):
    reply = message.text.strip()
    if not reply or len(reply) > MAX_REPLY:
        await message.answer(f"Нужен текст до {MAX_REPLY} символов.")
        return
    trigger = (await state.get_data()).get("trigger", "")
    if not trigger:
        await state.clear()
        await message.answer("Что-то пошло не так, начни заново: /autoreply")
        return
    db.add_rule(message.from_user.id, trigger, reply)
    await state.clear()
    await _show(message, db, manager, message.from_user.id)


@router.callback_query(F.data.startswith("ar:del:"))
async def rule_delete(callback: CallbackQuery, db: Database, manager: AutoReplyManager):
    try:
        rule_id = int(callback.data.split(":")[2])
    except (IndexError, ValueError):
        await callback.answer()
        return
    db.delete_rule(callback.from_user.id, rule_id)
    await _show(callback.message, db, manager, callback.from_user.id, edit=True)
    await callback.answer("Удалено")
