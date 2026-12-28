import math
import os
import re
import time
import aiosqlite

DB_PATH = os.getenv("DB_PATH", "/app/data/vape_shops.db")
_db_dir = os.path.dirname(DB_PATH)
if _db_dir:
    os.makedirs(_db_dir, exist_ok=True)

DEFAULT_CATEGORIES = [
    "💧 Жидкости",
    "🔌 Картриджи",
    "🔋 POD-системы",
    "💨 Одноразки",
    "🌿 Жевательный табак",
]

_LOWER_WORDS = {"на", "у", "в", "при", "над", "под"}


def normalize_city(raw: str | None) -> tuple[str, str]:
    """Возвращает (красивое_название, ключ_для_поиска)."""
    text = re.sub(r"\s+", " ", (raw or "").strip())
    if not text:
        return "", ""

    def _cap_part(part: str, is_first: bool) -> str:
        low = part.lower()
        if not is_first and low in _LOWER_WORDS:
            return low
        return low.capitalize()

    words = []
    for wi, word in enumerate(text.split(" ")):
        subparts = word.split("-")
        fixed = "-".join(_cap_part(p, wi == 0 and si == 0) for si, p in enumerate(subparts))
        words.append(fixed)
    display = " ".join(words)
    norm = display.lower().replace("ё", "е")
    return display, norm


def normalize_name_key(raw: str | None) -> str:
    return re.sub(r"\s+", " ", (raw or "").strip().lower().replace("ё", "е"))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


async def _add_col_if_missing(db, table: str, col: str, col_def: str):
    async with db.execute(f"PRAGMA table_info({table})") as cur:
        cols = [r[1] for r in await cur.fetchall()]
    if cols and col not in cols:
        await db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                first_seen INTEGER,
                referred_by INTEGER DEFAULT 0,
                city TEXT DEFAULT '',
                city_norm TEXT DEFAULT '',
                utm_source TEXT DEFAULT '',
                app_opened INTEGER DEFAULT 0,
                is_banned INTEGER DEFAULT 0,
                last_want_at INTEGER DEFAULT 0,
                last_spin_at INTEGER DEFAULT 0
            )
        """)
        await _add_col_if_missing(db, "users", "referred_by", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "users", "city", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "users", "city_norm", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "users", "utm_source", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "users", "app_opened", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "users", "is_banned", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "users", "last_want_at", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "users", "last_spin_at", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "users", "first_name", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "users", "muted_until", "INTEGER DEFAULT 0")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS city_tariffs (
                city_norm TEXT PRIMARY KEY,
                city TEXT,
                price INTEGER,
                pay_url TEXT DEFAULT ''
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS shops (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER UNIQUE,
                owner_username TEXT,
                city TEXT DEFAULT 'Воткинск',
                city_norm TEXT DEFAULT 'воткинск',
                name TEXT,
                address TEXT,
                work_hours TEXT,
                tz_offset INTEGER DEFAULT 4,
                shop_type TEXT DEFAULT 'retail',
                min_order TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                expires_at INTEGER DEFAULT 0,
                notified_expired INTEGER DEFAULT 0,
                map_url TEXT DEFAULT '',
                lat REAL DEFAULT 0,
                lon REAL DEFAULT 0,
                delivery TEXT DEFAULT '',
                is_vip INTEGER DEFAULT 0,
                is_verified INTEGER DEFAULT 0,
                views INTEGER DEFAULT 0,
                last_restock_at INTEGER DEFAULT 0,
                loyalty_target INTEGER DEFAULT 0,
                loyalty_discount INTEGER DEFAULT 0,
                moysklad_token TEXT DEFAULT '',
                moysklad_last_sync INTEGER DEFAULT 0,
                notified_3d INTEGER DEFAULT 0,
                notified_1d INTEGER DEFAULT 0,
                referred_by INTEGER DEFAULT 0,
                ref_bonus_given INTEGER DEFAULT 0
            )
        """)
        await _add_col_if_missing(db, "shops", "city", "TEXT DEFAULT 'Воткинск'")
        await _add_col_if_missing(db, "shops", "city_norm", "TEXT DEFAULT 'воткинск'")
        await _add_col_if_missing(db, "shops", "tz_offset", "INTEGER DEFAULT 4")
        await _add_col_if_missing(db, "shops", "shop_type", "TEXT DEFAULT 'retail'")
        await _add_col_if_missing(db, "shops", "min_order", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "shops", "map_url", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "shops", "lat", "REAL DEFAULT 0")
        await _add_col_if_missing(db, "shops", "lon", "REAL DEFAULT 0")
        await _add_col_if_missing(db, "shops", "delivery", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "shops", "is_vip", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "is_verified", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "views", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "last_restock_at", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "loyalty_target", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "loyalty_discount", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "moysklad_token", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "shops", "moysklad_last_sync", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "notified_3d", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "notified_1d", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "referred_by", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "ref_bonus_given", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "tier1_min", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "tier2_min", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "tier3_min", "INTEGER DEFAULT 0")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS shop_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                shop_id INTEGER,
                created_at INTEGER,
                UNIQUE(user_id, shop_id)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS search_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city_norm TEXT DEFAULT '',
                query_text TEXT,
                results_count INTEGER DEFAULT 0,
                created_at INTEGER
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS product_ratings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                product_id INTEGER,
                product_name TEXT,
                product_norm TEXT,
                user_id INTEGER,
                rating INTEGER,
                created_at INTEGER,
                UNIQUE(product_norm, user_id)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS wheel_prizes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                prize_type TEXT,
                prize_text TEXT,
                code TEXT DEFAULT '',
                shop_id INTEGER DEFAULT 0,
                created_at INTEGER
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS flea_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_id INTEGER,
                reporter_id INTEGER,
                reason TEXT,
                status TEXT DEFAULT 'open',
                created_at INTEGER
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS shop_staff (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shop_id INTEGER,
                user_id INTEGER,
                UNIQUE(shop_id, user_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS payment_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shop_id INTEGER,
                owner_id INTEGER,
                status TEXT DEFAULT 'pending',
                created_at INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shop_id INTEGER,
                name TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shop_id INTEGER,
                category_id INTEGER,
                name TEXT,
                description TEXT,
                price INTEGER,
                old_price INTEGER DEFAULT 0,
                photo_id TEXT,
                in_stock INTEGER DEFAULT 1,
                variants TEXT DEFAULT ''
            )
        """)
        await _add_col_if_missing(db, "products", "variants", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "products", "old_price", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "products", "price_tier2", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "products", "price_tier3", "INTEGER DEFAULT 0")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS promocodes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shop_id INTEGER,
                code TEXT,
                discount_percent INTEGER,
                is_active INTEGER DEFAULT 1,
                UNIQUE(shop_id, code)
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS banners (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT,
                subtitle TEXT DEFAULT '',
                image_id TEXT DEFAULT '',
                link_url TEXT DEFAULT '',
                shop_id INTEGER DEFAULT 0,
                is_active INTEGER DEFAULT 1,
                created_at INTEGER
            )
        """)

        async with db.execute("PRAGMA table_info(cart)") as cur:
            cart_cols = [r[1] for r in await cur.fetchall()]
        if cart_cols and "variant" not in cart_cols:
            await db.execute("DROP TABLE cart")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS cart (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                shop_id INTEGER,
                product_id INTEGER,
                variant TEXT DEFAULT '',
                qty INTEGER DEFAULT 1,
                UNIQUE(user_id, product_id, variant)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shop_id INTEGER,
                buyer_id INTEGER,
                buyer_username TEXT,
                items_text TEXT,
                items_json TEXT DEFAULT '',
                total_price INTEGER,
                promo_code TEXT DEFAULT '',
                comment TEXT,
                status TEXT DEFAULT 'new',
                reserve_until INTEGER DEFAULT 0,
                created_at INTEGER,
                seller_confirmed INTEGER DEFAULT 0,
                buyer_confirmed INTEGER DEFAULT 0,
                completed_at INTEGER DEFAULT 0,
                rated INTEGER DEFAULT 0
            )
        """)
        await _add_col_if_missing(db, "orders", "items_json", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "orders", "promo_code", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "orders", "reserve_until", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "orders", "seller_confirmed", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "orders", "buyer_confirmed", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "orders", "completed_at", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "orders", "rated", "INTEGER DEFAULT 0")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shop_id INTEGER,
                order_id INTEGER UNIQUE,
                buyer_id INTEGER,
                buyer_name TEXT,
                rating INTEGER,
                text TEXT,
                created_at INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS favorites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                item_type TEXT,
                item_id INTEGER,
                UNIQUE(user_id, item_type, item_id)
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS want_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                buyer_id INTEGER,
                buyer_username TEXT,
                city TEXT DEFAULT '',
                query_text TEXT,
                req_type TEXT DEFAULT 'retail',
                created_at INTEGER
            )
        """)
        await _add_col_if_missing(db, "want_requests", "city", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "want_requests", "req_type", "TEXT DEFAULT 'retail'")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS flea_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_id INTEGER,
                seller_username TEXT,
                contact_info TEXT,
                city TEXT DEFAULT 'Воткинск',
                city_norm TEXT DEFAULT 'воткинск',
                delivery TEXT DEFAULT '',
                category TEXT,
                title TEXT,
                description TEXT,
                price INTEGER,
                photo_id TEXT,
                vip_until INTEGER DEFAULT 0,
                created_at INTEGER
            )
        """)
        await _add_col_if_missing(db, "flea_items", "city", "TEXT DEFAULT 'Воткинск'")
        await _add_col_if_missing(db, "flea_items", "city_norm", "TEXT DEFAULT 'воткинск'")
        await _add_col_if_missing(db, "flea_items", "delivery", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "flea_items", "vip_until", "INTEGER DEFAULT 0")

        await db.execute("UPDATE shops SET city = 'Воткинск', city_norm = 'воткинск' WHERE city IS NULL OR city = ''")
        await db.execute("UPDATE shops SET shop_type = 'retail' WHERE shop_type IS NULL OR shop_type = ''")
        await db.execute("UPDATE shops SET tz_offset = 4 WHERE tz_offset IS NULL")
        await db.execute("UPDATE flea_items SET city = 'Воткинск', city_norm = 'воткинск' WHERE city IS NULL OR city = ''")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS city_chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city TEXT NOT NULL,
                city_norm TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                sender_name TEXT NOT NULL,
                sender_role TEXT DEFAULT 'user',
                text TEXT DEFAULT '',
                photo_id TEXT DEFAULT '',
                created_at INTEGER NOT NULL
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_city_chat_norm_id ON city_chat_messages(city_norm, id)")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS direct_chats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_type TEXT DEFAULT 'user',
                user_a INTEGER NOT NULL,
                user_b INTEGER NOT NULL,
                shop_id INTEGER DEFAULT 0,
                flea_id INTEGER DEFAULT 0,
                title TEXT DEFAULT '',
                city TEXT DEFAULT '',
                city_norm TEXT DEFAULT '',
                last_msg_text TEXT DEFAULT '',
                last_msg_at INTEGER DEFAULT 0,
                created_at INTEGER NOT NULL
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_dchats_users ON direct_chats(user_a, user_b)")
        await db.execute("CREATE INDEX IF NOT EXISTS idx_dchats_last ON direct_chats(last_msg_at DESC)")
        await db.execute("""
            CREATE TABLE IF NOT EXISTS direct_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                sender_id INTEGER NOT NULL,
                sender_name TEXT NOT NULL,
                text TEXT DEFAULT '',
                photo_id TEXT DEFAULT '',
                is_read INTEGER DEFAULT 0,
                created_at INTEGER NOT NULL
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_dmsg_chat_id ON direct_messages(chat_id, id)")
        for _tbl in ("city_chat_messages", "direct_messages"):
            await _add_col_if_missing(db, _tbl, "reply_to_id", "INTEGER DEFAULT 0")
            await _add_col_if_missing(db, _tbl, "reply_sender", "TEXT DEFAULT ''")
            await _add_col_if_missing(db, _tbl, "reply_text", "TEXT DEFAULT ''")
            await _add_col_if_missing(db, _tbl, "product_id", "INTEGER DEFAULT 0")
            await _add_col_if_missing(db, _tbl, "edited_at", "INTEGER DEFAULT 0")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS chat_reactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_mode TEXT NOT NULL,
                msg_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                emoji TEXT NOT NULL,
                UNIQUE(chat_mode, msg_id, user_id, emoji)
            )
        """)
        await db.execute("CREATE INDEX IF NOT EXISTS idx_chat_react_lookup ON chat_reactions(chat_mode, msg_id)")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS city_chat_pins (
                city_norm TEXT PRIMARY KEY,
                msg_id INTEGER DEFAULT 0,
                text TEXT DEFAULT '',
                sender_name TEXT DEFAULT '',
                pinned_at INTEGER DEFAULT 0
            )
        """)

        await db.execute("""
            CREATE TABLE IF NOT EXISTS chat_reports (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                msg_id INTEGER NOT NULL,
                city_norm TEXT DEFAULT '',
                city TEXT DEFAULT '',
                offender_id INTEGER NOT NULL,
                offender_name TEXT DEFAULT '',
                msg_text TEXT DEFAULT '',
                reporter_id INTEGER NOT NULL,
                reason TEXT DEFAULT '',
                status TEXT DEFAULT 'open',
                created_at INTEGER NOT NULL
            )
        """)
        await db.commit()


