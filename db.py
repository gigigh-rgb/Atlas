import sqlite3
from datetime import datetime
from pathlib import Path


class Database:
    """SQLite. Таблицы под следующие части (автоответ, автовыдача) создаются заранее."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=5000")
        self._migrate()

    def _migrate(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                owner_id INTEGER PRIMARY KEY,
                token_enc TEXT NOT NULL,
                playerok_id TEXT NOT NULL DEFAULT '',
                username TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS autoreply_rules (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                trigger TEXT NOT NULL,
                reply TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS greeted_chats (
                owner_id INTEGER NOT NULL,
                chat_id TEXT NOT NULL,
                greeted_at TEXT NOT NULL,
                PRIMARY KEY(owner_id, chat_id)
            );
            CREATE TABLE IF NOT EXISTS delivery_products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                mode TEXT NOT NULL,
                text TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS delivery_stock (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER NOT NULL,
                content TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'free',
                deal_id TEXT,
                sold_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_stock_free ON delivery_stock(product_id, status, id);
            CREATE TABLE IF NOT EXISTS deliveries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER NOT NULL,
                deal_id TEXT NOT NULL,
                chat_id TEXT NOT NULL DEFAULT '',
                item_name TEXT NOT NULL DEFAULT '',
                item_id TEXT NOT NULL DEFAULT '',
                product_id INTEGER,
                status TEXT NOT NULL DEFAULT 'processing',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(owner_id, deal_id)
            );
            CREATE TABLE IF NOT EXISTS users (
                telegram_id INTEGER PRIMARY KEY,
                email TEXT NOT NULL,
                email_key TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS email_codes (
                telegram_id INTEGER PRIMARY KEY,
                email TEXT NOT NULL DEFAULT '',
                email_key TEXT NOT NULL DEFAULT '',
                code_hash TEXT NOT NULL DEFAULT '',
                expires_at INTEGER NOT NULL DEFAULT 0,
                attempts INTEGER NOT NULL DEFAULT 0,
                locked_until INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS email_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                telegram_id INTEGER NOT NULL,
                email_key TEXT NOT NULL,
                requested_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_email_requests_tid ON email_requests(telegram_id, requested_at);
            CREATE INDEX IF NOT EXISTS idx_email_requests_key ON email_requests(email_key, requested_at);
            CREATE TABLE IF NOT EXISTS settings (
                owner_id INTEGER NOT NULL,
                key TEXT NOT NULL,
                value TEXT NOT NULL DEFAULT '',
                PRIMARY KEY(owner_id, key)
            );
        """)
        self.conn.commit()

    def save_account(self, owner_id, token_enc, playerok_id, username):
        self.conn.execute(
            "INSERT INTO accounts(owner_id,token_enc,playerok_id,username,created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(owner_id) DO UPDATE SET token_enc=excluded.token_enc, playerok_id=excluded.playerok_id, "
            "username=excluded.username, created_at=excluded.created_at",
            (owner_id, token_enc, str(playerok_id), username, datetime.now().isoformat(timespec="seconds")))
        self.conn.commit()

    def get_account(self, owner_id):
        return self.conn.execute("SELECT * FROM accounts WHERE owner_id=?", (owner_id,)).fetchone()

    def delete_account(self, owner_id):
        cur = self.conn.execute("DELETE FROM accounts WHERE owner_id=?", (owner_id,))
        self.conn.commit()
        return cur.rowcount > 0

    def all_accounts(self):
        return self.conn.execute("SELECT * FROM accounts").fetchall()

    # --- настройки
    def get_setting(self, owner_id, key, default=""):
        row = self.conn.execute("SELECT value FROM settings WHERE owner_id=? AND key=?", (owner_id, key)).fetchone()
        return row["value"] if row else default

    def set_setting(self, owner_id, key, value):
        self.conn.execute("INSERT INTO settings(owner_id,key,value) VALUES(?,?,?) "
                          "ON CONFLICT(owner_id,key) DO UPDATE SET value=excluded.value", (owner_id, key, str(value)))
        self.conn.commit()

    # --- правила автоответа
    def add_rule(self, owner_id, trigger, reply):
        cur = self.conn.execute("INSERT INTO autoreply_rules(owner_id,trigger,reply,created_at) VALUES(?,?,?,?)",
                                (owner_id, trigger, reply, datetime.now().isoformat(timespec="seconds")))
        self.conn.commit()
        return cur.lastrowid

    def list_rules(self, owner_id):
        return self.conn.execute("SELECT * FROM autoreply_rules WHERE owner_id=? ORDER BY id", (owner_id,)).fetchall()

    def delete_rule(self, owner_id, rule_id):
        cur = self.conn.execute("DELETE FROM autoreply_rules WHERE owner_id=? AND id=?", (owner_id, rule_id))
        self.conn.commit()
        return cur.rowcount > 0

    # --- приветствия: один раз на чат
    def was_greeted(self, owner_id, chat_id):
        return self.conn.execute("SELECT 1 FROM greeted_chats WHERE owner_id=? AND chat_id=?",
                                 (owner_id, str(chat_id))).fetchone() is not None

    def mark_greeted(self, owner_id, chat_id):
        self.conn.execute("INSERT OR IGNORE INTO greeted_chats(owner_id,chat_id,greeted_at) VALUES(?,?,?)",
                          (owner_id, str(chat_id), datetime.now().isoformat(timespec="seconds")))
        self.conn.commit()

    # --- товары автовыдачи
    def add_product(self, owner_id, title, mode, text=""):
        cur = self.conn.execute("INSERT INTO delivery_products(owner_id,title,mode,text,created_at) VALUES(?,?,?,?,?)",
                                (owner_id, title, mode, text, datetime.now().isoformat(timespec="seconds")))
        self.conn.commit()
        return cur.lastrowid

    def list_products(self, owner_id):
        return self.conn.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM delivery_stock s WHERE s.product_id=p.id AND s.status='free') AS free_count "
            "FROM delivery_products p WHERE p.owner_id=? ORDER BY p.id", (owner_id,)).fetchall()

    def get_product(self, owner_id, product_id):
        return self.conn.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM delivery_stock s WHERE s.product_id=p.id AND s.status='free') AS free_count, "
            "(SELECT COUNT(*) FROM delivery_stock s WHERE s.product_id=p.id AND s.status='sold') AS sold_count "
            "FROM delivery_products p WHERE p.owner_id=? AND p.id=?", (owner_id, product_id)).fetchone()

    def delete_product(self, owner_id, product_id):
        if not self.get_product(owner_id, product_id):
            return False
        self.conn.execute("DELETE FROM delivery_stock WHERE product_id=?", (product_id,))
        self.conn.execute("DELETE FROM delivery_products WHERE owner_id=? AND id=?", (owner_id, product_id))
        self.conn.commit()
        return True

    def add_stock(self, product_id, lines):
        self.conn.executemany("INSERT INTO delivery_stock(product_id,content) VALUES(?,?)", [(product_id, line) for line in lines])
        self.conn.commit()
        return len(lines)

    def find_product(self, owner_id, item_name, item_id=""):
        """Товар, чьё название входит в название лота (самое длинное совпадение) или равно ID лота."""
        name, best = str(item_name or "").lower(), None
        for product in self.list_products(owner_id):
            title = product["title"].strip().lower()
            if not title:
                continue
            if title == str(item_id or "").lower() or title in name:
                if best is None or len(title) > len(best["title"].strip()):
                    best = product
        return best

    def take_stock(self, product_id, deal_id):
        """Атомарно выдаёт самую старую свободную единицу. None — склад пуст."""
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            row = self.conn.execute("SELECT id, content FROM delivery_stock WHERE product_id=? AND status='free' ORDER BY id LIMIT 1",
                                    (product_id,)).fetchone()
            if not row:
                self.conn.rollback()
                return None
            self.conn.execute("UPDATE delivery_stock SET status='sold', deal_id=?, sold_at=? WHERE id=?",
                              (str(deal_id), datetime.now().isoformat(timespec="seconds"), row["id"]))
            self.conn.commit()
            return row["content"]
        except Exception:
            self.conn.rollback()
            raise

    def release_stock(self, product_id, deal_id):
        self.conn.execute("UPDATE delivery_stock SET status='free', deal_id=NULL, sold_at=NULL WHERE product_id=? AND deal_id=?",
                          (product_id, str(deal_id)))
        self.conn.commit()

    # --- журнал выдач (защита от двойной выдачи: одна сделка = одна запись)
    def claim_deal(self, owner_id, deal_id, chat_id, item_name, item_id):
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO deliveries(owner_id,deal_id,chat_id,item_name,item_id,created_at) VALUES(?,?,?,?,?,?)",
            (owner_id, str(deal_id), str(chat_id), str(item_name), str(item_id), datetime.now().isoformat(timespec="seconds")))
        self.conn.commit()
        return cur.rowcount == 1

    def finish_delivery(self, owner_id, deal_id, status, product_id=None, note=""):
        self.conn.execute("UPDATE deliveries SET status=?, product_id=?, note=? WHERE owner_id=? AND deal_id=?",
                          (status, product_id, note[:300], owner_id, str(deal_id)))
        self.conn.commit()

    def recent_deliveries(self, owner_id, limit=10):
        return self.conn.execute("SELECT * FROM deliveries WHERE owner_id=? ORDER BY id DESC LIMIT ?", (owner_id, limit)).fetchall()

    def get_delivery(self, owner_id, row_id):
        return self.conn.execute("SELECT * FROM deliveries WHERE owner_id=? AND id=?", (owner_id, row_id)).fetchone()

    def reset_delivery(self, owner_id, row_id):
        self.conn.execute("DELETE FROM deliveries WHERE owner_id=? AND id=?", (owner_id, row_id))
        self.conn.commit()

    # --- статистика для панели
    def delivery_stats(self, owner_id):
        today = datetime.now().strftime("%Y-%m-%d") + "%"
        one = lambda sql, args: self.conn.execute(sql, args).fetchone()[0]
        return {
            "today": one("SELECT COUNT(*) FROM deliveries WHERE owner_id=? AND status='done' AND created_at LIKE ?", (owner_id, today)),
            "total": one("SELECT COUNT(*) FROM deliveries WHERE owner_id=? AND status='done'", (owner_id,)),
            "attention": one("SELECT COUNT(*) FROM deliveries WHERE owner_id=? AND status IN ('error','no_stock','no_product')", (owner_id,)),
        }

    def product_sales(self, owner_id):
        """По каждому товару: сколько раз выдан и сколько осталось на складе."""
        return self.conn.execute(
            "SELECT p.id, p.title, p.mode, "
            "(SELECT COUNT(*) FROM deliveries d WHERE d.owner_id=p.owner_id AND d.product_id=p.id AND d.status='done') AS given, "
            "(SELECT COUNT(*) FROM delivery_stock s WHERE s.product_id=p.id AND s.status='free') AS free_count "
            "FROM delivery_products p WHERE p.owner_id=? ORDER BY p.id", (owner_id,)).fetchall()

    def reset_greeted(self, owner_id):
        cur = self.conn.execute("DELETE FROM greeted_chats WHERE owner_id=?", (owner_id,))
        self.conn.commit()
        return cur.rowcount

    # --- пользователи бота (регистрация по почте)
    def get_user(self, telegram_id):
        return self.conn.execute("SELECT * FROM users WHERE telegram_id=?", (telegram_id,)).fetchone()

    def user_by_email_key(self, email_key):
        return self.conn.execute("SELECT * FROM users WHERE email_key=?", (email_key,)).fetchone()

    def create_user(self, telegram_id, email, email_key):
        """IntegrityError, если этот Telegram ID или адрес уже зарегистрированы."""
        self.conn.execute("INSERT INTO users(telegram_id,email,email_key,created_at) VALUES(?,?,?,?)",
                          (telegram_id, email, email_key, datetime.now().isoformat(timespec="seconds")))
        self.conn.commit()

    # --- коды подтверждения (в базе только хэш)
    def get_code(self, telegram_id):
        return self.conn.execute("SELECT * FROM email_codes WHERE telegram_id=?", (telegram_id,)).fetchone()

    def put_code(self, telegram_id, email, email_key, code_hash, expires_at):
        self.conn.execute(
            "INSERT INTO email_codes(telegram_id,email,email_key,code_hash,expires_at,attempts,locked_until) VALUES(?,?,?,?,?,0,"
            "COALESCE((SELECT locked_until FROM email_codes WHERE telegram_id=?),0)) "
            "ON CONFLICT(telegram_id) DO UPDATE SET email=excluded.email, email_key=excluded.email_key, "
            "code_hash=excluded.code_hash, expires_at=excluded.expires_at, attempts=0",
            (telegram_id, email, email_key, code_hash, expires_at, telegram_id))
        self.conn.commit()

    def bump_attempts(self, telegram_id):
        self.conn.execute("UPDATE email_codes SET attempts=attempts+1 WHERE telegram_id=?", (telegram_id,))
        self.conn.commit()
        row = self.get_code(telegram_id)
        return row["attempts"] if row else 0

    def clear_code(self, telegram_id, lock_until=None):
        """Стирает код. Если задан lock_until, оставляет запись только с блокировкой."""
        if lock_until:
            self.conn.execute("UPDATE email_codes SET code_hash='', attempts=0, expires_at=0, locked_until=? WHERE telegram_id=?",
                              (lock_until, telegram_id))
        else:
            self.conn.execute("UPDATE email_codes SET code_hash='', attempts=0, expires_at=0 WHERE telegram_id=?", (telegram_id,))
        self.conn.commit()

    def log_email_request(self, telegram_id, email_key, now):
        self.conn.execute("INSERT INTO email_requests(telegram_id,email_key,requested_at) VALUES(?,?,?)", (telegram_id, email_key, int(now)))
        self.conn.execute("DELETE FROM email_requests WHERE requested_at<?", (int(now) - 86400,))
        self.conn.commit()

    def count_email_requests(self, since, telegram_id=None, email_key=None):
        if telegram_id is not None:
            return self.conn.execute("SELECT COUNT(*) FROM email_requests WHERE telegram_id=? AND requested_at>=?", (telegram_id, int(since))).fetchone()[0]
        return self.conn.execute("SELECT COUNT(*) FROM email_requests WHERE email_key=? AND requested_at>=?", (email_key, int(since))).fetchone()[0]

    def last_email_request(self, telegram_id):
        row = self.conn.execute("SELECT MAX(requested_at) AS t FROM email_requests WHERE telegram_id=?", (telegram_id,)).fetchone()
        return row["t"] or 0
