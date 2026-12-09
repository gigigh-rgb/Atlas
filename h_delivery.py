import logging

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from db import Database
from delivery import DEFAULT_TEMPLATE
from engine import AutoReplyManager

log = logging.getLogger("playerok_bot.delivery_ui")
router = Router()
MAX_PRODUCTS, MAX_LINES, MAX_LINE_LEN, MAX_TEXT = 50, 500, 1000, 2000
STATUS = {"done": "✅", "processing": "⏳", "error": "❌", "no_stock": "📭", "no_product": "❓"}


class DL(StatesGroup):
    title = State()
    text = State()
    stock = State()
    template = State()


def _btn(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def _panel(db: Database, owner_id: int):
    on = db.get_setting(owner_id, "delivery_enabled", "0") == "1"
    products = db.list_products(owner_id)
    lines = ["📦 Автовыдача: " + ("включена ✅" if on else "выключена ⛔"),
             "Когда покупатель оплачивает лот, бот находит товар по названию лота и отправляет его в чат сделки.", "",
             f"Товары ({len(products)}):"]
    lines += [f"№{p['id']} «{p['title'][:40]}» — " + (f"{p['free_count']} шт." if p["mode"] == "stock" else "один текст") for p in products[:20]] or ["пока нет"]
    keyboard = [[_btn("⛔ Выключить" if on else "✅ Включить", "dl:toggle")],
                [_btn("➕ Добавить товар", "dl:add"), _btn("✏️ Шаблон сообщения", "dl:tpl")],
                [_btn("📜 Последние выдачи", "dl:log")]]
    keyboard += [[_btn(f"📦 №{p['id']} {p['title'][:30]}", f"dl:p:{p['id']}")] for p in products[:20]]
    keyboard.append([InlineKeyboardButton(text="⬅️ В меню", callback_data="home:main")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=keyboard)


async def show_panel(target, db, owner_id, edit=False):
    text, markup = _panel(db, owner_id)
    if edit:
        try:
            await target.edit_text(text, reply_markup=markup)
            return
        except Exception:
            pass
    await target.answer(text, reply_markup=markup)


@router.message(Command("delivery"))
async def delivery_menu(message: Message, state: FSMContext, db: Database):
    await state.clear()
    await show_panel(message, db, message.from_user.id)


@router.callback_query(F.data == "dl:back")
async def back(callback: CallbackQuery, db: Database):
    await show_panel(callback.message, db, callback.from_user.id, edit=True)
    await callback.answer()


@router.callback_query(F.data == "dl:toggle")
async def toggle(callback: CallbackQuery, db: Database, manager: AutoReplyManager):
    owner_id = callback.from_user.id
    if db.get_setting(owner_id, "delivery_enabled", "0") == "1":
        db.set_setting(owner_id, "delivery_enabled", "0")
        await manager.refresh(owner_id)
    else:
        if not db.get_account(owner_id):
            await callback.answer("Сначала войди в аккаунт: /login", show_alert=True)
            return
        if not db.list_products(owner_id):
            await callback.answer("Сначала добавь хотя бы один товар.", show_alert=True)
            return
        db.set_setting(owner_id, "delivery_enabled", "1")
        if not await manager.refresh(owner_id):
            db.set_setting(owner_id, "delivery_enabled", "0")
            await callback.answer("Не удалось запустить: токен не читается. Войди заново: /login", show_alert=True)
            return
    await show_panel(callback.message, db, owner_id, edit=True)
    await callback.answer()


# ---------- добавление товара
@router.callback_query(F.data == "dl:add")
async def add_start(callback: CallbackQuery, state: FSMContext, db: Database):
    if len(db.list_products(callback.from_user.id)) >= MAX_PRODUCTS:
        await callback.answer(f"Максимум {MAX_PRODUCTS} товаров.", show_alert=True)
        return
    await state.set_state(DL.title)
    await callback.message.answer("Напиши название лота на Playerok (или его часть, или ID лота). "
                                  "По нему бот поймёт, какой товар выдавать. Отмена: /cancel")
    await callback.answer()


@router.message(DL.title, F.text)
async def add_title(message: Message, state: FSMContext):
    title = message.text.strip()
    if not title or len(title) > 200:
        await message.answer("Нужно название до 200 символов.")
        return
    await state.update_data(title=title)
    await message.answer("Как выдавать?", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [_btn("🔑 Список ключей/аккаунтов (по одному на покупку)", "dl:mode:stock")],
        [_btn("📝 Один и тот же текст каждому", "dl:mode:text")]]))