# --- ПОЛЬЗОВАТЕЛИ, UTM, БАН, АНТИСПАМ, КОЛЕСО ФОРТУНЫ ---
async def register_user(user_id: int, username: str | None, referred_by: int = 0, utm_source: str = "", first_name: str = ""):
    now = int(time.time())
    uname = f"@{username}" if username else ""
    fname = (first_name or "").strip()[:80]
    ref = referred_by if (referred_by and referred_by != user_id) else 0
    utm = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ_\-]", "", (utm_source or "").strip())[:60]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO users (user_id, username, first_name, first_seen, referred_by, utm_source)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = excluded.username,
                first_name = CASE WHEN excluded.first_name != '' THEN excluded.first_name ELSE users.first_name END,
                utm_source = CASE WHEN (users.utm_source IS NULL OR users.utm_source = '') AND excluded.utm_source != '' THEN excluded.utm_source ELSE users.utm_source END
        """, (user_id, uname, fname, now, ref, utm))
        await db.commit()


async def mark_user_app_opened(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET app_opened = 1 WHERE user_id = ?", (user_id,))
        await db.commit()


async def is_user_banned(user_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT is_banned FROM users WHERE user_id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
            return bool(row and row[0])


async def set_user_banned(user_id: int, banned: int):
    now = int(time.time())
    val = 1 if banned else 0
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO users (user_id, username, first_seen, is_banned) VALUES (?, '', ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET is_banned = excluded.is_banned
        """, (user_id, now, val))
        await db.commit()


async def get_banned_users():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT user_id, username FROM users WHERE is_banned = 1 ORDER BY user_id DESC") as cur:
            return await cur.fetchall()


async def get_utm_analytics():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT u.utm_source,
                   COUNT(DISTINCT u.user_id) AS users_cnt,
                   SUM(CASE WHEN u.app_opened = 1 THEN 1 ELSE 0 END) AS opened_cnt,
                   COUNT(DISTINCT o.id) AS orders_cnt,
                   COALESCE(SUM(CASE WHEN o.status = 'completed' THEN o.total_price ELSE 0 END), 0) AS revenue
            FROM users u
            LEFT JOIN orders o ON o.buyer_id = u.user_id
            WHERE u.utm_source IS NOT NULL AND u.utm_source != ''
            GROUP BY u.utm_source
            ORDER BY users_cnt DESC
            LIMIT 40
        """) as cur:
            return await cur.fetchall()


async def check_want_cooldown(user_id: int, cooldown_sec: int = 3600) -> int:
    """Возвращает сколько секунд осталось до следующего запроса (0 если можно отправлять)."""
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT last_want_at FROM users WHERE user_id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
            last = row[0] if (row and row[0]) else 0
    left = (last + cooldown_sec) - now
    return left if left > 0 else 0


async def touch_user_want(user_id: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET last_want_at = ? WHERE user_id = ?", (now, user_id))
        await db.commit()


async def get_wheel_cooldown(user_id: int) -> int:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT last_spin_at FROM users WHERE user_id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
            last = row[0] if (row and row[0]) else 0
    left = (last + 86400) - now
    return left if left > 0 else 0


async def record_wheel_spin(user_id: int, prize_type: str, prize_text: str, code: str = "", shop_id: int = 0):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE users SET last_spin_at = ? WHERE user_id = ?", (now, user_id))
        await db.execute("""
            INSERT INTO wheel_prizes (user_id, prize_type, prize_text, code, shop_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (user_id, prize_type, prize_text, code, shop_id, now))
        await db.commit()


async def get_user_wheel_prizes(user_id: int, limit: int = 10):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM wheel_prizes WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ) as cur:
            return await cur.fetchall()


async def get_random_active_promocode(city_norm: str = ""):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if city_norm:
            async with db.execute("""
                SELECT pr.*, s.name AS shop_name, s.city AS shop_city
                FROM promocodes pr
                JOIN shops s ON pr.shop_id = s.id
                WHERE pr.is_active = 1 AND s.status = 'approved' AND s.expires_at > ? AND s.city_norm = ?
                ORDER BY RANDOM() LIMIT 1
            """, (now, city_norm)) as cur:
                row = await cur.fetchone()
                if row:
                    return row
        async with db.execute("""
            SELECT pr.*, s.name AS shop_name, s.city AS shop_city
            FROM promocodes pr
            JOIN shops s ON pr.shop_id = s.id
            WHERE pr.is_active = 1 AND s.status = 'approved' AND s.expires_at > ?
            ORDER BY RANDOM() LIMIT 1
        """, (now,)) as cur:
            return await cur.fetchone()


async def get_user(user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cur:
            return await cur.fetchone()


async def set_user_city(user_id: int, city_raw: str) -> str:
    display, norm = normalize_city(city_raw)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE users SET city = ?, city_norm = ? WHERE user_id = ?",
            (display, norm, user_id),
        )
        await db.commit()
    return display


async def get_user_city(user_id: int) -> tuple[str, str]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT city, city_norm FROM users WHERE user_id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
            return (row[0] or "", row[1] or "") if row else ("", "")


async def get_users_count() -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT COUNT(*) FROM users") as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def get_referral_count(user_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT COUNT(*) FROM users WHERE referred_by = ?", (user_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def get_referred_shops_count(user_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM shops WHERE referred_by = ? AND status = 'approved'", (user_id,)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def get_top_referrers(limit: int = 10):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT u.referred_by AS ref_id,
                   COALESCE(p.username, 'ID ' || u.referred_by) AS ref_name,
                   COUNT(*) AS cnt
            FROM users u
            LEFT JOIN users p ON p.user_id = u.referred_by
            WHERE u.referred_by > 0
            GROUP BY u.referred_by
            ORDER BY cnt DESC
            LIMIT ?
        """, (limit,)) as cur:
            return await cur.fetchall()


async def get_broadcast_targets(target: str, city_norm: str = "") -> list[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        if target == "sellers":
            if city_norm:
                async with db.execute("""
                    SELECT owner_id AS uid FROM shops WHERE city_norm = ?
                    UNION
                    SELECT st.user_id AS uid FROM shop_staff st
                    JOIN shops s ON s.id = st.shop_id WHERE s.city_norm = ?
                """, (city_norm, city_norm)) as cur:
                    return [r[0] for r in await cur.fetchall()]
            async with db.execute("""
                SELECT owner_id AS uid FROM shops
                UNION
                SELECT user_id AS uid FROM shop_staff
            """) as cur:
                return [r[0] for r in await cur.fetchall()]
        if target == "buyers":
            if city_norm:
                async with db.execute("""
                    SELECT user_id FROM users
                    WHERE city_norm = ? AND is_banned = 0 AND user_id NOT IN (
                        SELECT owner_id FROM shops UNION SELECT user_id FROM shop_staff
                    )
                """, (city_norm,)) as cur:
                    return [r[0] for r in await cur.fetchall()]
            async with db.execute("""
                SELECT user_id FROM users
                WHERE is_banned = 0 AND user_id NOT IN (
                    SELECT owner_id FROM shops UNION SELECT user_id FROM shop_staff
                )
            """) as cur:
                return [r[0] for r in await cur.fetchall()]
        if city_norm:
            async with db.execute("SELECT user_id FROM users WHERE city_norm = ? AND is_banned = 0", (city_norm,)) as cur:
                return [r[0] for r in await cur.fetchall()]
        async with db.execute("SELECT user_id FROM users WHERE is_banned = 0") as cur:
            return [r[0] for r in await cur.fetchall()]


# --- НАРОДНЫЙ РЕЙТИНГ ВКУСОВ ---
async def rate_product_flavor(product_id: int, user_id: int, rating: int):
    prod = await get_product(product_id)
    if not prod:
        return None
    norm = normalize_name_key(prod["name"])
    stars = max(1, min(5, int(rating)))
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO product_ratings (product_id, product_name, product_norm, user_id, rating, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(product_norm, user_id) DO UPDATE SET rating = excluded.rating, created_at = excluded.created_at
        """, (product_id, prod["name"], norm, user_id, stars, now))
        await db.commit()
        async with db.execute(
            "SELECT ROUND(AVG(rating), 1), COUNT(*) FROM product_ratings WHERE product_norm = ?", (norm,)
        ) as cur:
            return await cur.fetchone()


async def get_product_flavor_rating(product_name: str):
    norm = normalize_name_key(product_name)
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT COALESCE(ROUND(AVG(rating), 1), 0), COUNT(*) FROM product_ratings WHERE product_norm = ?", (norm,)
        ) as cur:
            return await cur.fetchone()


