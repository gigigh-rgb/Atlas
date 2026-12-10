import logging

log = logging.getLogger("playerok_bot.delivery")
DEFAULT_TEMPLATE = "Спасибо за покупку! Ваш товар:\n{content}"
NO_STOCK_TEXT = "Товар временно закончился. Продавец уже уведомлён и скоро свяжется с вами."

_PATHS = {
    "deal_id": ("deal.id", "deal_id", "id"),
    "chat_id": ("deal.chat.id", "deal.chat_id", "deal.chatId", "chat.id", "chat_id", "chatId"),
    "item_name": ("deal.item.name", "deal.item.title", "deal.item_name", "deal.title", "item.name", "item.title", "item_name"),
    "item_id": ("deal.item.id", "deal.item_id", "deal.itemId", "item.id", "item_id", "itemId"),
    "seller_id": ("deal.item.user.id", "deal.item.seller.id"),
}


def _dig(obj, paths):
    for path in paths:
        cur = obj
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else getattr(cur, part, None)
            if cur is None:
                break
        if cur not in (None, ""):
            return cur
    return None


def extract_deal(event):
    """Достаёт данные сделки из события. ПОЛЯ СОБЫТИЯ NEW_DEAL В ОПИСАНИИ БИБЛИОТЕКИ НЕ ПОКАЗАНЫ:
    пути перебираются наугад; если не нашлись — владельцу уйдёт список реальных полей (см. describe_event)."""
    info = {key: _dig(event, paths) for key, paths in _PATHS.items()}
    return {key: ("" if value is None else str(value)) for key, value in info.items()}


def describe_event(event):
    def names(obj):
        if obj is None:
            return []
        if isinstance(obj, dict):
            return sorted(obj)
        return sorted(a for a in dir(obj) if not a.startswith("_") and not callable(getattr(obj, a, None)))
    deal = getattr(event, "deal", None)
    values = []
    for label, obj, attrs in (("event", event, ("type",)), ("deal", deal, ("status", "direction", "is_automated"))):
        for attr in attrs:
            value = getattr(obj, attr, None) if obj is not None else None
            if value is not None:
                values.append(f"{label}.{attr}={value}")
    return f"event: {names(event)}; deal: {names(deal)}" + ("; значения: " + ", ".join(values) if values else "")


def render(template, content, item_name=""):
    return (template or DEFAULT_TEMPLATE).replace("{content}", content).replace("{item}", item_name)


class Deliverer:
    def __init__(self, bot, db):
        self.bot, self.db = bot, db

    def enabled(self, owner_id):
        return self.db.get_setting(owner_id, "delivery_enabled", "0") == "1"

    async def _notify(self, owner_id, text):
        try:
            await self.bot.send_message(owner_id, text)
        except Exception:
            log.debug("Не удалось уведомить владельца %s", owner_id, exc_info=True)

    async def handle_deal(self, owner_id, acc, event, me_id=None):
        if not self.enabled(owner_id):
            return
        info = extract_deal(event)
        self.db.set_setting(owner_id, "last_event_shape", describe_event(event)[:1500])
        if not info["deal_id"] or not info["chat_id"]:
            log.warning("Не удалось разобрать сделку: %s", describe_event(event))
            await self._notify(owner_id, "⚠️ Пришла новая сделка, но я не смог разобрать её поля — выдача не выполнена. "
                                         "Выдай товар вручную и перешли это сообщение разработчику:\n" + describe_event(event)[:900])
            return
        if info["seller_id"] and me_id and info["seller_id"] != str(me_id):
            log.info("Сделка %s не наша продажа (продавец другой), пропускаю", info["deal_id"])
            return  # например, покупка, которую сделали вы сами
        if not self.db.claim_deal(owner_id, info["deal_id"], info["chat_id"], info["item_name"], info["item_id"]):
            return  # эта сделка уже обработана
        await self.deliver(owner_id, acc, info)

    async def deliver(self, owner_id, acc, info):
        deal_id, chat_id = info["deal_id"], info["chat_id"]
        product = self.db.find_product(owner_id, info["item_name"], info["item_id"])
        if not product:
            self.db.finish_delivery(owner_id, deal_id, "no_product")
            await self._notify(owner_id, f"📭 Сделка {deal_id}: нет товара автовыдачи для лота «{info['item_name'] or info['item_id']}». Выдай вручную.")
            return
        if product["mode"] == "text":
            content, taken = product["text"], False
        else:
            content, taken = self.db.take_stock(product["id"], deal_id), True
            if content is None:
                self.db.finish_delivery(owner_id, deal_id, "no_stock", product["id"])
                await self._notify(owner_id, f"⚠️ Товар «{product['title']}» закончился. Сделка {deal_id} ждёт выдачи вручную.")
                try:
                    await acc.send_message(chat_id, NO_STOCK_TEXT)
                except Exception:
                    log.warning("Не удалось отправить покупателю уведомление об отсутствии товара", exc_info=True)
                return
        try:
            await acc.send_message(chat_id, render(self.db.get_setting(owner_id, "delivery_template", DEFAULT_TEMPLATE), content, info["item_name"]))
        except Exception as exc:
            log.exception("Ошибка выдачи по сделке %s", deal_id)
            if taken:
                self.db.release_stock(product["id"], deal_id)
            self.db.finish_delivery(owner_id, deal_id, "error", product["id"], repr(exc))
            await self._notify(owner_id, f"❌ Не удалось выдать товар по сделке {deal_id}: {exc}. Единица возвращена на склад. "
                                         "Повтори в /delivery → «Последние выдачи».")
            return
        self.db.finish_delivery(owner_id, deal_id, "done", product["id"])
        left = self.db.get_product(owner_id, product["id"])["free_count"] if taken else None
        if self.db.get_setting(owner_id, "notify_done", "1") == "1":
            await self._notify(owner_id, f"✅ Выдано: «{product['title']}», сделка {deal_id}." + (f" Осталось: {left}." if left is not None else ""))

    async def retry(self, owner_id, acc, row_id):
        row = self.db.get_delivery(owner_id, row_id)
        if not row or row["status"] not in ("error", "no_stock", "no_product"):
            return False
        info = {"deal_id": row["deal_id"], "chat_id": row["chat_id"], "item_name": row["item_name"], "item_id": row["item_id"]}
        self.db.reset_delivery(owner_id, row_id)
        if not self.db.claim_deal(owner_id, info["deal_id"], info["chat_id"], info["item_name"], info["item_id"]):
            return False
        await self.deliver(owner_id, acc, info)
        return True
