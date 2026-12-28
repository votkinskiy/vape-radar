import asyncio
import csv
import datetime
import hashlib
import hmac
import html
import io
import json
import os
import random
import re
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qsl

import aiohttp
import aiosqlite
from aiohttp import web
from aiogram import Bot
from aiogram.types import (
    BufferedInputFile,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    WebAppInfo,
)
from openpyxl import Workbook, load_workbook

import database as db

WEBAPP_DIR = Path(__file__).parent / "webapp"
UPLOADS_DIR = Path(db.DB_PATH).parent / "uploads"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)

POD_MODELS = [
    {"id": "xros", "name": "Vaporesso XROS (все версии / Mini / Pro / 4)", "keywords": ["xros", "хрос", "крос"]},
    {"id": "vmate", "name": "Voopoo VMATE / V.THRU Pro / Infinity", "keywords": ["vmate", "v.thru", "vthru", "вмейт", "втру"]},
    {"id": "pasito2", "name": "Smoant Pasito 2 / Knight 80 (испарители K)", "keywords": ["pasito", "пасито", "knight", "k-1", "k-2", "k-3", "k1", "k2"]},
    {"id": "charon", "name": "Smoant Charon Baby / Battlestar Baby", "keywords": ["charon", "чарон", "шарон", "battlestar"]},
    {"id": "charon_plus", "name": "Smoant Charon Baby Plus / Santi (испарители S)", "keywords": ["santi", "санти", "charon baby plus", "s-1", "s-2", "s-3"]},
    {"id": "aegis", "name": "Geekvape Aegis Hero / Boost / B60 (B-Series)", "keywords": ["aegis", "аегис", "эгис", "b-series", "boost", "hero"]},
    {"id": "wenax", "name": "Geekvape Wenax Q / Sonder Q / U", "keywords": ["wenax", "венакс", "sonder", "сондер"]},
    {"id": "ursa", "name": "Lost Vape Ursa Nano / Baby / Pro", "keywords": ["ursa", "урса"]},
    {"id": "minican", "name": "Brusko Minican / Minican 2 / 3 / Plus", "keywords": ["minican", "миникан"]},
    {"id": "jellybox", "name": "Rincoe Jellybox / Manto AIO", "keywords": ["jellybox", "джеллибокс", "manto", "манто"]},
    {"id": "drag", "name": "Voopoo Drag S / X / Argus (PnP / ITO)", "keywords": ["pnp", "пнп", "argus", "аргус", "ito", "drag"]},
]


def parse_variants(variants_str: str | None) -> list[str]:
    if not variants_str:
        return []
    parts = re.split(r"[,;\n/]+", variants_str)
    return [p.strip().lstrip("-•*— ").strip() for p in parts if p.strip().lstrip("-•*— ").strip()]


def is_valid_url(url: str | None) -> bool:
    u = (url or "").strip()
    return (u.startswith("https://") or u.startswith("http://")) and " " not in u


def compute_open_now(work_hours: str | None, tz_offset: int | None = 4) -> bool | None:
    txt = (work_hours or "").strip().lower()
    if not txt:
        return None
    if any(k in txt for k in ("24/7", "24\\7", "круглосуточн", "00:00-24:00", "00:00–24:00")):
        return True
    m = re.search(r"(\d{1,2})[:.](\d{2})\s*[-–—до]+\s*(\d{1,2})[:.](\d{2})", txt)
    if not m:
        m2 = re.search(r"с\s*(\d{1,2})\s*до\s*(\d{1,2})", txt)
        if not m2:
            return None
        sh, sm, eh, em = int(m2.group(1)), 0, int(m2.group(2)), 0
    else:
        sh, sm, eh, em = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))

    offset = int(tz_offset) if tz_offset is not None else 4
    tz = datetime.timezone(datetime.timedelta(hours=offset))
    now_dt = datetime.datetime.now(tz)
    cur_min = now_dt.hour * 60 + now_dt.minute
    start_min = (sh % 24) * 60 + sm
    end_min = 24 * 60 if eh == 24 else (eh % 24) * 60 + em

    if start_min == end_min:
        return True
    if start_min < end_min:
        return start_min <= cur_min < end_min
    return cur_min >= start_min or cur_min < end_min


def enrich_shop(shop_row) -> dict:
    d = dict(shop_row)
    d["shop_type"] = d.get("shop_type") or "retail"
    d["min_order"] = d.get("min_order") or ""
    d["tier1_min"] = int(d.get("tier1_min") or 0)
    d["tier2_min"] = int(d.get("tier2_min") or 0)
    d["tier3_min"] = int(d.get("tier3_min") or 0)
    d["tz_offset"] = int(d.get("tz_offset") if d.get("tz_offset") is not None else 4)
    d["is_open_now"] = compute_open_now(d.get("work_hours"), d["tz_offset"])
    return d


def calc_wholesale_tier(items: list, tier1_min: int, tier2_min: int, tier3_min: int) -> dict:
    t1 = int(tier1_min or 0)
    t2 = int(tier2_min or 0)
    t3 = int(tier3_min or 0)
    base_total = sum(int(i["qty"]) * int(i["price"]) for i in items)

    if t3 > 0 and base_total >= t3:
        active_tier = 3
    elif t2 > 0 and base_total >= t2:
        active_tier = 2
    else:
        active_tier = 1

    eff_prices = []
    total = 0
    for i in items:
        p1 = int(i["price"])
        p2 = int(i.get("price_tier2") or 0) if isinstance(i, dict) else int(i["price_tier2"] or 0)
        p3 = int(i.get("price_tier3") or 0) if isinstance(i, dict) else int(i["price_tier3"] or 0)
        if active_tier == 3:
            ep = p3 if p3 > 0 else (p2 if p2 > 0 else p1)
        elif active_tier == 2:
            ep = p2 if p2 > 0 else p1
        else:
            ep = p1
        eff_prices.append(ep)
        total += int(i["qty"]) * ep

    next_tier = 0
    next_threshold = 0
    need_for_next = 0
    if active_tier == 1:
        if t2 > 0 and base_total < t2:
            next_tier, next_threshold, need_for_next = 2, t2, t2 - base_total
        elif t3 > 0 and base_total < t3:
            next_tier, next_threshold, need_for_next = 3, t3, t3 - base_total
    elif active_tier == 2 and t3 > 0 and base_total < t3:
        next_tier, next_threshold, need_for_next = 3, t3, t3 - base_total

    need_for_min = (t1 - base_total) if (t1 > 0 and base_total < t1) else 0
    return {
        "active_tier": active_tier,
        "base_total": base_total,
        "total": total,
        "savings": max(0, base_total - total),
        "eff_prices": eff_prices,
        "tier1_min": t1,
        "tier2_min": t2,
        "tier3_min": t3,
        "next_tier": next_tier,
        "next_threshold": next_threshold,
        "need_for_next": need_for_next,
        "need_for_min": need_for_min,
    }


def format_time_left(expires_at: int) -> str:
    left = expires_at - int(time.time())
    if left <= 0:
        return "🔴 Истёк (магазин скрыт)"
    days = left // 86400
    hours = (left % 86400) // 3600
    minutes = (left % 3600) // 60
    parts = []
    if days > 0:
        parts.append(f"{days} дн.")
    if hours > 0 or days > 0:
        parts.append(f"{hours} ч.")
    parts.append(f"{minutes} мин.")
    return f"🟢 Активен (осталось: {' '.join(parts)})"


async def send_autopost(bot: Bot, text: str, webapp_url: str = "", shop_id: int = 0) -> bool:
    channel = (await db.get_setting("autopost_channel", "")).strip()
    if not channel:
        return False
    me = await bot.get_me()
    bot_uname = me.username or ""
    btn_url = f"https://t.me/{bot_uname}?start=shop_{shop_id}" if (bot_uname and shop_id) else (f"https://t.me/{bot_uname}" if bot_uname else "")
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🚀 Открыть в VapeРадар", url=btn_url)
    ]]) if btn_url else None
    try:
        await bot.send_message(channel, text, reply_markup=kb)
        return True
    except Exception:
        return False


async def notify_shop_subscribers(bot: Bot, shop, text: str, webapp_url: str = ""):
    subs = await db.get_shop_subscribers(shop["id"])
    if not subs:
        return
    kb = None
    if is_valid_url(webapp_url):
        sep = "&" if "?" in webapp_url else "?"
        url = f"{webapp_url}{sep}shop={shop['id']}"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=f"🏪 Открыть «{shop['name']}»", web_app=WebAppInfo(url=url))
        ]])

    async def _send_all():
        for uid in subs:
            try:
                await bot.send_message(uid, text, reply_markup=kb)
            except Exception:
                pass
            await asyncio.sleep(0.05)

    asyncio.create_task(_send_all())


# ==========================================
# СИНХРОНИЗАЦИЯ С «МОЙСКЛАД» (API 1.2)
# ==========================================
async def sync_shop_moysklad(shop_id: int, token: str) -> tuple[int, int, str]:
    tok = (token or "").strip()
    if not tok:
        return 0, 0, "Токен МойСклад не указан"
    headers = {
        "Authorization": f"Bearer {tok}",
        "Accept-Encoding": "gzip",
    }
    url = "https://api.moysklad.ru/api/remap/1.2/entity/assortment?limit=250"
    try:
        timeout = aiohttp.ClientTimeout(total=20)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers) as resp:
                if resp.status == 401:
                    return 0, 0, "Неверный токен МойСклад (401)"
                if resp.status != 200:
                    return 0, 0, f"Ошибка МойСклад (HTTP {resp.status})"
                data = await resp.json()
    except Exception as e:
        return 0, 0, f"Ошибка соединения с МойСклад: {e}"

    rows_to_import = []
    for item in data.get("rows", []):
        name = (item.get("name") or "").strip()
        if not name:
            continue
        stock = item.get("stock")
        if stock is not None and float(stock) <= 0:
            continue
        sale_prices = item.get("salePrices") or []
        price_val = 0
        if sale_prices and isinstance(sale_prices[0], dict):
            raw_val = sale_prices[0].get("value") or 0
            price_val = int(round(float(raw_val) / 100.0))
        if price_val <= 0:
            continue
        path_name = (item.get("pathName") or "") + " " + name
        rows_to_import.append((path_name, name, "", price_val, 0))

    if not rows_to_import:
        await db.touch_moysklad_sync(shop_id)
        return 0, 0, "В МойСклад не найдено товаров с ценой и положительным остатком"

    added, updated = await db.bulk_add_products(shop_id, rows_to_import, mode="update")
    await db.touch_moysklad_sync(shop_id)
    return added, updated, ""


async def sync_all_moysklad_shops():
    shops = await db.get_shops_with_moysklad()
    for s in shops:
        try:
            await sync_shop_moysklad(s["id"], s["moysklad_token"])
        except Exception:
            pass


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict | None:
    if not init_data:
        return None
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", "")
        if not received_hash:
            return None
        data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
        secret_key = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
        calc_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc_hash, received_hash):
            return None
        user_json = parsed.get("user")
        return json.loads(user_json) if user_json else None
    except Exception:
        return None


def get_auth_user(request: web.Request) -> dict | None:
    bot_token = request.app["bot_token"]
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    user = verify_telegram_init_data(init_data, bot_token)
    if user:
        return user
    dev_uid = os.getenv("DEV_USER_ID", "").strip()
    if dev_uid.isdigit():
        return {"id": int(dev_uid), "username": "dev_user", "first_name": "Test"}
    return None


def is_admin_user(request: web.Request, user: dict | None) -> bool:
    return bool(user and int(user["id"]) == int(request.app["admin_id"]))


async def require_user(request: web.Request) -> tuple[dict | None, web.Response | None]:
    user = get_auth_user(request)
    if not user:
        return None, web.json_response({"error": "unauthorized"}, status=401)
    if not is_admin_user(request, user) and await db.is_user_banned(user["id"]):
        return None, web.json_response({"error": "Ваш аккаунт заблокирован администратором"}, status=403)
    return user, None


async def get_bot_username(request: web.Request) -> str:
    uname = request.app.get("bot_username")
    if not uname:
        bot: Bot = request.app["bot"]
        me = await bot.get_me()
        uname = me.username or ""
        request.app["bot_username"] = uname
    return uname


def save_uploaded_image(raw_bytes: bytes, filename: str = "img.jpg") -> str:
    ext = Path(filename or "img.jpg").suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp"):
        ext = ".jpg"
    fname = f"{uuid.uuid4().hex}{ext}"
    (UPLOADS_DIR / fname).write_bytes(raw_bytes)
    return f"local:{fname}"


async def get_stars_prices() -> dict:
    f3 = await db.get_setting("stars_flea_3d", "25")
    f7 = await db.get_setting("stars_flea_7d", "50")
    sv = await db.get_setting("stars_shop_vip_7d", "150")
    return {
        "flea_3d": int(f3) if f3.isdigit() else 25,
        "flea_7d": int(f7) if f7.isdigit() else 50,
        "shop_vip_7d": int(sv) if sv.isdigit() else 150,
    }