async def get_top_rated_flavors(city_norm: str = "", limit: int = 25):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT product_norm,
                   MAX(product_name) AS name,
                   ROUND(AVG(rating), 1) AS avg_rating,
                   COUNT(*) AS votes
            FROM product_ratings
            GROUP BY product_norm
            ORDER BY avg_rating DESC, votes DESC
            LIMIT ?
        """, (limit,)) as cur:
            rated = [dict(r) for r in await cur.fetchall()]

        # Подтягиваем наличие и минимальную цену в городе пользователя
        conds = ["s.status = 'approved'", "s.expires_at > ?", "p.in_stock = 1", "COALESCE(s.shop_type, 'retail') = 'retail'"]
        params: list = [now]
        if city_norm:
            conds.append("s.city_norm = ?")
            params.append(city_norm)
        where_sql = " AND ".join(conds)
        async with db.execute(f"""
            SELECT p.id, p.name, p.price, p.photo_id, s.id AS shop_id, s.name AS shop_name
            FROM products p
            JOIN shops s ON p.shop_id = s.id
            WHERE {where_sql}
        """, tuple(params)) as cur:
            stock_rows = await cur.fetchall()

    by_norm: dict[str, list] = {}
    for r in stock_rows:
        k = normalize_name_key(r["name"])
        by_norm.setdefault(k, []).append(dict(r))

    result = []
    for item in rated:
        offers = sorted(by_norm.get(item["product_norm"], []), key=lambda x: x["price"])
        item["shops_count"] = len({o["shop_id"] for o in offers})
        item["min_price"] = offers[0]["price"] if offers else 0
        item["photo_id"] = offers[0]["photo_id"] if offers else None
        result.append(item)
    return result


# --- УМНЫЕ ДОПРОДАЖИ В КОРЗИНЕ И СОВМЕСТИМЫЕ КАРТРИДЖИ ---
async def get_cart_upsell_consumables(shop_id: int, exclude_ids: list[int], limit: int = 6):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT p.*, s.name AS shop_name, s.city AS shop_city
            FROM products p
            JOIN categories c ON p.category_id = c.id
            JOIN shops s ON p.shop_id = s.id
            WHERE p.shop_id = ? AND p.in_stock = 1 AND c.name LIKE '%Картридж%'
            ORDER BY p.price ASC
            LIMIT 20
        """, (shop_id,)) as cur:
            rows = await cur.fetchall()
    excl = set(exclude_ids)
    return [dict(r) for r in rows if r["id"] not in excl][:limit]


async def search_compatible_cartridges(keywords: list[str], city_norm: str = "", limit: int = 40):
    now = int(time.time())
    conds = [
        "s.status = 'approved'",
        "s.expires_at > ?",
        "p.in_stock = 1",
        "COALESCE(s.shop_type, 'retail') = 'retail'",
        "c.name LIKE '%Картридж%'",
    ]
    params: list = [now]
    if city_norm:
        conds.append("s.city_norm = ?")
        params.append(city_norm)
    where_sql = " AND ".join(conds)

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"""
            SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address,
                   s.is_vip, s.is_verified, COALESCE(s.delivery, '') AS shop_delivery
            FROM products p
            JOIN categories c ON p.category_id = c.id
            JOIN shops s ON p.shop_id = s.id
            WHERE {where_sql}
            ORDER BY s.is_vip DESC, p.price ASC
        """, tuple(params)) as cur:
            rows = await cur.fetchall()

    kws = [k.lower().replace("ё", "е") for k in keywords if k]
    matched = []
    for r in rows:
        hay = f"{r['name']} {r['description'] or ''} {r['variants'] or ''}".lower().replace("ё", "е")
        if any(k in hay for k in kws):
            matched.append(r)
    return matched[:limit]


# --- ЖАЛОБЫ НА БАРАХОЛКУ ---
async def add_flea_report(item_id: int, reporter_id: int, reason: str):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO flea_reports (item_id, reporter_id, reason, status, created_at)
            VALUES (?, ?, ?, 'open', ?)
        """, (item_id, reporter_id, reason[:250], now))
        await db.commit()
        return cur.lastrowid


async def get_open_flea_reports(limit: int = 30):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT fr.*, fi.title, fi.price, fi.city, fi.seller_id, fi.seller_username
            FROM flea_reports fr
            LEFT JOIN flea_items fi ON fr.item_id = fi.id
            WHERE fr.status = 'open'
            ORDER BY fr.created_at DESC
            LIMIT ?
        """, (limit,)) as cur:
            return await cur.fetchall()


async def resolve_flea_report(report_id: int, delete_item: bool = False):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT item_id FROM flea_reports WHERE id = ?", (report_id,)) as cur:
            row = await cur.fetchone()
        await db.execute("UPDATE flea_reports SET status = 'closed' WHERE id = ?", (report_id,))
        if delete_item and row and row[0]:
            await db.execute("DELETE FROM flea_items WHERE id = ?", (row[0],))
            await db.execute("UPDATE flea_reports SET status = 'closed' WHERE item_id = ?", (row[0],))
        await db.commit()


# --- ПОДПИСКИ НА МАГАЗИНЫ (ЗАВОЗЫ И СКИДКИ) ---
async def toggle_shop_subscription(user_id: int, shop_id: int) -> bool:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT id FROM shop_subscriptions WHERE user_id = ? AND shop_id = ?", (user_id, shop_id)
        ) as cur:
            row = await cur.fetchone()
        if row:
            await db.execute("DELETE FROM shop_subscriptions WHERE id = ?", (row[0],))
            await db.commit()
            return False
        await db.execute(
            "INSERT INTO shop_subscriptions (user_id, shop_id, created_at) VALUES (?, ?, ?)",
            (user_id, shop_id, now),
        )
        await db.commit()
        return True


async def is_shop_subscribed(user_id: int, shop_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM shop_subscriptions WHERE user_id = ? AND shop_id = ?", (user_id, shop_id)
        ) as cur:
            return (await cur.fetchone()) is not None


async def get_shop_subscribers(shop_id: int) -> list[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT user_id FROM shop_subscriptions WHERE shop_id = ?", (shop_id,)) as cur:
            return [r[0] for r in await cur.fetchall()]


async def get_shop_subscribers_count(shop_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT COUNT(*) FROM shop_subscriptions WHERE shop_id = ?", (shop_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


# --- АНАЛИТИКА СПРОСА (ПОИСКОВЫЕ ЗАПРОСЫ ПО ГОРОДАМ) ---
async def log_search_query(city_norm: str, query_text: str, results_count: int):
    q = re.sub(r"\s+", " ", (query_text or "").strip().lower().replace("ё", "е"))
    if len(q) < 2:
        return
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO search_logs (city_norm, query_text, results_count, created_at)
            VALUES (?, ?, ?, ?)
        """, (city_norm or "", q[:80], int(results_count), now))
        await db.commit()


async def get_city_demand(city_norm: str, days: int = 7, limit: int = 12):
    since = int(time.time()) - days * 86400
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if city_norm:
            async with db.execute("""
                SELECT query_text,
                       COUNT(*) AS cnt,
                       SUM(CASE WHEN results_count = 0 THEN 1 ELSE 0 END) AS zero_cnt
                FROM search_logs
                WHERE created_at >= ? AND (city_norm = ? OR city_norm = '')
                GROUP BY query_text
                ORDER BY zero_cnt DESC, cnt DESC
                LIMIT ?
            """, (since, city_norm, limit)) as cur:
                return await cur.fetchall()
        async with db.execute("""
            SELECT query_text,
                   COUNT(*) AS cnt,
                   SUM(CASE WHEN results_count = 0 THEN 1 ELSE 0 END) AS zero_cnt
            FROM search_logs
            WHERE created_at >= ?
            GROUP BY query_text
            ORDER BY zero_cnt DESC, cnt DESC
            LIMIT ?
        """, (since, limit)) as cur:
            return await cur.fetchall()


# --- ГОРОДА И РЕГИОНАЛЬНЫЕ ТАРИФЫ ---
async def get_active_cities():
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT city, city_norm, COUNT(*) AS shops_cnt
            FROM shops
            WHERE status = 'approved' AND expires_at > ? AND city != ''
            GROUP BY city_norm
            ORDER BY shops_cnt DESC, city ASC
        """, (now,)) as cur:
            return await cur.fetchall()


async def search_active_cities(query: str):
    _, q_norm = normalize_city(query)
    cities = await get_active_cities()
    return [c for c in cities if q_norm in c["city_norm"]]


async def set_city_tariff(city_raw: str, price: int, pay_url: str = ""):
    disp, norm = normalize_city(city_raw)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO city_tariffs (city_norm, city, price, pay_url) VALUES (?, ?, ?, ?)
            ON CONFLICT(city_norm) DO UPDATE SET city = excluded.city, price = excluded.price, pay_url = excluded.pay_url
        """, (norm, disp, price, pay_url.strip()))
        await db.commit()


async def get_city_tariff(city_norm: str):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM city_tariffs WHERE city_norm = ?", (city_norm,)) as cur:
            return await cur.fetchone()


async def get_all_city_tariffs():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM city_tariffs ORDER BY city ASC") as cur:
            return await cur.fetchall()


async def delete_city_tariff(city_norm: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM city_tariffs WHERE city_norm = ?", (city_norm,))
        await db.commit()


# --- НАСТРОЙКИ ---
async def get_setting(key: str, default: str = "") -> str:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT value FROM settings WHERE key = ?", (key,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else default


async def set_setting(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (key, value))
        await db.commit()


# --- РЕКЛАМНЫЕ БАННЕРЫ ---
async def get_active_banners():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM banners WHERE is_active = 1 ORDER BY id DESC LIMIT 10"
        ) as cur:
            return await cur.fetchall()


async def add_banner(title: str, subtitle: str, image_id: str, link_url: str, shop_id: int = 0):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO banners (title, subtitle, image_id, link_url, shop_id, is_active, created_at)
            VALUES (?, ?, ?, ?, ?, 1, ?)
        """, (title, subtitle, image_id, link_url, shop_id, now))
        await db.commit()
        return cur.lastrowid


async def delete_banner(banner_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM banners WHERE id = ?", (banner_id,))
        await db.commit()


# --- МАГАЗИНЫ (РОЗНИЦА И ОПТ), МОЙСКЛАД, ГЕО, ВЕРИФИКАЦИЯ ---
async def create_shop_request(
    owner_id: int,
    owner_username: str,
    city: str,
    name: str,
    address: str,
    work_hours: str,
    referred_by: int = 0,
    shop_type: str = "retail",
    min_order: str = "",
):
    city_disp, city_norm = normalize_city(city)
    ref = referred_by if (referred_by and referred_by != owner_id) else 0
    stype = "wholesale" if shop_type == "wholesale" else "retail"
    morder = (min_order or "").strip() if stype == "wholesale" else ""
    tz = 4 if city_norm in ("воткинск", "ижевск", "самара", "сарапул", "глазов", "можга") else 3
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO shops (
                owner_id, owner_username, city, city_norm, name, address, work_hours, tz_offset,
                shop_type, min_order, status, expires_at, notified_expired, referred_by
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', 0, 0, ?)
            ON CONFLICT(owner_id) DO UPDATE SET
                owner_username=excluded.owner_username,
                city=excluded.city,
                city_norm=excluded.city_norm,
                name=excluded.name,
                address=excluded.address,
                work_hours=excluded.work_hours,
                tz_offset=excluded.tz_offset,
                shop_type=excluded.shop_type,
                min_order=excluded.min_order,
                status='pending'
        """, (owner_id, owner_username, city_disp, city_norm, name, address, work_hours, tz, stype, morder, ref))
        await db.commit()
        async with db.execute("SELECT id FROM shops WHERE owner_id = ?", (owner_id,)) as cur:
            row = await cur.fetchone()
            return row[0]


async def get_shop_by_owner(owner_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM shops WHERE owner_id = ?", (owner_id,)) as cur:
            return await cur.fetchone()


async def get_shop_by_id(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM shops WHERE id = ?", (shop_id,)) as cur:
            return await cur.fetchone()


async def get_shops_with_moysklad():
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT * FROM shops
            WHERE status = 'approved' AND expires_at > ? AND moysklad_token IS NOT NULL AND moysklad_token != ''
        """, (now,)) as cur:
            return await cur.fetchall()


async def touch_moysklad_sync(shop_id: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET moysklad_last_sync = ? WHERE id = ?", (now, shop_id))
        await db.commit()


async def get_active_shops(city_norm: str = "", shop_type: str = ""):
    now = int(time.time())
    conds = ["s.status = 'approved'", "s.expires_at > ?"]
    params: list = [now]
    if city_norm:
        conds.append("s.city_norm = ?")
        params.append(city_norm)
    if shop_type in ("retail", "wholesale"):
        conds.append("COALESCE(s.shop_type, 'retail') = ?")
        params.append(shop_type)
    where_sql = " AND ".join(conds)

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"""
            SELECT s.*,
                   COALESCE(ROUND(AVG(r.rating), 1), 0) AS avg_rating,
                   COUNT(r.id) AS reviews_cnt
            FROM shops s
            LEFT JOIN reviews r ON r.shop_id = s.id
            WHERE {where_sql}
            GROUP BY s.id
            ORDER BY s.is_vip DESC, s.is_verified DESC, avg_rating DESC, s.id DESC
        """, tuple(params)) as cur:
            return await cur.fetchall()


async def get_fresh_restock_shops(city_norm: str = "", hours: int = 24, limit: int = 12):
    now = int(time.time())
    since = now - hours * 3600
    conds = [
        "s.status = 'approved'",
        "s.expires_at > ?",
        "s.last_restock_at >= ?",
        "COALESCE(s.shop_type, 'retail') = 'retail'",
    ]
    params: list = [now, since]
    if city_norm:
        conds.append("s.city_norm = ?")
        params.append(city_norm)
    params.append(limit)
    where_sql = " AND ".join(conds)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"""
            SELECT s.*,
                   COALESCE(ROUND(AVG(r.rating), 1), 0) AS avg_rating,
                   COUNT(r.id) AS reviews_cnt
            FROM shops s
            LEFT JOIN reviews r ON r.shop_id = s.id
            WHERE {where_sql}
            GROUP BY s.id
            ORDER BY s.last_restock_at DESC
            LIMIT ?
        """, tuple(params)) as cur:
            return await cur.fetchall()


