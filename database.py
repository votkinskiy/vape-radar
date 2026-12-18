import os
import time
import aiosqlite

DB_PATH = os.getenv("DB_PATH", "/app/data/vape_shops.db")
_db_dir = os.path.dirname(DB_PATH)
if _db_dir:
    os.makedirs(_db_dir, exist_ok=True)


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
                referred_by INTEGER DEFAULT 0
            )
        """)
        await _add_col_if_missing(db, "users", "referred_by", "INTEGER DEFAULT 0")

        await db.execute("""
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS shops (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_id INTEGER UNIQUE,
                owner_username TEXT,
                name TEXT,
                address TEXT,
                work_hours TEXT,
                status TEXT DEFAULT 'pending',
                expires_at INTEGER DEFAULT 0,
                notified_expired INTEGER DEFAULT 0,
                map_url TEXT DEFAULT '',
                is_vip INTEGER DEFAULT 0,
                views INTEGER DEFAULT 0,
                notified_3d INTEGER DEFAULT 0,
                notified_1d INTEGER DEFAULT 0
            )
        """)
        await _add_col_if_missing(db, "shops", "map_url", "TEXT DEFAULT ''")
        await _add_col_if_missing(db, "shops", "is_vip", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "views", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "notified_3d", "INTEGER DEFAULT 0")
        await _add_col_if_missing(db, "shops", "notified_1d", "INTEGER DEFAULT 0")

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
                total_price INTEGER,
                comment TEXT,
                status TEXT DEFAULT 'new',
                created_at INTEGER,
                seller_confirmed INTEGER DEFAULT 0,
                buyer_confirmed INTEGER DEFAULT 0,
                completed_at INTEGER DEFAULT 0,
                rated INTEGER DEFAULT 0
            )
        """)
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
                query_text TEXT,
                created_at INTEGER
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS flea_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                seller_id INTEGER,
                seller_username TEXT,
                contact_info TEXT,
                category TEXT,
                title TEXT,
                description TEXT,
                price INTEGER,
                photo_id TEXT,
                created_at INTEGER
            )
        """)
        await db.commit()


# --- ПОЛЬЗОВАТЕЛИ, РЕФЕРАЛЫ И РАССЫЛКА ---
async def register_user(user_id: int, username: str | None, referred_by: int = 0):
    now = int(time.time())
    uname = f"@{username}" if username else ""
    ref = referred_by if (referred_by and referred_by != user_id) else 0
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO users (user_id, username, first_seen, referred_by) VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET username = excluded.username
        """, (user_id, uname, now, ref))
        await db.commit()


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


async def get_broadcast_targets(target: str) -> list[int]:
    async with aiosqlite.connect(DB_PATH) as db:
        if target == "sellers":
            async with db.execute("""
                SELECT owner_id AS uid FROM shops
                UNION
                SELECT user_id AS uid FROM shop_staff
            """) as cur:
                return [r[0] for r in await cur.fetchall()]
        if target == "buyers":
            async with db.execute("""
                SELECT user_id FROM users
                WHERE user_id NOT IN (
                    SELECT owner_id FROM shops
                    UNION
                    SELECT user_id FROM shop_staff
                )
            """) as cur:
                return [r[0] for r in await cur.fetchall()]
        async with db.execute("SELECT user_id FROM users") as cur:
            return [r[0] for r in await cur.fetchall()]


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


# --- МАГАЗИНЫ И СОТРУДНИКИ ---
async def create_shop_request(owner_id: int, owner_username: str, name: str, address: str, work_hours: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO shops (owner_id, owner_username, name, address, work_hours, status, expires_at, notified_expired)
            VALUES (?, ?, ?, ?, ?, 'pending', 0, 0)
            ON CONFLICT(owner_id) DO UPDATE SET
                owner_username=excluded.owner_username,
                name=excluded.name,
                address=excluded.address,
                work_hours=excluded.work_hours,
                status='pending'
        """, (owner_id, owner_username, name, address, work_hours))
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


async def get_active_shops():
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT s.*,
                   COALESCE(ROUND(AVG(r.rating), 1), 0) AS avg_rating,
                   COUNT(r.id) AS reviews_cnt
            FROM shops s
            LEFT JOIN reviews r ON r.shop_id = s.id
            WHERE s.status = 'approved' AND s.expires_at > ?
            GROUP BY s.id
            ORDER BY s.is_vip DESC, avg_rating DESC, s.id DESC
        """, (now,)) as cur:
            return await cur.fetchall()