@router.callback_query(F.data.startswith("dl:mode:"))
async def add_mode(callback: CallbackQuery, state: FSMContext, db: Database):
    data = await state.get_data()
    title = data.get("title")
    if not title:
        await callback.answer("Начни заново: /delivery", show_alert=True)
        return
    if callback.data.endswith("text"):
        await state.set_state(DL.text)
        await callback.message.answer("Отправь текст, который получит каждый покупатель (до 2000 символов).")
    else:
        product_id = db.add_product(callback.from_user.id, title, "stock")
        await state.set_state(DL.stock)
        await state.update_data(product_id=product_id)
        await callback.message.answer("Товар создан. Отправь ключи/аккаунты — каждый с новой строки "
                                      f"(до {MAX_LINES} штук за раз). Завершить: /done")
    await callback.answer()


@router.message(DL.text, F.text)
async def add_text(message: Message, state: FSMContext, db: Database):
    text = message.text.strip()
    title = (await state.get_data()).get("title")
    if not text or len(text) > MAX_TEXT or not title:
        await message.answer(f"Нужен текст до {MAX_TEXT} символов.")
        return
    db.add_product(message.from_user.id, title, "text", text)
    await state.clear()
    await show_panel(message, db, message.from_user.id)


# ---------- склад
@router.callback_query(F.data.startswith("dl:stock:"))
async def stock_start(callback: CallbackQuery, state: FSMContext, db: Database):
    product_id = int(callback.data.split(":")[2])
    if not db.get_product(callback.from_user.id, product_id):
        await callback.answer("Товар не найден.", show_alert=True)
        return
    await state.set_state(DL.stock)
    await state.update_data(product_id=product_id)
    await callback.message.answer(f"Отправь ключи/аккаунты — каждый с новой строки (до {MAX_LINES} за раз). Завершить: /done")
    await callback.answer()


@router.message(Command("done"), DL.stock)
async def stock_done(message: Message, state: FSMContext, db: Database):
    await state.clear()
    await show_panel(message, db, message.from_user.id)


@router.message(DL.stock, F.text)
async def stock_add(message: Message, state: FSMContext, db: Database):
    product_id = (await state.get_data()).get("product_id")
    if not product_id or not db.get_product(message.from_user.id, product_id):
        await state.clear()
        await message.answer("Товар не найден. Начни заново: /delivery")
        return
    lines = [line.strip() for line in message.text.splitlines() if line.strip()]
    if not lines:
        await message.answer("Пусто. Отправь строки или /done.")
        return
    if len(lines) > MAX_LINES or any(len(line) > MAX_LINE_LEN for line in lines):
        await message.answer(f"Слишком много: не больше {MAX_LINES} строк, каждая до {MAX_LINE_LEN} символов.")
        return
    added = db.add_stock(product_id, lines)
    free = db.get_product(message.from_user.id, product_id)["free_count"]
    await message.answer(f"✅ Добавлено: {added}. На складе: {free}. Ещё строки или /done.")


