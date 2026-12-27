import hashlib
import hmac
import html
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl

import aiosqlite
from aiohttp import web
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

import database as db

WEBAPP_DIR = Path(__file__).parent / "webapp"


def parse_variants(variants_str: str | None) -> list[str]:
    if not variants_str:
        return []
    parts = re.split(r"[,;\n/]+", variants_str)
    return [p.strip().lstrip("-•*— ").strip() for p in parts if p.strip().lstrip("-•*— ").strip()]


def verify_telegram_init_data(init_data: str, bot_token: str) -> dict | None:
    """Проверяет подпись Telegram WebApp initData и возвращает словарь user."""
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
    # Запасной режим только если явно включён DEV_USER_ID в env
    dev_uid = os.getenv("DEV_USER_ID", "").strip()
    if dev_uid.isdigit():
        return {"id": int(dev_uid), "username": "dev_user", "first_name": "Test"}
    return None


def row_to_dict(row) -> dict:
    return dict(row) if row is not None else {}


async def _get_all_cart_items(user_id: int) -> list[dict]:
    async with aiosqlite.connect(db.DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        async with conn.execute("""
            SELECT c.id AS cart_id, c.shop_id, c.product_id, c.variant, c.qty,
                   p.name, p.price, p.photo_id,
                   s.name AS shop_name, s.city AS shop_city, s.address AS shop_address,
                   s.work_hours AS shop_hours, s.owner_username, s.owner_id
            FROM cart c
            JOIN products p ON c.product_id = p.id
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
                WHERE s.status = 'approved' AND s.expires_at > ? AND s.city_norm = ? AND p.in_stock = 1
                GROUP BY c.name
            """, (now, city_norm)) as cur:
                counts = {r["name"]: r["cnt"] for r in await cur.fetchall()}
        else:
            async with conn.execute("""
                SELECT c.name, COUNT(p.id) AS cnt
                FROM products p
                JOIN categories c ON p.category_id = c.id
                JOIN shops s ON p.shop_id = s.id
                WHERE s.status = 'approved' AND s.expires_at > ? AND p.in_stock = 1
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
                SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address, s.is_vip, s.is_verified
                FROM products p
                JOIN categories c ON p.category_id = c.id
                JOIN shops s ON p.shop_id = s.id
                WHERE s.status = 'approved' AND s.expires_at > ? AND s.city_norm = ?
                  AND p.in_stock = 1 AND c.name = ?
                ORDER BY s.is_vip DESC, p.price ASC
                LIMIT 80
            """, (now, city_norm, cat_name)) as cur:
                rows = await cur.fetchall()
        else:
            async with conn.execute("""
                SELECT p.*, s.name AS shop_name, s.city AS shop_city, s.address AS shop_address, s.is_vip, s.is_verified
                FROM products p
                JOIN categories c ON p.category_id = c.id
                JOIN shops s ON p.shop_id = s.id
                WHERE s.status = 'approved' AND s.expires_at > ?
                  AND p.in_stock = 1 AND c.name = ?
                ORDER BY s.is_vip DESC, p.price ASC
                LIMIT 80
            """, (now, cat_name)) as cur:
                rows = await cur.fetchall()
    res = []
    for r in rows:
        d = dict(r)
        d["variants_list"] = parse_variants(d.get("variants"))
        res.append(d)
    return res


# ==========================================
# HTTP-ОБРАБОТЧИКИ
# ==========================================
async def handle_index(request: web.Request):
    index_file = WEBAPP_DIR / "index.html"
    if not index_file.exists():
        return web.Response(text="webapp/index.html not found", status=404)
    return web.FileResponse(index_file)


async def handle_photo(request: web.Request):
    file_id = request.match_info["file_id"]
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


async def api_init(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    uid = user["id"]
    await db.register_user(uid, user.get("username"))

    city_disp, city_norm = await db.get_user_city(uid)
    cities = [dict(c) for c in await db.get_active_cities()]
    shops = [dict(s) for s in await db.get_active_shops(city_norm)]
    discounts = []
    for p in await db.get_discount_products(city_norm, limit=20):
        d = dict(p)
        d["variants_list"] = parse_variants(d.get("variants"))
        discounts.append(d)
    categories = await _get_category_counts(city_norm)
    cart_items = await _get_all_cart_items(uid)
    cart_count = sum(i["qty"] for i in cart_items)
    my_shop = await db.get_shop_by_owner(uid)

    return web.json_response({
        "user": {
            "id": uid,
            "username": user.get("username") or "",
            "first_name": user.get("first_name") or "",
            "city": city_disp,
            "city_norm": city_norm,
            "has_shop": my_shop is not None,
            "shop_name": my_shop["name"] if my_shop else "",
            "shop_status": my_shop["status"] if my_shop else "",
        },
        "cities": cities,
        "shops_count": len(shops),
        "categories": categories,
        "discounts": discounts,
        "cart_count": cart_count,
    })


async def api_set_city(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    city = (body.get("city") or "").strip()
    saved = await db.set_user_city(user["id"], city)
    return web.json_response({"ok": True, "city": saved})


async def api_shops(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    _, city_norm = await db.get_user_city(user["id"])
    shops = [dict(s) for s in await db.get_active_shops(city_norm)]
    return web.json_response({"shops": shops})


async def api_nearby(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    try:
        lat = float(request.query.get("lat", "0"))
        lon = float(request.query.get("lon", "0"))
    except ValueError:
        return web.json_response({"shops": []})
    found = await db.get_nearby_shops(lat, lon, max_km=50.0)
    res = []
    for dist, s in found[:25]:
        d = dict(s)
        d["distance_km"] = round(dist, 2)
        res.append(d)
    return web.json_response({"shops": res})


async def api_shop_detail(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    shop_id = int(request.match_info["shop_id"])
    shop = await db.get_shop_by_id(shop_id)
    if not shop:
        return web.json_response({"error": "not_found"}, status=404)
    await db.increment_shop_views(shop_id)
    cats = await db.get_buyer_categories(shop_id)
    avg_r, r_cnt = await db.get_shop_rating(shop_id)
    is_fav = await db.is_favorite(user["id"], "shop", shop_id)

    cat_blocks = []
    for c in cats:
        prods = []
        for p in await db.get_products(c["id"], only_in_stock=True):
            pd = dict(p)
            pd["variants_list"] = parse_variants(pd.get("variants"))
            pd["is_fav"] = await db.is_favorite(user["id"], "product", p["id"])
            prods.append(pd)
        cat_blocks.append({"id": c["id"], "name": c["name"], "products": prods})

    revs = [dict(r) for r in await db.get_shop_reviews(shop_id, limit=10)]
    shop_dict = dict(shop)
    shop_dict["avg_rating"] = avg_r
    shop_dict["reviews_cnt"] = r_cnt
    shop_dict["is_fav"] = is_fav
    return web.json_response({"shop": shop_dict, "categories": cat_blocks, "reviews": revs})


async def api_category_products(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    cat_name = request.query.get("name", "")
    _, city_norm = await db.get_user_city(user["id"])
    products = await _get_products_by_cat_name(cat_name, city_norm)
    return web.json_response({"products": products})


async def api_search(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    q = (request.query.get("q") or "").strip()
    if len(q) < 2:
        return web.json_response({"products": []})
    _, city_norm = await db.get_user_city(user["id"])
    rows = await db.search_active_products(q, city_norm)
    products = []
    for r in rows:
        d = dict(r)
        d["variants_list"] = parse_variants(d.get("variants"))
        products.append(d)
    return web.json_response({"products": products})


async def api_cart_get(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    items = await _get_all_cart_items(user["id"])
    grouped: dict[int, dict] = {}
    for i in items:
        sid = i["shop_id"]
        if sid not in grouped:
            grouped[sid] = {
                "shop_id": sid,
                "shop_name": i["shop_name"],
                "shop_city": i["shop_city"],
                "shop_address": i["shop_address"],
                "shop_hours": i["shop_hours"],
                "owner_username": i["owner_username"],
                "items": [],
                "total": 0,
            }
        sub = i["qty"] * i["price"]
        grouped[sid]["items"].append({
            "cart_id": i["cart_id"],
            "product_id": i["product_id"],
            "name": i["name"],
            "variant": i["variant"],
            "qty": i["qty"],
            "price": i["price"],
            "subtotal": sub,
        })
        grouped[sid]["total"] += sub
    return web.json_response({
        "groups": list(grouped.values()),
        "cart_count": sum(i["qty"] for i in items),
    })


async def api_cart_add(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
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
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    cart_id = int(body.get("cart_id", 0))
    delta = int(body.get("delta", 0))
    if delta == 0:
        await db.remove_cart_item(user["id"], cart_id)
    else:
        await db.update_cart_qty_by_id(user["id"], cart_id, delta)
    items = await _get_all_cart_items(user["id"])
    return web.json_response({"ok": True, "cart_count": sum(i["qty"] for i in items)})


async def api_checkout(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    shop_id = int(body.get("shop_id", 0))
    comment = (body.get("comment") or "").strip() or "Без комментария"
    uid = user["id"]

    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(uid, shop_id)
    if not shop or not items:
        return web.json_response({"error": "empty_cart"}, status=400)

    lines, total = [], 0
    for i in items:
        sub = i["qty"] * i["price"]
        total += sub
        var_txt = f" [{i['variant']}]" if i["variant"] else ""
        lines.append(f"• {i['name']}{var_txt} × {i['qty']} шт. ({sub} ₽)")
    items_text = "\n".join(lines)

    uname = user.get("username")
    full_name = user.get("first_name") or "Покупатель"
    buyer_label = f"@{uname}" if uname else f"<a href='tg://user?id={uid}'>{html.escape(full_name)}</a>"
    order_id = await db.create_order(shop_id, uid, buyer_label, items_text, total, comment)
    await db.clear_cart(uid, shop_id)

    bot: Bot = request.app["bot"]
    seller_rows = [[
        InlineKeyboardButton(text="✅ Принять заявку", callback_data=f"ord_ok:{order_id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"ord_no:{order_id}"),
    ]]
    if uname:
        seller_rows.append([InlineKeyboardButton(text="💬 Написать покупателю", url=f"https://t.me/{uname}")])
    seller_msg = (
        f"🔔 <b>Новая заявка #{order_id} (из Mini App)!</b>\n👤 Покупатель: {buyer_label}\n\n"
        f"<b>Состав:</b>\n{html.escape(items_text)}\n\n💰 Сумма: <b>{total} ₽</b>\n💬 Комментарий: {html.escape(comment)}"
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
        "shop_name": shop["name"],
        "seller_url": seller_url,
        "seller_username": f"@{owner_uname}" if owner_uname else "",
    })


async def api_favorites_get(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    shops = [dict(s) for s in await db.get_user_favorite_shops(user["id"])]
    prods = []
    for p in await db.get_user_favorite_products(user["id"]):
        d = dict(p)
        d["variants_list"] = parse_variants(d.get("variants"))
        prods.append(d)
    return web.json_response({"shops": shops, "products": prods})


async def api_favorites_toggle(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    item_type = body.get("item_type")
    item_id = int(body.get("item_id", 0))
    if item_type not in ("shop", "product"):
        return web.json_response({"error": "bad_type"}, status=400)
    added = await db.toggle_favorite(user["id"], item_type, item_id)
    return web.json_response({"ok": True, "added": added})


async def api_flea(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    cat = request.query.get("category", "all")
    _, city_norm = await db.get_user_city(user["id"])
    items = [dict(i) for i in await db.get_flea_items(cat, city_norm, limit=60)]
    return web.json_response({"items": items})


async def api_want(request: web.Request):
    user = get_auth_user(request)
    if not user:
        return web.json_response({"error": "unauthorized"}, status=401)
    body = await request.json()
    q = (body.get("query") or "").strip()
    if len(q) < 3:
        return web.json_response({"error": "too_short"}, status=400)
    uid = user["id"]
    city_disp, city_norm = await db.get_user_city(uid)
    if not city_norm:
        return web.json_response({"error": "need_city"}, status=400)
    shops = await db.get_active_shops(city_norm)
    if not shops:
        return web.json_response({"error": "no_shops"}, status=400)

    uname = f"@{user['username']}" if user.get("username") else (user.get("first_name") or str(uid))
    req_id = await db.create_want_request(uid, uname, city_disp, q)

    bot: Bot = request.app["bot"]
    sent = 0
    for s in shops:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Есть в наличии (ответить)", callback_data=f"want_reply:{req_id}:{s['id']}")
        ]])
        delivered = False
        for notify_uid in await db.get_shop_notify_ids(s["id"]):
            try:
                await bot.send_message(
                    notify_uid,
                    f"📣 <b>Покупатель из г. {html.escape(city_disp)} ищет товар (запрос #{req_id})!</b>\n\n"
                    f"🔎 Ищет: <b>{html.escape(q)}</b>\n\nЕсли товар есть в «{html.escape(s['name'])}», нажмите кнопку ниже:",
                    reply_markup=kb,
                )
                delivered = True
            except Exception:
                pass
        if delivered:
            sent += 1
    return web.json_response({"ok": True, "sent_shops": sent, "city": city_disp})


async def start_webapp_server(bot: Bot, bot_token: str) -> web.AppRunner:
    app = web.Application()
    app["bot"] = bot
    app["bot_token"] = bot_token

    app.router.add_get("/", handle_index)
    img_dir = WEBAPP_DIR / "img"
    if img_dir.exists():
        app.router.add_static("/img", img_dir)
    app.router.add_get("/api/photo/{file_id}", handle_photo)
    app.router.add_get("/api/init", api_init)
    app.router.add_post("/api/city", api_set_city)
    app.router.add_get("/api/shops", api_shops)
    app.router.add_get("/api/nearby", api_nearby)
    app.router.add_get("/api/shop/{shop_id}", api_shop_detail)
    app.router.add_get("/api/category_products", api_category_products)
    app.router.add_get("/api/search", api_search)
    app.router.add_get("/api/cart", api_cart_get)
    app.router.add_post("/api/cart/add", api_cart_add)
    app.router.add_post("/api/cart/update", api_cart_update)
    app.router.add_post("/api/checkout", api_checkout)
    app.router.add_get("/api/favorites", api_favorites_get)
    app.router.add_post("/api/favorites/toggle", api_favorites_toggle)
    app.router.add_get("/api/flea", api_flea)
    app.router.add_post("/api/want", api_want)

    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.getenv("PORT", os.getenv("WEBAPP_PORT", "8080")))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()
    return runner