async def touch_shop_restock(shop_id: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET last_restock_at = ? WHERE id = ?", (now, shop_id))
        await db.commit()


async def get_nearby_shops(user_lat: float, user_lon: float, max_km: float = 50.0, shop_type: str = "retail"):
    shops = await get_active_shops("", shop_type=shop_type)
    found = []
    for s in shops:
        if s["lat"] and s["lon"]:
            dist = haversine_km(user_lat, user_lon, s["lat"], s["lon"])
            if dist <= max_km:
                found.append((dist, s))
    found.sort(key=lambda x: x[0])
    return found


async def get_map_shops(city_norm: str = ""):
    shops = await get_active_shops(city_norm, shop_type="")
    with_geo = [s for s in shops if s["lat"] and s["lon"]]
    if not with_geo and city_norm:
        all_shops = await get_active_shops("", shop_type="")
        with_geo = [s for s in all_shops if s["lat"] and s["lon"]]
    return with_geo


async def get_pending_shops():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM shops WHERE status = 'pending' ORDER BY id ASC") as cur:
            return await cur.fetchall()


async def get_all_approved_shops():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM shops WHERE status = 'approved' ORDER BY is_vip DESC, city ASC, id DESC") as cur:
            return await cur.fetchall()


async def update_shop_field(shop_id: int, field: str, value):
    if field == "city":
        disp, norm = normalize_city(str(value))
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE shops SET city = ?, city_norm = ? WHERE id = ?", (disp, norm, shop_id))
            await db.commit()
        return
    if field == "shop_type":
        value = "wholesale" if value == "wholesale" else "retail"
    if field in ("tz_offset", "loyalty_target", "loyalty_discount", "tier1_min", "tier2_min", "tier3_min"):
        try:
            value = int(value)
        except (TypeError, ValueError):
            return
        if field == "tz_offset":
            value = max(2, min(12, value))
        elif field == "loyalty_target":
            value = max(0, min(50, value))
        elif field == "loyalty_discount":
            value = max(0, min(90, value))
        else:
            value = max(0, value)
    elif field not in ("name", "address", "work_hours", "map_url", "delivery", "shop_type", "min_order", "moysklad_token"):
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE shops SET {field} = ? WHERE id = ?", (value, shop_id))
        await db.commit()


async def update_shop_geo(shop_id: int, lat: float, lon: float):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET lat = ?, lon = ? WHERE id = ?", (lat, lon, shop_id))
        await db.commit()


async def toggle_shop_vip(shop_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET is_vip = CASE WHEN is_vip = 1 THEN 0 ELSE 1 END WHERE id = ?", (shop_id,))
        await db.commit()
        async with db.execute("SELECT is_vip FROM shops WHERE id = ?", (shop_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def set_shop_vip(shop_id: int, val: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET is_vip = ? WHERE id = ?", (1 if val else 0, shop_id))
        await db.commit()


async def set_shop_verified(shop_id: int, val: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET is_verified = ? WHERE id = ?", (1 if val else 0, shop_id))
        await db.commit()


async def increment_shop_views(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET views = views + 1 WHERE id = ?", (shop_id,))
        await db.commit()


async def approve_shop_24h(shop_id: int):
    expires = int(time.time()) + 24 * 3600
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            UPDATE shops
            SET status = 'approved', expires_at = ?, notified_expired = 0, notified_3d = 1, notified_1d = 1
            WHERE id = ?
        """, (expires, shop_id))
        await db.commit()


async def reject_shop(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET status = 'rejected', expires_at = 0 WHERE id = ?", (shop_id,))
        await db.commit()


async def extend_shop_days(shop_id: int, days: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT expires_at FROM shops WHERE id = ?", (shop_id,)) as cur:
            row = await cur.fetchone()
            if not row:
                return 0
            base = row[0] if row[0] > now else now
            new_exp = base + days * 86400
        n3 = 0 if (new_exp - now) > 3 * 86400 else 1
        n1 = 0 if (new_exp - now) > 86400 else 1
        await db.execute("""
            UPDATE shops
            SET status = 'approved', expires_at = ?, notified_expired = 0, notified_3d = ?, notified_1d = ?
            WHERE id = ?
        """, (new_exp, n3, n1, shop_id))
        await db.commit()
        return new_exp


async def grant_shop_referral_bonus(shop_id: int, bonus_days: int = 14):
    shop = await get_shop_by_id(shop_id)
    if not shop or not shop["referred_by"] or shop["ref_bonus_given"]:
        return None
    ref_uid = shop["referred_by"]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET ref_bonus_given = 1 WHERE id = ?", (shop_id,))
        await db.commit()
    ref_shop = await get_shop_by_owner(ref_uid)
    if ref_shop and ref_shop["status"] == "approved":
        new_exp = await extend_shop_days(ref_shop["id"], bonus_days)
        return (ref_uid, ref_shop["name"], new_exp)
    return (ref_uid, "", 0)


async def disable_shop_access(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET expires_at = 0, notified_expired = 1 WHERE id = ?", (shop_id,))
        await db.commit()


async def delete_shop(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM shop_subscriptions WHERE shop_id = ?", (shop_id,))
        await db.execute("DELETE FROM shop_staff WHERE shop_id = ?", (shop_id,))
        await db.execute("DELETE FROM promocodes WHERE shop_id = ?", (shop_id,))
        await db.execute("DELETE FROM reviews WHERE shop_id = ?", (shop_id,))
        await db.execute("DELETE FROM favorites WHERE item_type = 'shop' AND item_id = ?", (shop_id,))
        await db.execute("DELETE FROM favorites WHERE item_type = 'product' AND item_id IN (SELECT id FROM products WHERE shop_id = ?)", (shop_id,))
        await db.execute("DELETE FROM payment_requests WHERE shop_id = ?", (shop_id,))
        await db.execute("DELETE FROM cart WHERE shop_id = ?", (shop_id,))
        await db.execute("DELETE FROM products WHERE shop_id = ?", (shop_id,))
        await db.execute("DELETE FROM categories WHERE shop_id = ?", (shop_id,))
        await db.execute("DELETE FROM shops WHERE id = ?", (shop_id,))
        await db.commit()


async def get_newly_expired_shops():
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT * FROM shops
            WHERE status = 'approved' AND expires_at > 0 AND expires_at <= ? AND notified_expired = 0
        """, (now,)) as cur:
            return await cur.fetchall()


async def mark_shop_notified(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET notified_expired = 1 WHERE id = ?", (shop_id,))
        await db.commit()


async def get_shops_expiring_soon(seconds_left: int, flag_col: str):
    if flag_col not in ("notified_3d", "notified_1d"):
        return []
    now = int(time.time())
    border = now + seconds_left
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"""
            SELECT * FROM shops
            WHERE status = 'approved' AND expires_at > ? AND expires_at <= ? AND {flag_col} = 0
        """, (now, border)) as cur:
            return await cur.fetchall()


async def mark_shop_reminder(shop_id: int, flag_col: str):
    if flag_col not in ("notified_3d", "notified_1d"):
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE shops SET {flag_col} = 1 WHERE id = ?", (shop_id,))
        await db.commit()


# --- НАКОПИТЕЛЬНАЯ СИСТЕМА (ШТАМПЫ) ---
async def get_buyer_loyalty_progress(user_id: int, shop_id: int) -> dict:
    shop = await get_shop_by_id(shop_id)
    if not shop:
        return {"enabled": False, "target": 0, "discount": 0, "stamps": 0, "ready": False}
    target = int(shop["loyalty_target"] or 0)
    discount = int(shop["loyalty_discount"] or 0)
    if target <= 0 or discount <= 0:
        return {"enabled": False, "target": 0, "discount": 0, "stamps": 0, "ready": False}

    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM orders WHERE buyer_id = ? AND shop_id = ? AND status = 'completed'",
            (user_id, shop_id),
        ) as cur:
            row = await cur.fetchone()
            completed = row[0] if row else 0

    cycle = target + 1
    stamps = completed % cycle
    ready = stamps == target
    return {
        "enabled": True,
        "target": target,
        "discount": discount,
        "stamps": stamps,
        "ready": ready,
    }


# --- ПРОМОКОДЫ МАГАЗИНОВ ---
async def add_promocode(shop_id: int, code: str, discount_percent: int):
    clean = code.strip().upper()
    pct = max(1, min(90, int(discount_percent)))
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO promocodes (shop_id, code, discount_percent, is_active) VALUES (?, ?, ?, 1)
            ON CONFLICT(shop_id, code) DO UPDATE SET discount_percent = excluded.discount_percent, is_active = 1
        """, (shop_id, clean, pct))
        await db.commit()


async def get_shop_promocodes(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM promocodes WHERE shop_id = ? AND is_active = 1 ORDER BY id DESC", (shop_id,)
        ) as cur:
            return await cur.fetchall()


async def get_promocode(shop_id: int, code: str):
    clean = (code or "").strip().upper()
    if not clean:
        return None
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM promocodes WHERE shop_id = ? AND code = ? AND is_active = 1", (shop_id, clean)
        ) as cur:
            return await cur.fetchone()


async def delete_promocode(shop_id: int, promo_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM promocodes WHERE id = ? AND shop_id = ?", (promo_id, shop_id))
        await db.commit()


# --- СОТРУДНИКИ МАГАЗИНА ---
async def add_shop_staff(shop_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT OR IGNORE INTO shop_staff (shop_id, user_id) VALUES (?, ?)", (shop_id, user_id))
        await db.commit()


async def remove_shop_staff(shop_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM shop_staff WHERE shop_id = ? AND user_id = ?", (shop_id, user_id))
        await db.commit()


async def get_shop_staff(shop_id: int) -> list[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT user_id FROM shop_staff WHERE shop_id = ? ORDER BY id ASC", (shop_id,)) as cur:
            return [r[0] for r in await cur.fetchall()]


async def get_shop_notify_ids(shop_id: int) -> list[int]:
    shop = await get_shop_by_id(shop_id)
    if not shop:
        return []
    staff = await get_shop_staff(shop_id)
    return list(dict.fromkeys([shop["owner_id"], *staff]))


# --- ЗАЯВКИ НА ОПЛАТУ ПОДПИСКИ ---
async def create_payment_request(shop_id: int, owner_id: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT id FROM payment_requests WHERE shop_id = ? AND status = 'pending'", (shop_id,)
        ) as cur:
            if await cur.fetchone():
                return None
        cur = await db.execute("""
            INSERT INTO payment_requests (shop_id, owner_id, status, created_at)
            VALUES (?, ?, 'pending', ?)
        """, (shop_id, owner_id, now))
        await db.commit()
        return cur.lastrowid


async def get_pending_payment_requests():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT pr.*, s.name AS shop_name, s.city AS shop_city, s.shop_type AS shop_type, s.owner_username
            FROM payment_requests pr
            JOIN shops s ON pr.shop_id = s.id
            WHERE pr.status = 'pending'
            ORDER BY pr.created_at ASC
        """) as cur:
            return await cur.fetchall()


async def get_payment_request(req_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT pr.*, s.name AS shop_name, s.city AS shop_city, s.shop_type AS shop_type, s.owner_username
            FROM payment_requests pr
            JOIN shops s ON pr.shop_id = s.id
            WHERE pr.id = ?
        """, (req_id,)) as cur:
            return await cur.fetchone()


async def update_payment_request_status(req_id: int, status: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE payment_requests SET status = ? WHERE id = ?", (status, req_id))
        await db.commit()


# --- КАТЕГОРИИ, ТОВАРЫ И УМНЫЙ ИМПОРТ ---
async def ensure_default_categories(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT name FROM categories WHERE shop_id = ?", (shop_id,)) as cur:
            existing = {r[0] for r in await cur.fetchall()}
        for name in DEFAULT_CATEGORIES:
            if name not in existing:
                await db.execute("INSERT INTO categories (shop_id, name) VALUES (?, ?)", (shop_id, name))
        await db.commit()


async def get_categories(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM categories WHERE shop_id = ? ORDER BY id ASC", (shop_id,)) as cur:
            return await cur.fetchall()


async def get_buyer_categories(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT c.*
            FROM categories c
            JOIN products p ON p.category_id = c.id
            WHERE c.shop_id = ? AND p.in_stock = 1
            GROUP BY c.id
            ORDER BY c.id ASC
        """, (shop_id,)) as cur:
            return await cur.fetchall()


async def add_product(
    shop_id: int, category_id: int, name: str, description: str,
    price: int, photo_id: str | None, variants: str = "", old_price: int = 0,
    price_tier2: int = 0, price_tier3: int = 0
):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO products (shop_id, category_id, name, description, price, old_price, price_tier2, price_tier3, photo_id, in_stock, variants)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
        """, (shop_id, category_id, name, description, price, old_price, price_tier2, price_tier3, photo_id, variants))
        await db.execute("UPDATE shops SET last_restock_at = ? WHERE id = ?", (now, shop_id))
        await db.commit()


def _match_category_id(cat_map: dict[str, int], raw_cat: str) -> int:
    q = (raw_cat or "").strip().lower()
    if "жиж" in q or "жидк" in q:
        key = "жидкости"
    elif "картр" in q or "испар" in q:
        key = "картриджи"
    elif "pod" in q or "под" in q or "устр" in q or "вейп" in q:
        key = "pod-системы"
    elif "однораз" in q:
        key = "одноразки"
    elif "табак" in q or "жев" in q or "снюс" in q:
        key = "жевательный табак"
    else:
        return next(iter(cat_map.values()))
    for cname, cid in cat_map.items():
        if key in cname.lower():
            return cid
    return next(iter(cat_map.values()))


async def bulk_add_products(
    shop_id: int,
    rows: list[tuple[str, str, str, int, int]],
    mode: str = "update",
) -> tuple[int, int]:
    await ensure_default_categories(shop_id)
    cats = await get_categories(shop_id)
    cat_map = {c["name"]: c["id"] for c in cats}
    added, updated = 0, 0
    now = int(time.time())

    async with aiosqlite.connect(DB_PATH) as db:
        existing_map: dict[str, int] = {}
        if mode == "update":
            async with db.execute("SELECT id, name FROM products WHERE shop_id = ?", (shop_id,)) as cur:
                for pid, pname in await cur.fetchall():
                    key = normalize_name_key(pname)
                    if key:
                        existing_map[key] = pid

        for row in rows:
            cat_raw, name, variants, price, old_price = row[0], row[1], row[2], row[3], row[4]
            price_tier2 = int(row[5]) if len(row) > 5 else 0
            price_tier3 = int(row[6]) if len(row) > 6 else 0
            cat_id = _match_category_id(cat_map, cat_raw)
            norm_name = normalize_name_key(name)
            if mode == "update" and norm_name in existing_map:
                pid = existing_map[norm_name]
                await db.execute("""
                    UPDATE products
                    SET category_id = ?, price = ?, old_price = ?, price_tier2 = ?, price_tier3 = ?, variants = ?, in_stock = 1
                    WHERE id = ?
                """, (cat_id, price, old_price, price_tier2, price_tier3, variants, pid))
                updated += 1
            else:
                cur = await db.execute("""
                    INSERT INTO products (shop_id, category_id, name, description, price, old_price, price_tier2, price_tier3, photo_id, in_stock, variants)
                    VALUES (?, ?, ?, '', ?, ?, ?, ?, NULL, 1, ?)
                """, (shop_id, cat_id, name, price, old_price, price_tier2, price_tier3, variants))
                existing_map[norm_name] = cur.lastrowid
                added += 1

        if added or updated:
            await db.execute("UPDATE shops SET last_restock_at = ? WHERE id = ?", (now, shop_id))
        await db.commit()
    return added, updated


async def update_product_field(prod_id: int, field: str, value):
    if field not in ("name", "description", "price", "old_price", "price_tier2", "price_tier3", "variants"):
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE products SET {field} = ? WHERE id = ?", (value, prod_id))
        await db.commit()


async def get_products(category_id: int, only_in_stock: bool = False):
    query = "SELECT * FROM products WHERE category_id = ?"
    if only_in_stock:
        query += " AND in_stock = 1"
    query += " ORDER BY id ASC"
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(query, (category_id,)) as cur:
            return await cur.fetchall()


async def get_shop_all_products_with_cat(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT c.name AS category_name, p.name, p.variants, p.price, p.old_price, COALESCE(p.price_tier2, 0) AS price_tier2, COALESCE(p.price_tier3, 0) AS price_tier3, p.in_stock
            FROM products p
            JOIN categories c ON p.category_id = c.id
            WHERE p.shop_id = ?
            ORDER BY c.id ASC, p.id ASC
        """, (shop_id,)) as cur:
            return await cur.fetchall()


async def get_product(prod_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM products WHERE id = ?", (prod_id,)) as cur:
            return await cur.fetchone()


async def find_cheaper_alternatives(prod_id: int, city_norm: str = "", limit: int = 12):
    prod = await get_product(prod_id)
    if not prod:
        return []
    now = int(time.time())
    tokens = [w for w in re.findall(r"[a-zа-яё0-9]+", (prod["name"] or "").lower().replace("ё", "е")) if len(w) >= 3]
    if not tokens:
        return []

    conds = [
        "s.status = 'approved'",
        "s.expires_at > ?",
        "p.in_stock = 1",
        "p.id != ?",
        "COALESCE(s.shop_type, 'retail') = 'retail'",
    ]
    params: list = [now, prod_id]
    if city_norm:
        conds.append("s.city_norm = ?")
        params.append(city_norm)
    where_sql = " AND ".join(conds)

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"""
            SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address,
                   s.is_vip, s.is_verified, COALESCE(s.delivery, '') AS shop_delivery
            FROM products p
            JOIN shops s ON p.shop_id = s.id
            WHERE {where_sql}
            ORDER BY p.price ASC
        """, tuple(params)) as cur:
            rows = await cur.fetchall()

    need = 1 if len(tokens) == 1 else min(2, len(tokens))
    matched = []
    for r in rows:
        hay = (r["name"] or "").lower().replace("ё", "е")
        hits = sum(1 for t in tokens if t in hay)
        if hits >= need:
            matched.append((r["price"], -hits, r))
    matched.sort(key=lambda x: (x[0], x[1]))
    return [m[2] for m in matched[:limit]]


async def get_discount_products(city_norm: str = "", limit: int = 100, shop_type: str = "retail"):
    now = int(time.time())
    conds = ["s.status = 'approved'", "s.expires_at > ?", "p.in_stock = 1", "p.old_price > p.price"]
    params: list = [now]
    if city_norm:
        conds.append("s.city_norm = ?")
        params.append(city_norm)
    if shop_type in ("retail", "wholesale"):
        conds.append("COALESCE(s.shop_type, 'retail') = ?")
        params.append(shop_type)
    params.append(limit)
    where_sql = " AND ".join(conds)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"""
            SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address, s.is_vip, s.is_verified,
                   COALESCE(s.delivery, '') AS shop_delivery, COALESCE(s.shop_type, 'retail') AS shop_type
            FROM products p
            JOIN shops s ON p.shop_id = s.id
            WHERE {where_sql}
            ORDER BY s.is_vip DESC, (p.old_price - p.price) DESC
            LIMIT ?
        """, tuple(params)) as cur:
            return await cur.fetchall()


async def search_active_products(query_text: str, city_norm: str = "", shop_type: str = "retail"):
    now = int(time.time())
    q = query_text.strip().lower().replace("ё", "е")
    conds = ["s.status = 'approved'", "s.expires_at > ?", "p.in_stock = 1"]
    params: list = [now]
    if city_norm:
        conds.append("s.city_norm = ?")
        params.append(city_norm)
    if shop_type in ("retail", "wholesale"):
        conds.append("COALESCE(s.shop_type, 'retail') = ?")
        params.append(shop_type)
    where_sql = " AND ".join(conds)

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"""
            SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address,
                   s.is_vip, s.is_verified, COALESCE(s.delivery, '') AS shop_delivery,
                   COALESCE(s.shop_type, 'retail') AS shop_type,
                   COALESCE(s.tier1_min, 0) AS tier1_min,
                   COALESCE(s.tier2_min, 0) AS tier2_min,
                   COALESCE(s.tier3_min, 0) AS tier3_min
            FROM products p
            JOIN shops s ON p.shop_id = s.id
            WHERE {where_sql}
            ORDER BY s.is_vip DESC, p.price ASC
        """, tuple(params)) as cur:
            rows = await cur.fetchall()

    results = []
    for r in rows:
        haystack = f"{r['name']} {r['description']} {r['variants'] or ''}".lower().replace("ё", "е")
        if q in haystack:
            results.append(r)
    return results[:60]


async def get_quiz_candidates(city_norm: str = ""):
    now = int(time.time())
    conds = [
        "s.status = 'approved'",
        "s.expires_at > ?",
        "p.in_stock = 1",
        "COALESCE(s.shop_type, 'retail') = 'retail'",
        "(c.name LIKE '%Жидкости%' OR c.name LIKE '%Одноразки%')",
    ]
    params: list = [now]
    if city_norm:
        conds.append("s.city_norm = ?")
        params.append(city_norm)
    where_sql = " AND ".join(conds)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(f"""
            SELECT p.*, c.name AS cat_name, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address,
                   s.is_vip, s.is_verified, COALESCE(s.delivery, '') AS shop_delivery
            FROM products p
            JOIN categories c ON p.category_id = c.id
            JOIN shops s ON p.shop_id = s.id
            WHERE {where_sql}
            ORDER BY s.is_vip DESC, p.price ASC
            LIMIT 250
        """, tuple(params)) as cur:
            return await cur.fetchall()


async def toggle_product_stock(prod_id: int) -> int:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE products SET in_stock = CASE WHEN in_stock = 1 THEN 0 ELSE 1 END WHERE id = ?", (prod_id,))
        async with db.execute("SELECT in_stock, shop_id FROM products WHERE id = ?", (prod_id,)) as cur:
            row = await cur.fetchone()
        if row and row[0] == 1:
            await db.execute("UPDATE shops SET last_restock_at = ? WHERE id = ?", (now, row[1]))
        await db.commit()
        return row[0] if row else 0


async def delete_product(prod_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM favorites WHERE item_type = 'product' AND item_id = ?", (prod_id,))
        await db.execute("DELETE FROM cart WHERE product_id = ?", (prod_id,))
        await db.execute("DELETE FROM products WHERE id = ?", (prod_id,))
        await db.commit()


# --- ИЗБРАННОЕ ---
async def toggle_favorite(user_id: int, item_type: str, item_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT id FROM favorites WHERE user_id = ? AND item_type = ? AND item_id = ?",
            (user_id, item_type, item_id),
        ) as cur:
            row = await cur.fetchone()
        if row:
            await db.execute("DELETE FROM favorites WHERE id = ?", (row[0],))
            await db.commit()
            return False
        await db.execute(
            "INSERT INTO favorites (user_id, item_type, item_id) VALUES (?, ?, ?)",
            (user_id, item_type, item_id),
        )
        await db.commit()
        return True


async def is_favorite(user_id: int, item_type: str, item_id: int) -> bool:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT 1 FROM favorites WHERE user_id = ? AND item_type = ? AND item_id = ?",
            (user_id, item_type, item_id),
        ) as cur:
            return (await cur.fetchone()) is not None


async def get_user_favorite_shops(user_id: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT s.*
            FROM favorites f
            JOIN shops s ON f.item_id = s.id
            WHERE f.user_id = ? AND f.item_type = 'shop' AND s.status = 'approved' AND s.expires_at > ?
            ORDER BY f.id DESC
        """, (user_id, now)) as cur:
            return await cur.fetchall()


async def get_user_favorite_products(user_id: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address
            FROM favorites f
            JOIN products p ON f.item_id = p.id
            JOIN shops s ON p.shop_id = s.id
            WHERE f.user_id = ? AND f.item_type = 'product' AND s.status = 'approved' AND s.expires_at > ?
            ORDER BY f.id DESC
        """, (user_id, now)) as cur:
            return await cur.fetchall()


async def get_product_favorite_users(prod_id: int) -> list[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT user_id FROM favorites WHERE item_type = 'product' AND item_id = ?", (prod_id,)
        ) as cur:
            return [r[0] for r in await cur.fetchall()]


# --- КОРЗИНА ---
async def add_to_cart(user_id: int, shop_id: int, product_id: int, variant: str = "", qty: int = 1):
    qty = max(1, int(qty))
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO cart (user_id, shop_id, product_id, variant, qty) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, product_id, variant) DO UPDATE SET qty = qty + excluded.qty
        """, (user_id, shop_id, product_id, variant, qty))
        await db.commit()


async def update_cart_qty_by_id(user_id: int, cart_id: int, delta: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT qty FROM cart WHERE id = ? AND user_id = ?", (cart_id, user_id)) as cur:
            row = await cur.fetchone()
            if not row:
                return
            new_qty = row[0] + delta
        if new_qty <= 0:
            await db.execute("DELETE FROM cart WHERE id = ? AND user_id = ?", (cart_id, user_id))
        else:
            await db.execute("UPDATE cart SET qty = ? WHERE id = ? AND user_id = ?", (new_qty, cart_id, user_id))
        await db.commit()


async def remove_cart_item(user_id: int, cart_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM cart WHERE id = ? AND user_id = ?", (cart_id, user_id))
        await db.commit()


async def get_cart_items(user_id: int, shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT c.id AS cart_id, c.product_id, c.variant, c.qty, p.name, p.price, COALESCE(p.price_tier2, 0) AS price_tier2, COALESCE(p.price_tier3, 0) AS price_tier3
            FROM cart c
            JOIN products p ON c.product_id = p.id
            WHERE c.user_id = ? AND c.shop_id = ?
        """, (user_id, shop_id)) as cur:
            return await cur.fetchall()