# ---------- карточка товара
@router.callback_query(F.data.startswith("dl:p:"))
async def product_card(callback: CallbackQuery, db: Database):
    product = db.get_product(callback.from_user.id, int(callback.data.split(":")[2]))
    if not product:
        await callback.answer("Товар не найден.", show_alert=True)
        return
    if product["mode"] == "stock":
        info = f"Режим: список. Свободно: {product['free_count']}, выдано: {product['sold_count']}."
        keyboard = [[_btn("➕ Добавить ключи", f"dl:stock:{product['id']}")]]
    else:
        info = f"Режим: один текст:\n{product['text'][:300]}"
        keyboard = []
    keyboard += [[_btn("🗑 Удалить товар", f"dl:delask:{product['id']}")], [_btn("⬅️ Назад", "dl:back")]]
    await callback.message.answer(f"📦 №{product['id']} «{product['title']}»\n{info}", reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard))
    await callback.answer()


@router.callback_query(F.data.startswith("dl:delask:"))
async def delete_ask(callback: CallbackQuery):
    product_id = callback.data.split(":")[2]
    await callback.message.answer("Удалить товар вместе со всем остатком на складе?", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [_btn("🗑 Да, удалить", f"dl:delyes:{product_id}"), _btn("Отмена", "dl:back")]]))
    await callback.answer()


@router.callback_query(F.data.startswith("dl:delyes:"))
async def delete_yes(callback: CallbackQuery, db: Database, manager: AutoReplyManager):
    owner_id = callback.from_user.id
    db.delete_product(owner_id, int(callback.data.split(":")[2]))
    if not db.list_products(owner_id) and db.get_setting(owner_id, "delivery_enabled", "0") == "1":
        db.set_setting(owner_id, "delivery_enabled", "0")
        await manager.refresh(owner_id)
    await show_panel(callback.message, db, owner_id)
    await callback.answer("Удалено")


# ---------- шаблон и журнал
@router.callback_query(F.data == "dl:tpl")
async def template_start(callback: CallbackQuery, state: FSMContext, db: Database):
    current = db.get_setting(callback.from_user.id, "delivery_template", DEFAULT_TEMPLATE)
    await state.set_state(DL.template)
    await callback.message.answer("Текущий шаблон:\n" + current + "\n\nОтправь новый. {content} — сюда подставится товар, "
                                  "{item} — название лота. Без {content} товар не отправится — он обязателен. Отмена: /cancel")
    await callback.answer()


@router.message(DL.template, F.text)
async def template_save(message: Message, state: FSMContext, db: Database):
    text = message.text.strip()
    if "{content}" not in text or len(text) > MAX_TEXT:
        await message.answer("В шаблоне обязательно должно быть {content} (и не больше 2000 символов).")
        return
    db.set_setting(message.from_user.id, "delivery_template", text)
    await state.clear()
    await show_panel(message, db, message.from_user.id)


@router.callback_query(F.data == "dl:log")
async def log_view(callback: CallbackQuery, db: Database):
    rows = db.recent_deliveries(callback.from_user.id, 10)
    if not rows:
        await callback.message.answer("Выдач пока не было.")
        await callback.answer()
        return
    text = "📜 Последние выдачи:\n" + "\n".join(
        f"{STATUS.get(r['status'], '•')} {r['created_at'][5:16]} сделка {r['deal_id'][:12]} — {r['item_name'][:30] or '—'} ({r['status']})" for r in rows)
    keyboard = [[_btn(f"🔁 Повторить {r['deal_id'][:10]}", f"dl:retry:{r['id']}")] for r in rows if r["status"] in ("error", "no_stock", "no_product")]
    await callback.message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=keyboard) if keyboard else None)
    await callback.answer()


@router.callback_query(F.data.startswith("dl:retry:"))
async def retry(callback: CallbackQuery, manager: AutoReplyManager):
    result = await manager.retry_delivery(callback.from_user.id, int(callback.data.split(":")[2]))
    if result is None:
        await callback.answer("Автовыдача не запущена. Включи её в /delivery.", show_alert=True)
    elif result:
        await callback.answer("Повторная выдача выполнена, см. уведомление.")
    else:
        await callback.answer("Эту запись повторить нельзя.", show_alert=True)