async def _get_all_cart_items(user_id: int) -> list[dict]:
    async with aiosqlite.connect(db.DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute("""
            SELECT c.id AS cart_id, c.shop_id, c.product_id, c.variant, c.qty,
                   p.name, p.price, COALESCE(p.price_tier2, 0) AS price_tier2, COALESCE(p.price_tier3, 0) AS price_tier3,
                   p.photo_id, cat.name AS cat_name,
                   s.name AS shop_name, s.city AS shop_city, s.address AS shop_address,
                   s.work_hours AS shop_hours, s.owner_username, s.owner_id,
                   COALESCE(s.shop_type, 'retail') AS shop_type,
                   COALESCE(s.min_order, '') AS min_order,
                   COALESCE(s.tier1_min, 0) AS tier1_min,
                   COALESCE(s.tier2_min, 0) AS tier2_min,
                   COALESCE(s.tier3_min, 0) AS tier3_min
            FROM cart c
            JOIN products p ON c.product_id = p.id
            LEFT JOIN categories cat ON p.category_id = cat.id
            JOIN shops s ON c.shop_id = s.id
            WHERE c.user_id = ?
            ORDER BY c.shop_id ASC, c.id ASC
        """, (user_id,)) as cur:
            return [dict(r) for r in await cur.fetchall()]


async def _get_category_counts(city_norm: str) -> list[dict]:
    now = int(time.time())
    async with aiosqlite.connect(db.DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        if city_norm:
            async with conn.execute("""
                SELECT c.name, COUNT(p.id) AS cnt
                FROM products p
                JOIN categories c ON p.category_id = c.id
                JOIN shops s ON p.shop_id = s.id
                WHERE s.status = 'approved' AND s.expires_at > ? AND s.city_norm = ?
                  AND COALESCE(s.shop_type, 'retail') = 'retail' AND p.in_stock = 1
                GROUP BY c.name
            """, (now, city_norm)) as cur:
                counts = {r["name"]: r["cnt"] for r in await cur.fetchall()}
        else:
            async with conn.execute("""
                SELECT c.name, COUNT(p.id) AS cnt
                FROM products p
                JOIN categories c ON p.category_id = c.id
                JOIN shops s ON p.shop_id = s.id
                WHERE s.status = 'approved' AND s.expires_at > ?
                  AND COALESCE(s.shop_type, 'retail') = 'retail' AND p.in_stock = 1
                GROUP BY c.name
            """, (now,)) as cur:
                counts = {r["name"]: r["cnt"] for r in await cur.fetchall()}
    return [{"name": name, "count": counts.get(name, 0)} for name in db.DEFAULT_CATEGORIES]


async def _get_products_by_cat_name(cat_name: str, city_norm: str) -> list[dict]:
    now = int(time.time())
    async with aiosqlite.connect(db.DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        if city_norm:
            async with conn.execute("""
                SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address,
                       s.is_vip, s.is_verified, COALESCE(s.delivery, '') AS shop_delivery
                FROM products p
                JOIN categories c ON p.category_id = c.id
                JOIN shops s ON p.shop_id = s.id
                WHERE s.status = 'approved' AND s.expires_at > ? AND s.city_norm = ?
                  AND COALESCE(s.shop_type, 'retail') = 'retail'
                  AND p.in_stock = 1 AND c.name = ?
                ORDER BY s.is_vip DESC, p.price ASC
                LIMIT 100
            """, (now, city_norm, cat_name)) as cur:
                rows = await cur.fetchall()
        else:
            async with conn.execute("""
                SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address,
                       s.is_vip, s.is_verified, COALESCE(s.delivery, '') AS shop_delivery
                FROM products p
                JOIN categories c ON p.category_id = c.id
                JOIN shops s ON p.shop_id = s.id
                WHERE s.status = 'approved' AND s.expires_at > ?
                  AND COALESCE(s.shop_type, 'retail') = 'retail'
                  AND p.in_stock = 1 AND c.name = ?
                ORDER BY s.is_vip DESC, p.price ASC
                LIMIT 100
            """, (now, cat_name)) as cur:
                rows = await cur.fetchall()
    res = []
    for r in rows:
        d = dict(r)
        d["variants_list"] = parse_variants(d.get("variants"))
        res.append(d)
    return res


# ==========================================
# БАЗОВЫЕ МАРШРУТЫ И ФОТО
# ==========================================
async def handle_index(request: web.Request):
    index_file = WEBAPP_DIR / "index.html"
    if not index_file.exists():
        return web.Response(text="webapp/index.html not found", status=404)
    return web.FileResponse(index_file)


async def handle_static_img(request: web.Request):
    raw_name = os.path.basename(request.match_info.get("filename", ""))
    if not raw_name:
        return web.Response(status=404)
    stem = Path(raw_name).stem.lower()
    allowed_exts = (".png", ".jpg", ".jpeg", ".webp")
    base_dir = Path(__file__).parent
    search_dirs = [WEBAPP_DIR / "img", base_dir / "img", WEBAPP_DIR, base_dir]

    for d in search_dirs:
        if not d.exists() or not d.is_dir():
            continue
        exact = d / raw_name
        if exact.exists() and exact.is_file():
            return web.FileResponse(exact, headers={"Cache-Control": "public, max-age=3600"})
        for entry in d.iterdir():
            if entry.is_file() and entry.suffix.lower() in allowed_exts and entry.stem.lower() == stem:
                return web.FileResponse(entry, headers={"Cache-Control": "public, max-age=3600"})
    return web.Response(status=404)


async def handle_photo(request: web.Request):
    file_id = request.match_info["file_id"]
    if file_id.startswith("local:"):
        fname = os.path.basename(file_id[6:])
        fpath = UPLOADS_DIR / fname
        if fpath.exists() and fpath.is_file():
            return web.FileResponse(fpath, headers={"Cache-Control": "public, max-age=86400"})
        return web.Response(status=404)

    bot: Bot = request.app["bot"]
    try:
        file_obj = await bot.get_file(file_id)
        data = await bot.download_file(file_obj.file_path)
        raw = data.read()
        return web.Response(
            body=raw,
            content_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=86400"},
        )
    except Exception:
        return web.Response(status=404)


async def handle_avatar(request: web.Request):
    uid_raw = (request.match_info.get("user_id") or "").strip()
    if not uid_raw.isdigit():
        return web.Response(status=404)
    uid = int(uid_raw)
    cache_path = UPLOADS_DIR / f"av_{uid}.jpg"
    now = time.time()
    if cache_path.exists() and (now - cache_path.stat().st_mtime) < 86400:
        return web.FileResponse(cache_path, headers={"Cache-Control": "public, max-age=3600"})

    missing = request.app.setdefault("avatar_missing", {})
    if now - missing.get(uid, 0.0) < 3600:
        return web.Response(status=404)

    bot: Bot = request.app["bot"]
    try:
        photos = await bot.get_user_profile_photos(uid, limit=1)
        if not photos or not photos.photos or not photos.photos[0]:
            missing[uid] = now
            return web.Response(status=404)
        # Берем миниатюру среднего размера (или первую доступную)
        sizes = photos.photos[0]
        pick = sizes[1] if len(sizes) > 1 else sizes[0]
        file_obj = await bot.get_file(pick.file_id)
        data = await bot.download_file(file_obj.file_path)
        raw = data.read()
        cache_path.write_bytes(raw)
        return web.Response(
            body=raw,
            content_type="image/jpeg",
            headers={"Cache-Control": "public, max-age=3600"},
        )
    except Exception:
        missing[uid] = now
        return web.Response(status=404)


async def api_user_profile(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid_raw = (request.match_info.get("user_id") or "").strip()
    if not uid_raw.isdigit():
        return web.json_response({"error": "Неверный ID пользователя"}, status=400)
    target_uid = int(uid_raw)
    prof = await db.get_user_public_profile(target_uid)
    if not prof:
        return web.json_response({"error": "Пользователь не найден"}, status=404)
    display_name = prof["first_name"] or prof["username"] or f"Участник #{target_uid}"
    prof["display_name"] = display_name
    prof["is_admin"] = target_uid == int(request.app["admin_id"])
    prof["is_me"] = target_uid == int(user["id"])
    prof["avatar_url"] = f"/api/avatar/{target_uid}"
    return web.json_response({"profile": prof})


# ==========================================
# ПОКУПАТЕЛЬ: ИНИТ, ГОРОД, КАРТА, МАГАЗИНЫ, КВИЗ, РЕЙТИНГ ВКУСОВ, КОЛЕСО, КАРТРИДЖИ
# ==========================================
async def api_init(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    full_fname = " ".join(p for p in ((user.get("first_name") or "").strip(), (user.get("last_name") or "").strip()) if p)
    await db.register_user(uid, user.get("username"), first_name=full_fname)
    await db.mark_user_app_opened(uid)

    city_disp, city_norm = await db.get_user_city(uid)
    cities = [dict(c) for c in await db.get_active_cities()]
    retail_shops = [enrich_shop(s) for s in await db.get_active_shops(city_norm, shop_type="retail")]
    wholesale_shops = [enrich_shop(s) for s in await db.get_active_shops("", shop_type="wholesale")]
    fresh_restocks = [enrich_shop(s) for s in await db.get_fresh_restock_shops(city_norm, hours=24, limit=12)]
    banners = [dict(b) for b in await db.get_active_banners()]

    discounts = []
    for p in await db.get_discount_products(city_norm, limit=25, shop_type="retail"):
        d = dict(p)
        d["variants_list"] = parse_variants(d.get("variants"))
        discounts.append(d)
    categories = await _get_category_counts(city_norm)
    cart_items = await _get_all_cart_items(uid)
    cart_count = sum(i["qty"] for i in cart_items)
    my_shop = await db.get_shop_by_owner(uid)
    bot_username = await get_bot_username(request)
    wheel_cd = await db.get_wheel_cooldown(uid)
    prizes = [dict(pr) for pr in await db.get_user_wheel_prizes(uid, limit=8)]

    return web.json_response({
        "user": {
            "id": uid,
            "username": user.get("username") or "",
            "first_name": user.get("first_name") or "",
            "city": city_disp,
            "city_norm": city_norm,
            "is_admin": is_admin_user(request, user),
            "has_shop": my_shop is not None,
            "shop_id": my_shop["id"] if my_shop else 0,
            "shop_name": my_shop["name"] if my_shop else "",
            "shop_type": (my_shop["shop_type"] or "retail") if my_shop else "",
            "shop_status": my_shop["status"] if my_shop else "",
        },
        "bot_username": bot_username,
        "admin_contact_url": request.app["admin_contact_url"],
        "stars_prices": await get_stars_prices(),
        "wheel_cooldown": wheel_cd,
        "user_prizes": prizes,
        "pod_models": [{"id": m["id"], "name": m["name"]} for m in POD_MODELS],
        "users_count": await db.get_users_count(),
        "cities": cities,
        "shops_count": len(retail_shops),
        "open_shops_count": sum(1 for s in retail_shops if s["is_open_now"] is True),
        "wholesale_count": len(wholesale_shops),
        "fresh_restocks": fresh_restocks,
        "banners": banners,
        "categories": categories,
        "discounts": discounts,
        "cart_count": cart_count,
        "unread_chats": await db.get_total_unread_messages(uid),
    })


async def api_flavors_top(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    _, city_norm = await db.get_user_city(user["id"])
    items = await db.get_top_rated_flavors(city_norm, limit=30)
    return web.json_response({"flavors": items})


async def api_flavors_rate(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    prod_id = int(body.get("product_id", 0))
    rating = int(body.get("rating", 5))
    res = await db.rate_product_flavor(prod_id, user["id"], rating)
    if not res:
        return web.json_response({"error": "Товар не найден"}, status=404)
    return web.json_response({"ok": True, "avg_rating": res[0], "votes": res[1]})


async def api_compatible(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    model_id = request.query.get("model", "")
    model = next((m for m in POD_MODELS if m["id"] == model_id), None)
    if not model:
        return web.json_response({"products": [], "model_name": ""})
    _, city_norm = await db.get_user_city(user["id"])
    rows = await db.search_compatible_cartridges(model["keywords"], city_norm, limit=40)
    products = []
    for r in rows:
        d = dict(r)
        d["variants_list"] = parse_variants(d.get("variants"))
        products.append(d)
    return web.json_response({"products": products, "model_name": model["name"]})


async def api_wheel_spin(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    cd = await db.get_wheel_cooldown(uid)
    if cd > 0:
        hrs = cd // 3600
        mins = (cd % 3600) // 60
        return web.json_response({"error": f"Следующий спин доступен через {hrs} ч. {mins} мин."}, status=400)

    _, city_norm = await db.get_user_city(uid)
    roll = random.random()

    # Вариант 1: Промокод от магазина-партнёра (45%)
    promo = await db.get_random_active_promocode(city_norm)
    if promo and roll < 0.48:
        prize_text = f"🎟 Промокод {promo['code']} (−{promo['discount_percent']}%) в «{promo['shop_name']}»"
        await db.record_wheel_spin(uid, "promo", prize_text, code=promo["code"], shop_id=promo["shop_id"])
        return web.json_response({
            "ok": True, "sector": 0, "prize_type": "promo",
            "prize_text": prize_text, "code": promo["code"], "shop_id": promo["shop_id"],
        })

    # Вариант 2: Бесплатное поднятие объявления в барахолке на 1 день (25%, если есть объявление)
    my_flea = await db.get_user_flea_items(uid)
    if my_flea and roll < 0.72:
        it = my_flea[0]
        await db.boost_flea_item(it["id"], 1)
        prize_text = f"⚡ Бесплатный ТОП на 1 день для «{it['title']}» в барахолке!"
        await db.record_wheel_spin(uid, "flea_boost", prize_text)
        return web.json_response({
            "ok": True, "sector": 2, "prize_type": "flea_boost",
            "prize_text": prize_text, "code": "", "shop_id": 0,
        })

    # Вариант 3: Совет / мини-бонус или пустой сектор
    if roll < 0.85:
        prize_text = "🎁 +1 к удаче! Подпишись на любимый магазин, чтобы первым ловить свежие завозы."
        sector = 4
    else:
        prize_text = "💨 Почти! Попробуй снова через 24 часа — призы обновляются каждый день."
        sector = 5
    await db.record_wheel_spin(uid, "luck", prize_text)
    return web.json_response({
        "ok": True, "sector": sector, "prize_type": "luck",
        "prize_text": prize_text, "code": "", "shop_id": 0,
    })


async def api_set_city(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    city = (body.get("city") or "").strip()
    saved = await db.set_user_city(user["id"], city)
    return web.json_response({"ok": True, "city": saved})


async def api_shops(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop_type = request.query.get("type", "retail")
    if shop_type not in ("retail", "wholesale"):
        shop_type = "retail"
    _, city_norm = await db.get_user_city(user["id"])

    if shop_type == "wholesale":
        shops = [enrich_shop(s) for s in await db.get_active_shops("", shop_type="wholesale")]
        if city_norm:
            shops.sort(key=lambda s: (0 if s.get("city_norm") == city_norm else 1, -int(s.get("is_vip") or 0)))
    else:
        shops = [enrich_shop(s) for s in await db.get_active_shops(city_norm, shop_type="retail")]
    return web.json_response({"shops": shops, "type": shop_type})


async def api_map_shops(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    _, city_norm = await db.get_user_city(user["id"])
    shops = [enrich_shop(s) for s in await db.get_map_shops(city_norm)]
    return web.json_response({"shops": shops})


async def api_discounts(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    _, city_norm = await db.get_user_city(user["id"])
    items = []
    for p in await db.get_discount_products(city_norm, limit=60, shop_type="retail"):
        d = dict(p)
        d["variants_list"] = parse_variants(d.get("variants"))
        items.append(d)
    return web.json_response({"products": items})


async def api_nearby(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    try:
        lat = float(request.query.get("lat", "0"))
        lon = float(request.query.get("lon", "0"))
    except ValueError:
        return web.json_response({"shops": []})
    found = await db.get_nearby_shops(lat, lon, max_km=50.0, shop_type="retail")
    res = []
    for dist, s in found[:25]:
        d = enrich_shop(s)
        d["distance_km"] = round(dist, 2)
        res.append(d)
    return web.json_response({"shops": res})


async def api_shop_detail(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop_id = int(request.match_info["shop_id"])
    shop = await db.get_shop_by_id(shop_id)
    if not shop:
        return web.json_response({"error": "not_found"}, status=404)
    await db.increment_shop_views(shop_id)
    cats = await db.get_buyer_categories(shop_id)
    avg_r, r_cnt = await db.get_shop_rating(shop_id)
    is_fav = await db.is_favorite(user["id"], "shop", shop_id)
    is_sub = await db.is_shop_subscribed(user["id"], shop_id)
    subs_cnt = await db.get_shop_subscribers_count(shop_id)
    loyalty = await db.get_buyer_loyalty_progress(user["id"], shop_id)

    cat_blocks = []
    for c in cats:
        prods = []
        for p in await db.get_products(c["id"], only_in_stock=True):
            pd = dict(p)
            pd["variants_list"] = parse_variants(pd.get("variants"))
            pd["is_fav"] = await db.is_favorite(user["id"], "product", p["id"])
            pd["shop_city"] = shop["city"]
            pd["shop_address"] = shop["address"]
            pd["shop_type"] = shop["shop_type"] or "retail"
            pd["tier1_min"] = int(shop["tier1_min"] or 0)
            pd["tier2_min"] = int(shop["tier2_min"] or 0)
            pd["tier3_min"] = int(shop["tier3_min"] or 0)
            prods.append(pd)
        cat_blocks.append({"id": c["id"], "name": c["name"], "products": prods})

    revs = [dict(r) for r in await db.get_shop_reviews(shop_id, limit=15)]
    bot_username = await get_bot_username(request)
    shop_dict = enrich_shop(shop)
    shop_dict["avg_rating"] = avg_r
    shop_dict["reviews_cnt"] = r_cnt
    shop_dict["is_fav"] = is_fav
    shop_dict["is_subscribed"] = is_sub
    shop_dict["subs_cnt"] = subs_cnt
    shop_dict["loyalty"] = loyalty
    shop_dict["share_url"] = f"https://t.me/{bot_username}?start=shop_{shop_id}" if bot_username else ""
    return web.json_response({"shop": shop_dict, "categories": cat_blocks, "reviews": revs})


async def api_shop_subscribe(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop_id = int(request.match_info["shop_id"])
    subscribed = await db.toggle_shop_subscription(user["id"], shop_id)
    cnt = await db.get_shop_subscribers_count(shop_id)
    return web.json_response({"ok": True, "subscribed": subscribed, "subs_cnt": cnt})


async def api_product_alternatives(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    prod_id = int(request.match_info["prod_id"])
    _, city_norm = await db.get_user_city(user["id"])
    rows = await db.find_cheaper_alternatives(prod_id, city_norm, limit=12)
    res = []
    for r in rows:
        d = dict(r)
        d["variants_list"] = parse_variants(d.get("variants"))
        res.append(d)
    return web.json_response({"products": res})


QUIZ_KEYWORDS = {
    "berry": ["ягод", "клубн", "малин", "черник", "ежевик", "смородин", "вишн", "клюкв", "брусник", "berry", "straw", "rasp", "cherry", "blue"],
    "fruit": ["манго", "арбуз", "дын", "персик", "яблок", "виноград", "ананас", "киви", "банан", "маракуй", "лимон", "апельсин", "грейп", "груш", "mango", "peach", "apple", "grape", "melon", "citrus", "tropical"],
    "drink": ["кола", "cola", "энерг", "energy", "ред булл", "лимонад", "чай", "tea", "кофе", "coffee", "мохито", "спрайт", "фанта", "сок", "тархун", "байкал", "soda"],
    "dessert": ["выпеч", "торт", "печень", "ванил", "карамел", "шоколад", "пирог", "морож", "крем", "жвач", "бабл", "bubble", "мармелад", "конфет", "cookie", "cake", "cream", "sweet"],
    "mint": ["мят", "хво", "ментол", "эвкалипт", "mint", "menthol", "pine", "свеж", "орбит", "дирол"],
}
ICE_WORDS = ["ice", "айс", "холод", "лед", "лёд", "мороз", "фриз", "freeze", "frost", "cool", "ментол", "мят"]
HARD_WORDS = ["hard", "хард", "strong", "стронг", "ultra", "ультра", "50", "45", "60", "20+", "крепк"]
LIGHT_WORDS = ["0мг", "0 мг", "без никотина", "zero", "light", "лайт", "10мг", "12мг"]


async def api_quiz(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    strength = body.get("strength", "any")
    ice = body.get("ice", "any")
    profile = body.get("profile", "any")

    _, city_norm = await db.get_user_city(user["id"])
    rows = await db.get_quiz_candidates(city_norm)
    prof_kws = QUIZ_KEYWORDS.get(profile, [])

    scored = []
    for r in rows:
        hay = f"{r['name']} {r['variants'] or ''} {r['description'] or ''}".lower().replace("ё", "е")
        score = 0
        if prof_kws:
            if any(k in hay for k in prof_kws):
                score += 5
        else:
            score += 2

        has_ice = any(k in hay for k in ICE_WORDS)
        if ice == "yes":
            score += 3 if has_ice else -1
        elif ice == "no":
            score += 2 if not has_ice else -3

        if strength == "hard":
            if any(k in hay for k in HARD_WORDS):
                score += 3
        elif strength == "light":
            if any(k in hay for k in LIGHT_WORDS):
                score += 3
            elif any(k in hay for k in HARD_WORDS):
                score -= 2

        if score > 0:
            d = dict(r)
            d["variants_list"] = parse_variants(d.get("variants"))
            scored.append((score, int(r["is_vip"] or 0), -int(r["price"] or 0), d))

    scored.sort(key=lambda x: (-x[0], -x[1], x[2]))
    products = [x[3] for x in scored[:20]]
    if not products and rows:
        for r in rows[:10]:
            d = dict(r)
            d["variants_list"] = parse_variants(d.get("variants"))
            products.append(d)
    return web.json_response({"products": products})


async def api_category_products(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    cat_name = request.query.get("name", "")
    _, city_norm = await db.get_user_city(user["id"])
    products = await _get_products_by_cat_name(cat_name, city_norm)
    return web.json_response({"products": products})


async def api_search(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    q = (request.query.get("q") or "").strip()
    shop_type = request.query.get("type", "retail")
    if shop_type not in ("retail", "wholesale"):
        shop_type = "retail"
    if len(q) < 2:
        return web.json_response({"products": []})
    _, city_norm = await db.get_user_city(user["id"])
    search_city = "" if shop_type == "wholesale" else city_norm
    rows = await db.search_active_products(q, search_city, shop_type=shop_type)
    if shop_type == "retail":
        await db.log_search_query(city_norm, q, len(rows))
    products = []
    for r in rows:
        d = dict(r)
        d["variants_list"] = parse_variants(d.get("variants"))
        products.append(d)
    return web.json_response({"products": products})


async def api_cart_get(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    items = await _get_all_cart_items(user["id"])
    grouped: dict[int, dict] = {}
    for i in items:
        sid = i["shop_id"]
        if sid not in grouped:
            loyalty = await db.get_buyer_loyalty_progress(user["id"], sid)
            grouped[sid] = {
                "shop_id": sid,
                "shop_name": i["shop_name"],
                "shop_city": i["shop_city"],
                "shop_address": i["shop_address"],
                "shop_hours": i["shop_hours"],
                "shop_type": i["shop_type"] or "retail",
                "min_order": i["min_order"] or "",
                "tier1_min": int(i.get("tier1_min") or 0),
                "tier2_min": int(i.get("tier2_min") or 0),
                "tier3_min": int(i.get("tier3_min") or 0),
                "owner_username": i["owner_username"],
                "loyalty": loyalty,
                "tier_info": None,
                "items": [],
                "upsell": [],
                "total": 0,
                "_need_upsell": False,
                "_prod_ids": [],
                "_raw_items": [],
            }
        sub = i["qty"] * i["price"]
        cat_low = (i.get("cat_name") or "").lower()
        if "жидк" in cat_low or "pod" in cat_low:
            grouped[sid]["_need_upsell"] = True
        grouped[sid]["_prod_ids"].append(i["product_id"])
        grouped[sid]["_raw_items"].append(i)
        grouped[sid]["items"].append({
            "cart_id": i["cart_id"],
            "product_id": i["product_id"],
            "name": i["name"],
            "variant": i["variant"],
            "qty": i["qty"],
            "price": i["price"],
            "base_price": i["price"],
            "subtotal": sub,
        })
        grouped[sid]["total"] += sub

    groups_out = []
    for sid, g in grouped.items():
        if g["shop_type"] == "wholesale":
            ti = calc_wholesale_tier(g["_raw_items"], g["tier1_min"], g["tier2_min"], g["tier3_min"])
            for idx_it, ep in enumerate(ti["eff_prices"]):
                g["items"][idx_it]["price"] = ep
                g["items"][idx_it]["subtotal"] = g["items"][idx_it]["qty"] * ep
            g["total"] = ti["total"]
            g["tier_info"] = {k: v for k, v in ti.items() if k != "eff_prices"}
        if g["_need_upsell"] and g["shop_type"] != "wholesale":
            g["upsell"] = await db.get_cart_upsell_consumables(sid, g["_prod_ids"], limit=6)
        del g["_need_upsell"]
        del g["_prod_ids"]
        del g["_raw_items"]
        groups_out.append(g)

    return web.json_response({
        "groups": groups_out,
        "cart_count": sum(i["qty"] for i in items),
    })


async def api_cart_add(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    prod_id = int(body.get("product_id", 0))
    variant = (body.get("variant") or "").strip()
    prod = await db.get_product(prod_id)
    if not prod or not prod["in_stock"]:
        return web.json_response({"error": "out_of_stock"}, status=400)
    await db.add_to_cart(user["id"], prod["shop_id"], prod_id, variant)
    items = await _get_all_cart_items(user["id"])
    return web.json_response({"ok": True, "cart_count": sum(i["qty"] for i in items)})


async def api_cart_update(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    cart_id = int(body.get("cart_id", 0))
    delta = int(body.get("delta", 0))
    if delta == 0:
        await db.remove_cart_item(user["id"], cart_id)
    else:
        await db.update_cart_qty_by_id(user["id"], cart_id, delta)
    items = await _get_all_cart_items(user["id"])
    return web.json_response({"ok": True, "cart_count": sum(i["qty"] for i in items)})


async def api_cart_promo(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    shop_id = int(body.get("shop_id", 0))
    code = (body.get("code") or "").strip().upper()
    promo = await db.get_promocode(shop_id, code)
    if not promo:
        return web.json_response({"error": "Промокод не найден или недействителен"}, status=404)
    return web.json_response({"ok": True, "code": promo["code"], "discount_percent": promo["discount_percent"]})


async def api_checkout(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    shop_id = int(body.get("shop_id", 0))
    comment = (body.get("comment") or "").strip() or "Без комментария"
    promo_raw = (body.get("promo_code") or "").strip().upper()
    reserve_hours = int(body.get("reserve_hours") or 0)
    if reserve_hours not in (0, 2, 3):
        reserve_hours = 0
    reserve_until = int(time.time()) + reserve_hours * 3600 if reserve_hours > 0 else 0
    uid = user["id"]

    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(uid, shop_id)
    if not shop or not items:
        return web.json_response({"error": "empty_cart"}, status=400)

    is_opt = (shop["shop_type"] or "retail") == "wholesale"
    tier_info = calc_wholesale_tier(
        items,
        int(shop["tier1_min"] or 0),
        int(shop["tier2_min"] or 0),
        int(shop["tier3_min"] or 0),
    ) if is_opt else None

    lines, subtotal = [], 0
    structured = []
    for idx_i, i in enumerate(items):
        unit_price = tier_info["eff_prices"][idx_i] if tier_info else i["price"]
        sub = i["qty"] * unit_price
        subtotal += sub
        var_txt = f" [{i['variant']}]" if i["variant"] else ""
        lines.append(f"• {i['name']}{var_txt} × {i['qty']} шт. × {unit_price} ₽ = {sub} ₽")
        structured.append({
            "product_id": i["product_id"],
            "variant": i["variant"] or "",
            "qty": i["qty"],
        })

    if tier_info and (tier_info["tier2_min"] > 0 or tier_info["tier3_min"] > 0 or tier_info["savings"] > 0):
        sav_txt = f" (экономия {tier_info['savings']} ₽)" if tier_info["savings"] > 0 else ""
        lines.append(f"📦 Оптовая колонка цен №{tier_info['active_tier']}{sav_txt}")

    applied_promo = ""
    total = subtotal
    if promo_raw:
        promo = await db.get_promocode(shop_id, promo_raw)
        if promo:
            applied_promo = promo["code"]
            disc = int(round(total * promo["discount_percent"] / 100.0))
            total = max(1, total - disc)
            lines.append(f"🎟 Промокод {applied_promo} (−{promo['discount_percent']}%, −{disc} ₽)")

    loyalty = await db.get_buyer_loyalty_progress(uid, shop_id)
    if loyalty["enabled"] and loyalty["ready"]:
        ldisc = int(round(total * loyalty["discount"] / 100.0))
        total = max(1, total - ldisc)
        lines.append(f"🎁 Накопительная скидка (штампы {loyalty['target']}/{loyalty['target']}): −{loyalty['discount']}% (−{ldisc} ₽)")

    items_text = "\n".join(lines)
    items_json = json.dumps(structured, ensure_ascii=False)

    uname = user.get("username")
    full_name = user.get("first_name") or "Покупатель"
    buyer_label = f"@{uname}" if uname else f"<a href='tg://user?id={uid}'>{html.escape(full_name)}</a>"
    order_id = await db.create_order(
        shop_id, uid, buyer_label, items_text, total, comment,
        items_json=items_json, promo_code=applied_promo, reserve_until=reserve_until,
    )
    await db.clear_cart(uid, shop_id)

    bot: Bot = request.app["bot"]
    seller_rows = [[
        InlineKeyboardButton(text="✅ Принять заявку", callback_data=f"ord_ok:{order_id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"ord_no:{order_id}"),
    ]]
    if uname:
        seller_rows.append([InlineKeyboardButton(text="💬 Написать покупателю", url=f"https://t.me/{uname}")])
    tag = "📦 ОПТОВАЯ заявка" if (shop["shop_type"] == "wholesale") else ("⏳ БРОНЬ" if reserve_hours else "Новая заявка")
    res_line = f"\n⏳ <b>Бронь на {reserve_hours} ч.</b> (снимется автоматически при истечении)" if reserve_hours else ""
    seller_msg = (
        f"🔔 <b>{tag} #{order_id}!</b>\n👤 Покупатель: {buyer_label}{res_line}\n\n"
        f"<b>Состав:</b>\n{html.escape(items_text)}\n\n💰 Итого: <b>{total} ₽</b>\n💬 Комментарий: {html.escape(comment)}"
    )
    for notify_uid in await db.get_shop_notify_ids(shop_id):
        try:
            await bot.send_message(notify_uid, seller_msg, reply_markup=InlineKeyboardMarkup(inline_keyboard=seller_rows))
        except Exception:
            pass

    owner_uname = (shop["owner_username"] or "").strip().lstrip("@")
    seller_url = f"https://t.me/{owner_uname}" if (owner_uname and not owner_uname.isdigit() and " " not in owner_uname) else ""
    return web.json_response({
        "ok": True,
        "order_id": order_id,
        "total": total,
        "reserve_hours": reserve_hours,
        "shop_name": shop["name"],
        "seller_url": seller_url,
        "seller_username": f"@{owner_uname}" if owner_uname else "",
    })


# ==========================================
# TELEGRAM STARS INVOICE (XTR)
# ==========================================
async def api_stars_invoice(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    kind = body.get("kind", "")
    prices = await get_stars_prices()
    bot: Bot = request.app["bot"]

    if kind in ("flea_3d", "flea_7d"):
        item_id = int(body.get("item_id", 0))
        it = await db.get_flea_item(item_id)
        if not it or it["seller_id"] != user["id"]:
            return web.json_response({"error": "Объявление не найдено"}, status=404)
        days = 7 if kind == "flea_7d" else 3
        amount = prices["flea_7d"] if days == 7 else prices["flea_3d"]
        title = f"ТОП барахолки ({days} дн.)"
        desc = f"Закрепление «{it['title'][:60]}» вверху ленты барахолки на {days} дн."
        payload = f"flea_vip:{item_id}:{days}"
    elif kind == "shop_vip_7d":
        shop = await db.get_shop_by_owner(user["id"])
        if not shop or shop["status"] != "approved":
            return web.json_response({"error": "Магазин не найден или не одобрен"}, status=404)
        days = 7
        amount = prices["shop_vip_7d"]
        title = "⭐ VIP-статус магазина (7 дн.)"
        desc = f"Закрепление «{shop['name'][:60]}» в топе выдачи +7 дней доступа."
        payload = f"shop_vip:{shop['id']}:{days}"
    else:
        return web.json_response({"error": "Неизвестный тип оплаты"}, status=400)

    try:
        invoice_url = await bot.create_invoice_link(
            title=title,
            description=desc,
            payload=payload,
            provider_token="",
            currency="XTR",
            prices=[LabeledPrice(label=title, amount=max(1, int(amount)))],
        )
        return web.json_response({"ok": True, "invoice_url": invoice_url, "amount": amount})
    except Exception as e:
        return web.json_response({"error": f"Не удалось создать счёт Stars: {e}"}, status=500)


# ==========================================
# МОИ ЗАКАЗЫ (ПОКУПАТЕЛЬ)
# ==========================================
async def api_orders_my(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    orders = [dict(o) for o in await db.get_buyer_orders(user["id"], limit=30)]
    return web.json_response({"orders": orders})


async def api_orders_repeat(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    order_id = int(body.get("order_id", 0))
    order = await db.get_order(order_id)
    if not order or order["buyer_id"] != user["id"]:
        return web.json_response({"error": "not_found"}, status=404)
    try:
        parsed = json.loads(order["items_json"] or "[]")
    except Exception:
        parsed = []
    if not parsed:
        return web.json_response({"error": "Для старых заказов повтор недоступен"}, status=400)

    added = 0
    for it in parsed:
        pid = int(it.get("product_id", 0))
        prod = await db.get_product(pid)
        if prod and prod["in_stock"]:
            await db.add_to_cart(user["id"], prod["shop_id"], pid, it.get("variant") or "", int(it.get("qty") or 1))
            added += 1
    if not added:
        return web.json_response({"error": "Товаров из этого заказа сейчас нет в наличии"}, status=400)
    items = await _get_all_cart_items(user["id"])
    return web.json_response({"ok": True, "added": added, "cart_count": sum(i["qty"] for i in items)})


async def api_orders_buyer_confirm(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    order_id = int(body.get("order_id", 0))
    order = await db.get_order(order_id)
    if not order or order["buyer_id"] != user["id"] or order["status"] not in ("accepted", "completed") or order["buyer_confirmed"]:
        return web.json_response({"error": "Недоступно для подтверждения"}, status=400)
    updated = await db.confirm_order_party(order_id, "buyer")
    bot: Bot = request.app["bot"]
    if updated["status"] == "completed":
        for uid in await db.get_shop_notify_ids(order["shop_id"]):
            try:
                await bot.send_message(uid, f"🎉 <b>Сделка #{order_id} ({order['total_price']} ₽) завершена и добавлена в статистику!</b>")
            except Exception:
                pass
    else:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📦 Подтвердить выдачу товара", callback_data=f"ord_s_done:{order_id}")
        ]])
        for uid in await db.get_shop_notify_ids(order["shop_id"]):
            try:
                await bot.send_message(uid, f"✅ Покупатель подтвердил получение заказа #{order_id}. Подтвердите выдачу:", reply_markup=kb)
            except Exception:
                pass
    return web.json_response({"ok": True, "status": updated["status"]})


async def api_orders_rate(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    order_id = int(body.get("order_id", 0))
    rating = max(1, min(5, int(body.get("rating", 5))))
    text = (body.get("text") or "").strip()
    order = await db.get_order(order_id)
    if not order or order["buyer_id"] != user["id"] or order["rated"]:
        return web.json_response({"error": "Оценка уже поставлена или недоступна"}, status=400)
    name = f"@{user['username']}" if user.get("username") else (user.get("first_name") or "Покупатель")
    await db.add_review(order["shop_id"], order_id, user["id"], name, rating, text)
    return web.json_response({"ok": True})


async def api_favorites_get(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shops = [enrich_shop(s) for s in await db.get_user_favorite_shops(user["id"])]
    prods = []
    for p in await db.get_user_favorite_products(user["id"]):
        d = dict(p)
        d["variants_list"] = parse_variants(d.get("variants"))
        prods.append(d)
    return web.json_response({"shops": shops, "products": prods})


async def api_favorites_toggle(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    item_type = body.get("item_type")
    item_id = int(body.get("item_id", 0))
    if item_type not in ("shop", "product"):
        return web.json_response({"error": "bad_type"}, status=400)
    added = await db.toggle_favorite(user["id"], item_type, item_id)
    return web.json_response({"ok": True, "added": added})


async def api_want(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    if not is_admin_user(request, user):
        cd = await db.check_want_cooldown(uid, cooldown_sec=3600)
        if cd > 0:
            mins = max(1, cd // 60)
            return web.json_response({"error": f"Антиспам: следующий запрос можно отправить через {mins} мин."}, status=429)

    body = await request.json()
    q = (body.get("query") or "").strip()
    req_type = "wholesale" if body.get("type") == "wholesale" else "retail"
    if len(q) < 3:
        return web.json_response({"error": "Опишите запрос чуть подробнее"}, status=400)

    city_disp, city_norm = await db.get_user_city(uid)
    if req_type == "retail":
        if not city_norm:
            return web.json_response({"error": "Сначала выберите ваш город"}, status=400)
        shops = await db.get_active_shops(city_norm, shop_type="retail")
    else:
        shops = await db.get_active_shops("", shop_type="wholesale")

    if not shops:
        msg = "Оптовых поставщиков пока нет" if req_type == "wholesale" else "В этом городе пока нет открытых магазинов"
        return web.json_response({"error": msg}, status=400)

    uname = f"@{user['username']}" if user.get("username") else (user.get("first_name") or str(uid))
    req_id = await db.create_want_request(uid, uname, city_disp or "РФ", q, req_type=req_type)
    await db.touch_user_want(uid)

    bot: Bot = request.app["bot"]
    sent = 0
    for s in shops:
        btn_txt = "📦 Предложить опт (ответить)" if req_type == "wholesale" else "✅ Есть в наличии (ответить)"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text=btn_txt, callback_data=f"want_reply:{req_id}:{s['id']}")
        ]])
        if req_type == "wholesale":
            msg_text = (
                f"📦 <b>ОПТОВЫЙ ТЕНДЕР #{req_id} ({html.escape(city_disp or 'РФ')})!</b>\n"
                f"👤 Заказчик: {html.escape(uname)}\n\n"
                f"🔎 Запрос: <b>{html.escape(q)}</b>\n\nОтправьте оптовое предложение от «{html.escape(s['name'])}»:"
            )
        else:
            msg_text = (
                f"📣 <b>Покупатель из г. {html.escape(city_disp)} ищет товар (запрос #{req_id})!</b>\n\n"
                f"🔎 Ищет: <b>{html.escape(q)}</b>\n\nЕсли товар есть в «{html.escape(s['name'])}», нажмите кнопку ниже:"
            )
        delivered = False
        for notify_uid in await db.get_shop_notify_ids(s["id"]):
            try:
                await bot.send_message(notify_uid, msg_text, reply_markup=kb)
                delivered = True
            except Exception:
                pass
        if delivered:
            sent += 1
    return web.json_response({"ok": True, "sent_shops": sent, "city": city_disp or "РФ"})


# ==========================================
# СТАТИСТИКА (24Ч) И РЕФЕРАЛЫ
# ==========================================
async def api_stats24h(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    city_disp, city_norm = await db.get_user_city(user["id"])
    total_orders, total_rev, rows = await db.get_sales_stats_24h(city_norm)
    return web.json_response({
        "scope": f"г. {city_disp}" if city_disp else "Вся Россия",
        "users_count": await db.get_users_count(),
        "total_orders": total_orders,
        "total_revenue": total_rev,
        "shops": [dict(r) for r in rows[:20]],
    })


async def api_referrals(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    bot_username = await get_bot_username(request)
    return web.json_response({
        "link": f"https://t.me/{bot_username}?start=ref_{uid}",
        "users_invited": await db.get_referral_count(uid),
        "shops_invited": await db.get_referred_shops_count(uid),
        "top": [dict(r) for r in await db.get_top_referrers(5)],
    })


# ==========================================
# БАРАХОЛКА + ЖАЛОБЫ
# ==========================================
async def api_flea(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    cat = request.query.get("category", "all")
    _, city_norm = await db.get_user_city(user["id"])
    now = int(time.time())
    items = []
    for i in await db.get_flea_items(cat, city_norm, limit=60):
        d = dict(i)
        d["is_vip"] = (d.get("vip_until") or 0) > now
        items.append(d)
    return web.json_response({"items": items})


async def api_flea_my(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    now = int(time.time())
    items = []
    for i in await db.get_user_flea_items(user["id"]):
        d = dict(i)
        d["is_vip"] = (d.get("vip_until") or 0) > now
        items.append(d)
    return web.json_response({"items": items})


async def api_flea_add(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err

    photo_id = None
    if request.content_type.startswith("multipart/"):
        reader = await request.multipart()
        fields = {}
        async for part in reader:
            if part.name == "photo":
                raw = await part.read(decode=False)
                if raw:
                    photo_id = save_uploaded_image(raw, part.filename or "flea.jpg")
            else:
                fields[part.name] = (await part.text()).strip()
    else:
        fields = await request.json()

    city = (fields.get("city") or "").strip()
    title = (fields.get("title") or "").strip()
    description = (fields.get("description") or "").strip()
    category = fields.get("category") or "device"
    delivery = fields.get("delivery") or ""
    contact = (fields.get("contact") or "").strip() or (f"@{user['username']}" if user.get("username") else "")
    price_raw = str(fields.get("price") or "").strip()

    if len(city) < 2 or not title or not price_raw.isdigit() or not contact:
        return web.json_response({"error": "Заполните город, название, цену (числом) и контакт"}, status=400)

    item_id = await db.add_flea_item(
        user["id"], user.get("username") or "", contact, city, delivery,
        category, title, description or "Без описания", int(price_raw), photo_id,
    )
    return web.json_response({"ok": True, "id": item_id})


async def api_flea_delete(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    item_id = int(body.get("id", 0))
    it = await db.get_flea_item(item_id)
    if not it:
        return web.json_response({"error": "not_found"}, status=404)
    if it["seller_id"] != user["id"] and not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    await db.delete_flea_item(item_id)
    return web.json_response({"ok": True})


async def api_flea_report(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    item_id = int(body.get("id", 0))
    reason = (body.get("reason") or "").strip() or "Нарушение правил / неактуально"
    it = await db.get_flea_item(item_id)
    if not it:
        return web.json_response({"error": "Объявление не найдено"}, status=404)
    await db.add_flea_report(item_id, user["id"], reason)
    bot: Bot = request.app["bot"]
    try:
        await bot.send_message(
            request.app["admin_id"],
            f"🚩 <b>Жалоба на объявление барахолки #{item_id}!</b>\n"
            f"📌 {html.escape(it['title'])} — {it['price']} ₽ ({html.escape(it['city'])})\n"
            f"👤 Автор ID: <code>{it['seller_id']}</code>\n"
            f"💬 Причина: {html.escape(reason)}\n\nОткройте Админ-панель → 🛡 Модерация.",
        )
    except Exception:
        pass
    return web.json_response({"ok": True})


async def api_flea_boost_request(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    item_id = int(body.get("id", 0))
    days = 7 if int(body.get("days", 3)) >= 7 else 3
    it = await db.get_flea_item(item_id)
    if not it or it["seller_id"] != user["id"]:
        return web.json_response({"error": "not_found"}, status=404)

    bot: Bot = request.app["bot"]
    uname = f"@{user['username']}" if user.get("username") else str(user["id"])
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="⚡ Поднять на 3 дн.", callback_data=f"adm_flea_vip:{item_id}:3"),
        InlineKeyboardButton(text="⚡ Поднять на 7 дн.", callback_data=f"adm_flea_vip:{item_id}:7"),
    ]])
    try:
        await bot.send_message(
            request.app["admin_id"],
            f"⚡ <b>Запрос на поднятие объявления в ТОП барахолки ({days} дн.)!</b>\n\n"
            f"📌 <b>{html.escape(it['title'])}</b> — {it['price']} ₽ ({html.escape(it['city'])})\n"
            f"👤 Продавец: {html.escape(uname)} (ID: <code>{user['id']}</code>)",
            reply_markup=kb,
        )
    except Exception:
        pass
    return web.json_response({"ok": True, "payment_details": await db.get_setting("payment_details", "")})


# ==========================================
# КАБИНЕТ ПРОДАВЦА (+ МОЙСКЛАД)
# ==========================================
async def api_seller_me(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"shop": None})

    await db.ensure_default_categories(shop["id"])
    cats = await db.get_categories(shop["id"])
    cat_blocks = []
    for c in cats:
        prods = [dict(p) for p in await db.get_products(c["id"], only_in_stock=False)]
        cat_blocks.append({"id": c["id"], "name": c["name"], "products": prods})

    stats = await db.get_shop_personal_stats(shop["id"])
    demand = [dict(d) for d in await db.get_city_demand(shop["city_norm"], days=7, limit=12)]
    staff = await db.get_shop_staff(shop["id"])
    promos = [dict(pr) for pr in await db.get_shop_promocodes(shop["id"])]
    orders = [dict(o) for o in await db.get_shop_orders(shop["id"], limit=40)]
    tariff = await db.get_city_tariff(shop["city_norm"])
    req_text = await db.get_setting("payment_details", "")
    bot_username = await get_bot_username(request)

    shop_d = enrich_shop(shop)
    shop_d["time_left_text"] = format_time_left(shop["expires_at"])
    shop_d["share_url"] = f"https://t.me/{bot_username}?start=shop_{shop['id']}" if bot_username else ""
    return web.json_response({
        "shop": shop_d,
        "categories": cat_blocks,
        "stats": stats,
        "demand": demand,
        "staff": staff,
        "promocodes": promos,
        "orders": orders,
        "tariff": dict(tariff) if tariff else None,
        "payment_details": req_text,
        "stars_prices": await get_stars_prices(),
    })


async def api_seller_moysklad_sync(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    token = (body.get("token") or "").strip()
    if token:
        await db.update_shop_field(shop["id"], "moysklad_token", token)
    else:
        token = (shop["moysklad_token"] or "").strip()
    if not token:
        return web.json_response({"error": "Введите API-токен МойСклад"}, status=400)
    added, updated, err_msg = await sync_shop_moysklad(shop["id"], token)
    if err_msg:
        return web.json_response({"error": err_msg}, status=400)
    return web.json_response({"ok": True, "added": added, "updated": updated})


async def api_seller_export(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)

    rows = await db.get_shop_all_products_with_cat(shop["id"])
    wb = Workbook()
    ws = wb.active
    ws.title = "Прайс"
    is_opt = (shop["shop_type"] or "retail") == "wholesale"
    if is_opt:
        ws.append(["Категория", "Название", "Вкусы/цвета", "Цена 1", "Цена 2", "Цена 3"])
        for r in rows:
            cat_clean = re.sub(r"^[^\wА-Яа-яЁё]+", "", r["category_name"] or "").strip()
            ws.append([cat_clean, r["name"], r["variants"] or "", r["price"], r["price_tier2"] or 0, r["price_tier3"] or 0])
    else:
        ws.append(["Категория", "Название", "Вкусы/цвета", "Цена", "Старая цена"])
        for r in rows:
            cat_clean = re.sub(r"^[^\wА-Яа-яЁё]+", "", r["category_name"] or "").strip()
            ws.append([cat_clean, r["name"], r["variants"] or "", r["price"], r["old_price"] or 0])

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    bot: Bot = request.app["bot"]
    try:
        await bot.send_document(
            user["id"],
            BufferedInputFile(buf.getvalue(), filename=f"price_shop_{shop['id']}.xlsx"),
            caption=f"📤 <b>Прайс-лист «{html.escape(shop['name'])}»</b> ({len(rows)} поз.)\n"
                    f"Отредактируйте цены в Excel и загрузите обратно через «Умный импорт» без дубликатов.",
        )
    except Exception as e:
        return web.json_response({"error": f"Не удалось отправить файл в чат: {e}"}, status=500)
    return web.json_response({"ok": True, "count": len(rows)})


async def api_seller_order_action(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    order_id = int(body.get("order_id", 0))
    action = body.get("action", "")
    order = await db.get_order(order_id)
    if not order or order["shop_id"] != shop["id"]:
        return web.json_response({"error": "not_found"}, status=404)

    bot: Bot = request.app["bot"]
    owner_uname = (shop["owner_username"] or "").strip().lstrip("@")
    seller_url = f"https://t.me/{owner_uname}" if (owner_uname and not owner_uname.isdigit() and " " not in owner_uname) else ""
    seller_contact_html = f"@{html.escape(owner_uname)}" if seller_url else f"<a href='tg://user?id={shop['owner_id']}'>Написать в Telegram</a>"

    if action == "accept" and order["status"] == "new":
        await db.update_order_status(order_id, "accepted")
        buyer_rows = [[InlineKeyboardButton(text="✅ Подтвердить получение товара", callback_data=f"ord_b_done:{order_id}")]]
        if seller_url:
            buyer_rows.append([InlineKeyboardButton(text="💬 Написать продавцу", url=seller_url)])
        try:
            await bot.send_message(
                order["buyer_id"],
                f"✅ <b>Заявка #{order_id} подтверждена!</b>\n"
                f"Магазин «{html.escape(shop['name'])}» (г. {html.escape(shop['city'])}) ждёт вас.\n"
                f"👤 Продавец: {seller_contact_html}\n📍 {html.escape(shop['address'])}\n🕒 {html.escape(shop['work_hours'])}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buyer_rows),
            )
        except Exception:
            pass
    elif action == "decline" and order["status"] == "new":
        await db.update_order_status(order_id, "declined")
        try:
            await bot.send_message(order["buyer_id"], f"❌ Магазин «{html.escape(shop['name'])}» отклонил заявку #{order_id}.")
        except Exception:
            pass
    elif action == "handover" and order["status"] in ("accepted", "completed") and not order["seller_confirmed"]:
        updated = await db.confirm_order_party(order_id, "seller")
        if updated["status"] == "completed":
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=f"{i}⭐", callback_data=f"rate_pick:{order_id}:{i}") for i in range(1, 6)
            ]])
            try:
                await bot.send_message(
                    order["buyer_id"],
                    f"🎉 <b>Сделка #{order_id} в «{html.escape(shop['name'])}» завершена!</b>\nОцените магазин:",
                    reply_markup=kb,
                )
            except Exception:
                pass
        else:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Подтвердить получение товара", callback_data=f"ord_b_done:{order_id}")
            ]])
            try:
                await bot.send_message(
                    order["buyer_id"],
                    f"📦 Продавец «{html.escape(shop['name'])}» подтвердил выдачу заказа #{order_id}. Подтвердите получение:",
                    reply_markup=kb,
                )
            except Exception:
                pass
    else:
        return web.json_response({"error": "Действие недоступно для текущего статуса"}, status=400)
    return web.json_response({"ok": True})


async def api_seller_restock(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    await db.touch_shop_restock(shop["id"])

    bot: Bot = request.app["bot"]
    webapp_url = request.app.get("webapp_url", "")
    msg_sub = (
        f"🚚 <b>Свежий завоз в «{html.escape(shop['name'])}»!</b>\n"
        f"🏙 {html.escape(shop['city'])} • {html.escape(shop['address'])}\n"
        f"Ассортимент только что обновился — успей забрать нужные вкусы!"
    )
    await notify_shop_subscribers(bot, shop, msg_sub, webapp_url=webapp_url)

    if await db.get_setting("autopost_restock", "1") == "1":
        await send_autopost(bot, msg_sub, webapp_url=webapp_url, shop_id=shop["id"])

    subs_cnt = await db.get_shop_subscribers_count(shop["id"])
    return web.json_response({"ok": True, "notified": subs_cnt})


async def api_seller_promo_add(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    code = (body.get("code") or "").strip().upper()
    pct_raw = str(body.get("discount_percent") or "").strip()
    if len(code) < 2 or not pct_raw.isdigit() or not (1 <= int(pct_raw) <= 90):
        return web.json_response({"error": "Укажите код (от 2 символов) и скидку от 1 до 90%"}, status=400)
    await db.add_promocode(shop["id"], code, int(pct_raw))
    return web.json_response({"ok": True})


async def api_seller_promo_delete(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    await db.delete_promocode(shop["id"], int(body.get("promo_id", 0)))
    return web.json_response({"ok": True})


async def api_seller_apply(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    shop_type = "wholesale" if body.get("shop_type") == "wholesale" else "retail"
    city = (body.get("city") or "").strip()
    name = (body.get("name") or "").strip()
    address = (body.get("address") or "").strip()
    work_hours = (body.get("work_hours") or "").strip()
    min_order = (body.get("min_order") or "").strip() if shop_type == "wholesale" else ""
    if len(city) < 2 or not name or not address or not work_hours:
        return web.json_response({"error": "Заполните все обязательные поля"}, status=400)

    u = await db.get_user(user["id"])
    ref_by = u["referred_by"] if u else 0
    username = f"@{user['username']}" if user.get("username") else str(user["id"])
    shop_id = await db.create_shop_request(
        user["id"], username, city, name, address, work_hours,
        referred_by=ref_by, shop_type=shop_type, min_order=min_order,
    )

    bot: Bot = request.app["bot"]
    adm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Одобрить (дать 24ч)", callback_data=f"adm_app:{shop_id}")],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"adm_rej:{shop_id}")],
    ])
    type_label = "📦 ОПТОВЫЙ ПОСТАВЩИК" if shop_type == "wholesale" else "🏪 РОЗНИЧНЫЙ МАГАЗИН"
    min_line = f"\n💼 Мин. заказ: {html.escape(min_order)}" if min_order else ""
    try:
        await bot.send_message(
            request.app["admin_id"],
            f"📩 <b>Новая заявка ({type_label})!</b>\n\n"
            f"🏙 Город: <b>{html.escape(city)}</b>\n"
            f"🏪 {html.escape(name)}\n📍 {html.escape(address)}\n🕒 {html.escape(work_hours)}{min_line}\n"
            f"👤 {username} (ID: <code>{user['id']}</code>)",
            reply_markup=adm_kb,
        )
    except Exception:
        pass
    return web.json_response({"ok": True, "shop_id": shop_id})


async def api_seller_update(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    for field in ("work_hours", "delivery", "map_url", "shop_type", "min_order", "tier1_min", "tier2_min", "tier3_min", "tz_offset", "loyalty_target", "loyalty_discount", "moysklad_token"):
        if field in body:
            val = body[field]
            if field == "map_url":
                val = str(val or "").strip()
                if val and not is_valid_url(val):
                    return web.json_response({"error": "Ссылка на карту должна начинаться с https://"}, status=400)
            await db.update_shop_field(shop["id"], field, val)
    if "lat" in body and "lon" in body:
        try:
            await db.update_shop_geo(shop["id"], float(body["lat"]), float(body["lon"]))
        except ValueError:
            return web.json_response({"error": "Неверные координаты"}, status=400)
    return web.json_response({"ok": True})


async def api_seller_verify(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)

    reader = await request.multipart()
    raw = b""
    fname = "verify.jpg"
    async for part in reader:
        if part.name == "photo":
            raw = await part.read(decode=False)
            fname = part.filename or "verify.jpg"
    if not raw:
        return web.json_response({"error": "Прикрепите фото вывески, склада или витрины"}, status=400)

    bot: Bot = request.app["bot"]
    adm_kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Одобрить значок", callback_data=f"adm_ver_ok:{shop['id']}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"adm_ver_no:{shop['id']}"),
    ]])
    type_tag = "[ОПТ]" if shop["shop_type"] == "wholesale" else "[РОЗНИЦА]"
    try:
        await bot.send_photo(
            request.app["admin_id"],
            photo=BufferedInputFile(raw, filename=fname),
            caption=(
                f"🛡 <b>Запрос на верификацию {type_tag}!</b>\n"
                f"🏪 {html.escape(shop['name'])} ({html.escape(shop['city'])})\n"
                f"📍 {html.escape(shop['address'])}\n"
                f"👤 {html.escape(shop['owner_username'])}"
            ),
            reply_markup=adm_kb,
        )
    except Exception as e:
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"ok": True})


async def api_seller_pay(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    req_id = await db.create_payment_request(shop["id"], user["id"])
    if req_id is None:
        return web.json_response({"error": "Заявка на проверку оплаты уже отправлена"}, status=400)

    bot: Bot = request.app["bot"]
    adm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить оплату (+30 дн.)", callback_data=f"adm_pay_ok:{req_id}")],
        [InlineKeyboardButton(text="❌ Отклонить оплату", callback_data=f"adm_pay_no:{req_id}")],
    ])
    type_tag = "[ОПТ]" if shop["shop_type"] == "wholesale" else "[РОЗНИЦА]"
    try:
        await bot.send_message(
            request.app["admin_id"],
            f"💰 <b>Продавец отметил подписку как оплаченную {type_tag}!</b>\n\n"
            f"🏪 Магазин: <b>{html.escape(shop['name'])}</b> ({html.escape(shop['city'])})\n"
            f"👤 Продавец: {html.escape(shop['owner_username'])} (ID: <code>{shop['owner_id']}</code>)",
            reply_markup=adm_kb,
        )
    except Exception:
        pass
    return web.json_response({"ok": True, "req_id": req_id})


async def api_seller_product_add(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)

    photo_id = None
    if request.content_type.startswith("multipart/"):
        reader = await request.multipart()
        fields = {}
        async for part in reader:
            if part.name == "photo":
                raw = await part.read(decode=False)
                if raw:
                    photo_id = save_uploaded_image(raw, part.filename or "prod.jpg")
            else:
                fields[part.name] = (await part.text()).strip()
    else:
        fields = await request.json()

    cat_id = int(fields.get("category_id") or 0)
    name = (fields.get("name") or "").strip()
    description = (fields.get("description") or "").strip()
    variants = (fields.get("variants") or "").strip()
    price_raw = str(fields.get("price") or "").strip()
    old_raw = str(fields.get("old_price") or "0").strip()
    t2_raw = str(fields.get("price_tier2") or "0").strip()
    t3_raw = str(fields.get("price_tier3") or "0").strip()
    if not cat_id or not name or not price_raw.isdigit():
        return web.json_response({"error": "Укажите категорию, название и цену"}, status=400)

    price_val = int(price_raw)
    old_val = int(old_raw) if old_raw.isdigit() else 0
    t2_val = int(t2_raw) if t2_raw.isdigit() else 0
    t3_val = int(t3_raw) if t3_raw.isdigit() else 0
    await db.add_product(shop["id"], cat_id, name, description, price_val, photo_id, variants, old_val, t2_val, t3_val)

    if old_val > price_val:
        bot: Bot = request.app["bot"]
        webapp_url = request.app.get("webapp_url", "")
        sale_msg = (
            f"🔥 <b>Горячая акция в «{html.escape(shop['name'])}» ({html.escape(shop['city'])})!</b>\n\n"
            f"💨 <b>{html.escape(name)}</b>\n"
            f"💰 Цена: <b>{price_val} ₽</b> <s>{old_val} ₽</s>"
        )
        await notify_shop_subscribers(bot, shop, sale_msg, webapp_url=webapp_url)
        if await db.get_setting("autopost_discounts", "1") == "1":
            await send_autopost(bot, sale_msg, webapp_url=webapp_url, shop_id=shop["id"])

    return web.json_response({"ok": True})


async def api_seller_product_update(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    prod_id = int(body.get("product_id", 0))
    prod = await db.get_product(prod_id)
    if not prod or prod["shop_id"] != shop["id"]:
        return web.json_response({"error": "not_found"}, status=404)

    for f in ("name", "description", "variants"):
        if f in body:
            await db.update_product_field(prod_id, f, str(body[f] or "").strip())
    for f in ("price", "old_price", "price_tier2", "price_tier3"):
        if f in body and str(body[f]).strip().isdigit():
            await db.update_product_field(prod_id, f, int(str(body[f]).strip()))
    return web.json_response({"ok": True})


async def api_seller_product_toggle(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    prod_id = int(body.get("product_id", 0))
    prod = await db.get_product(prod_id)
    if not prod or prod["shop_id"] != shop["id"]:
        return web.json_response({"error": "not_found"}, status=404)

    new_stock = await db.toggle_product_stock(prod_id)
    if new_stock == 1:
        bot: Bot = request.app["bot"]
        fav_users = await db.get_product_favorite_users(prod_id)
        for uid in fav_users:
            try:
                await bot.send_message(
                    uid,
                    f"🔔 <b>Товар из вашего избранного снова в наличии!</b>\n"
                    f"💨 {html.escape(prod['name'])} — <b>{prod['price']} ₽</b>\n"
                    f"🏪 {html.escape(shop['name'])} ({html.escape(shop['city'])})",
                )
            except Exception:
                pass
    return web.json_response({"ok": True, "in_stock": new_stock})


async def api_seller_product_delete(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    prod_id = int(body.get("product_id", 0))
    prod = await db.get_product(prod_id)
    if not prod or prod["shop_id"] != shop["id"]:
        return web.json_response({"error": "not_found"}, status=404)
    await db.delete_product(prod_id)
    return web.json_response({"ok": True})


async def api_seller_import(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)

    reader = await request.multipart()
    raw = b""
    fname = ""
    mode = "update"
    async for part in reader:
        if part.name == "file":
            raw = await part.read(decode=False)
            fname = (part.filename or "").lower()
        elif part.name == "mode":
            val = (await part.text()).strip()
            if val in ("update", "add"):
                mode = val
    if not raw or not (fname.endswith(".xlsx") or fname.endswith(".csv")):
        return web.json_response({"error": "Нужен файл .xlsx или .csv"}, status=400)

    try:
        raw_rows = []
        if fname.endswith(".xlsx"):
            wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                raw_rows.append([str(c).strip() if c is not None else "" for c in row])
        else:
            raw_text = raw.decode("utf-8-sig", errors="ignore")
            lines = raw_text.splitlines()
            delim = ";" if lines and ";" in lines[0] else ","
            for row in csv.reader(io.StringIO(raw_text), delimiter=delim):
                raw_rows.append([c.strip() for c in row])

        is_opt = (shop["shop_type"] or "retail") == "wholesale"
        parsed = []
        for idx, r in enumerate(raw_rows):
            if len(r) < 4:
                continue
            if idx == 0 and any(w in r[0].lower() for w in ("катег", "category")):
                continue
            cat_name, name, variants = r[0], r[1], r[2]
            price_str = re.sub(r"[^\d]", "", r[3])
            if not name or not price_str.isdigit():
                continue
            if is_opt:
                t2_str = re.sub(r"[^\d]", "", r[4]) if len(r) > 4 else ""
                t3_str = re.sub(r"[^\d]", "", r[5]) if len(r) > 5 else ""
                parsed.append((
                    cat_name, name, variants, int(price_str), 0,
                    int(t2_str) if t2_str.isdigit() else 0,
                    int(t3_str) if t3_str.isdigit() else 0,
                ))
            else:
                old_str = re.sub(r"[^\d]", "", r[4]) if len(r) > 4 else ""
                parsed.append((cat_name, name, variants, int(price_str), int(old_str) if old_str.isdigit() else 0))

        if not parsed:
            return web.json_response({"error": "В файле не найдено корректных строк товаров"}, status=400)
        added, updated = await db.bulk_add_products(shop["id"], parsed, mode=mode)
        return web.json_response({"ok": True, "added": added, "updated": updated})
    except Exception as e:
        return web.json_response({"error": f"Ошибка чтения файла: {e}"}, status=400)


async def api_seller_staff_add(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    uid_raw = str(body.get("user_id") or "").strip()
    if not uid_raw.isdigit():
        return web.json_response({"error": "Введите числовой Telegram ID"}, status=400)
    await db.add_shop_staff(shop["id"], int(uid_raw))
    return web.json_response({"ok": True})


async def api_seller_staff_remove(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    shop = await db.get_shop_by_owner(user["id"])
    if not shop:
        return web.json_response({"error": "no_shop"}, status=404)
    body = await request.json()
    await db.remove_shop_staff(shop["id"], int(body.get("user_id", 0)))
    return web.json_response({"ok": True})


# ==========================================
# АДМИН-ПАНЕЛЬ (+ UTM, ЖАЛОБЫ, ЧЁРНЫЙ СПИСОК)
# ==========================================
async def api_admin_overview(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    pending = [enrich_shop(s) for s in await db.get_pending_shops()]
    payments = [dict(r) for r in await db.get_pending_payment_requests()]
    all_shops = []
    for s in await db.get_all_approved_shops():
        d = enrich_shop(s)
        d["time_left_text"] = format_time_left(s["expires_at"])
        d["is_active"] = s["expires_at"] > int(time.time())
        all_shops.append(d)
    tariffs = [dict(t) for t in await db.get_all_city_tariffs()]
    banners = [dict(b) for b in await db.get_active_banners()]
    requisites = await db.get_setting("payment_details", "")
    autopost = {
        "channel": await db.get_setting("autopost_channel", ""),
        "restock": await db.get_setting("autopost_restock", "1") == "1",
        "discounts": await db.get_setting("autopost_discounts", "1") == "1",
        "flea": await db.get_setting("autopost_flea", "1") == "1",
    }
    utm_stats = [dict(u) for u in await db.get_utm_analytics()]
    flea_reports = [dict(r) for r in await db.get_open_flea_reports(limit=30)]
    chat_reports = await db.get_open_chat_reports(limit=30)
    banned_users = [dict(b) for b in await db.get_banned_users()]
    return web.json_response({
        "bot_username": await get_bot_username(request),
        "users_count": await db.get_users_count(),
        "active_shops_count": sum(1 for s in all_shops if s["is_active"]),
        "pending_shops": pending,
        "payment_requests": payments,
        "shops": all_shops,
        "tariffs": tariffs,
        "banners": banners,
        "requisites": requisites,
        "autopost": autopost,
        "stars_prices": await get_stars_prices(),
        "utm_stats": utm_stats,
        "flea_reports": flea_reports,
        "chat_reports": chat_reports,
        "banned_users": banned_users,
    })


async def api_admin_ban(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    uid_raw = str(body.get("user_id") or "").strip()
    banned = 1 if body.get("banned") else 0
    if not uid_raw.isdigit():
        return web.json_response({"error": "Введите числовой Telegram ID"}, status=400)
    uid = int(uid_raw)
    if uid == int(request.app["admin_id"]):
        return web.json_response({"error": "Нельзя заблокировать администратора"}, status=400)
    await db.set_user_banned(uid, banned)
    return web.json_response({"ok": True})


async def api_admin_report_resolve(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    report_id = int(body.get("report_id", 0))
    delete_item = bool(body.get("delete_item", False))
    await db.resolve_flea_report(report_id, delete_item=delete_item)
    return web.json_response({"ok": True})


async def api_admin_autopost_save(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    await db.set_setting("autopost_channel", (body.get("channel") or "").strip())
    await db.set_setting("autopost_restock", "1" if body.get("restock") else "0")
    await db.set_setting("autopost_discounts", "1" if body.get("discounts") else "0")
    await db.set_setting("autopost_flea", "1" if body.get("flea") else "0")
    if body.get("test"):
        ok = await send_autopost(
            request.app["bot"],
            "📡 <b>VapeРадар подключён к этому каналу!</b>\nТеперь сюда будут автоматически приходить свежие завозы, горячие скидки и ТОП-объявления.",
            webapp_url=request.app.get("webapp_url", ""),
        )
        if not ok:
            return web.json_response({"error": "Не удалось отправить тест. Добавьте бота админом в канал!"}, status=400)
    return web.json_response({"ok": True})


async def api_admin_stars_save(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    for key, setting_key in (("flea_3d", "stars_flea_3d"), ("flea_7d", "stars_flea_7d"), ("shop_vip_7d", "stars_shop_vip_7d")):
        val = str(body.get(key) or "").strip()
        if val.isdigit() and int(val) >= 1:
            await db.set_setting(setting_key, val)
    return web.json_response({"ok": True})


async def api_admin_banner_add(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    image_id = ""
    if request.content_type.startswith("multipart/"):
        reader = await request.multipart()
        fields = {}
        async for part in reader:
            if part.name == "photo":
                raw = await part.read(decode=False)
                if raw:
                    image_id = save_uploaded_image(raw, part.filename or "banner.jpg")
            else:
                fields[part.name] = (await part.text()).strip()
    else:
        fields = await request.json()

    title = (fields.get("title") or "").strip()
    subtitle = (fields.get("subtitle") or "").strip()
    link_url = (fields.get("link_url") or "").strip()
    shop_id_raw = str(fields.get("shop_id") or "0").strip()
    shop_id = int(shop_id_raw) if shop_id_raw.isdigit() else 0
    if not title:
        return web.json_response({"error": "Введите заголовок баннера"}, status=400)
    if link_url and not is_valid_url(link_url):
        return web.json_response({"error": "Ссылка должна начинаться с https://"}, status=400)
    bid = await db.add_banner(title, subtitle, image_id, link_url, shop_id)
    return web.json_response({"ok": True, "id": bid})


async def api_admin_banner_delete(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    await db.delete_banner(int(body.get("id", 0)))
    return web.json_response({"ok": True})


async def api_admin_flea_boost(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    item_id = int(body.get("id", 0))
    days = int(body.get("days", 7))
    await db.boost_flea_item(item_id, days)
    it = await db.get_flea_item(item_id)
    if it and await db.get_setting("autopost_flea", "1") == "1":
        await send_autopost(
            request.app["bot"],
            f"⚡ <b>ТОП-объявление барахолки ({html.escape(it['city'])})!</b>\n\n"
            f"📌 <b>{html.escape(it['title'])}</b> — <b>{it['price']} ₽</b>\n"
            f"💬 {html.escape(it['description'])}\n📞 {html.escape(it['contact_info'])}",
            webapp_url=request.app.get("webapp_url", ""),
        )
    return web.json_response({"ok": True})


async def api_admin_shop_action(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    shop_id = int(body.get("shop_id", 0))
    action = body.get("action", "")
    s = await db.get_shop_by_id(shop_id)
    if not s:
        return web.json_response({"error": "not_found"}, status=404)
    bot: Bot = request.app["bot"]

    if action == "approve":
        await db.approve_shop_24h(shop_id)
        await db.ensure_default_categories(shop_id)
        try:
            await bot.send_message(
                s["owner_id"],
                f"🎉 <b>Ваша заявка на магазин «{html.escape(s['name'])}» (г. {html.escape(s['city'])}) одобрена!</b>\n"
                f"Выдано <b>24 часа</b>. Откройте приложение → Кабинет → Мой магазин.",
            )
        except Exception:
            pass
    elif action == "reject":
        await db.reject_shop(shop_id)
        try:
            await bot.send_message(s["owner_id"], "❌ Ваша заявка на создание магазина отклонена администратором.")
        except Exception:
            pass
    elif action == "vip":
        await db.toggle_shop_vip(shop_id)
    elif action == "verify":
        new_v = 0 if s["is_verified"] else 1
        await db.set_shop_verified(shop_id, new_v)
    elif action in ("ext30", "ext1"):
        days = 30 if action == "ext30" else 1
        new_exp = await db.extend_shop_days(shop_id, days)
        try:
            await bot.send_message(
                s["owner_id"],
                f"✅ <b>Доступ к магазину «{html.escape(s['name'])}» продлён на {days} дн.!</b>\n"
                f"Статус: {format_time_left(new_exp)}",
            )
        except Exception:
            pass
    elif action == "stop":
        await db.disable_shop_access(shop_id)
        try:
            await bot.send_message(s["owner_id"], "⛔️ Доступ к вашему магазину приостановлен администратором.")
        except Exception:
            pass
    elif action == "delete":
        await db.delete_shop(shop_id)
    elif action == "edit":
        for f in ("city", "name", "address", "work_hours", "map_url", "shop_type", "min_order"):
            if f in body:
                await db.update_shop_field(shop_id, f, str(body[f] or "").strip())
    else:
        return web.json_response({"error": "unknown_action"}, status=400)

    return web.json_response({"ok": True})


async def api_admin_payment_action(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    req_id = int(body.get("req_id", 0))
    action = body.get("action", "")
    req = await db.get_payment_request(req_id)
    if not req or req["status"] != "pending":
        return web.json_response({"error": "already_processed"}, status=400)
    bot: Bot = request.app["bot"]

    if action == "approve":
        await db.update_payment_request_status(req_id, "approved")
        new_exp = await db.extend_shop_days(req["shop_id"], 30)
        try:
            await bot.send_message(
                req["owner_id"],
                f"✅ <b>Оплата подписки для «{html.escape(req['shop_name'])}» подтверждена!</b>\n"
                f"Доступ продлён на <b>30 дней</b>.\nСтатус: {format_time_left(new_exp)}",
            )
        except Exception:
            pass
        bonus = await db.grant_shop_referral_bonus(req["shop_id"], 14)
        if bonus:
            ref_uid, ref_shop_name, ref_exp = bonus
            try:
                if ref_shop_name:
                    await bot.send_message(
                        ref_uid,
                        f"🎁 <b>Партнёрский бонус!</b>\n"
                        f"Магазин «{html.escape(req['shop_name'])}» оплатил подписку. "
                        f"Вашему магазину «{html.escape(ref_shop_name)}» начислено <b>+14 дней бесплатно</b>!\n"
                        f"Статус: {format_time_left(ref_exp)}",
                    )
            except Exception:
                pass
    elif action == "reject":
        await db.update_payment_request_status(req_id, "rejected")
        try:
            await bot.send_message(
                req["owner_id"],
                f"❌ Заявка на оплату для «{html.escape(req['shop_name'])}» отклонена. Свяжитесь с администратором.",
            )
        except Exception:
            pass
    else:
        return web.json_response({"error": "unknown_action"}, status=400)
    return web.json_response({"ok": True})


async def api_admin_requisites(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    await db.set_setting("payment_details", (body.get("text") or "").strip())
    return web.json_response({"ok": True})


async def api_admin_tariff_set(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    city = (body.get("city") or "").strip()
    price_raw = str(body.get("price") or "").strip()
    pay_url = (body.get("pay_url") or "").strip()
    if len(city) < 2 or not price_raw.isdigit():
        return web.json_response({"error": "Укажите город и цену числом"}, status=400)
    if pay_url and not is_valid_url(pay_url):
        return web.json_response({"error": "Ссылка должна начинаться с https://"}, status=400)
    await db.set_city_tariff(city, int(price_raw), pay_url)
    return web.json_response({"ok": True})


async def api_admin_tariff_delete(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    await db.delete_city_tariff(body.get("city_norm") or "")
    return web.json_response({"ok": True})


async def api_admin_broadcast(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)

    photo_bytes = None
    photo_name = "bc.jpg"
    if request.content_type.startswith("multipart/"):
        reader = await request.multipart()
        fields = {}
        async for part in reader:
            if part.name == "photo":
                raw = await part.read(decode=False)
                if raw:
                    photo_bytes = raw
                    photo_name = part.filename or "bc.jpg"
            else:
                fields[part.name] = (await part.text()).strip()
    else:
        fields = await request.json()

    target = fields.get("target") or "all"
    city_raw = fields.get("city") or ""
    text = fields.get("text") or ""
    if not text and not photo_bytes:
        return web.json_response({"error": "Введите текст или прикрепите фото"}, status=400)

    _, city_norm = db.normalize_city(city_raw)
    targets = await db.get_broadcast_targets(target, city_norm)
    bot: Bot = request.app["bot"]
    admin_id = request.app["admin_id"]

    async def _run_bc():
        ok, fail = 0, 0
        for uid in targets:
            try:
                if photo_bytes:
                    await bot.send_photo(uid, photo=BufferedInputFile(photo_bytes, filename=photo_name), caption=text)
                else:
                    await bot.send_message(uid, text)
                ok += 1
            except Exception:
                fail += 1
            await asyncio.sleep(0.05)
        try:
            await bot.send_message(admin_id, f"✅ <b>Рассылка завершена!</b>\nДоставлено: <b>{ok}</b>\nОшибок: <b>{fail}</b>")
        except Exception:
            pass

    asyncio.create_task(_run_bc())
    return web.json_response({"ok": True, "count": len(targets)})


async def api_admin_backup(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    if not os.path.exists(db.DB_PATH):
        return web.json_response({"error": "Файл БД не найден"}, status=404)
    bot: Bot = request.app["bot"]
    await bot.send_document(
        request.app["admin_id"],
        FSInputFile(db.DB_PATH, filename="vape_shops_backup.db"),
        caption="💾 <b>Резервная копия базы данных VapeРадар.</b>",
    )
    return web.json_response({"ok": True})


async def api_admin_restore(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    reader = await request.multipart()
    raw = b""
    fname = ""
    async for part in reader:
        if part.name == "file":
            raw = await part.read(decode=False)
            fname = (part.filename or "").lower()
    if not raw or not fname.endswith(".db"):
        return web.json_response({"error": "Нужен файл с расширением .db"}, status=400)
    tmp_path = db.DB_PATH + ".tmp"
    try:
        with open(tmp_path, "wb") as f:
            f.write(raw)
        os.replace(tmp_path, db.DB_PATH)
        await db.init_db()
    except Exception as e:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        return web.json_response({"error": str(e)}, status=500)
    return web.json_response({"ok": True})


# ==========================================
# ЧАТЫ ПО ГОРОДАМ, ЛИЧНЫЕ ЧАТЫ И WEBSOCKET
# ==========================================
_LINK_RE = re.compile(
    r"(https?://|t\.me/|telegram\.me/|tg://|www\.|\b[a-z0-9-]+\.(ru|com|net|org|me|io|shop|store|pro|info|cc|xyz)\b)",
    re.I,
)
_ALLOWED_REACTIONS = {"🔥", "👍", "😂", "❤️"}


def _display_sender_name(user: dict) -> str:
    fname = (user.get("first_name") or "").strip()
    lname = (user.get("last_name") or "").strip()
    full = " ".join(p for p in (fname, lname) if p).strip()
    if full:
        return full
    uname = (user.get("username") or "").strip()
    if uname:
        return f"@{uname}"
    return f"Участник #{user['id']}"


def _check_rate_limit(app: web.Application, user_id: int, sec: float = 1.5) -> bool:
    rl = app.setdefault("chat_rl", {})
    now = time.time()
    last = rl.get(user_id, 0.0)
    if now - last < sec:
        return False
    rl[user_id] = now
    return True


def _get_city_online_count(app: web.Application, city_norm: str) -> int:
    rooms = app.get("ws_city_rooms", {})
    uid_map = app.get("ws_uid_map", {})
    conns = rooms.get(city_norm, set())
    uids = {uid_map[ws] for ws in conns if not ws.closed and ws in uid_map}
    return len(uids)


async def _ws_broadcast_city(app: web.Application, city_norm: str, payload: dict, exclude_uid: int = 0):
    rooms = app.get("ws_city_rooms", {})
    uid_map = app.get("ws_uid_map", {})
    conns = list(rooms.get(city_norm, set()))
    for ws in conns:
        if exclude_uid and uid_map.get(ws) == exclude_uid:
            continue
        try:
            if not ws.closed:
                await ws.send_json(payload)
        except Exception:
            rooms.get(city_norm, set()).discard(ws)


async def _ws_send_to_users(app: web.Application, user_ids: set[int], payload: dict):
    users_map = app.get("ws_users", {})
    for uid in user_ids:
        for ws in list(users_map.get(uid, set())):
            try:
                if not ws.closed:
                    await ws.send_json(payload)
            except Exception:
                users_map.get(uid, set()).discard(ws)


async def ws_chat_handler(request: web.Request):
    init_data = request.query.get("init_data", "")
    user = verify_telegram_init_data(init_data, request.app["bot_token"])
    if not user:
        dev_uid = os.getenv("DEV_USER_ID", "").strip()
        if dev_uid.isdigit():
            user = {"id": int(dev_uid), "username": "dev_user", "first_name": "Test"}
    if not user:
        return web.Response(status=401, text="unauthorized")

    uid = int(user["id"])
    sender_name = _display_sender_name(user)
    ws = web.WebSocketResponse(heartbeat=25.0)
    await ws.prepare(request)

    users_map = request.app.setdefault("ws_users", {})
    city_rooms = request.app.setdefault("ws_city_rooms", {})
    uid_map = request.app.setdefault("ws_uid_map", {})
    users_map.setdefault(uid, set()).add(ws)
    uid_map[ws] = uid

    _, user_city_norm = await db.get_user_city(uid)
    cur_city = (request.query.get("city_norm") or user_city_norm or "all").strip().lower() or "all"
    city_rooms.setdefault(cur_city, set()).add(ws)
    await _ws_broadcast_city(
        request.app, cur_city,
        {"type": "city_online", "city_norm": cur_city, "online": _get_city_online_count(request.app, cur_city)},
    )

    try:
        async for msg in ws:
            if msg.type == aiohttp.WSMsgType.TEXT:
                try:
                    data = json.loads(msg.data)
                    ev_type = data.get("type")
                    if ev_type == "switch_city":
                        new_city = (data.get("city_norm") or "all").strip().lower() or "all"
                        if new_city != cur_city:
                            old_city = cur_city
                            city_rooms.get(old_city, set()).discard(ws)
                            cur_city = new_city
                            city_rooms.setdefault(cur_city, set()).add(ws)
                            await _ws_broadcast_city(
                                request.app, old_city,
                                {"type": "city_online", "city_norm": old_city, "online": _get_city_online_count(request.app, old_city)},
                            )
                            await _ws_broadcast_city(
                                request.app, cur_city,
                                {"type": "city_online", "city_norm": cur_city, "online": _get_city_online_count(request.app, cur_city)},
                            )
                    elif ev_type == "typing":
                        mode = data.get("mode")
                        if mode == "city":
                            c_norm = (data.get("city_norm") or cur_city).strip().lower() or "all"
                            await _ws_broadcast_city(
                                request.app, c_norm,
                                {"type": "typing", "mode": "city", "city_norm": c_norm, "user_id": uid, "name": sender_name},
                                exclude_uid=uid,
                            )
                        elif mode == "direct":
                            chat_id = int(data.get("chat_id") or 0)
                            if chat_id:
                                ch = await db.get_direct_chat(chat_id)
                                if ch and await db.is_user_in_direct_chat(ch, uid):
                                    targets = {int(ch["user_a"]), int(ch["user_b"])}
                                    if ch.get("shop_id"):
                                        targets.update(int(x) for x in await db.get_shop_notify_ids(int(ch["shop_id"])))
                                    targets.discard(uid)
                                    await _ws_send_to_users(
                                        request.app, targets,
                                        {"type": "typing", "mode": "direct", "chat_id": chat_id, "user_id": uid, "name": sender_name},
                                    )
                except Exception:
                    pass
    finally:
        users_map.get(uid, set()).discard(ws)
        city_rooms.get(cur_city, set()).discard(ws)
        uid_map.pop(ws, None)
        await _ws_broadcast_city(
            request.app, cur_city,
            {"type": "city_online", "city_norm": cur_city, "online": _get_city_online_count(request.app, cur_city)},
        )
    return ws


async def api_chats_overview(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    only_city = request.query.get("only_city", "0") == "1"
    city_disp, city_norm = await db.get_user_city(uid)

    active_cities = await db.get_active_cities()
    msg_rooms = await db.get_city_chat_rooms()
    rooms_map: dict[str, dict] = {}
    for c in active_cities:
        cn = c["city_norm"]
        rooms_map[cn] = {"city_norm": cn, "city": c["city"], "msg_cnt": 0}
    for r in msg_rooms:
        cn = r["city_norm"]
        if cn in rooms_map:
            rooms_map[cn]["msg_cnt"] = r["msg_cnt"]
        else:
            rooms_map[cn] = {"city_norm": cn, "city": r["city"], "msg_cnt": r["msg_cnt"]}
    if city_norm and city_norm not in rooms_map:
        rooms_map[city_norm] = {"city_norm": city_norm, "city": city_disp, "msg_cnt": 0}
    if "all" not in rooms_map:
        rooms_map["all"] = {"city_norm": "all", "city": "Вся Россия", "msg_cnt": 0}

    rooms_list = sorted(
        rooms_map.values(),
        key=lambda x: (0 if x["city_norm"] == (city_norm or "all") else 1, -x["msg_cnt"], x["city"]),
    )

    direct_chats = await db.get_user_direct_chats(uid, city_norm=city_norm if (only_city and city_norm) else "")
    for ch in direct_chats:
        if ch["chat_type"] == "support":
            ch["peer_label"] = "👑 Поддержка VapeРадар" if uid != int(request.app["admin_id"]) else f"👤 {ch.get('user_a_fname') or ch.get('user_a_name') or ('ID ' + str(ch['user_a']))}"
        elif ch["chat_type"] == "shop":
            if int(ch["user_a"]) == uid:
                ch["peer_label"] = f"🏪 {ch['title'] or 'Магазин'}"
            else:
                ch["peer_label"] = f"👤 {ch.get('user_a_fname') or ch.get('user_a_name') or ('Покупатель #' + str(ch['user_a']))} • {ch['title']}"
        elif ch["chat_type"] == "flea":
            other = (ch.get("user_b_fname") or ch.get("user_b_name")) if int(ch["user_a"]) == uid else (ch.get("user_a_fname") or ch.get("user_a_name"))
            ch["peer_label"] = f"♻️ {ch['title'] or 'Барахолка'}" + (f" ({other})" if other else "")
        elif ch["chat_type"] == "user":
            if int(ch["user_a"]) == uid:
                other = ch.get("user_b_fname") or ch.get("user_b_name") or ch["title"] or f"Участник #{ch['user_b']}"
            else:
                other = ch.get("user_a_fname") or ch.get("user_a_name") or ch["title"] or f"Участник #{ch['user_a']}"
            ch["peer_label"] = f"👤 {other}"
        else:
            ch["peer_label"] = ch["title"] or "Диалог"

    return web.json_response({
        "city": city_disp or "Вся Россия",
        "city_norm": city_norm or "all",
        "rooms": rooms_list,
        "direct_chats": direct_chats,
        "unread_total": await db.get_total_unread_messages(uid),
    })


async def api_chats_city_get(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    req_city = (request.query.get("city") or "").strip()
    after_id = int(request.query.get("after_id") or 0)
    before_id = int(request.query.get("before_id") or 0)
    limit = 40 if before_id > 0 else 50

    if req_city:
        if req_city.lower() == "all":
            c_disp, c_norm = "Вся Россия", "all"
        else:
            c_disp, c_norm = db.normalize_city(req_city)
    else:
        c_disp, c_norm = await db.get_user_city(uid)
        if not c_norm:
            c_disp, c_norm = "Вся Россия", "all"

    msgs = await db.get_city_messages(c_norm, after_id=after_id, before_id=before_id, limit=limit, viewer_id=uid)
    pin = await db.get_city_pin(c_norm)
    online = max(1, _get_city_online_count(request.app, c_norm))
    return web.json_response({
        "city": c_disp,
        "city_norm": c_norm,
        "messages": msgs,
        "pin": pin,
        "online": online,
        "has_more": len(msgs) >= limit if after_id == 0 else False,
    })


async def api_chats_city_send(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    is_adm = is_admin_user(request, user)

    if not is_adm:
        mute_left = await db.get_user_mute_left(uid)
        if mute_left > 0:
            mins = max(1, (mute_left + 59) // 60)
            hrs = mins // 60
            rem = mins % 60
            t_str = f"{hrs} ч. {rem} мин." if hrs > 0 else f"{mins} мин."
            return web.json_response({"error": f"🔇 Вы не можете писать в чат (мут ещё {t_str})"}, status=403)
        if not _check_rate_limit(request.app, uid, sec=1.5):
            return web.json_response({"error": "Не пишите так быстро (подождите 2 сек.)"}, status=429)

    photo_id = ""
    if request.content_type.startswith("multipart/"):
        reader = await request.multipart()
        fields = {}
        async for part in reader:
            if part.name == "photo":
                raw = await part.read(decode=False)
                if raw:
                    photo_id = save_uploaded_image(raw, part.filename or "chat.jpg")
            else:
                fields[part.name] = (await part.text()).strip()
    else:
        fields = await request.json()

    text = (fields.get("text") or "").strip()
    product_id = int(fields.get("product_id") or 0)
    reply_to_id = int(fields.get("reply_to_id") or 0)

    if not text and not photo_id and not product_id:
        return web.json_response({"error": "Введите сообщение или прикрепите фото/товар"}, status=400)
    if len(text) > 1000:
        text = text[:1000]

    role = "user"
    sender_name = _display_sender_name(user)
    is_verified_shop = False
    if is_adm:
        role = "admin"
    else:
        shop = await db.get_shop_by_owner(uid)
        if shop and shop["status"] == "approved":
            role = "shop"
            sender_name = f"{shop['name']} ({sender_name})"
            is_verified_shop = bool(shop["is_verified"])

    # Фильтр чужих ссылок для обычных пользователей
    if text and not is_adm and not is_verified_shop and _LINK_RE.search(text):
        return web.json_response(
            {"error": "🔗 Ссылки в городском чате запрещены (разрешено только проверенным магазинам)"},
            status=400,
        )

    reply_sender, reply_text = "", ""
    if reply_to_id > 0:
        orig = await db.get_city_message(reply_to_id)
        if orig:
            reply_sender = orig.get("sender_name") or ""
            reply_text = (orig.get("text") or ("🛍 Товар" if orig.get("product_id") else "📷 Фото"))[:120]

    req_city = (fields.get("city") or "").strip()
    if req_city:
        if req_city.lower() == "all":
            c_disp, c_norm = "Вся Россия", "all"
        else:
            c_disp, c_norm = db.normalize_city(req_city)
    else:
        c_disp, c_norm = await db.get_user_city(uid)
        if not c_norm:
            c_disp, c_norm = "Вся Россия", "all"

    msg = await db.add_city_message(
        c_disp, c_norm, uid, sender_name, role, text, photo_id,
        reply_to_id=reply_to_id, reply_sender=reply_sender, reply_text=reply_text,
        product_id=product_id,
    )
    await _ws_broadcast_city(request.app, c_norm, {"type": "city_msg", "city_norm": c_norm, "message": msg})
    return web.json_response({"ok": True, "message": msg})


async def api_chats_city_delete(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    msg_id = int(body.get("id", 0))
    msg = await db.get_city_message(msg_id)
    if not msg:
        return web.json_response({"error": "not_found"}, status=404)
    if msg["user_id"] != user["id"] and not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    c_norm = msg.get("city_norm") or "all"
    await db.delete_city_message(msg_id)
    await _ws_broadcast_city(request.app, c_norm, {"type": "msg_deleted", "mode": "city", "id": msg_id, "city_norm": c_norm})
    return web.json_response({"ok": True})


async def api_chats_edit(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    is_adm = is_admin_user(request, user)
    body = await request.json()
    mode = body.get("mode", "city")
    msg_id = int(body.get("id", 0))
    new_text = (body.get("text") or "").strip()
    if not new_text:
        return web.json_response({"error": "Текст не может быть пустым"}, status=400)
    if len(new_text) > 1500:
        new_text = new_text[:1500]

    now = int(time.time())
    if mode == "city":
        orig = await db.get_city_message(msg_id)
        if not orig:
            return web.json_response({"error": "Сообщение не найдено"}, status=404)
        if int(orig["user_id"]) != uid and not is_adm:
            return web.json_response({"error": "forbidden"}, status=403)
        if not is_adm and (now - int(orig["created_at"])) > 600:
            return web.json_response({"error": "Редактировать можно только в течение 10 минут"}, status=400)
        if not is_adm:
            shop = await db.get_shop_by_owner(uid)
            is_ver = bool(shop and shop["status"] == "approved" and shop["is_verified"])
            if not is_ver and _LINK_RE.search(new_text):
                return web.json_response({"error": "🔗 Ссылки в городском чате запрещены"}, status=400)
        updated = await db.edit_city_message(msg_id, new_text)
        c_norm = orig.get("city_norm") or "all"
        await _ws_broadcast_city(request.app, c_norm, {
            "type": "msg_edited", "mode": "city", "city_norm": c_norm,
            "id": msg_id, "text": new_text, "edited_at": updated["edited_at"],
        })
        return web.json_response({"ok": True, "message": updated})

    if mode == "direct":
        orig = await db.get_direct_message(msg_id)
        if not orig:
            return web.json_response({"error": "Сообщение не найдено"}, status=404)
        if int(orig["sender_id"]) != uid and not is_adm:
            return web.json_response({"error": "forbidden"}, status=403)
        if not is_adm and (now - int(orig["created_at"])) > 600:
            return web.json_response({"error": "Редактировать можно только в течение 10 минут"}, status=400)
        updated = await db.edit_direct_message(msg_id, new_text)
        ch = await db.get_direct_chat(int(orig["chat_id"]))
        if ch:
            targets = {int(ch["user_a"]), int(ch["user_b"])}
            if ch.get("shop_id"):
                targets.update(int(x) for x in await db.get_shop_notify_ids(int(ch["shop_id"])))
            await _ws_send_to_users(request.app, targets, {
                "type": "msg_edited", "mode": "direct", "chat_id": int(orig["chat_id"]),
                "id": msg_id, "text": new_text, "edited_at": updated["edited_at"],
            })
        return web.json_response({"ok": True, "message": updated})

    return web.json_response({"error": "bad_mode"}, status=400)


async def api_chats_react(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    body = await request.json()
    mode = body.get("mode", "city")
    msg_id = int(body.get("id", 0))
    emoji = (body.get("emoji") or "").strip()
    if mode not in ("city", "direct") or emoji not in _ALLOWED_REACTIONS:
        return web.json_response({"error": "Недопустимая реакция"}, status=400)

    reactions = await db.toggle_chat_reaction(mode, msg_id, uid, emoji)
    public_reacts = [{"emoji": r["emoji"], "count": r["count"]} for r in reactions]

    if mode == "city":
        orig = await db.get_city_message(msg_id)
        if orig:
            c_norm = orig.get("city_norm") or "all"
            await _ws_broadcast_city(request.app, c_norm, {
                "type": "msg_react", "mode": "city", "city_norm": c_norm,
                "id": msg_id, "reactions": public_reacts,
            })
    else:
        orig = await db.get_direct_message(msg_id)
        if orig:
            ch = await db.get_direct_chat(int(orig["chat_id"]))
            if ch:
                targets = {int(ch["user_a"]), int(ch["user_b"])}
                if ch.get("shop_id"):
                    targets.update(int(x) for x in await db.get_shop_notify_ids(int(ch["shop_id"])))
                await _ws_send_to_users(request.app, targets, {
                    "type": "msg_react", "mode": "direct", "chat_id": int(orig["chat_id"]),
                    "id": msg_id, "reactions": public_reacts,
                })

    return web.json_response({"ok": True, "reactions": reactions})


async def api_chats_city_pin(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "Только администратор может закреплять сообщения"}, status=403)
    body = await request.json()
    city_norm = (body.get("city_norm") or "all").strip().lower() or "all"
    msg_id = int(body.get("msg_id") or 0)
    if msg_id <= 0:
        await db.clear_city_pin(city_norm)
        pin = None
    else:
        msg = await db.get_city_message(msg_id)
        if not msg:
            return web.json_response({"error": "Сообщение не найдено"}, status=404)
        city_norm = msg.get("city_norm") or city_norm
        pin_text = (msg.get("text") or ("🛍 Карточка товара" if msg.get("product_id") else "📷 Фото"))[:240]
        await db.set_city_pin(city_norm, msg_id, pin_text, msg.get("sender_name") or "")
        pin = await db.get_city_pin(city_norm)

    await _ws_broadcast_city(request.app, city_norm, {"type": "city_pin", "city_norm": city_norm, "pin": pin})
    return web.json_response({"ok": True, "pin": pin})


async def api_chats_city_report(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    body = await request.json()
    msg_id = int(body.get("id", 0))
    reason = (body.get("reason") or "").strip() or "Спам / нарушение правил чата"
    msg = await db.get_city_message(msg_id)
    if not msg:
        return web.json_response({"error": "Сообщение не найдено"}, status=404)
    if int(msg["user_id"]) == int(user["id"]):
        return web.json_response({"error": "Нельзя пожаловаться на своё сообщение"}, status=400)
    await db.add_chat_report(msg, user["id"], reason)
    bot: Bot = request.app["bot"]
    try:
        await bot.send_message(
            request.app["admin_id"],
            f"🚩 <b>Жалоба на сообщение в чате (г. {html.escape(msg.get('city') or 'РФ')})!</b>\n"
            f"👤 Автор: <b>{html.escape(msg.get('sender_name') or '')}</b> (ID: <code>{msg['user_id']}</code>)\n"
            f"💬 Сообщение: {html.escape((msg.get('text') or '📷 Фото')[:200])}\n"
            f"⚠️ Причина: {html.escape(reason)}\n\nОткройте Админ-панель → 🛡 Модерация.",
        )
    except Exception:
        pass
    return web.json_response({"ok": True})


async def api_chats_my_products(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    q = (request.query.get("q") or "").strip()
    shop = await db.get_shop_by_owner(uid)
    prods = []
    if shop and shop["status"] == "approved":
        cats = await db.get_categories(shop["id"])
        for c in cats:
            for p in await db.get_products(c["id"], only_in_stock=True):
                pd = dict(p)
                pd["shop_name"] = shop["name"]
                if not q or q.lower() in (pd["name"] or "").lower():
                    prods.append(pd)
    elif len(q) >= 2:
        _, city_norm = await db.get_user_city(uid)
        for r in await db.search_active_products(q, city_norm, shop_type="retail"):
            prods.append(dict(r))
    return web.json_response({"products": prods[:30], "has_shop": bool(shop and shop["status"] == "approved")})


async def api_admin_mute(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    uid_raw = str(body.get("user_id") or "").strip()
    minutes = int(body.get("minutes") or 0)
    if not uid_raw.isdigit():
        return web.json_response({"error": "Неверный Telegram ID"}, status=400)
    uid = int(uid_raw)
    if uid == int(request.app["admin_id"]):
        return web.json_response({"error": "Нельзя замутить администратора"}, status=400)
    await db.set_user_mute(uid, max(0, minutes) * 60)
    return web.json_response({"ok": True})


async def api_admin_chat_report_resolve(request: web.Request):
    user = get_auth_user(request)
    if not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)
    body = await request.json()
    report_id = int(body.get("report_id", 0))
    action = body.get("action", "close")
    if action not in ("close", "delete", "mute_1h", "mute_24h", "ban"):
        action = "close"
    rep = await db.resolve_chat_report(report_id, action=action)
    if rep and action in ("delete", "mute_1h", "mute_24h", "ban"):
        c_norm = rep.get("city_norm") or "all"
        await _ws_broadcast_city(request.app, c_norm, {
            "type": "msg_deleted", "mode": "city", "id": int(rep["msg_id"]), "city_norm": c_norm,
        })
    return web.json_response({"ok": True})


async def api_chats_direct_open(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    body = await request.json()
    chat_type = body.get("chat_type", "shop")
    user_city_disp, user_city_norm = await db.get_user_city(uid)

    if chat_type == "shop":
        shop_id = int(body.get("shop_id", 0))
        shop = await db.get_shop_by_id(shop_id)
        if not shop:
            return web.json_response({"error": "Магазин не найден"}, status=404)
        target_uid = int(shop["owner_id"])
        if target_uid == uid:
            return web.json_response({"error": "Это ваш собственный магазин"}, status=400)
        chat = await db.get_or_create_direct_chat(
            "shop", uid, target_uid, shop_id=shop_id, flea_id=0,
            title=shop["name"], city=shop["city"], city_norm=shop["city_norm"],
        )
    elif chat_type == "flea":
        flea_id = int(body.get("flea_id", 0))
        it = await db.get_flea_item(flea_id)
        if not it:
            return web.json_response({"error": "Объявление не найдено"}, status=404)
        target_uid = int(it["seller_id"])
        if target_uid == uid:
            return web.json_response({"error": "Это ваше собственное объявление"}, status=400)
        chat = await db.get_or_create_direct_chat(
            "flea", uid, target_uid, shop_id=0, flea_id=flea_id,
            title=it["title"], city=it["city"], city_norm=it["city_norm"],
        )
    elif chat_type == "support":
        admin_id = int(request.app["admin_id"])
        if admin_id == uid:
            return web.json_response({"error": "Вы сами администратор"}, status=400)
        chat = await db.get_or_create_direct_chat(
            "support", uid, admin_id, shop_id=0, flea_id=0,
            title="Поддержка VapeРадар", city=user_city_disp, city_norm=user_city_norm,
        )
    elif chat_type == "order":
        order_id = int(body.get("order_id", 0))
        order = await db.get_order(order_id)
        if not order:
            return web.json_response({"error": "Заказ не найден"}, status=404)
        shop = await db.get_shop_by_id(order["shop_id"])
        if not shop:
            return web.json_response({"error": "Магазин не найден"}, status=404)
        buyer_id = int(order["buyer_id"])
        owner_id = int(shop["owner_id"])
        if uid not in (buyer_id, owner_id) and uid not in await db.get_shop_notify_ids(shop["id"]):
            return web.json_response({"error": "forbidden"}, status=403)
        chat = await db.get_or_create_direct_chat(
            "shop", buyer_id, owner_id, shop_id=shop["id"], flea_id=0,
            title=shop["name"], city=shop["city"], city_norm=shop["city_norm"],
        )
    elif chat_type == "user":
        target_uid = int(body.get("target_user_id", 0))
        if not target_uid or target_uid == uid:
            return web.json_response({"error": "Нельзя открыть чат с самим собой"}, status=400)
        target_u = await db.get_user(target_uid)
        t_city, t_cnorm = user_city_disp, user_city_norm
        if target_u:
            t_name = (target_u["first_name"] or target_u["username"] or f"Участник #{target_uid}")
            if target_u["city"]:
                t_city, t_cnorm = target_u["city"], target_u["city_norm"]
        else:
            t_name = f"Участник #{target_uid}"
        chat = await db.get_or_create_direct_chat(
            "user", uid, target_uid, shop_id=0, flea_id=0,
            title=t_name, city=t_city, city_norm=t_cnorm,
        )
    else:
        return web.json_response({"error": "bad_chat_type"}, status=400)

    return web.json_response({"ok": True, "chat": chat})


async def api_chats_direct_messages(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    chat_id = int(request.match_info["chat_id"])
    after_id = int(request.query.get("after_id") or 0)
    before_id = int(request.query.get("before_id") or 0)
    limit = 40 if before_id > 0 else 60
    chat = await db.get_direct_chat(chat_id)
    if not chat:
        return web.json_response({"error": "Чат не найден"}, status=404)
    if not await db.is_user_in_direct_chat(chat, uid) and not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)

    changed = await db.mark_direct_chat_read(chat_id, uid)
    if changed > 0:
        targets = {int(chat["user_a"]), int(chat["user_b"])}
        if chat.get("shop_id"):
            targets.update(int(x) for x in await db.get_shop_notify_ids(int(chat["shop_id"])))
        targets.discard(uid)
        await _ws_send_to_users(request.app, targets, {
            "type": "read_receipt", "chat_id": chat_id, "reader_id": uid,
        })

    msgs = await db.get_direct_messages(chat_id, after_id=after_id, before_id=before_id, limit=limit, viewer_id=uid)

    context_card = None
    if chat.get("flea_id"):
        it = await db.get_flea_item(int(chat["flea_id"]))
        if it:
            context_card = {
                "type": "flea", "id": it["id"], "title": it["title"],
                "price": it["price"], "city": it["city"], "photo_id": it["photo_id"] or "",
            }
    elif chat.get("shop_id"):
        sh = await db.get_shop_by_id(int(chat["shop_id"]))
        if sh:
            context_card = {
                "type": "shop", "id": sh["id"], "title": sh["name"],
                "subtitle": f"{sh['city']} • {sh['address']}",
            }

    return web.json_response({
        "chat": chat,
        "context_card": context_card,
        "messages": msgs,
        "has_more": len(msgs) >= limit if after_id == 0 else False,
        "unread_total": await db.get_total_unread_messages(uid),
    })


async def api_chats_direct_send(request: web.Request):
    user, err = await require_user(request)
    if err:
        return err
    uid = user["id"]
    if not is_admin_user(request, user) and not _check_rate_limit(request.app, uid, sec=1.2):
        return web.json_response({"error": "Подождите секунду перед отправкой"}, status=429)

    chat_id = int(request.match_info["chat_id"])
    chat = await db.get_direct_chat(chat_id)
    if not chat:
        return web.json_response({"error": "Чат не найден"}, status=404)
    if not await db.is_user_in_direct_chat(chat, uid) and not is_admin_user(request, user):
        return web.json_response({"error": "forbidden"}, status=403)

    photo_id = ""
    if request.content_type.startswith("multipart/"):
        reader = await request.multipart()
        fields = {}
        async for part in reader:
            if part.name == "photo":
                raw = await part.read(decode=False)
                if raw:
                    photo_id = save_uploaded_image(raw, part.filename or "dm.jpg")
            else:
                fields[part.name] = (await part.text()).strip()
    else:
        fields = await request.json()

    text = (fields.get("text") or "").strip()
    product_id = int(fields.get("product_id") or 0)
    reply_to_id = int(fields.get("reply_to_id") or 0)

    if not text and not photo_id and not product_id:
        return web.json_response({"error": "Пустое сообщение"}, status=400)
    if len(text) > 1500:
        text = text[:1500]

    reply_sender, reply_text = "", ""
    if reply_to_id > 0:
        orig = await db.get_direct_message(reply_to_id)
        if orig and int(orig["chat_id"]) == chat_id:
            reply_sender = orig.get("sender_name") or ""
            reply_text = (orig.get("text") or ("🛍 Товар" if orig.get("product_id") else "📷 Фото"))[:120]

    sender_name = _display_sender_name(user)
    if chat["chat_type"] == "shop" and chat.get("shop_id") and int(chat["user_a"]) != uid:
        sender_name = f"🏪 {chat['title'] or 'Магазин'}"
    elif chat["chat_type"] == "support" and is_admin_user(request, user):
        sender_name = "👑 Поддержка"

    msg = await db.add_direct_message(
        chat_id, uid, sender_name, text, photo_id,
        reply_to_id=reply_to_id, reply_sender=reply_sender, reply_text=reply_text,
        product_id=product_id,
    )

    recipients: set[int] = set()
    if int(chat["user_a"]) == uid:
        recipients.add(int(chat["user_b"]))
        if chat.get("shop_id"):
            for sid in await db.get_shop_notify_ids(int(chat["shop_id"])):
                if sid != uid:
                    recipients.add(int(sid))
    else:
        recipients.add(int(chat["user_a"]))

    ws_targets = set(recipients) | {uid}
    await _ws_send_to_users(request.app, ws_targets, {
        "type": "direct_msg",
        "chat_id": chat_id,
        "message": msg,
    })

    bot: Bot = request.app["bot"]
    webapp_url = request.app.get("webapp_url", "")
    push_cd = request.app.setdefault("chat_push_cd", {})
    now = time.time()
    kb = None
    if is_valid_url(webapp_url):
        sep = "&" if "?" in webapp_url else "?"
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="💬 Открыть чат и ответить", web_app=WebAppInfo(url=f"{webapp_url}{sep}chat={chat_id}"))
        ]])
    preview = html.escape(text[:180]) if text else ("🛍 Карточка товара" if product_id else "📷 Фотография")
    city_tag = f" ({html.escape(chat['city'])})" if chat.get("city") else ""
    push_text = f"💬 <b>Новое сообщение в чате{city_tag}</b>\nОт: <b>{html.escape(sender_name)}</b>\n\n{preview}"

    for r_uid in recipients:
        key = (chat_id, r_uid)
        if now - push_cd.get(key, 0.0) >= 25.0:
            push_cd[key] = now
            try:
                await bot.send_message(r_uid, push_text, reply_markup=kb)
            except Exception:
                pass

    return web.json_response({"ok": True, "message": msg})


# ==========================================
# ЗАПУСК СЕРВЕРА
# ==========================================
async def start_webapp_server(
    bot: Bot,
    bot_token: str,
    admin_id: int,
    admin_contact_url: str = "",
    webapp_url: str = "",
) -> web.AppRunner:
    app = web.Application(client_max_size=20 * 1024 * 1024)
    app["bot"] = bot
    app["bot_token"] = bot_token
    app["admin_id"] = admin_id
    app["admin_contact_url"] = admin_contact_url
    app["webapp_url"] = webapp_url

    app.router.add_get("/", handle_index)
    app.router.add_get("/img/{filename}", handle_static_img)
    app.router.add_get("/api/photo/{file_id}", handle_photo)
    app.router.add_get("/api/avatar/{user_id}", handle_avatar)
    app.router.add_get("/api/user/{user_id}/profile", api_user_profile)

    # Покупатель
    app.router.add_get("/api/init", api_init)
    app.router.add_post("/api/city", api_set_city)
    app.router.add_get("/api/shops", api_shops)
    app.router.add_get("/api/map_shops", api_map_shops)
    app.router.add_get("/api/discounts", api_discounts)
    app.router.add_get("/api/nearby", api_nearby)
    app.router.add_get("/api/shop/{shop_id}", api_shop_detail)
    app.router.add_post("/api/shop/{shop_id}/subscribe", api_shop_subscribe)
    app.router.add_get("/api/product/{prod_id}/alternatives", api_product_alternatives)
    app.router.add_get("/api/flavors/top", api_flavors_top)
    app.router.add_post("/api/flavors/rate", api_flavors_rate)
    app.router.add_get("/api/compatible", api_compatible)
    app.router.add_post("/api/wheel/spin", api_wheel_spin)
    app.router.add_post("/api/quiz", api_quiz)
    app.router.add_get("/api/category_products", api_category_products)
    app.router.add_get("/api/search", api_search)
    app.router.add_get("/api/cart", api_cart_get)
    app.router.add_post("/api/cart/add", api_cart_add)
    app.router.add_post("/api/cart/update", api_cart_update)
    app.router.add_post("/api/cart/promo", api_cart_promo)
    app.router.add_post("/api/checkout", api_checkout)
    app.router.add_post("/api/stars/invoice", api_stars_invoice)
    app.router.add_get("/api/orders/my", api_orders_my)
    app.router.add_post("/api/orders/repeat", api_orders_repeat)
    app.router.add_post("/api/orders/buyer_confirm", api_orders_buyer_confirm)
    app.router.add_post("/api/orders/rate", api_orders_rate)
    app.router.add_get("/api/favorites", api_favorites_get)
    app.router.add_post("/api/favorites/toggle", api_favorites_toggle)
    app.router.add_post("/api/want", api_want)

    # Статистика и рефералы
    app.router.add_get("/api/stats24h", api_stats24h)
    app.router.add_get("/api/referrals", api_referrals)

    # Барахолка
    app.router.add_get("/api/flea", api_flea)
    app.router.add_get("/api/flea/my", api_flea_my)
    app.router.add_post("/api/flea/add", api_flea_add)
    app.router.add_post("/api/flea/delete", api_flea_delete)
    app.router.add_post("/api/flea/report", api_flea_report)
    app.router.add_post("/api/flea/boost_request", api_flea_boost_request)

    # Продавец
    app.router.add_get("/api/seller/me", api_seller_me)
    app.router.add_post("/api/seller/moysklad/sync", api_seller_moysklad_sync)
    app.router.add_post("/api/seller/export", api_seller_export)
    app.router.add_post("/api/seller/apply", api_seller_apply)
    app.router.add_post("/api/seller/update", api_seller_update)
    app.router.add_post("/api/seller/verify", api_seller_verify)
    app.router.add_post("/api/seller/pay", api_seller_pay)
    app.router.add_post("/api/seller/restock", api_seller_restock)
    app.router.add_post("/api/seller/order/action", api_seller_order_action)
    app.router.add_post("/api/seller/promo/add", api_seller_promo_add)
    app.router.add_post("/api/seller/promo/delete", api_seller_promo_delete)
    app.router.add_post("/api/seller/product/add", api_seller_product_add)
    app.router.add_post("/api/seller/product/update", api_seller_product_update)
    app.router.add_post("/api/seller/product/toggle", api_seller_product_toggle)
    app.router.add_post("/api/seller/product/delete", api_seller_product_delete)
    app.router.add_post("/api/seller/import", api_seller_import)
    app.router.add_post("/api/seller/staff/add", api_seller_staff_add)
    app.router.add_post("/api/seller/staff/remove", api_seller_staff_remove)

    # Админ
    app.router.add_get("/api/admin/overview", api_admin_overview)
    app.router.add_post("/api/admin/ban", api_admin_ban)
    app.router.add_post("/api/admin/report/resolve", api_admin_report_resolve)
    app.router.add_post("/api/admin/autopost", api_admin_autopost_save)
    app.router.add_post("/api/admin/stars", api_admin_stars_save)
    app.router.add_post("/api/admin/banner/add", api_admin_banner_add)
    app.router.add_post("/api/admin/banner/delete", api_admin_banner_delete)
    app.router.add_post("/api/admin/flea/boost", api_admin_flea_boost)
    app.router.add_post("/api/admin/shop/action", api_admin_shop_action)
    app.router.add_post("/api/admin/payment/action", api_admin_payment_action)
    app.router.add_post("/api/admin/requisites", api_admin_requisites)
    app.router.add_post("/api/admin/tariff/set", api_admin_tariff_set)
    app.router.add_post("/api/admin/tariff/delete", api_admin_tariff_delete)
    app.router.add_post("/api/admin/broadcast", api_admin_broadcast)
    app.router.add_post("/api/admin/backup", api_admin_backup)
    app.router.add_post("/api/admin/restore", api_admin_restore)

    # Чаты (по городам и личные) + WebSocket
    app.router.add_get("/ws/chat", ws_chat_handler)
    app.router.add_get("/api/chats/overview", api_chats_overview)
    app.router.add_get("/api/chats/city", api_chats_city_get)
    app.router.add_post("/api/chats/city/send", api_chats_city_send)
    app.router.add_post("/api/chats/city/delete", api_chats_city_delete)
    app.router.add_post("/api/chats/direct/open", api_chats_direct_open)
    app.router.add_get("/api/chats/direct/{chat_id}/messages", api_chats_direct_messages)
    app.router.add_post("/api/chats/direct/{chat_id}/send", api_chats_direct_send)
    app.router.add_post("/api/chats/edit", api_chats_edit)
    app.router.add_post("/api/chats/react", api_chats_react)
    app.router.add_post("/api/chats/city/pin", api_chats_city_pin)
    app.router.add_post("/api/chats/city/report", api_chats_city_report)
    app.router.add_get("/api/chats/my_products", api_chats_my_products)
    app.router.add_post("/api/admin/mute", api_admin_mute)
    app.router.add_post("/api/admin/chat_report/resolve", api_admin_chat_report_resolve)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", os.getenv("WEBAPP_PORT", "8080")))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    return runner