async def get_cart_summary(user_id: int, shop_id: int):
    items = await get_cart_items(user_id, shop_id)
    count = sum(i["qty"] for i in items)
    total = sum(i["qty"] * i["price"] for i in items)
    return count, total


async def clear_cart(user_id: int, shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM cart WHERE user_id = ? AND shop_id = ?", (user_id, shop_id))
        await db.commit()


# --- ЗАЯВКИ, БРОНЬ С ТАЙМЕРОМ, СТАТИСТИКА И ОТЗЫВЫ ---
async def create_order(
    shop_id: int,
    buyer_id: int,
    buyer_username: str,
    items_text: str,
    total_price: int,
    comment: str,
    items_json: str = "",
    promo_code: str = "",
    reserve_until: int = 0,
):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO orders (
                shop_id, buyer_id, buyer_username, items_text, items_json,
                total_price, promo_code, comment, status, reserve_until, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)
        """, (shop_id, buyer_id, buyer_username, items_text, items_json, total_price, promo_code, comment, reserve_until, now))
        await db.commit()
        return cur.lastrowid


async def get_expired_reservations():
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT o.*, s.name AS shop_name
            FROM orders o
            LEFT JOIN shops s ON o.shop_id = s.id
            WHERE o.reserve_until > 0 AND o.reserve_until <= ? AND o.status IN ('new', 'accepted')
        """, (now,)) as cur:
            return await cur.fetchall()


