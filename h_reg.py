import logging

from aiogram import F, Router
from aiogram.filters import Command, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

import registration as regmod
from db import Database

log = logging.getLogger("playerok_bot.reg")
router = Router()


class Reg(StatesGroup):
    email = State()
    code = State()


class NotRegistered(Filter):
    """Срабатывает только для тех, кто не владелец и ещё не зарегистрирован."""

    async def __call__(self, message: Message, db, owner_ids) -> bool:
        user = message.from_user
        return user is not None and user.id not in owner_ids and db.get_user(user.id) is None


def _b(text, data):
    return InlineKeyboardButton(text=text, callback_data=data)


def _kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows])


WELCOME = ("👋 Добро пожаловать!\n\n"
           "Этот бот помогает продавцам Playerok: автоответ покупателям и автовыдача товаров.\n\n"
           "Чтобы начать, зарегистрируйся по электронной почте. Это регистрация в самом боте, "
           "а вход в аккаунт Playerok выполняется отдельно после неё.")
LOGIN_INFO = ("🔑 Вход\n\n"
              "Твоя учётная запись привязана к аккаунту Telegram. Если ты уже регистрировался, просто открой бота "
              "с того же аккаунта Telegram: вход произойдёт автоматически.\n\n"
              "Если ты сменил аккаунт Telegram, обратись к администратору бота, чтобы перенести учётную запись.")


def _welcome_markup():
    return _kb([_b("📝 Зарегистрироваться", "reg:start")], [_b("🔑 Уже зарегистрирован", "reg:login")])


async def _edit_or_answer(message, text, markup=None):
    try:
        await message.edit_text(text, reply_markup=markup)
    except Exception:
        await message.answer(text, reply_markup=markup)


@router.message(Command("start"), NotRegistered())
async def start_unregistered(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(WELCOME, reply_markup=_welcome_markup())


@router.callback_query(F.data == "reg:home")
async def go_welcome(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await _edit_or_answer(callback.message, WELCOME, _welcome_markup())
    await callback.answer()


@router.callback_query(F.data == "reg:login")
async def go_login_info(callback: CallbackQuery):
    await _edit_or_answer(callback.message, LOGIN_INFO, _kb([_b("⬅️ Назад", "reg:home")]))
    await callback.answer()


async def _ask_email(message, state):
    await state.set_state(Reg.email)
    await message.answer("📧 Введи адрес электронной почты. Я отправлю на него одноразовый код.\n\nОтмена: /cancel")


@router.callback_query(F.data.in_({"reg:start", "reg:email"}))
async def ask_email(callback: CallbackQuery, state: FSMContext):
    await _ask_email(callback.message, state)
    await callback.answer()


STATUS_TEXT = {
    "invalid": "⚠️ Это не похоже на адрес почты. Проверь его и отправь ещё раз.",
    "taken": "⚠️ Этот адрес недоступен для регистрации. Используй другой адрес.",
    "limit": "⛔ Слишком много запросов. Попробуй через час.",
    "unavailable": "🛠 Отправка писем сейчас не настроена. Обратись к администратору бота.",
    "failed": "⚠️ Не удалось отправить письмо. Проверь адрес и попробуй чуть позже.",
}


async def _issue_code(message, state, registration, telegram_id, raw_email):
    status, number = await registration.request_code(telegram_id, raw_email)
    if status == "sent":
        email = regmod.normalize_email(raw_email)
        await state.update_data(email=email)
        await state.set_state(Reg.code)
        await message.answer(
            f"✅ Код отправлен на {regmod.mask_email(email)}.\n"
            f"Он действует {regmod.CODE_TTL // 60} минут. Введи 6 цифр из письма.\n"
            "Письмо не пришло? Загляни в папку «Спам».",
            reply_markup=_kb([_b("🔁 Отправить ещё раз", "reg:resend")], [_b("✏️ Другая почта", "reg:email")]))
        return
    if status == "locked":
        text = f"⛔ Слишком много неверных попыток. Попробуй через {max(1, number // 60)} мин."
    elif status == "cooldown":
        text = f"⏳ Следующий код можно запросить через {number} с."
    else:
        text = STATUS_TEXT.get(status, "⚠️ Что-то пошло не так. Попробуй ещё раз.")
    await message.answer(text)


@router.message(Reg.email, F.text)
async def got_email(message: Message, state: FSMContext, registration):
    await _issue_code(message, state, registration, message.from_user.id, message.text)


@router.callback_query(F.data == "reg:resend")
async def resend(callback: CallbackQuery, state: FSMContext, registration):
    email = (await state.get_data()).get("email")
    if not email:
        await _ask_email(callback.message, state)
    else:
        await _issue_code(callback.message, state, registration, callback.from_user.id, email)
    await callback.answer()


@router.message(Reg.code, F.text)
async def got_code(message: Message, state: FSMContext, registration, db: Database, manager):
    status, number = registration.verify(message.from_user.id, message.text)
    try:
        await message.delete()
    except Exception:
        pass
    if status == "ok":
        await state.clear()
        from h_home import send_banner, show_home  # импорт внутри функции: h_home импортирует другие модули
        await message.answer("🎉 Регистрация завершена! Теперь подключи аккаунт Playerok кнопкой «🔑 Войти».")
        await send_banner(message)
        await show_home(message, db, manager, message.from_user.id)
        return
    if status == "wrong":
        await message.answer(f"❌ Неверный код. Осталось попыток: {number}.")
    elif status == "expired":
        await message.answer("⌛ Срок действия кода истёк. Нажми «Отправить ещё раз».",
                             reply_markup=_kb([_b("🔁 Отправить ещё раз", "reg:resend")]))
    elif status == "locked":
        await state.clear()
        await message.answer(f"⛔ Слишком много неверных попыток. Новый код можно запросить через {max(1, number // 60)} мин. Нажми /start.")
    elif status == "taken":
        await state.clear()
        await message.answer("⚠️ Этот адрес уже занят. Начни заново с другим адресом: /start.")
    else:
        await state.clear()
        await message.answer("Код не найден. Запроси новый: /start.")
