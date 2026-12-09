"""Тексты экранов панели. Здесь нет aiogram, поэтому модуль легко проверять отдельно."""


def proxy_line():
    """Строка про прокси для панели. Адрес показываем без логина и пароля. Работу прокси бот не проверяет."""
    import os
    from urllib.parse import urlparse
    raw = os.environ.get("PROXY_URL", "").strip()
    if not raw:
        return ""
    try:
        parsed = urlparse(raw if "://" in raw else "http://" + raw)
        host = f"{parsed.hostname}:{parsed.port}" if parsed.hostname and parsed.port else (parsed.hostname or "задан")
    except ValueError:
        host = "задан"
    return f"🛡 Прокси: {host} (задан, работа не проверялась)"


def _flag(on, yes="включён ✅", no="выключен ⛔"):
    return yes if on else no


def _money(value):
    return "—" if value in (None, "", "None") else str(value)


def dashboard_text(db, manager, owner_id):
    acc = db.get_account(owner_id)
    if not acc:
        return ("📊 Панель продавца\n\n⚠️ Аккаунт Playerok не подключён.\n"
                "Нажми «🔑 Войти» и выбери способ входа.")
    autoreply = db.get_setting(owner_id, "autoreply_enabled", "0") == "1"
    delivery = db.get_setting(owner_id, "delivery_enabled", "0") == "1"
    products = db.list_products(owner_id)
    stock = sum(p["free_count"] for p in products if p["mode"] == "stock")
    stats = db.delivery_stats(owner_id)
    running = manager.is_running(owner_id)
    lines = [
        "📊 Панель продавца", "",
        f"👤 Аккаунт: {acc['username'] or acc['playerok_id']}",
        f"💰 Баланс: {_money(db.get_setting(owner_id, 'last_balance', ''))} (на момент последней проверки)",
        f"🤖 Автоответ: {_flag(autoreply)}",
        f"📦 Автовыдача: {_flag(delivery, 'включена ✅', 'выключена ⛔')}",
        f"🛍 Товаров в боте: {len(products)} · на складе: {stock} шт.",
        f"📈 Выдано ботом: сегодня {stats['today']} · всего {stats['total']}",
    ]
    proxy = proxy_line()
    if proxy:
        lines.append(proxy)
    if stats["attention"]:
        lines.append(f"⚠️ Нужно проверить выдач: {stats['attention']}")
    lines.append("")
    if (autoreply or delivery) and running:
        lines.append("✅ Всё настроено, бот работает")
    elif autoreply or delivery:
        lines.append("⚠️ Включено, но слушатель чатов не запущен. Открой «Настройки» → «Перезапустить».")
    else:
        lines.append("ℹ️ Включи автоответ или автовыдачу, чтобы бот заработал.")
    return "\n".join(lines)


def stats_text(db, owner_id):
    stats = db.delivery_stats(owner_id)
    lines = ["📈 Статистика выдач", "",
             f"Сегодня: {stats['today']}", f"Всего: {stats['total']}",
             f"Требуют проверки (ошибка, нет товара, нет склада): {stats['attention']}", ""]
    rows = db.product_sales(owner_id)
    if not rows:
        lines.append("Товаров пока нет. Добавь их в разделе «Автовыдача».")
    else:
        lines.append("По товарам:")
        for r in rows:
            left = f", осталось {r['free_count']}" if r["mode"] == "stock" else ", безлимит"
            lines.append(f"• {r['title'][:40]}: выдано {r['given']}{left}")
    lines += ["", "Считаются только выдачи, сделанные этим ботом. Продажи и доход с Playerok бот пока не показывает."]
    return "\n".join(lines)


def profile_text(db, owner_id, info=None, error=""):
    acc = db.get_account(owner_id)
    if not acc:
        return "👤 Профиль\n\nАккаунт не подключён."
    balance = info["balance"] if info else db.get_setting(owner_id, "last_balance", "")
    lines = ["👤 Профиль", "", f"Имя: {acc['username'] or '—'}", f"ID: {acc['playerok_id'] or '—'}",
             f"Баланс: {_money(balance)}", f"Подключён: {acc['created_at']}"]
    if error:
        lines += ["", f"⚠️ {error}"]
    return "\n".join(lines)


def settings_text(db, owner_id):
    notify = db.get_setting(owner_id, "notify_done", "1") == "1"
    return ("⚙️ Настройки\n\n"
            f"🔔 Уведомления об успешной выдаче: {'включены' if notify else 'выключены'}\n"
            "(об ошибках и нехватке товара бот сообщает всегда)\n\n"
            "♻️ «Сбросить приветствия» — бот снова поздоровается с покупателями, которых уже приветствовал.\n"
            "🔄 «Перезапустить» — переподключить слушатель чатов, если бот завис.\n"
            "🛠 «Диагностика» — показывает, какие поля сделки даёт библиотека Playerok. Присылай этот текст разработчику, если автовыдача не срабатывает.")


HELP_TEXT = ("🆘 Помощь\n\n"
             "🤖 Автоответ: приветствие новому покупателю и ответы по ключевым словам.\n"
             "📦 Автовыдача: товары, склад ключей, шаблон сообщения, журнал выдач.\n"
             "📈 Статистика: выдачи, сделанные ботом.\n"
             "👤 Профиль: аккаунт, баланс, выход.\n\n"
             "Команды: /start, /menu, /login, /autoreply, /delivery, /account, /logout, /cancel.\n\n"
             "Если бот не отвечает: проверь «Настройки» → «Перезапустить», затем смотри логи на Railway (Deploy Logs).\n"
             "Бот работает через неофициальную библиотеку Playerok, поэтому автоматизация аккаунта идёт на твой риск.")

SOON_TEXT = ("🚧 Скоро\n\nЭти разделы ещё не сделаны: автоподнятие товаров, чтение чатов и сделок прямо в боте, вывод средств. "
             "Для них нужны проверенные методы API Playerok, и без проверки на живом аккаунте я их не выпускаю. "
             "Вывод средств в боте не планируется: делай его на самом сайте.")