async def expire_order_reservation(order_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE orders SET status = 'expired' WHERE id = ?", (order_id,))
        await db.commit()


async def get_order(order_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)) as cur:
            return await cur.fetchone()


async def get_buyer_orders(buyer_id: int, limit: int = 30):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT o.*, s.name AS shop_name, s.city AS shop_city, s.owner_username
            FROM orders o
            LEFT JOIN shops s ON o.shop_id = s.id
            WHERE o.buyer_id = ?
            ORDER BY o.created_at DESC
            LIMIT ?
        """, (buyer_id, limit)) as cur:
            return await cur.fetchall()


async def get_shop_orders(shop_id: int, limit: int = 40):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT * FROM orders
            WHERE shop_id = ?
            ORDER BY created_at DESC
            LIMIT ?
        """, (shop_id, limit)) as cur:
            return await cur.fetchall()


async def update_order_status(order_id: int, status: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
        await db.commit()


async def confirm_order_party(order_id: int, party: str):
    col = "seller_confirmed" if party == "seller" else "buyer_confirmed"
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(f"UPDATE orders SET {col} = 1 WHERE id = ?", (order_id,))
        async with db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)) as cur:
            order = await cur.fetchone()
        if order and order["seller_confirmed"] == 1 and order["buyer_confirmed"] == 1 and order["status"] != "completed":
            await db.execute(
                "UPDATE orders SET status = 'completed', completed_at = ? WHERE id = ?",
                (now, order_id)
            )
            async with db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)) as cur:
                order = await cur.fetchone()
        await db.commit()
        return order


async def get_sales_stats_24h(city_norm: str = ""):
    since = int(time.time()) - 86400
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if city_norm:
            async with db.execute("""
                SELECT COALESCE(s.name, 'Удалённый магазин') AS shop_name,
                       COALESCE(s.city, '') AS shop_city,
                       COUNT(o.id) AS orders_cnt,
                       COALESCE(SUM(o.total_price), 0) AS total_sum
                FROM orders o
                LEFT JOIN shops s ON o.shop_id = s.id
                WHERE o.status = 'completed' AND o.completed_at >= ? AND s.city_norm = ?
                GROUP BY o.shop_id
                ORDER BY total_sum DESC, orders_cnt DESC
            """, (since, city_norm)) as cur:
                rows = await cur.fetchall()
        else:
            async with db.execute("""
                SELECT COALESCE(s.name, 'Удалённый магазин') AS shop_name,
                       COALESCE(s.city, '') AS shop_city,
                       COUNT(o.id) AS orders_cnt,
                       COALESCE(SUM(o.total_price), 0) AS total_sum
                FROM orders o
                LEFT JOIN shops s ON o.shop_id = s.id
                WHERE o.status = 'completed' AND o.completed_at >= ?
                GROUP BY o.shop_id
                ORDER BY total_sum DESC, orders_cnt DESC
            """, (since,)) as cur:
                rows = await cur.fetchall()
    total_orders = sum(r["orders_cnt"] for r in rows)
    total_revenue = sum(r["total_sum"] for r in rows)
    return total_orders, total_revenue, rows


async def get_shop_personal_stats(shop_id: int) -> dict:
    now = int(time.time())
    t7, t30 = now - 7 * 86400, now - 30 * 86400
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT views FROM shops WHERE id = ?", (shop_id,)) as cur:
            row = await cur.fetchone()
            views = row[0] if row else 0
        async with db.execute(
            "SELECT COUNT(*), COALESCE(SUM(total_price), 0) FROM orders WHERE shop_id = ? AND status = 'completed' AND completed_at >= ?",
            (shop_id, t7),
        ) as cur:
            c7, s7 = await cur.fetchone()
        async with db.execute(
            "SELECT COUNT(*), COALESCE(SUM(total_price), 0) FROM orders WHERE shop_id = ? AND status = 'completed' AND completed_at >= ?",
            (shop_id, t30),
        ) as cur:
            c30, s30 = await cur.fetchone()
        async with db.execute(
            "SELECT COUNT(*), COALESCE(SUM(total_price), 0) FROM orders WHERE shop_id = ? AND status = 'completed'",
            (shop_id,),
        ) as cur:
            call, sall = await cur.fetchone()
        async with db.execute(
            "SELECT COALESCE(ROUND(AVG(rating), 1), 0), COUNT(*) FROM reviews WHERE shop_id = ?",
            (shop_id,),
        ) as cur:
            avg_r, r_cnt = await cur.fetchone()
    subs_cnt = await get_shop_subscribers_count(shop_id)
    return {
        "views": views,
        "subs_cnt": subs_cnt,
        "c7": c7, "s7": s7,
        "c30": c30, "s30": s30,
        "call": call, "sall": sall,
        "avg_rating": avg_r, "reviews_cnt": r_cnt,
    }


async def add_review(shop_id: int, order_id: int, buyer_id: int, buyer_name: str, rating: int, text: str):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT OR IGNORE INTO reviews (shop_id, order_id, buyer_id, buyer_name, rating, text, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (shop_id, order_id, buyer_id, buyer_name, rating, text, now))
        await db.execute("UPDATE orders SET rated = 1 WHERE id = ?", (order_id,))
        await db.commit()


