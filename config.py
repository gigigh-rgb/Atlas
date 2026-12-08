import os
from dataclasses import dataclass
from pathlib import Path

try:  # .env подхватывается, если установлен python-dotenv; иначе берутся обычные переменные окружения
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_ids: frozenset
    secret_key: str
    db_path: Path


def load_config() -> Config:
    bot_token = os.environ.get("BOT_TOKEN", "").strip()
    secret_key = os.environ.get("SECRET_KEY", "").strip()
    owners = {int(x) for x in os.environ.get("OWNER_IDS", "").replace(" ", "").split(",") if x.isdigit()}
    missing = [name for name, value in (("BOT_TOKEN", bot_token), ("SECRET_KEY", secret_key), ("OWNER_IDS", owners)) if not value]
    if missing:
        raise SystemExit("Не заданы переменные окружения: " + ", ".join(missing) + ". См. .env.example")
    return Config(bot_token, frozenset(owners), secret_key, Path(os.environ.get("DB_PATH", "data/bot.db")))