async def get_pending_shops():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM shops WHERE status = 'pending' ORDER BY id ASC") as cur:
            return await cur.fetchall()


async def get_all_approved_shops():
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM shops WHERE status = 'approved' ORDER BY is_vip DESC, id DESC") as cur:
            return await cur.fetchall()


async def update_shop_field(shop_id: int, field: str, value: str):
    if field not in ("name", "address", "work_hours", "map_url"):
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(f"UPDATE shops SET {field} = ? WHERE id = ?", (value, shop_id))
        await db.commit()


async def toggle_shop_vip(shop_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET is_vip = CASE WHEN is_vip = 1 THEN 0 ELSE 1 END WHERE id = ?", (shop_id,))
        await db.commit()
        async with db.execute("SELECT is_vip FROM shops WHERE id = ?", (shop_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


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


async def disable_shop_access(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE shops SET expires_at = 0, notified_expired = 1 WHERE id = ?", (shop_id,))
        await db.commit()


async def delete_shop(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM shop_staff WHERE shop_id = ?", (shop_id,))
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
            SELECT pr.*, s.name AS shop_name, s.owner_username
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
            SELECT pr.*, s.name AS shop_name, s.owner_username
            FROM payment_requests pr
            JOIN shops s ON pr.shop_id = s.id
            WHERE pr.id = ?
        """, (req_id,)) as cur:
            return await cur.fetchone()


async def update_payment_request_status(req_id: int, status: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE payment_requests SET status = ? WHERE id = ?", (status, req_id))
        await db.commit()


# --- КАТЕГОРИИ И ТОВАРЫ ---
async def add_category(shop_id: int, name: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("INSERT INTO categories (shop_id, name) VALUES (?, ?)", (shop_id, name))
        await db.commit()


async def get_categories(shop_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM categories WHERE shop_id = ? ORDER BY id ASC", (shop_id,)) as cur:
            return await cur.fetchall()


async def delete_category(cat_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM favorites WHERE item_type = 'product' AND item_id IN (SELECT id FROM products WHERE category_id = ?)", (cat_id,))
        await db.execute("DELETE FROM cart WHERE product_id IN (SELECT id FROM products WHERE category_id = ?)", (cat_id,))
        await db.execute("DELETE FROM products WHERE category_id = ?", (cat_id,))
        await db.execute("DELETE FROM categories WHERE id = ?", (cat_id,))
        await db.commit()


async def add_product(
    shop_id: int, category_id: int, name: str, description: str,
    price: int, photo_id: str | None, variants: str = "", old_price: int = 0
):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO products (shop_id, category_id, name, description, price, old_price, photo_id, in_stock, variants)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
        """, (shop_id, category_id, name, description, price, old_price, photo_id, variants))
        await db.commit()


async def update_product_field(prod_id: int, field: str, value):
    if field not in ("name", "description", "price", "old_price", "variants"):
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


async def get_product(prod_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM products WHERE id = ?", (prod_id,)) as cur:
            return await cur.fetchone()


async def get_discount_products(limit: int = 30):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT p.*, s.name AS shop_name, s.is_vip
            FROM products p
            JOIN shops s ON p.shop_id = s.id
            WHERE s.status = 'approved' AND s.expires_at > ? AND p.in_stock = 1 AND p.old_price > p.price
            ORDER BY s.is_vip DESC, (p.old_price - p.price) DESC
            LIMIT ?
        """, (now, limit)) as cur:
            return await cur.fetchall()


async def search_active_products(query_text: str):
    now = int(time.time())
    q = query_text.strip().lower()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT p.*, s.name AS shop_name, s.address AS shop_address, s.is_vip
            FROM products p
            JOIN shops s ON p.shop_id = s.id
            WHERE s.status = 'approved' AND s.expires_at > ? AND p.in_stock = 1
            ORDER BY s.is_vip DESC, p.price ASC
        """, (now,)) as cur:
            rows = await cur.fetchall()

    results = []
    for r in rows:
        haystack = f"{r['name']} {r['description']} {r['variants'] or ''}".lower()
        if q in haystack:
            results.append(r)
    return results[:25]


async def toggle_product_stock(prod_id: int) -> int:
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE products SET in_stock = CASE WHEN in_stock = 1 THEN 0 ELSE 1 END WHERE id = ?", (prod_id,))
        await db.commit()
        async with db.execute("SELECT in_stock FROM products WHERE id = ?", (prod_id,)) as cur:
            row = await cur.fetchone()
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
            SELECT p.*, s.name AS shop_name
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
async def add_to_cart(user_id: int, shop_id: int, product_id: int, variant: str = ""):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            INSERT INTO cart (user_id, shop_id, product_id, variant, qty) VALUES (?, ?, ?, ?, 1)
            ON CONFLICT(user_id, product_id, variant) DO UPDATE SET qty = qty + 1
        """, (user_id, shop_id, product_id, variant))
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
            SELECT c.id AS cart_id, c.product_id, c.variant, c.qty, p.name, p.price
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


# --- ЗАЯВКИ, СТАТИСТИКА И ОТЗЫВЫ ---
async def create_order(shop_id: int, buyer_id: int, buyer_username: str, items_text: str, total_price: int, comment: str):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO orders (shop_id, buyer_id, buyer_username, items_text, total_price, comment, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'new', ?)
        """, (shop_id, buyer_id, buyer_username, items_text, total_price, comment, now))
        await db.commit()
        return cur.lastrowid


async def get_order(order_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM orders WHERE id = ?", (order_id,)) as cur:
            return await cur.fetchone()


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


async def get_sales_stats_24h():
    since = int(time.time()) - 86400
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT COALESCE(s.name, 'Удалённый магазин') AS shop_name,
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
    return {
        "views": views,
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


# --- ХОЧУ КУПИТЬ (ЗАПРОС ВСЕМ МАГАЗИНАМ) ---
async def create_want_request(buyer_id: int, buyer_username: str, query_text: str):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO want_requests (buyer_id, buyer_username, query_text, created_at)
            VALUES (?, ?, ?, ?)
        """, (buyer_id, buyer_username, query_text, now))
        await db.commit()
        return cur.lastrowid


async def get_want_request(req_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM want_requests WHERE id = ?", (req_id,)) as cur:
            return await cur.fetchone()


# --- ВЕЙП-БАРАХОЛКА (Б/У) ---
async def add_flea_item(
    seller_id: int, seller_username: str, contact_info: str,
    category: str, title: str, description: str, price: int, photo_id: str | None
):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("""
            INSERT INTO flea_items (seller_id, seller_username, contact_info, category, title, description, price, photo_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (seller_id, seller_username, contact_info, category, title, description, price, photo_id, now))
        await db.commit()
        return cur.lastrowid


async def get_flea_items(category: str = "all", limit: int = 30):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if category == "all":
            async with db.execute(
                "SELECT * FROM flea_items ORDER BY created_at DESC LIMIT ?", (limit,)
            ) as cur:
                return await cur.fetchall()
        async with db.execute(
            "SELECT * FROM flea_items WHERE category = ? ORDER BY created_at DESC LIMIT ?",
            (category, limit),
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


async def delete_flea_item(item_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM flea_items WHERE id = ?", (item_id,))
        await db.commit()