async def get_shop_rating(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute(
            "SELECT COALESCE(ROUND(AVG(rating), 1), 0), COUNT(*) FROM reviews WHERE shop_id = ?", (shop_id,)
        ) as cur:
            return await cur.fetchone()


async def get_shop_reviews(shop_id: int, limit: int = 10):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM reviews WHERE shop_id = ? ORDER BY created_at DESC LIMIT ?", (shop_id, limit)
        ) as cur:
            return await cur.fetchall()


# --- ХОЧУ КУПИТЬ И ОПТОВЫЕ ТЕНДЕРЫ ---
async def create_want_request(
    buyer_id: int,
    buyer_username: str,
    city: str,
    query_text: str,
    req_type: str = "retail",
):
    now = int(time.time())
    rtype = "wholesale" if req_type == "wholesale" else "retail"
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO want_requests (buyer_id, buyer_username, city, query_text, req_type, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (buyer_id, buyer_username, city, query_text, rtype, now))
        await db.commit()
        return cur.lastrowid


async def get_want_request(req_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM want_requests WHERE id = ?", (req_id,)) as cur:
            return await cur.fetchone()


# --- ВЕЙП-БАРАХОЛКА (Б/У) + VIP-ПОДНЯТИЕ ---
async def add_flea_item(
    seller_id: int, seller_username: str, contact_info: str, city: str, delivery: str,
    category: str, title: str, description: str, price: int, photo_id: str | None
):
    now = int(time.time())
    city_disp, city_norm = normalize_city(city)
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO flea_items (
                seller_id, seller_username, contact_info, city, city_norm, delivery,
                category, title, description, price, photo_id, vip_until, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
        """, (seller_id, seller_username, contact_info, city_disp, city_norm, delivery, category, title, description, price, photo_id, now))
        await db.commit()
        return cur.lastrowid


async def get_flea_items(category: str = "all", city_norm: str = "", limit: int = 100):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        conds = []
        params = []
        if category != "all":
            conds.append("category = ?")
            params.append(category)
        if city_norm:
            conds.append("city_norm = ?")
            params.append(city_norm)
        where = f"WHERE {' AND '.join(conds)}" if conds else ""
        params.extend([now, limit])
        async with db.execute(
            f"SELECT * FROM flea_items {where} ORDER BY (vip_until > ?) DESC, created_at DESC LIMIT ?",
            tuple(params),
        ) as cur:
            return await cur.fetchall()


async def get_flea_item(item_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM flea_items WHERE id = ?", (item_id,)) as cur:
            return await cur.fetchone()


async def get_user_flea_items(seller_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM flea_items WHERE seller_id = ? ORDER BY created_at DESC", (seller_id,)
        ) as cur:
            return await cur.fetchall()


async def boost_flea_item(item_id: int, days: int = 7) -> int:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT vip_until FROM flea_items WHERE id = ?", (item_id,)) as cur:
            row = await cur.fetchone()
            base = row[0] if (row and row[0] > now) else now
        new_until = base + days * 86400
        await db.execute("UPDATE flea_items SET vip_until = ? WHERE id = ?", (new_until, item_id))
        await db.commit()
        return new_until


async def delete_flea_item(item_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM flea_items WHERE id = ?", (item_id,))
        await db.execute("UPDATE flea_reports SET status = 'closed' WHERE item_id = ?", (item_id,))
        await db.commit()


# ==========================================
# ЧАТЫ ПО ГОРОДАМ, ЛИЧНЫЕ ДИАЛОГИ, РЕАКЦИИ, ЗАКРЕПЫ, МУТ, ЖАЛОБЫ
# ==========================================
async def set_user_mute(user_id: int, duration_sec: int) -> int:
    now = int(time.time())
    until = (now + int(duration_sec)) if duration_sec > 0 else 0
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO users (user_id, username, first_seen, muted_until) VALUES (?, '', ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET muted_until = excluded.muted_until
        """, (user_id, now, until))
        await db.commit()
    return until


async def get_user_mute_left(user_id: int) -> int:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        async with db.execute("SELECT muted_until FROM users WHERE user_id = ?", (user_id,)) as cur:
            row = await cur.fetchone()
            until = int(row[0] or 0) if row else 0
    left = until - now
    return left if left > 0 else 0


async def _attach_chat_extras(db, msgs: list[dict], chat_mode: str, viewer_id: int = 0) -> list[dict]:
    if not msgs:
        return msgs
    msg_ids = [int(m["id"]) for m in msgs]
    ph = ",".join("?" for _ in msg_ids)

    # Реакции
    react_map: dict[int, dict[str, dict]] = {}
    async with db.execute(
        f"SELECT msg_id, emoji, user_id FROM chat_reactions WHERE chat_mode = ? AND msg_id IN ({ph})",
        [chat_mode, *msg_ids],
    ) as cur:
        for r in await cur.fetchall():
            mid = int(r["msg_id"])
            em = r["emoji"]
            uid = int(r["user_id"])
            bucket = react_map.setdefault(mid, {}).setdefault(em, {"emoji": em, "count": 0, "me": False})
            bucket["count"] += 1
            if viewer_id and uid == int(viewer_id):
                bucket["me"] = True

    # Карточки товаров
    prod_ids = list({int(m.get("product_id") or 0) for m in msgs if int(m.get("product_id") or 0) > 0})
    prod_map: dict[int, dict] = {}
    if prod_ids:
        pph = ",".join("?" for _ in prod_ids)
        async with db.execute(
            f"""
            SELECT p.id, p.name, p.price, p.old_price, p.photo_id, p.shop_id, p.description, p.variants,
                   s.name AS shop_name, s.city AS shop_city, s.address AS shop_address
            FROM products p
            LEFT JOIN shops s ON s.id = p.shop_id
            WHERE p.id IN ({pph})
            """,
            prod_ids,
        ) as cur:
            for r in await cur.fetchall():
                prod_map[int(r["id"])] = dict(r)

    for m in msgs:
        mid = int(m["id"])
        m["reactions"] = list(react_map.get(mid, {}).values())
        pid = int(m.get("product_id") or 0)
        m["product"] = prod_map.get(pid) if pid else None
    return msgs


async def add_city_message(
    city: str,
    city_norm: str,
    user_id: int,
    sender_name: str,
    sender_role: str = "user",
    text: str = "",
    photo_id: str = "",
    reply_to_id: int = 0,
    reply_sender: str = "",
    reply_text: str = "",
    product_id: int = 0,
):
    now = int(time.time())
    c_disp = (city or "").strip() or "Вся Россия"
    c_norm = (city_norm or "").strip() or "all"
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            INSERT INTO city_chat_messages (
                city, city_norm, user_id, sender_name, sender_role, text, photo_id,
                reply_to_id, reply_sender, reply_text, product_id, edited_at, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (
                c_disp, c_norm, user_id, sender_name, sender_role, text, photo_id or "",
                int(reply_to_id or 0), (reply_sender or "")[:80], (reply_text or "")[:140],
                int(product_id or 0), now,
            ),
        )
        msg_id = cur.lastrowid
        await db.commit()
        async with db.execute("SELECT * FROM city_chat_messages WHERE id = ?", (msg_id,)) as c2:
            msg = dict(await c2.fetchone())
        await _attach_chat_extras(db, [msg], "city", viewer_id=user_id)
        return msg


async def get_city_messages(city_norm: str, after_id: int = 0, before_id: int = 0, limit: int = 50, viewer_id: int = 0):
    c_norm = (city_norm or "").strip() or "all"
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if after_id > 0:
            async with db.execute(
                """
                SELECT * FROM city_chat_messages
                WHERE city_norm = ? AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (c_norm, after_id, limit),
            ) as cur:
                msgs = [dict(r) for r in await cur.fetchall()]
        elif before_id > 0:
            async with db.execute(
                """
                SELECT * FROM (
                    SELECT * FROM city_chat_messages
                    WHERE city_norm = ? AND id < ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (c_norm, before_id, limit),
            ) as cur:
                msgs = [dict(r) for r in await cur.fetchall()]
        else:
            async with db.execute(
                """
                SELECT * FROM (
                    SELECT * FROM city_chat_messages
                    WHERE city_norm = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (c_norm, limit),
            ) as cur:
                msgs = [dict(r) for r in await cur.fetchall()]
        return await _attach_chat_extras(db, msgs, "city", viewer_id=viewer_id)


async def get_city_message(msg_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM city_chat_messages WHERE id = ?", (msg_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def edit_city_message(msg_id: int, new_text: str):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            "UPDATE city_chat_messages SET text = ?, edited_at = ? WHERE id = ?",
            (new_text, now, msg_id),
        )
        await db.commit()
        async with db.execute("SELECT * FROM city_chat_messages WHERE id = ?", (msg_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def delete_city_message(msg_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM city_chat_messages WHERE id = ?", (msg_id,))
        await db.execute("DELETE FROM chat_reactions WHERE chat_mode = 'city' AND msg_id = ?", (msg_id,))
        await db.execute("DELETE FROM city_chat_pins WHERE msg_id = ?", (msg_id,))
        await db.execute("UPDATE chat_reports SET status = 'closed' WHERE msg_id = ?", (msg_id,))
        await db.commit()


async def get_city_chat_rooms():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT city_norm, MAX(city) AS city, COUNT(*) AS msg_cnt, MAX(created_at) AS last_at
            FROM city_chat_messages
            GROUP BY city_norm
            ORDER BY last_at DESC
            LIMIT 40
            """
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


# --- РЕАКЦИИ ---
async def toggle_chat_reaction(chat_mode: str, msg_id: int, user_id: int, emoji: str) -> list[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT id FROM chat_reactions WHERE chat_mode = ? AND msg_id = ? AND user_id = ? AND emoji = ?",
            (chat_mode, msg_id, user_id, emoji),
        ) as cur:
            row = await cur.fetchone()
        if row:
            await db.execute("DELETE FROM chat_reactions WHERE id = ?", (row["id"],))
        else:
            await db.execute(
                "INSERT OR IGNORE INTO chat_reactions (chat_mode, msg_id, user_id, emoji) VALUES (?, ?, ?, ?)",
                (chat_mode, msg_id, user_id, emoji),
            )
        await db.commit()

        # Возвращаем обновлённый список реакций для этого сообщения
        agg: dict[str, dict] = {}
        async with db.execute(
            "SELECT emoji, user_id FROM chat_reactions WHERE chat_mode = ? AND msg_id = ?",
            (chat_mode, msg_id),
        ) as cur:
            for r in await cur.fetchall():
                em = r["emoji"]
                b = agg.setdefault(em, {"emoji": em, "count": 0, "me": False})
                b["count"] += 1
                if int(r["user_id"]) == int(user_id):
                    b["me"] = True
        return list(agg.values())


# --- ЗАКРЕПЛЁННЫЕ СООБЩЕНИЯ В ГОРОДСКОМ ЧАТЕ ---
async def set_city_pin(city_norm: str, msg_id: int, text: str, sender_name: str):
    now = int(time.time())
    c_norm = (city_norm or "").strip() or "all"
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """
            INSERT INTO city_chat_pins (city_norm, msg_id, text, sender_name, pinned_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(city_norm) DO UPDATE SET
                msg_id = excluded.msg_id,
                text = excluded.text,
                sender_name = excluded.sender_name,
                pinned_at = excluded.pinned_at
            """,
            (c_norm, int(msg_id or 0), (text or "")[:240], (sender_name or "")[:80], now),
        )
        await db.commit()


async def clear_city_pin(city_norm: str):
    c_norm = (city_norm or "").strip() or "all"
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM city_chat_pins WHERE city_norm = ?", (c_norm,))
        await db.commit()


async def get_city_pin(city_norm: str) -> dict | None:
    c_norm = (city_norm or "").strip() or "all"
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM city_chat_pins WHERE city_norm = ?", (c_norm,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


# --- ЖАЛОБЫ НА СООБЩЕНИЯ В ЧАТЕ ---
async def add_chat_report(msg: dict, reporter_id: int, reason: str):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            """
            INSERT INTO chat_reports (msg_id, city_norm, city, offender_id, offender_name, msg_text, reporter_id, reason, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?)
            """,
            (
                int(msg["id"]), msg.get("city_norm") or "", msg.get("city") or "",
                int(msg["user_id"]), msg.get("sender_name") or "",
                (msg.get("text") or "📷 Фото")[:250], int(reporter_id), (reason or "")[:200], now,
            ),
        )
        await db.commit()
        return cur.lastrowid


async def get_open_chat_reports(limit: int = 30):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM chat_reports WHERE status = 'open' ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def resolve_chat_report(report_id: int, action: str = "close"):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM chat_reports WHERE id = ?", (report_id,)) as cur:
            rep = await cur.fetchone()
        if not rep:
            return None
        await db.execute("UPDATE chat_reports SET status = 'closed' WHERE id = ?", (report_id,))
        if action in ("delete", "mute_1h", "mute_24h", "ban"):
            await db.execute("DELETE FROM city_chat_messages WHERE id = ?", (rep["msg_id"],))
            await db.execute("UPDATE chat_reports SET status = 'closed' WHERE msg_id = ?", (rep["msg_id"],))
        await db.commit()

    if action == "mute_1h":
        await set_user_mute(int(rep["offender_id"]), 3600)
    elif action == "mute_24h":
        await set_user_mute(int(rep["offender_id"]), 86400)
    elif action == "ban":
        await set_user_banned(int(rep["offender_id"]), 1)
    return dict(rep)


# --- ЛИЧНЫЕ ДИАЛОГИ ---
async def get_or_create_direct_chat(
    chat_type: str,
    user_a: int,
    user_b: int,
    shop_id: int = 0,
    flea_id: int = 0,
    title: str = "",
    city: str = "",
    city_norm: str = "",
):
    now = int(time.time())
    c_disp, c_norm = normalize_city(city)
    if city_norm:
        c_norm = city_norm
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT * FROM direct_chats
            WHERE chat_type = ? AND shop_id = ? AND flea_id = ?
              AND ((user_a = ? AND user_b = ?) OR (user_a = ? AND user_b = ?))
            LIMIT 1
            """,
            (chat_type, shop_id, flea_id, user_a, user_b, user_b, user_a),
        ) as cur:
            row = await cur.fetchone()
            if row:
                return dict(row)
        cur = await db.execute(
            """
            INSERT INTO direct_chats (chat_type, user_a, user_b, shop_id, flea_id, title, city, city_norm, last_msg_text, last_msg_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
            """,
            (chat_type, user_a, user_b, shop_id, flea_id, title, c_disp, c_norm, now, now),
        )
        chat_id = cur.lastrowid
        await db.commit()
        async with db.execute("SELECT * FROM direct_chats WHERE id = ?", (chat_id,)) as c2:
            return dict(await c2.fetchone())


async def get_direct_chat(chat_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM direct_chats WHERE id = ?", (chat_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def is_user_in_direct_chat(chat: dict, user_id: int) -> bool:
    if not chat:
        return False
    if int(chat["user_a"]) == int(user_id) or int(chat["user_b"]) == int(user_id):
        return True
    if chat.get("shop_id"):
        staff_ids = await get_shop_notify_ids(int(chat["shop_id"]))
        if int(user_id) in staff_ids:
            return True
    return False


async def get_user_direct_chats(user_id: int, city_norm: str = ""):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT shop_id FROM shop_staff WHERE user_id = ?
            UNION
            SELECT id AS shop_id FROM shops WHERE owner_id = ?
            """,
            (user_id, user_id),
        ) as cs:
            my_shop_ids = [r["shop_id"] for r in await cs.fetchall()]

        if my_shop_ids:
            placeholders = ",".join("?" for _ in my_shop_ids)
            cond = f"(dc.user_a = ? OR dc.user_b = ? OR dc.shop_id IN ({placeholders}))"
            params = [user_id, user_id, *my_shop_ids]
        else:
            cond = "(dc.user_a = ? OR dc.user_b = ?)"
            params = [user_id, user_id]

        if city_norm:
            cond += " AND (dc.city_norm = ? OR dc.city_norm = '' OR dc.chat_type = 'support')"
            params.append(city_norm)

        query = f"""
            SELECT dc.*,
                   (SELECT COUNT(*) FROM direct_messages dm
                    WHERE dm.chat_id = dc.id AND dm.sender_id != ? AND dm.is_read = 0) AS unread_cnt,
                   ua.username AS user_a_name,
                   ua.first_name AS user_a_fname,
                   ub.username AS user_b_name,
                   ub.first_name AS user_b_fname
            FROM direct_chats dc
            LEFT JOIN users ua ON ua.user_id = dc.user_a
            LEFT JOIN users ub ON ub.user_id = dc.user_b
            WHERE {cond}
            ORDER BY dc.last_msg_at DESC, dc.id DESC
            LIMIT 60
        """
        async with db.execute(query, [user_id, *params]) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def add_direct_message(
    chat_id: int,
    sender_id: int,
    sender_name: str,
    text: str = "",
    photo_id: str = "",
    reply_to_id: int = 0,
    reply_sender: str = "",
    reply_text: str = "",
    product_id: int = 0,
):
    now = int(time.time())
    preview = (text or "").strip() or ("🛍 Карточка товара" if product_id else ("📷 Фото" if photo_id else ""))
    if len(preview) > 80:
        preview = preview[:77] + "..."
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            """
            INSERT INTO direct_messages (
                chat_id, sender_id, sender_name, text, photo_id,
                reply_to_id, reply_sender, reply_text, product_id, edited_at, is_read, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?)
            """,
            (
                chat_id, sender_id, sender_name, text, photo_id or "",
                int(reply_to_id or 0), (reply_sender or "")[:80], (reply_text or "")[:140],
                int(product_id or 0), now,
            ),
        )
        msg_id = cur.lastrowid
        await db.execute(
            "UPDATE direct_chats SET last_msg_text = ?, last_msg_at = ? WHERE id = ?",
            (preview, now, chat_id),
        )
        await db.commit()
        async with db.execute("SELECT * FROM direct_messages WHERE id = ?", (msg_id,)) as c2:
            msg = dict(await c2.fetchone())
        await _attach_chat_extras(db, [msg], "direct", viewer_id=sender_id)
        return msg


async def get_direct_message(msg_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM direct_messages WHERE id = ?", (msg_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def edit_direct_message(msg_id: int, new_text: str):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.execute(
            "UPDATE direct_messages SET text = ?, edited_at = ? WHERE id = ?",
            (new_text, now, msg_id),
        )
        await db.commit()
        async with db.execute("SELECT * FROM direct_messages WHERE id = ?", (msg_id,)) as cur:
            row = await cur.fetchone()
            return dict(row) if row else None


async def get_direct_messages(chat_id: int, after_id: int = 0, before_id: int = 0, limit: int = 60, viewer_id: int = 0):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if after_id > 0:
            async with db.execute(
                """
                SELECT * FROM direct_messages
                WHERE chat_id = ? AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (chat_id, after_id, limit),
            ) as cur:
                msgs = [dict(r) for r in await cur.fetchall()]
        elif before_id > 0:
            async with db.execute(
                """
                SELECT * FROM (
                    SELECT * FROM direct_messages
                    WHERE chat_id = ? AND id < ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (chat_id, before_id, limit),
            ) as cur:
                msgs = [dict(r) for r in await cur.fetchall()]
        else:
            async with db.execute(
                """
                SELECT * FROM (
                    SELECT * FROM direct_messages
                    WHERE chat_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC
                """,
                (chat_id, limit),
            ) as cur:
                msgs = [dict(r) for r in await cur.fetchall()]
        return await _attach_chat_extras(db, msgs, "direct", viewer_id=viewer_id)


async def mark_direct_chat_read(chat_id: int, reader_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "UPDATE direct_messages SET is_read = 1 WHERE chat_id = ? AND sender_id != ? AND is_read = 0",
            (chat_id, reader_id),
        )
        changed = cur.rowcount or 0
        await db.commit()
        return changed


async def get_total_unread_messages(user_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            """
            SELECT shop_id FROM shop_staff WHERE user_id = ?
            UNION
            SELECT id AS shop_id FROM shops WHERE owner_id = ?
            """,
            (user_id, user_id),
        ) as cs:
            my_shop_ids = [r["shop_id"] for r in await cs.fetchall()]

        if my_shop_ids:
            placeholders = ",".join("?" for _ in my_shop_ids)
            cond = f"(dc.user_a = ? OR dc.user_b = ? OR dc.shop_id IN ({placeholders}))"
            params = [user_id, user_id, *my_shop_ids]
        else:
            cond = "(dc.user_a = ? OR dc.user_b = ?)"
            params = [user_id, user_id]

        async with db.execute(
            f"""
            SELECT COUNT(*) AS cnt
            FROM direct_messages dm
            JOIN direct_chats dc ON dc.id = dm.chat_id
            WHERE {cond} AND dm.sender_id != ? AND dm.is_read = 0
            """,
            [*params, user_id],
        ) as cur:
            row = await cur.fetchone()
            return int(row["cnt"] or 0)


async def get_user_public_profile(user_id: int) -> dict | None:
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)) as cur:
            u = await cur.fetchone()
        if not u:
            return None
        u_dict = dict(u)
        async with db.execute(
            "SELECT COUNT(*) FROM city_chat_messages WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
            city_msgs_cnt = int(row[0] or 0) if row else 0
        async with db.execute(
            "SELECT COUNT(*) FROM orders WHERE buyer_id = ? AND status = 'completed'", (user_id,)
        ) as cur:
            row = await cur.fetchone()
            orders_cnt = int(row[0] or 0) if row else 0
    shop = await get_shop_by_owner(user_id)
    shop_info = None
    if shop and shop["status"] == "approved":
        shop_info = {
            "id": shop["id"],
            "name": shop["name"],
            "city": shop["city"],
            "address": shop["address"],
            "is_vip": bool(shop["is_vip"]),
            "is_verified": bool(shop["is_verified"]),
            "shop_type": shop["shop_type"] or "retail",
        }
    flea_items = [dict(it) for it in await get_user_flea_items(user_id)]
    muted_until = int(u_dict.get("muted_until") or 0)
    mute_left = max(0, muted_until - now)
    return {
        "user_id": u_dict["user_id"],
        "username": u_dict.get("username") or "",
        "first_name": u_dict.get("first_name") or "",
        "city": u_dict.get("city") or "",
        "first_seen": int(u_dict.get("first_seen") or 0),
        "is_banned": bool(u_dict.get("is_banned")),
        "muted_until": muted_until,
        "mute_left": mute_left,
        "city_msgs_cnt": city_msgs_cnt,
        "orders_cnt": orders_cnt,
        "shop": shop_info,
        "flea_items": flea_items[:15],
    }
