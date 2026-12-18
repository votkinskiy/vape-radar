import asyncio
import csv
import html
import io
import logging
import math
import os
import re
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)
from openpyxl import load_workbook

import database as db

# ==========================================
# КОНФИГУРАЦИЯ (из переменных окружения bothost)
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise ValueError("Не задана переменная окружения BOT_TOKEN")

_admin_id = os.getenv("ADMIN_ID", "").strip()
if not _admin_id.isdigit():
    raise ValueError("Не задана или неверно указана переменная ADMIN_ID")
ADMIN_ID = int(_admin_id)

_raw_username = os.getenv("ADMIN_USERNAME", "").strip()
for _prefix in ("https://t.me/", "http://t.me/", "t.me/", "@"):
    if _raw_username.lower().startswith(_prefix):
        _raw_username = _raw_username[len(_prefix):]
ADMIN_USERNAME = _raw_username.strip().strip("/")
ADMIN_CONTACT_URL = (
    f"https://t.me/{ADMIN_USERNAME}"
    if ADMIN_USERNAME and " " not in ADMIN_USERNAME
    else ""
)

# ==========================================
# УТИЛИТЫ, ПАГИНАЦИЯ И АВТООЧИСТКА ЧАТА
# ==========================================
USER_LAST_MSG: dict[int, int] = {}
USER_ANCHOR_MSG: dict[int, int] = {}

DELIVERY_LABELS = {
    "": "Только самовывоз",
    "city": "🚚 Доставка по городу",
    "rf": "📦 Отправка по РФ (СДЭК / Почта)",
    "both": "🚚 По городу и 📦 по РФ",
}


def add_admin_contact_btn(rows: list[list[InlineKeyboardButton]], text: str = "💬 Связь с админом"):
    if ADMIN_CONTACT_URL:
        rows.append([InlineKeyboardButton(text=text, url=ADMIN_CONTACT_URL)])


def get_seller_contact(shop) -> tuple[str, str]:
    uname = (shop["owner_username"] or "").strip().lstrip("@")
    if uname and not uname.isdigit() and " " not in uname:
        return f"https://t.me/{uname}", f"@{html.escape(uname)}"
    return "", f"<a href='tg://user?id={shop['owner_id']}'>Написать в Telegram</a>"


def is_valid_url(url: str | None) -> bool:
    u = (url or "").strip()
    return (u.startswith("https://") or u.startswith("http://")) and " " not in u


def main_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🏠 Главное меню"), KeyboardButton(text="🔍 Поиск товаров")],
            [KeyboardButton(text="📍 Сменить город")],
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def parse_variants(variants_str: str | None) -> list[str]:
    if not variants_str:
        return []
    parts = re.split(r"[,;\n/]+", variants_str)
    result = []
    for p in parts:
        clean = p.strip().lstrip("-•*— ").strip()
        if clean:
            result.append(clean)
    return result


def format_time_left(expires_at: int) -> str:
    left = expires_at - int(time.time())
    if left <= 0:
        return "🔴 Истёк (магазин скрыт от покупателей)"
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


def format_distance(km: float) -> str:
    if km < 1.0:
        return f"{int(km * 1000)} м"
    return f"{km:.1f} км"


def paginate(items: list, page: int, per_page: int = 8):
    total_pages = max(1, math.ceil(len(items) / per_page))
    page = max(0, min(page, total_pages - 1))
    start = page * per_page
    return items[start : start + per_page], page, total_pages


def add_nav_row(rows: list[list[InlineKeyboardButton]], prefix: str, page: int, total_pages: int):
    if total_pages <= 1:
        return
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="◀️", callback_data=f"{prefix}:{page - 1}"))
    nav.append(InlineKeyboardButton(text=f"{page + 1}/{total_pages}", callback_data="noop"))
    if page < total_pages - 1:
        nav.append(InlineKeyboardButton(text="▶️", callback_data=f"{prefix}:{page + 1}"))
    rows.append(nav)


async def delete_msg_safe(message: Message):
    try:
        await message.delete()
    except Exception:
        pass


async def drop_old_screen(bot: Bot, user_id: int):
    old_id = USER_LAST_MSG.pop(user_id, None)
    if old_id:
        try:
            await bot.delete_message(user_id, old_id)
        except Exception:
            pass


async def reset_anchor(bot: Bot, user_id: int):
    old_anchor = USER_ANCHOR_MSG.get(user_id)
    if old_anchor:
        try:
            await bot.delete_message(user_id, old_anchor)
        except Exception:
            pass
    msg = await bot.send_message(
        user_id,
        "💨 <b>VapeРадар Россия</b> — быстрое меню всегда доступно внизу 👇",
        reply_markup=main_reply_kb(),
    )
    USER_ANCHOR_MSG[user_id] = msg.message_id


async def show_screen(
    bot: Bot,
    user_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup | None = None,
    photo_id: str | None = None,
):
    old_id = USER_LAST_MSG.get(user_id)

    if photo_id:
        if old_id:
            try:
                await bot.delete_message(user_id, old_id)
            except Exception:
                pass
        msg = await bot.send_photo(user_id, photo=photo_id, caption=text, reply_markup=reply_markup)
        USER_LAST_MSG[user_id] = msg.message_id
        return

    if old_id:
        try:
            await bot.edit_message_text(chat_id=user_id, message_id=old_id, text=text, reply_markup=reply_markup)
            return
        except TelegramBadRequest as e:
            if "message is not modified" in str(e).lower():
                return
            try:
                await bot.delete_message(user_id, old_id)
            except Exception:
                pass
        except Exception:
            try:
                await bot.delete_message(user_id, old_id)
            except Exception:
                pass

    msg = await bot.send_message(user_id, text=text, reply_markup=reply_markup)
    USER_LAST_MSG[user_id] = msg.message_id


# ==========================================
# СОСТОЯНИЯ (FSM) И РОУТЕРЫ
# ==========================================
common_router = Router()
admin_router = Router()
seller_router = Router()
buyer_router = Router()
flea_router = Router()


class CitySearchState(StatesGroup):
    waiting_query = State()


class NearbyState(StatesGroup):
    waiting_location = State()


class CheckoutState(StatesGroup):
    waiting_comment = State()


class SearchState(StatesGroup):
    waiting_query = State()


class WantBuyState(StatesGroup):
    waiting_text = State()


class WantReplyState(StatesGroup):
    waiting_offer = State()


class ReviewState(StatesGroup):
    waiting_text = State()


class ShopApplyState(StatesGroup):
    city = State()
    name = State()
    address = State()
    work_hours = State()


class SellerEditShopState(StatesGroup):
    waiting_value = State()


class SellerGeoState(StatesGroup):
    waiting_location = State()


class SellerVerifyState(StatesGroup):
    waiting_photo = State()


class SellerImportState(StatesGroup):
    waiting_file = State()


class AddStaffState(StatesGroup):
    waiting_id = State()


class AddProductState(StatesGroup):
    name = State()
    variants = State()
    price = State()
    old_price = State()
    photo = State()


class EditProductState(StatesGroup):
    waiting_value = State()


class AdminEditShopState(StatesGroup):
    waiting_value = State()


class AdminRequisitesState(StatesGroup):
    waiting_text = State()


class AdminTariffState(StatesGroup):
    waiting_line = State()


class BroadcastState(StatesGroup):
    waiting_city = State()
    waiting_content = State()


class AdminRestoreDBState(StatesGroup):
    waiting_file = State()


class AddFleaState(StatesGroup):
    city = State()
    delivery = State()
    category = State()
    title = State()
    description = State()
    price = State()
    contact = State()
    photo = State()


# ==========================================
# ОБЩАЯ НАВИГАЦИЯ, ВЫБОР ГОРОДА, СТАТИСТИКА, РЕФЕРАЛЫ
# ==========================================
def start_keyboard(user_id: int, city_disp: str) -> InlineKeyboardMarkup:
    city_btn = f"📍 Город: {city_disp}" if city_disp else "📍 Выбрать город (Вся РФ)"
    rows = [
        [InlineKeyboardButton(text=city_btn, callback_data="city:menu:0")],
        [
            InlineKeyboardButton(text="🛍 Магазины", callback_data="role:buyer:0"),
            InlineKeyboardButton(text="📡 Рядом со мной", callback_data="b_nearby"),
        ],
        [
            InlineKeyboardButton(text="🔍 Поиск", callback_data="b_search"),
            InlineKeyboardButton(text="🔥 Акции дня", callback_data="b_discounts:0"),
        ],
        [
            InlineKeyboardButton(text="📣 Хочу купить", callback_data="want:new"),
            InlineKeyboardButton(text="❤️ Избранное", callback_data="fav:menu"),
        ],
        [InlineKeyboardButton(text="♻️ Вейп-барахолка (Б/У)", callback_data="flea:menu")],
        [InlineKeyboardButton(text="🏪 Я продавец (мой магазин)", callback_data="role:seller")],
        [
            InlineKeyboardButton(text="📊 Продажи (24ч)", callback_data="stats:24h"),
            InlineKeyboardButton(text="🎁 Пригласи друга", callback_data="ref:menu"),
        ],
    ]
    add_admin_contact_btn(rows)
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(text="👑 Админ-панель", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def show_main_menu(bot: Bot, user_id: int):
    users_cnt = await db.get_users_count()
    city_disp, city_norm = await db.get_user_city(user_id)
    shops_in_scope = await db.get_active_shops(city_norm)
    all_cities = await db.get_active_cities()
    scope_txt = f"г. <b>{html.escape(city_disp)}</b>" if city_disp else "<b>🇷🇺 Вся Россия</b>"

    text = (
        "💨 <b>Добро пожаловать в VapeРадар!</b>\n"
        "<i>Единая онлайн-витрина вейп-шопов и барахолка по всей России прямо в Telegram.</i>\n\n"
        f"📍 Текущий регион: {scope_txt}\n"
        f"🏪 Открытых магазинов здесь: <b>{len(shops_in_scope)}</b>\n"
        f"🗺 Городов в сети: <b>{len(all_cities)}</b> | 👥 Участников: <b>{users_cnt}</b>\n\n"
        "<b>Возможности бота:</b>\n"
        "• 🏙 Поиск магазинов по любому городу РФ и рядом по геолокации\n"
        "• 🔍 Умный поиск вкусов, жиж, одноразок и POD-систем\n"
        "• 📣 Запрос «Хочу купить» сразу во все магазины вашего города\n"
        "• ♻️ Барахолка (Б/У) с личной встречей и отправкой по РФ\n"
        "• 🏪 Открытие своего магазина с импортом Excel и статистикой\n\n"
        "🔞 <i>Продолжая пользоваться ботом, вы подтверждаете, что вам исполнилось 18 лет.</i>"
    )
    await show_screen(bot, user_id, text, reply_markup=start_keyboard(user_id, city_disp))


async def render_city_menu(bot: Bot, user_id: int, page: int = 0):
    cities = await db.get_active_cities()
    page_items, page, total_pages = paginate(cities, page, per_page=8)
    cur_city, _ = await db.get_user_city(user_id)

    rows = [
        [InlineKeyboardButton(text="🔎 Найти город по названию", callback_data="city:search")],
        [InlineKeyboardButton(text="🇷🇺 Смотреть всю Россию", callback_data="city:all")],
    ]
    start_idx = page * 8
    for offset, c in enumerate(page_items):
        idx = start_idx + offset
        rows.append([InlineKeyboardButton(
            text=f"🏙 {c['city']} ({c['shops_cnt']} маг.)",
            callback_data=f"city:pick:{idx}",
        )])
    add_nav_row(rows, "city:menu", page, total_pages)
    rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])

    cur_txt = f"<b>{html.escape(cur_city)}</b>" if cur_city else "<b>Вся Россия</b>"
    text = (
        f"📍 <b>Выбор города</b> (сейчас: {cur_txt})\n\n"
        "Выберите город из списка подключённых или нажмите <b>«🔎 Найти город по названию»</b>:"
    )
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@common_router.callback_query(F.data.startswith("city:menu:"))
async def cb_city_menu(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    page = int(callback.data.split(":")[2])
    await render_city_menu(bot, callback.from_user.id, page)
    await callback.answer()


@common_router.callback_query(F.data == "city:all")
async def cb_city_all(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await db.set_user_city(callback.from_user.id, "")
    await callback.answer("Регион: Вся Россия")
    await show_main_menu(bot, callback.from_user.id)


@common_router.callback_query(F.data.startswith("city:pick:"))
async def cb_city_pick(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    idx = int(callback.data.split(":")[2])
    cities = await db.get_active_cities()
    if 0 <= idx < len(cities):
        chosen = await db.set_user_city(callback.from_user.id, cities[idx]["city"])
        await callback.answer(f"Выбран город: {chosen}")
    else:
        await callback.answer("Список городов обновился")
    await show_main_menu(bot, callback.from_user.id)


@common_router.callback_query(F.data == "city:search")
async def cb_city_search(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(CitySearchState.waiting_query)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="city:menu:0")]])
    await show_screen(
        bot,
        callback.from_user.id,
        "🔎 Введите название вашего города (например: <i>Москва</i>, <i>Казань</i>, <i>Воткинск</i>):",
        reply_markup=kb,
    )
    await callback.answer()


@common_router.message(CitySearchState.waiting_query)
async def process_city_search(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    q = (message.text or "").strip()
    if len(q) < 2:
        await show_screen(bot, message.from_user.id, "⚠️ Введите минимум 2 буквы названия города:")
        return
    await state.clear()
    matches = await db.search_active_cities(q)
    if len(matches) == 1:
        await db.set_user_city(message.from_user.id, matches[0]["city"])
        await show_main_menu(bot, message.from_user.id)
        return
    if len(matches) > 1:
        all_cities = await db.get_active_cities()
        idx_map = {c["city_norm"]: i for i, c in enumerate(all_cities)}
        rows = []
        for m in matches[:10]:
            idx = idx_map.get(m["city_norm"], 0)
            rows.append([InlineKeyboardButton(text=f"🏙 {m['city']} ({m['shops_cnt']} маг.)", callback_data=f"city:pick:{idx}")])
        rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="city:menu:0")])
        await show_screen(bot, message.from_user.id, f"🔎 Найдено несколько городов по запросу «{html.escape(q)}»:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        return

    chosen = await db.set_user_city(message.from_user.id, q)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏪 Открыть первый магазин в городе", callback_data="role:seller")],
        [InlineKeyboardButton(text="🇷🇺 Смотреть всю Россию", callback_data="city:all")],
        [InlineKeyboardButton(text="🏠 В главное меню", callback_data="start_menu")],
    ])
    await show_screen(
        bot,
        message.from_user.id,
        f"📍 Город <b>{html.escape(chosen)}</b> сохранён!\n\n"
        f"В вашем городе пока нет подключённых магазинов. Вы можете смотреть товары с доставкой по всей России или открыть первый магазин в «{html.escape(chosen)}».",
        reply_markup=kb,
    )


@common_router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, bot: Bot):
    ref_id = 0
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].startswith("ref_"):
        raw = parts[1][4:]
        if raw.isdigit():
            ref_id = int(raw)
    await db.register_user(message.from_user.id, message.from_user.username, referred_by=ref_id)
    await state.clear()
    await delete_msg_safe(message)
    await drop_old_screen(bot, message.from_user.id)
    await reset_anchor(bot, message.from_user.id)
    await show_main_menu(bot, message.from_user.id)


@common_router.message(F.text == "🏠 Главное меню")
async def reply_main_menu(message: Message, state: FSMContext, bot: Bot):
    await db.register_user(message.from_user.id, message.from_user.username)
    await state.clear()
    await delete_msg_safe(message)
    await drop_old_screen(bot, message.from_user.id)
    await show_main_menu(bot, message.from_user.id)


@common_router.message(F.text == "📍 Сменить город")
async def reply_change_city(message: Message, state: FSMContext, bot: Bot):
    await db.register_user(message.from_user.id, message.from_user.username)
    await state.clear()
    await delete_msg_safe(message)
    await drop_old_screen(bot, message.from_user.id)
    await render_city_menu(bot, message.from_user.id, 0)


@common_router.message(F.text == "🔍 Поиск товаров")
async def reply_search(message: Message, state: FSMContext, bot: Bot):
    await db.register_user(message.from_user.id, message.from_user.username)
    await state.clear()
    await delete_msg_safe(message)
    await drop_old_screen(bot, message.from_user.id)
    await state.set_state(SearchState.waiting_query)
    city_disp, _ = await db.get_user_city(message.from_user.id)
    scope = f"в г. {html.escape(city_disp)}" if city_disp else "по всей России"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]])
    await show_screen(
        bot,
        message.from_user.id,
        f"🔍 <b>Поиск товаров ({scope})</b>\n\nВведите название, бренд, вкус или цвет (например: <i>XROS</i>, <i>HQD</i> или <i>манго</i>):",
        reply_markup=kb,
    )


@common_router.callback_query(F.data == "start_menu")
async def cb_start_menu(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await db.register_user(callback.from_user.id, callback.from_user.username)
    await state.clear()
    await show_main_menu(bot, callback.from_user.id)
    await callback.answer()


@common_router.callback_query(F.data == "stats:24h")
async def cb_stats_24h(callback: CallbackQuery, bot: Bot):
    users_cnt = await db.get_users_count()
    city_disp, city_norm = await db.get_user_city(callback.from_user.id)
    scope = f"г. {html.escape(city_disp)}" if city_disp else "Вся Россия"
    total_orders, total_rev, rows = await db.get_sales_stats_24h(city_norm)

    lines = [
        f"📊 <b>Статистика продаж за 24 часа ({scope})</b>\n",
        f"👥 Участников в боте: <b>{users_cnt}</b>",
        f"✅ Завершённых сделок: <b>{total_orders}</b>",
        f"💰 Общая сумма продаж: <b>{total_rev} ₽</b>\n",
    ]
    if rows:
        lines.append("<b>По магазинам:</b>")
        for idx, r in enumerate(rows[:15], 1):
            c_txt = f" ({html.escape(r['shop_city'])})" if not city_norm and r["shop_city"] else ""
            lines.append(f"{idx}. {html.escape(r['shop_name'])}{c_txt} — {r['orders_cnt']} шт. на <b>{r['total_sum']} ₽</b>")
    else:
        lines.append("<i>За последние 24 часа подтверждённых продаж пока нет.</i>")
    lines.append("\n<i>Учитываются заказы, подтверждённые и продавцом, и покупателем.</i>")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="stats:24h")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
    ])
    await show_screen(bot, callback.from_user.id, "\n".join(lines), reply_markup=kb)
    await callback.answer()


@common_router.callback_query(F.data == "ref:menu")
async def cb_ref_menu(callback: CallbackQuery, bot: Bot):
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{callback.from_user.id}"
    cnt = await db.get_referral_count(callback.from_user.id)
    shops_cnt = await db.get_referred_shops_count(callback.from_user.id)
    top = await db.get_top_referrers(5)

    lines = [
        "🎁 <b>Партнёрская и реферальная программа</b>\n",
        f"Ваша личная ссылка (нажмите, чтобы скопировать):\n<code>{link}</code>\n",
        f"👥 Приглашено пользователей: <b>{cnt}</b>",
        f"🏪 Подключено магазинов по вашей ссылке: <b>{shops_cnt}</b>\n",
        "🔥 <b>Бонус для продавцов:</b> если по вашей ссылке откроется и оплатит подписку новый магазин — ваш магазин автоматически получит <b>+14 дней бесплатной подписки</b>!\n",
    ]
    if top:
        lines.append("🏆 <b>Топ пригласивших:</b>")
        for idx, t in enumerate(top, 1):
            lines.append(f"{idx}. {html.escape(t['ref_name'])} — <b>{t['cnt']}</b> чел.")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]
    ])
    await show_screen(bot, callback.from_user.id, "\n".join(lines), reply_markup=kb)
    await callback.answer()


# ==========================================
# АДМИН-ПАНЕЛЬ (МОДЕРАЦИЯ, ТАРИФЫ, VIP, ВЕРИФИКАЦИЯ, РАССЫЛКА, БЭКАП)
# ==========================================
def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


async def render_admin_menu(bot: Bot, user_id: int):
    users_cnt = await db.get_users_count()
    pending = await db.get_pending_shops()
    all_shops = await db.get_all_approved_shops()
    active = await db.get_active_shops("")
    pay_reqs = await db.get_pending_payment_requests()

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📩 Заявки на открытие ({len(pending)})", callback_data="adm:pending")],
        [InlineKeyboardButton(text=f"💰 Заявки на оплату ({len(pay_reqs)})", callback_data="adm:payments")],
        [InlineKeyboardButton(text=f"🏪 Магазины, VIP и статус ({len(all_shops)})", callback_data="adm:shops:0")],
        [
            InlineKeyboardButton(text="💳 Реквизиты", callback_data="adm:requisites"),
            InlineKeyboardButton(text="🗺 Тарифы городов", callback_data="adm:tariffs"),
        ],
        [InlineKeyboardButton(text="📢 Рассылка сообщений", callback_data="adm:broadcast")],
        [
            InlineKeyboardButton(text="💾 Бэкап БД", callback_data="adm:backup"),
            InlineKeyboardButton(text="📥 Восстановить БД", callback_data="adm:restore"),
        ],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
    ])
    text = (
        f"👑 <b>Админ-панель (Вся Россия)</b>\n\n"
        f"• Участников в боте: <b>{users_cnt}</b>\n"
        f"• Активных магазинов: <b>{len(active)}</b> / {len(all_shops)}\n"
        f"• Заявок на открытие: <b>{len(pending)}</b>\n"
        f"• Ждут подтверждения оплаты: <b>{len(pay_reqs)}</b>"
    )
    await show_screen(bot, user_id, text, reply_markup=kb)


@admin_router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    if not is_admin(message.from_user.id):
        return
    await state.clear()
    await drop_old_screen(bot, message.from_user.id)
    await render_admin_menu(bot, message.from_user.id)


@admin_router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await state.clear()
    await render_admin_menu(bot, callback.from_user.id)
    await callback.answer()


# --- ТАРИФЫ ПО ГОРОДАМ ---
async def render_admin_tariffs(bot: Bot, user_id: int):
    tariffs = await db.get_all_city_tariffs()
    rows = [[InlineKeyboardButton(text="➕ Задать тариф для города", callback_data="adm:add_tariff")]]
    lines = ["🗺 <b>Региональные тарифы подписки</b>\n"]
    if tariffs:
        for idx, t in enumerate(tariffs):
            url_txt = " (со ссылкой)" if t["pay_url"] else ""
            lines.append(f"• <b>{html.escape(t['city'])}</b> — {t['price']} ₽/мес{url_txt}")
            rows.append([InlineKeyboardButton(text=f"🗑 Удалить тариф: {t['city']}", callback_data=f"adm:del_tar:{idx}")])
    else:
        lines.append("<i>Отдельные тарифы для городов пока не заданы (используются общие реквизиты).</i>")
    rows.append([InlineKeyboardButton(text="🔙 В админ-панель", callback_data="adm:menu")])
    await show_screen(bot, user_id, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data == "adm:tariffs")
async def cb_admin_tariffs(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await render_admin_tariffs(bot, callback.from_user.id)
    await callback.answer()


@admin_router.callback_query(F.data == "adm:add_tariff")
async def cb_add_tariff(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminTariffState.waiting_line)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm:tariffs")]])
    await show_screen(
        bot,
        callback.from_user.id,
        "🗺 Отправьте тариф в формате:\n<code>Город | Цена | Ссылка_на_оплату</code>\n\n"
        "<i>Ссылка необязательна. Примеры:\n"
        "Москва | 2500 | https://yookassa.ru/...\n"
        "Воткинск | 500</i>",
        reply_markup=kb,
    )
    await callback.answer()


@admin_router.message(AdminTariffState.waiting_line)
async def save_admin_tariff(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    if not is_admin(message.from_user.id):
        return
    parts = [p.strip() for p in (message.text or "").split("|")]
    if len(parts) < 2 or not parts[0] or not parts[1].isdigit():
        await show_screen(bot, message.from_user.id, "⚠️ Неверный формат. Пример: <code>Казань | 1500</code> или <code>Москва | 2500 | https://...</code>")
        return
    pay_url = parts[2] if len(parts) >= 3 and is_valid_url(parts[2]) else ""
    await state.clear()
    await db.set_city_tariff(parts[0], int(parts[1]), pay_url)
    await render_admin_tariffs(bot, message.from_user.id)


@admin_router.callback_query(F.data.startswith("adm:del_tar:"))
async def cb_del_tariff(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    idx = int(callback.data.split(":")[2])
    tariffs = await db.get_all_city_tariffs()
    if 0 <= idx < len(tariffs):
        await db.delete_city_tariff(tariffs[idx]["city_norm"])
    await callback.answer("Тариф удалён")
    await render_admin_tariffs(bot, callback.from_user.id)


# --- БЭКАП И ВОССТАНОВЛЕНИЕ БД ---
@admin_router.callback_query(F.data == "adm:backup")
async def cb_admin_backup(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    if not os.path.exists(db.DB_PATH):
        await callback.answer("Файл базы данных не найден", show_alert=True)
        return
    await bot.send_document(
        callback.from_user.id,
        FSInputFile(db.DB_PATH, filename="vape_shops_backup.db"),
        caption="💾 <b>Резервная копия базы данных VapeРадар.</b>",
    )
    await callback.answer("Бэкап отправлен в чат")


@admin_router.callback_query(F.data == "adm:restore")
async def cb_admin_restore(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminRestoreDBState.waiting_file)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm:menu")]])
    await show_screen(bot, callback.from_user.id, "📥 Отправьте файл резервной копии (<code>.db</code>) документом:", reply_markup=kb)
    await callback.answer()


@admin_router.message(AdminRestoreDBState.waiting_file, F.document)
async def process_admin_restore(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    if not is_admin(message.from_user.id):
        return
    doc = message.document
    if not (doc.file_name or "").endswith(".db"):
        await show_screen(bot, message.from_user.id, "⚠️ Нужен файл с расширением <code>.db</code>.")
        return
    await state.clear()
    tmp_path = db.DB_PATH + ".tmp"
    try:
        file_obj = await bot.get_file(doc.file_id)
        await bot.download_file(file_obj.file_path, tmp_path)
        os.replace(tmp_path, db.DB_PATH)
        await db.init_db()
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="👑 В админ-панель", callback_data="adm:menu")]])
        await show_screen(bot, message.from_user.id, "✅ <b>База данных успешно восстановлена!</b>", reply_markup=kb)
    except Exception as e:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        await show_screen(bot, message.from_user.id, f"❌ Ошибка восстановления: {html.escape(str(e))}")


# --- РАССЫЛКА (ВСЯ РФ ИЛИ КОНКРЕТНЫЙ ГОРОД) ---
@admin_router.callback_query(F.data == "adm:broadcast")
async def cb_admin_broadcast(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Всем участникам", callback_data="adm_bc:all")],
        [InlineKeyboardButton(text="🛍 Только покупателям", callback_data="adm_bc:buyers")],
        [InlineKeyboardButton(text="🏪 Только продавцам", callback_data="adm_bc:sellers")],
        [InlineKeyboardButton(text="🔙 В админ-панель", callback_data="adm:menu")],
    ])
    await show_screen(bot, callback.from_user.id, "📢 <b>Рекламная рассылка</b>\nВыберите аудиторию:", reply_markup=kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_bc:"))
async def cb_admin_bc_target(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    target = callback.data.split(":")[1]
    await state.set_state(BroadcastState.waiting_city)
    await state.update_data(target=target)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🇷🇺 По всей России", callback_data="adm_bc_allcities")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:menu")],
    ])
    await show_screen(bot, callback.from_user.id, "🏙 Введите <b>название города</b> для таргетированной рассылки или нажмите «По всей России»:", reply_markup=kb)
    await callback.answer()


@admin_router.callback_query(F.data == "adm_bc_allcities", BroadcastState.waiting_city)
async def cb_admin_bc_allcities(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(city_norm="", city_label="Вся Россия")
    await state.set_state(BroadcastState.waiting_content)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm:menu")]])
    await show_screen(bot, callback.from_user.id, "✍️ Отправьте сообщение для рассылки (текст или <b>фото с подписью</b>):", reply_markup=kb)
    await callback.answer()


@admin_router.message(BroadcastState.waiting_city)
async def msg_admin_bc_city(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    disp, norm = db.normalize_city(message.text or "")
    if not norm:
        await show_screen(bot, message.from_user.id, "⚠️ Введите название города текстом:")
        return
    await state.update_data(city_norm=norm, city_label=disp)
    await state.set_state(BroadcastState.waiting_content)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm:menu")]])
    await show_screen(bot, message.from_user.id, f"✍️ Регион: <b>{html.escape(disp)}</b>.\nОтправьте сообщение для рассылки (текст или фото):", reply_markup=kb)


@admin_router.message(BroadcastState.waiting_content)
async def process_broadcast(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    if not is_admin(message.from_user.id):
        return
    data = await state.get_data()
    await state.clear()
    targets = await db.get_broadcast_targets(data["target"], data.get("city_norm", ""))
    photo_id = message.photo[-1].file_id if message.photo else None
    text = message.caption or message.text or ""
    if not photo_id and not text:
        await show_screen(bot, message.from_user.id, "⚠️ Рассылка отменена: пустое сообщение.")
        return

    await show_screen(bot, message.from_user.id, f"⏳ Идёт рассылка ({html.escape(data.get('city_label', 'РФ'))}) на <b>{len(targets)}</b> чел...")
    ok, fail = 0, 0
    for uid in targets:
        try:
            if photo_id:
                await bot.send_photo(uid, photo=photo_id, caption=text)
            else:
                await bot.send_message(uid, text)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="👑 В админ-панель", callback_data="adm:menu")]])
    await show_screen(bot, message.from_user.id, f"✅ <b>Рассылка завершена!</b>\nДоставлено: <b>{ok}</b>\nОшибок: <b>{fail}</b>", reply_markup=kb)


# --- РЕКВИЗИТЫ И ЗАЯВКИ НА ОПЛАТУ ---
async def render_admin_requisites(bot: Bot, user_id: int):
    req = await db.get_setting("payment_details", "")
    text = (
        "💳 <b>Общие реквизиты для оплаты подписки</b>\n\n"
        f"{html.escape(req) if req else '<i>Реквизиты пока не заданы.</i>'}"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить реквизиты", callback_data="adm:edit_req")],
        [InlineKeyboardButton(text="🔙 В админ-панель", callback_data="adm:menu")],
    ])
    await show_screen(bot, user_id, text, reply_markup=kb)


@admin_router.callback_query(F.data == "adm:requisites")
async def cb_admin_requisites(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await render_admin_requisites(bot, callback.from_user.id)
    await callback.answer()


@admin_router.callback_query(F.data == "adm:edit_req")
async def cb_admin_edit_req(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await state.set_state(AdminRequisitesState.waiting_text)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="adm:requisites")]])
    await show_screen(bot, callback.from_user.id, "✏️ Отправьте текст реквизитов для оплаты подписки:", reply_markup=kb)
    await callback.answer()


@admin_router.message(AdminRequisitesState.waiting_text)
async def save_admin_requisites(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    if not is_admin(message.from_user.id):
        return
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Отправьте реквизиты текстом:")
        return
    await state.clear()
    await db.set_setting("payment_details", val)
    await render_admin_requisites(bot, message.from_user.id)


async def render_admin_payments(bot: Bot, user_id: int):
    reqs = await db.get_pending_payment_requests()
    rows = [[InlineKeyboardButton(text=f"💰 {r['shop_name']} ({r['shop_city']})", callback_data=f"adm_payview:{r['id']}")] for r in reqs]
    rows.append([InlineKeyboardButton(text="🔙 В админ-панель", callback_data="adm:menu")])
    text = "💰 <b>Заявки на подтверждение оплаты подписки:</b>" if reqs else "Новых заявок на подтверждение оплаты нет."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data == "adm:payments")
async def cb_admin_payments(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await render_admin_payments(bot, callback.from_user.id)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_payview:"))
async def cb_admin_pay_view(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    req_id = int(callback.data.split(":")[1])
    req = await db.get_payment_request(req_id)
    if not req:
        await callback.answer("Заявка не найдена", show_alert=True)
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить оплату (+30 дн.)", callback_data=f"adm_pay_ok:{req_id}")],
        [InlineKeyboardButton(text="❌ Отклонить оплату", callback_data=f"adm_pay_no:{req_id}")],
        [InlineKeyboardButton(text="🔙 К списку оплат", callback_data="adm:payments")],
    ])
    text = (
        f"💰 <b>Заявка на оплату #{req['id']}</b>\n\n"
        f"🏪 Магазин: <b>{html.escape(req['shop_name'])}</b> ({html.escape(req['shop_city'])})\n"
        f"👤 Продавец: {html.escape(req['owner_username'])} (ID: <code>{req['owner_id']}</code>)"
    )
    await show_screen(bot, callback.from_user.id, text, reply_markup=kb)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_pay_ok:") | F.data.startswith("adm_pay_no:"))
async def cb_admin_pay_decision(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    action, req_id = callback.data.split(":")
    req_id = int(req_id)
    req = await db.get_payment_request(req_id)
    if not req or req["status"] != "pending":
        await callback.answer("Заявка уже обработана", show_alert=True)
        if callback.message.message_id == USER_LAST_MSG.get(callback.from_user.id):
            await render_admin_payments(bot, callback.from_user.id)
        return

    if action == "adm_pay_ok":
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
                        f"Магазин «{html.escape(req['shop_name'])}», пришедший по вашей ссылке, оплатил подписку.\n"
                        f"Вашему магазину «{html.escape(ref_shop_name)}» начислено <b>+14 дней бесплатно</b>!\n"
                        f"Статус: {format_time_left(ref_exp)}",
                    )
                else:
                    await bot.send_message(
                        ref_uid,
                        f"🎁 Магазин «{html.escape(req['shop_name'])}», пришедший по вашей ссылке, оплатил подписку! "
                        f"Если откроете свой магазин, напишите администратору за бонусом.",
                    )
            except Exception:
                pass
        await callback.answer("✅ Оплата подтверждена (+30 дн.)", show_alert=True)
    else:
        await db.update_payment_request_status(req_id, "rejected")
        try:
            rows = []
            add_admin_contact_btn(rows)
            await bot.send_message(
                req["owner_id"],
                f"❌ <b>Заявка на оплату для «{html.escape(req['shop_name'])}» отклонена.</b>\nСвяжитесь с администратором.",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
            )
        except Exception:
            pass
        await callback.answer("❌ Оплата отклонена", show_alert=True)

    if callback.message.message_id != USER_LAST_MSG.get(callback.from_user.id):
        try:
            mark = "✅ Оплата подтверждена (+30 дн.)" if action == "adm_pay_ok" else "❌ Оплата отклонена"
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🏪 Открыть магазин в админке", callback_data=f"adm_shop:{req['shop_id']}")],
                [InlineKeyboardButton(text="👑 Админ-панель", callback_data="adm:menu")],
            ])
            await callback.message.edit_text(callback.message.html_text + f"\n\n<b>{mark}</b>", reply_markup=kb)
        except Exception:
            pass
    else:
        await render_admin_payments(bot, callback.from_user.id)


# --- ЗАЯВКИ НА ОТКРЫТИЕ, ВЕРИФИКАЦИЯ, VIP И УПРАВЛЕНИЕ МАГАЗИНАМИ ---
async def render_admin_pending_list(bot: Bot, user_id: int):
    pending = await db.get_pending_shops()
    rows = [[InlineKeyboardButton(text=f"⏳ {s['name']} ({s['city']})", callback_data=f"adm_shop:{s['id']}")] for s in pending]
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="adm:menu")])
    text = "📩 <b>Заявки на открытие магазинов:</b>" if pending else "Новых заявок пока нет."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data == "adm:pending")
async def adm_pending_list(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await render_admin_pending_list(bot, callback.from_user.id)
    await callback.answer()


async def render_admin_shops_list(bot: Bot, user_id: int, page: int = 0):
    shops = await db.get_all_approved_shops()
    page_items, page, total_pages = paginate(shops, page, per_page=8)
    rows = []
    for s in page_items:
        icon = "🟢" if "Активен" in format_time_left(s["expires_at"]) else "🔴"
        vip = "⭐" if s["is_vip"] else ""
        ver = "✅" if s["is_verified"] else ""
        rows.append([InlineKeyboardButton(text=f"{icon}{vip}{ver} {s['name']} ({s['city']})", callback_data=f"adm_shop:{s['id']}")])
    add_nav_row(rows, "adm:shops", page, total_pages)
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="adm:menu")])
    text = f"🏪 <b>Управление магазинами ({len(shops)}):</b>" if shops else "Одобренных магазинов пока нет."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data.startswith("adm:shops:"))
async def adm_shops_list(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await render_admin_shops_list(bot, callback.from_user.id, int(callback.data.split(":")[2]))
    await callback.answer()


async def render_admin_shop_card(bot: Bot, user_id: int, shop_id: int):
    s = await db.get_shop_by_id(shop_id)
    if not s:
        return
    rows = []
    if s["status"] == "pending":
        rows.append([InlineKeyboardButton(text="✅ Одобрить (дать 24ч)", callback_data=f"adm_app:{shop_id}")])
        rows.append([InlineKeyboardButton(text="❌ Отклонить", callback_data=f"adm_rej:{shop_id}")])
    else:
        rows.append([
            InlineKeyboardButton(text="⭐ VIP: ВКЛ" if s["is_vip"] else "☆ VIP: ВЫКЛ", callback_data=f"adm_vip:{shop_id}"),
            InlineKeyboardButton(text="✅ Проверен: ДА" if s["is_verified"] else "☑️ Проверен: НЕТ", callback_data=f"adm_vertog:{shop_id}"),
        ])
        rows.append([
            InlineKeyboardButton(text="💳 +30 дн.", callback_data=f"adm_ext30:{shop_id}"),
            InlineKeyboardButton(text="⏱ +24 часа", callback_data=f"adm_ext1:{shop_id}"),
        ])
        rows.append([
            InlineKeyboardButton(text="🏙 Город", callback_data=f"adm_edit:{shop_id}:city"),
            InlineKeyboardButton(text="✏️ Название", callback_data=f"adm_edit:{shop_id}:name"),
        ])
        rows.append([
            InlineKeyboardButton(text="📍 Адрес", callback_data=f"adm_edit:{shop_id}:address"),
            InlineKeyboardButton(text="🕒 График", callback_data=f"adm_edit:{shop_id}:work_hours"),
        ])
        rows.append([InlineKeyboardButton(text="🗺 Ссылка на карту", callback_data=f"adm_edit:{shop_id}:map_url")])
        rows.append([InlineKeyboardButton(text="⛔️ Скрыть (отключить доступ)", callback_data=f"adm_stop:{shop_id}")])
        rows.append([InlineKeyboardButton(text="🗑 Удалить магазин", callback_data=f"adm_del:{shop_id}")])
    rows.append([InlineKeyboardButton(text="🔙 К списку", callback_data="adm:shops:0")])

    ver_txt = "✅ Проверенный" if s["is_verified"] else "Нет"
    vip_txt = "⭐ VIP-топ" if s["is_vip"] else "Обычный"
    text = (
        f"🏪 <b>{html.escape(s['name'])}</b>\n"
        f"🏙 Город: <b>{html.escape(s['city'])}</b>\n"
        f"👤 Владелец: {html.escape(s['owner_username'])} (ID: <code>{s['owner_id']}</code>)\n"
        f"📍 Адрес: {html.escape(s['address'])}\n"
        f"🕒 График: {html.escape(s['work_hours'])}\n"
        f"🚚 Доставка: {DELIVERY_LABELS.get(s['delivery'] or '', 'Только самовывоз')}\n"
        f"🌟 Статус: {vip_txt} | Верификация: {ver_txt}\n"
        f"⏳ Доступ: {format_time_left(s['expires_at'])}"
    )
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data.startswith("adm_shop:"))
async def adm_shop_card(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    await render_admin_shop_card(bot, callback.from_user.id, int(callback.data.split(":")[1]))
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_vip:"))
async def adm_toggle_vip(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    shop_id = int(callback.data.split(":")[1])
    new_vip = await db.toggle_shop_vip(shop_id)
    await callback.answer("⭐ VIP включён!" if new_vip else "VIP снят")
    await render_admin_shop_card(bot, callback.from_user.id, shop_id)


@admin_router.callback_query(F.data.startswith("adm_vertog:"))
async def adm_toggle_ver(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    shop_id = int(callback.data.split(":")[1])
    s = await db.get_shop_by_id(shop_id)
    if s:
        new_v = 0 if s["is_verified"] else 1
        await db.set_shop_verified(shop_id, new_v)
        await callback.answer("✅ Значок выдан!" if new_v else "Значок снят")
        await render_admin_shop_card(bot, callback.from_user.id, shop_id)


@admin_router.callback_query(F.data.startswith("adm_ver_ok:") | F.data.startswith("adm_ver_no:"))
async def adm_verify_decision(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    action, shop_id = callback.data.split(":")
    shop_id = int(shop_id)
    s = await db.get_shop_by_id(shop_id)
    if not s:
        await callback.answer("Магазин не найден", show_alert=True)
        return
    if action == "adm_ver_ok":
        await db.set_shop_verified(shop_id, 1)
        try:
            await bot.send_message(s["owner_id"], f"✅ <b>Магазин «{html.escape(s['name'])}» прошёл проверку!</b>\nТеперь рядом с вашим названием отображается значок «✅ Проверенный магазин».")
        except Exception:
            pass
        mark = "✅ Верификация одобрена"
    else:
        try:
            await bot.send_message(s["owner_id"], f"❌ Заявка на верификацию «{html.escape(s['name'])}» отклонена. Отправьте чёткое фото вывески или витрины.")
        except Exception:
            pass
        mark = "❌ Верификация отклонена"
    try:
        await callback.message.edit_caption((callback.message.caption or "") + f"\n\n<b>{mark}</b>", reply_markup=None)
    except Exception:
        pass
    await callback.answer(mark)


@admin_router.callback_query(F.data.startswith("adm_edit:"))
async def adm_start_edit(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    _, shop_id, field = callback.data.split(":")
    labels = {
        "city": "новый город",
        "name": "новое название магазина",
        "address": "новый адрес",
        "work_hours": "новое время работы",
        "map_url": "ссылку на 2ГИС / Яндекс Карты (https://...)",
    }
    await state.set_state(AdminEditShopState.waiting_value)
    await state.update_data(shop_id=int(shop_id), field=field)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=f"adm_shop:{shop_id}")]])
    await show_screen(bot, callback.from_user.id, f"✏️ Введите {labels[field]}:", reply_markup=kb)
    await callback.answer()


@admin_router.message(AdminEditShopState.waiting_value)
async def adm_save_edit(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    if not is_admin(message.from_user.id):
        return
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите значение текстом:")
        return
    data = await state.get_data()
    await state.clear()
    await db.update_shop_field(data["shop_id"], data["field"], val)
    await render_admin_shop_card(bot, message.from_user.id, data["shop_id"])


@admin_router.callback_query(F.data.startswith("adm_app:"))
async def adm_approve(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    shop_id = int(callback.data.split(":")[1])
    s = await db.get_shop_by_id(shop_id)
    if not s:
        await callback.answer("Не найдено", show_alert=True)
        return
    await db.approve_shop_24h(shop_id)
    await db.ensure_default_categories(shop_id)
    try:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏪 Открыть мой магазин", callback_data="role:seller")]])
        await bot.send_message(
            s["owner_id"],
            f"🎉 <b>Ваша заявка на магазин «{html.escape(s['name'])}» (г. {html.escape(s['city'])}) одобрена!</b>\n\n"
            f"У вас есть <b>24 часа</b>, чтобы заполнить ассортимент (можно загрузить Excel/CSV) и оплатить подписку.",
            reply_markup=kb,
        )
    except Exception:
        pass
    await callback.answer("✅ Одобрено на 24 часа!", show_alert=True)
    if callback.message.message_id != USER_LAST_MSG.get(callback.from_user.id):
        try:
            kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="🏪 Открыть магазин в админке", callback_data=f"adm_shop:{shop_id}")],
                [InlineKeyboardButton(text="👑 Админ-панель", callback_data="adm:menu")],
            ])
            await callback.message.edit_text(callback.message.html_text + "\n\n<b>✅ Заявка одобрена (выдано 24ч)</b>", reply_markup=kb)
        except Exception:
            pass
    else:
        await render_admin_shop_card(bot, callback.from_user.id, shop_id)


@admin_router.callback_query(F.data.startswith("adm_rej:"))
async def adm_reject(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    shop_id = int(callback.data.split(":")[1])
    s = await db.get_shop_by_id(shop_id)
    if s:
        await db.reject_shop(shop_id)
        try:
            await bot.send_message(s["owner_id"], "❌ Ваша заявка на создание магазина отклонена администратором.")
        except Exception:
            pass
    await callback.answer("Заявка отклонена")
    if callback.message.message_id != USER_LAST_MSG.get(callback.from_user.id):
        try:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="👑 Админ-панель", callback_data="adm:menu")]])
            await callback.message.edit_text(callback.message.html_text + "\n\n<b>❌ Заявка отклонена</b>", reply_markup=kb)
        except Exception:
            pass
    else:
        await render_admin_pending_list(bot, callback.from_user.id)


@admin_router.callback_query(F.data.startswith("adm_ext30:") | F.data.startswith("adm_ext1:"))
async def adm_extend(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    action, shop_id = callback.data.split(":")
    shop_id, days = int(shop_id), (30 if action == "adm_ext30" else 1)
    s = await db.get_shop_by_id(shop_id)
    if not s:
        return
    new_exp = await db.extend_shop_days(shop_id, days)
    try:
        await bot.send_message(s["owner_id"], f"✅ <b>Доступ к магазину «{html.escape(s['name'])}» продлён на {days} дн.!</b>\nСтатус: {format_time_left(new_exp)}")
    except Exception:
        pass
    await callback.answer(f"Продлено на {days} дн.", show_alert=True)
    await render_admin_shop_card(bot, callback.from_user.id, shop_id)


@admin_router.callback_query(F.data.startswith("adm_stop:"))
async def adm_stop(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    shop_id = int(callback.data.split(":")[1])
    s = await db.get_shop_by_id(shop_id)
    if s:
        await db.disable_shop_access(shop_id)
        try:
            await bot.send_message(s["owner_id"], "⛔️ Доступ к вашему магазину приостановлен администратором.")
        except Exception:
            pass
    await callback.answer("Доступ отключен")
    await render_admin_shop_card(bot, callback.from_user.id, shop_id)


@admin_router.callback_query(F.data.startswith("adm_del:"))
async def adm_del(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await db.delete_shop(int(callback.data.split(":")[1]))
    await callback.answer("Магазин удалён")
    await render_admin_shops_list(bot, callback.from_user.id, 0)
	# ==========================================
# КАБИНЕТ ПРОДАВЦА (ИМПОРТ EXCEL, ГЕО, ДОСТАВКА, ВЕРИФИКАЦИЯ)
# ==========================================
def seller_dashboard_kb(is_verified: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="📦 Ассортимент и импорт Excel", callback_data="s_cats")],
        [
            InlineKeyboardButton(text="📊 Статистика", callback_data="s_stats"),
            InlineKeyboardButton(text="👥 Сотрудники", callback_data="s_staff"),
        ],
        [
            InlineKeyboardButton(text="🕒 График", callback_data="s_edit:work_hours"),
            InlineKeyboardButton(text="🚚 Доставка", callback_data="s_delivery"),
        ],
        [
            InlineKeyboardButton(text="🗺 Ссылка карты", callback_data="s_edit:map_url"),
            InlineKeyboardButton(text="📍 Геометка", callback_data="s_geo"),
        ],
        [InlineKeyboardButton(text="💳 Оплатить / Продлить подписку", callback_data="s_pay")],
    ]
    if not is_verified:
        rows.append([InlineKeyboardButton(text="✅ Пройти верификацию (значок)", callback_data="s_verify")])
    add_admin_contact_btn(rows)
    rows.append([InlineKeyboardButton(text="🔄 Главное меню", callback_data="start_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def render_seller_dashboard(bot: Bot, user_id: int):
    shop = await db.get_shop_by_owner(user_id)
    if not shop:
        rows = [[InlineKeyboardButton(text="📝 Подать заявку на открытие магазина", callback_data="s_apply")]]
        add_admin_contact_btn(rows)
        rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])
        await show_screen(
            bot,
            user_id,
            "🏪 <b>Кабинет продавца</b>\n\nОткройте свой вейп-шоп в любом городе России! "
            "После одобрения откроется доступ на <b>24 часа</b> для настройки и оплаты подписки.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    if shop["status"] == "pending":
        rows = []
        add_admin_contact_btn(rows, "💬 Написать администратору")
        rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])
        await show_screen(bot, user_id, f"⏳ <b>Заявка на «{html.escape(shop['name'])}» ({html.escape(shop['city'])}) на рассмотрении.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        return

    if shop["status"] == "rejected":
        rows = [[InlineKeyboardButton(text="📝 Подать заявку повторно", callback_data="s_apply")]]
        add_admin_contact_btn(rows)
        rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])
        await show_screen(bot, user_id, "❌ <b>Ваша заявка отклонена администратором.</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        return

    badges = (" ⭐ VIP" if shop["is_vip"] else "") + (" ✅ Проверен" if shop["is_verified"] else "")
    geo_status = "✅ указана" if (shop["lat"] and shop["lon"]) else "не указана"
    text = (
        f"🏪 <b>{html.escape(shop['name'])}{badges}</b>\n"
        f"🏙 Город: <b>{html.escape(shop['city'])}</b>\n"
        f"📍 Адрес: {html.escape(shop['address'])}\n"
        f"🕒 График: {html.escape(shop['work_hours'])}\n"
        f"🚚 Доставка: {DELIVERY_LABELS.get(shop['delivery'] or '', 'Только самовывоз')}\n"
        f"📡 Геометка для поиска рядом: {geo_status}\n\n"
        f"⏳ <b>Доступ:</b> {format_time_left(shop['expires_at'])}"
    )
    await show_screen(bot, user_id, text, reply_markup=seller_dashboard_kb(shop["is_verified"]))


@seller_router.callback_query(F.data == "role:seller")
async def open_seller_cabinet(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await render_seller_dashboard(bot, callback.from_user.id)
    await callback.answer()


# --- ДОСТАВКА, ГЕОМЕТКА И ВЕРИФИКАЦИЯ МАГАЗИНА ---
@seller_router.callback_query(F.data == "s_delivery")
async def cb_seller_delivery(callback: CallbackQuery, bot: Bot):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏪 Только самовывоз", callback_data="s_deliv_set:")],
        [InlineKeyboardButton(text="🚚 Доставка по городу", callback_data="s_deliv_set:city")],
        [InlineKeyboardButton(text="📦 Отправка по РФ (СДЭК / Почта)", callback_data="s_deliv_set:rf")],
        [InlineKeyboardButton(text="🚚 По городу и 📦 по всей РФ", callback_data="s_deliv_set:both")],
        [InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")],
    ])
    await show_screen(bot, callback.from_user.id, "🚚 <b>Выберите доступные варианты доставки:</b>", reply_markup=kb)
    await callback.answer()


@seller_router.callback_query(F.data.startswith("s_deliv_set:"))
async def cb_seller_delivery_set(callback: CallbackQuery, bot: Bot):
    val = callback.data.split(":", 1)[1]
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if shop:
        await db.update_shop_field(shop["id"], "delivery", val)
    await callback.answer("Вариант доставки обновлён")
    await render_seller_dashboard(bot, callback.from_user.id)


@seller_router.callback_query(F.data == "s_geo")
async def cb_seller_geo(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(SellerGeoState.waiting_location)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await show_screen(
        bot,
        callback.from_user.id,
        "📍 <b>Геометка магазина</b>\n\nОтправьте геопозицию вашей точки через скрепку (📎 → Геопозиция), чтобы покупатели находили вас в разделе «📡 Рядом со мной»:",
        reply_markup=kb,
    )
    await callback.answer()


@seller_router.message(SellerGeoState.waiting_location, F.location)
async def save_seller_geo(message: Message, state: FSMContext, bot: Bot):
    lat, lon = message.location.latitude, message.location.longitude
    await delete_msg_safe(message)
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.update_shop_geo(shop["id"], lat, lon)
    await render_seller_dashboard(bot, message.from_user.id)


@seller_router.callback_query(F.data == "s_verify")
async def cb_seller_verify(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(SellerVerifyState.waiting_photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await show_screen(
        bot,
        callback.from_user.id,
        "✅ <b>Получение значка «Проверенный магазин»</b>\n\nОтправьте фото вашей вывески или витрины магазина — администратор проверит его и выдаст значок доверия:",
        reply_markup=kb,
    )
    await callback.answer()


@seller_router.message(SellerVerifyState.waiting_photo, F.photo)
async def save_seller_verify(message: Message, state: FSMContext, bot: Bot):
    photo_id = message.photo[-1].file_id
    await delete_msg_safe(message)
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        adm_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Одобрить значок", callback_data=f"adm_ver_ok:{shop['id']}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"adm_ver_no:{shop['id']}"),
        ]])
        try:
            await bot.send_photo(
                ADMIN_ID,
                photo=photo_id,
                caption=f"🛡 <b>Запрос на верификацию магазина!</b>\n🏪 {html.escape(shop['name'])} ({html.escape(shop['city'])})\n📍 {html.escape(shop['address'])}\n👤 {html.escape(shop['owner_username'])}",
                reply_markup=adm_kb,
            )
        except Exception:
            pass
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")]])
    await show_screen(bot, message.from_user.id, "✅ Фото отправлено администратору на проверку!", reply_markup=kb)


# --- СТАТИСТИКА И СОТРУДНИКИ ---
@seller_router.callback_query(F.data == "s_stats")
async def seller_stats(callback: CallbackQuery, bot: Bot):
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if not shop:
        return
    st = await db.get_shop_personal_stats(shop["id"])
    rating_line = f"⭐ {st['avg_rating']} ({st['reviews_cnt']} отз.)" if st["reviews_cnt"] else "пока нет отзывов"
    text = (
        f"📊 <b>Статистика «{html.escape(shop['name'])}»</b>\n\n"
        f"👀 Просмотров магазина: <b>{st['views']}</b>\n"
        f"🌟 Рейтинг: <b>{rating_line}</b>\n\n"
        f"📅 <b>За 7 дней:</b> {st['c7']} сделок на <b>{st['s7']} ₽</b>\n"
        f"🗓 <b>За 30 дней:</b> {st['c30']} сделок на <b>{st['s30']} ₽</b>\n"
        f"🏆 <b>За всё время:</b> {st['call']} сделок на <b>{st['sall']} ₽</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")]])
    await show_screen(bot, callback.from_user.id, text, reply_markup=kb)
    await callback.answer()


async def render_seller_staff(bot: Bot, user_id: int):
    shop = await db.get_shop_by_owner(user_id)
    if not shop:
        return
    staff_ids = await db.get_shop_staff(shop["id"])
    rows = [[InlineKeyboardButton(text="➕ Добавить сотрудника по ID", callback_data="s_add_staff")]]
    for uid in staff_ids:
        rows.append([InlineKeyboardButton(text=f"🗑 Удалить сотрудника ID {uid}", callback_data=f"s_del_staff:{uid}")])
    rows.append([InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")])
    text = "👥 <b>Сотрудники магазина</b>\nДобавленные сотрудники получают заявки на заказы и запросы «Хочу купить» вместе с вами."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@seller_router.callback_query(F.data == "s_staff")
async def cb_seller_staff(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await render_seller_staff(bot, callback.from_user.id)
    await callback.answer()


@seller_router.callback_query(F.data == "s_add_staff")
async def cb_add_staff(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(AddStaffState.waiting_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="s_staff")]])
    await show_screen(bot, callback.from_user.id, "Введите числовой <b>Telegram ID</b> сотрудника:", reply_markup=kb)
    await callback.answer()


@seller_router.message(AddStaffState.waiting_id)
async def save_staff(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val.isdigit():
        await show_screen(bot, message.from_user.id, "⚠️ Введите числовой Telegram ID:")
        return
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.add_shop_staff(shop["id"], int(val))
    await render_seller_staff(bot, message.from_user.id)


@seller_router.callback_query(F.data.startswith("s_del_staff:"))
async def cb_del_staff(callback: CallbackQuery, bot: Bot):
    uid = int(callback.data.split(":")[1])
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if shop:
        await db.remove_shop_staff(shop["id"], uid)
    await callback.answer("Сотрудник удалён")
    await render_seller_staff(bot, callback.from_user.id)


# --- ОПЛАТА ПОДПИСКИ (С УЧЁТОМ РЕГИОНАЛЬНЫХ ТАРИФОВ) ---
@seller_router.callback_query(F.data == "s_pay")
async def seller_pay_screen(callback: CallbackQuery, bot: Bot):
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if not shop:
        return
    tariff = await db.get_city_tariff(shop["city_norm"])
    req_text = await db.get_setting("payment_details", "")
    rows = []

    price_line = f"💰 Тариф для г. {html.escape(shop['city'])}: <b>{tariff['price']} ₽ / 30 дней</b>\n\n" if tariff else ""
    if tariff and is_valid_url(tariff["pay_url"]):
        rows.append([InlineKeyboardButton(text=f"💳 Перейти к оплате ({tariff['price']} ₽)", url=tariff["pay_url"])])

    if req_text or (tariff and tariff["pay_url"]):
        req_block = f"<b>Реквизиты для перевода:</b>\n{html.escape(req_text)}\n\n" if req_text else ""
        text = (
            f"💳 <b>Оплата подписки для «{html.escape(shop['name'])}»</b>\n\n"
            f"{price_line}{req_block}"
            f"После оплаты нажмите <b>«✅ Подписка оплачена»</b>."
        )
        rows.append([InlineKeyboardButton(text="✅ Подписка оплачена", callback_data="s_paid_confirm")])
    else:
        text = f"💳 <b>Оплата подписки</b>\n\n{price_line}Реквизиты ещё не добавлены. Свяжитесь с администратором."
    add_admin_contact_btn(rows)
    rows.append([InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")])
    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@seller_router.callback_query(F.data == "s_paid_confirm")
async def seller_paid_confirm(callback: CallbackQuery, bot: Bot):
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if not shop:
        return
    req_id = await db.create_payment_request(shop["id"], callback.from_user.id)
    if req_id is None:
        await callback.answer("Заявка на проверку оплаты уже отправлена.", show_alert=True)
        return
    adm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить оплату (+30 дн.)", callback_data=f"adm_pay_ok:{req_id}")],
        [InlineKeyboardButton(text="❌ Отклонить оплату", callback_data=f"adm_pay_no:{req_id}")],
    ])
    try:
        await bot.send_message(
            ADMIN_ID,
            f"💰 <b>Продавец отметил подписку как оплаченную!</b>\n\n"
            f"🏪 Магазин: <b>{html.escape(shop['name'])}</b> ({html.escape(shop['city'])})\n"
            f"👤 Продавец: {html.escape(shop['owner_username'])} (ID: <code>{shop['owner_id']}</code>)",
            reply_markup=adm_kb,
        )
    except Exception:
        pass
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")]])
    await show_screen(bot, callback.from_user.id, "✅ <b>Заявка об оплате отправлена администратору!</b>", reply_markup=kb)
    await callback.answer()


# --- ПОДАЧА ЗАЯВКИ НА МАГАЗИН (С ГОРОДОМ) ---
@seller_router.callback_query(F.data == "s_apply")
async def start_apply(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(ShopApplyState.city)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await show_screen(bot, callback.from_user.id, "1/4. Введите <b>город</b>, в котором находится ваш вейп-шоп (например: <i>Москва</i>, <i>Казань</i>, <i>Воткинск</i>):", reply_markup=kb)
    await callback.answer()


@seller_router.message(ShopApplyState.city)
async def apply_city(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    disp, norm = db.normalize_city(message.text or "")
    if len(norm) < 2:
        await show_screen(bot, message.from_user.id, "⚠️ Введите корректное название города:")
        return
    await state.update_data(city=disp)
    await state.set_state(ShopApplyState.name)
    await show_screen(bot, message.from_user.id, f"2/4. Город: <b>{html.escape(disp)}</b>.\nВведите <b>название</b> вашего вейп-шопа:")


@seller_router.message(ShopApplyState.name)
async def apply_name(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите название текстом:")
        return
    await state.update_data(name=val)
    await state.set_state(ShopApplyState.address)
    await show_screen(bot, message.from_user.id, "3/4. Введите <b>адрес</b> магазина (улица, дом, ориентир):")


@seller_router.message(ShopApplyState.address)
async def apply_address(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите адрес текстом:")
        return
    await state.update_data(address=val)
    await state.set_state(ShopApplyState.work_hours)
    await show_screen(bot, message.from_user.id, "4/4. Укажите <b>время работы</b> (например: 10:00–22:00):")


@seller_router.message(ShopApplyState.work_hours)
async def apply_hours(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Укажите время работы текстом:")
        return
    data = await state.get_data()
    await state.clear()
    u = await db.get_user(message.from_user.id)
    ref_by = u["referred_by"] if u else 0
    username = f"@{message.from_user.username}" if message.from_user.username else str(message.from_user.id)
    shop_id = await db.create_shop_request(
        message.from_user.id, username, data["city"], data["name"], data["address"], val, referred_by=ref_by
    )
    adm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Одобрить (дать 24ч)", callback_data=f"adm_app:{shop_id}")],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"adm_rej:{shop_id}")],
    ])
    try:
        await bot.send_message(
            ADMIN_ID,
            f"📩 <b>Новая заявка на открытие магазина!</b>\n\n"
            f"🏙 Город: <b>{html.escape(data['city'])}</b>\n"
            f"🏪 {html.escape(data['name'])}\n📍 {html.escape(data['address'])}\n🕒 {html.escape(val)}\n"
            f"👤 {username} (ID: <code>{message.from_user.id}</code>)",
            reply_markup=adm_kb,
        )
    except Exception:
        pass
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏠 В главное меню", callback_data="start_menu")]])
    await show_screen(bot, message.from_user.id, "✅ <b>Заявка отправлена администратору!</b>", reply_markup=kb)


@seller_router.callback_query(F.data.startswith("s_edit:"))
async def start_seller_edit(callback: CallbackQuery, state: FSMContext, bot: Bot):
    field = callback.data.split(":")[1]
    await state.set_state(SellerEditShopState.waiting_value)
    await state.update_data(field=field)
    prompt = "🕒 Введите новое время работы:" if field == "work_hours" else "🗺 Отправьте ссылку на точку в 2ГИС или Яндекс Картах (https://...):"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await show_screen(bot, callback.from_user.id, prompt, reply_markup=kb)
    await callback.answer()


@seller_router.message(SellerEditShopState.waiting_value)
async def save_seller_edit(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    data = await state.get_data()
    if data["field"] == "map_url" and not is_valid_url(val):
        await show_screen(bot, message.from_user.id, "⚠️ Ссылка должна начинаться с <code>https://</code> или <code>http://</code>:")
        return
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите текст:")
        return
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.update_shop_field(shop["id"], data["field"], val)
    await render_seller_dashboard(bot, message.from_user.id)


# --- ФИКСИРОВАННЫЕ КАТЕГОРИИ, ТОВАРЫ И ИМПОРТ EXCEL/CSV ---
async def render_seller_categories(bot: Bot, user_id: int):
    shop = await db.get_shop_by_owner(user_id)
    if not shop:
        return
    await db.ensure_default_categories(shop["id"])
    cats = await db.get_categories(shop["id"])
    rows = [
        [InlineKeyboardButton(text="➕ Добавить товар", callback_data="s_pick_cat_add")],
        [InlineKeyboardButton(text="📥 Импорт прайса (Excel / CSV)", callback_data="s_import")],
    ]
    for c in cats:
        rows.append([InlineKeyboardButton(text=c["name"], callback_data=f"s_cat:{c['id']}")])
    rows.append([InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")])
    await show_screen(
        bot,
        user_id,
        "📦 <b>Ассортимент магазина</b>\nДобавляйте товары по одному или загрузите весь прайс файлом Excel/CSV:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@seller_router.callback_query(F.data == "s_cats")
async def seller_categories(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await render_seller_categories(bot, callback.from_user.id)
    await callback.answer()


@seller_router.callback_query(F.data == "s_import")
async def cb_seller_import(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(SellerImportState.waiting_file)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="s_cats")]])
    await show_screen(
        bot,
        callback.from_user.id,
        "📥 <b>Массовый импорт прайса (.xlsx или .csv)</b>\n\n"
        "Отправьте файл с колонками (первая строка — заголовки):\n"
        "<code>Категория | Название | Вкусы/цвета | Цена | Старая цена</code>\n\n"
        "<i>Пример строки:\n"
        "Жидкости | Hotspot | Манго, Арбуз, Кола | 450 | 550\n"
        "POD-системы | XROS 4 | Черный, Синий | 2900 | 0</i>",
        reply_markup=kb,
    )
    await callback.answer()


@seller_router.message(SellerImportState.waiting_file, F.document)
async def process_seller_import(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    doc = message.document
    fname = (doc.file_name or "").lower()
    if not (fname.endswith(".xlsx") or fname.endswith(".csv")):
        await show_screen(bot, message.from_user.id, "⚠️ Нужен файл формата <code>.xlsx</code> или <code>.csv</code>.")
        return

    shop = await db.get_shop_by_owner(message.from_user.id)
    if not shop:
        await state.clear()
        return

    buf = io.BytesIO()
    try:
        file_obj = await bot.get_file(doc.file_id)
        await bot.download_file(file_obj.file_path, buf)
        buf.seek(0)
        raw_rows = []
        if fname.endswith(".xlsx"):
            wb = load_workbook(buf, read_only=True, data_only=True)
            ws = wb.active
            for row in ws.iter_rows(values_only=True):
                raw_rows.append([str(c).strip() if c is not None else "" for c in row])
        else:
            raw_text = buf.read().decode("utf-8-sig", errors="ignore")
            delim = ";" if ";" in raw_text.splitlines()[0] else ","
            for row in csv.reader(io.StringIO(raw_text), delimiter=delim):
                raw_rows.append([c.strip() for c in row])

        parsed = []
        for idx, r in enumerate(raw_rows):
            if len(r) < 4:
                continue
            if idx == 0 and any(w in r[0].lower() for w in ("катег", "category")):
                continue
            cat_name, name, variants = r[0], r[1], r[2]
            price_str = re.sub(r"[^\d]", "", r[3])
            old_str = re.sub(r"[^\d]", "", r[4]) if len(r) > 4 else ""
            if not name or not price_str.isdigit():
                continue
            parsed.append((cat_name, name, variants, int(price_str), int(old_str) if old_str.isdigit() else 0))

        await state.clear()
        if not parsed:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Назад", callback_data="s_cats")]])
            await show_screen(bot, message.from_user.id, "⚠️ Не удалось найти корректные строки товаров в файле.", reply_markup=kb)
            return

        added = await db.bulk_add_products(shop["id"], parsed)
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📦 К ассортименту", callback_data="s_cats")]])
        await show_screen(bot, message.from_user.id, f"✅ <b>Импорт завершён!</b>\nДобавлено товаров: <b>{added}</b>.", reply_markup=kb)
    except Exception as e:
        await state.clear()
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Назад", callback_data="s_cats")]])
        await show_screen(bot, message.from_user.id, f"❌ Ошибка чтения файла: {html.escape(str(e))}", reply_markup=kb)


@seller_router.callback_query(F.data == "s_pick_cat_add")
async def pick_cat_for_new_product(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if not shop:
        return
    await db.ensure_default_categories(shop["id"])
    cats = await db.get_categories(shop["id"])
    rows = [[InlineKeyboardButton(text=c["name"], callback_data=f"s_add_prod:{c['id']}")] for c in cats]
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="s_cats")])
    await show_screen(bot, callback.from_user.id, "📂 <b>Выберите категорию для нового товара:</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


async def render_seller_products(bot: Bot, user_id: int, cat_id: int, page: int = 0):
    prods = await db.get_products(cat_id, only_in_stock=False)
    page_items, page, total_pages = paginate(prods, page, per_page=8)
    rows = [[InlineKeyboardButton(text="➕ Добавить товар в эту категорию", callback_data=f"s_add_prod:{cat_id}")]]
    for p in page_items:
        mark = "🟢" if p["in_stock"] else "🔴"
        sale = "🔥" if (p["old_price"] and p["old_price"] > p["price"]) else ""
        rows.append([
            InlineKeyboardButton(text=f"{mark}{sale} {p['name']} ({p['price']} ₽)", callback_data=f"s_tog:{cat_id}:{p['id']}:{page}"),
            InlineKeyboardButton(text="✏️", callback_data=f"s_edprod:{cat_id}:{p['id']}"),
            InlineKeyboardButton(text="🗑", callback_data=f"s_del_prod:{cat_id}:{p['id']}:{page}"),
        ])
    add_nav_row(rows, f"s_catp:{cat_id}", page, total_pages)
    rows.append([InlineKeyboardButton(text="🔙 К категориям", callback_data="s_cats")])
    await show_screen(
        bot,
        user_id,
        f"💨 <b>Товары в категории ({len(prods)})</b>\n<i>• Нажмите на название — наличие (🟢/🔴)\n• ✏️ — редактировать • 🗑 — удалить</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@seller_router.callback_query(F.data.startswith("s_cat:"))
async def seller_products(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await render_seller_products(bot, callback.from_user.id, int(callback.data.split(":")[1]), 0)
    await callback.answer()


@seller_router.callback_query(F.data.startswith("s_catp:"))
async def seller_products_page(callback: CallbackQuery, bot: Bot):
    _, cat_id, page = callback.data.split(":")
    await render_seller_products(bot, callback.from_user.id, int(cat_id), int(page))
    await callback.answer()


@seller_router.callback_query(F.data.startswith("s_tog:"))
async def toggle_stock(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    cat_id, prod_id, page = int(parts[1]), int(parts[2]), int(parts[3]) if len(parts) > 3 else 0
    new_stock = await db.toggle_product_stock(prod_id)
    if new_stock == 1:
        prod = await db.get_product(prod_id)
        if prod:
            shop = await db.get_shop_by_id(prod["shop_id"])
            fav_users = await db.get_product_favorite_users(prod_id)
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="👀 Открыть товар", callback_data=f"b_prod:{prod_id}")]])
            for uid in fav_users:
                try:
                    await bot.send_message(
                        uid,
                        f"🔔 <b>Товар из вашего избранного снова в наличии!</b>\n"
                        f"💨 {html.escape(prod['name'])} — <b>{prod['price']} ₽</b>\n🏪 {html.escape(shop['name'])} ({html.escape(shop['city'])})",
                        reply_markup=kb,
                    )
                except Exception:
                    pass
    await render_seller_products(bot, callback.from_user.id, cat_id, page)
    await callback.answer("Статус наличия обновлён")


@seller_router.callback_query(F.data.startswith("s_del_prod:"))
async def del_prod(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    cat_id, prod_id, page = int(parts[1]), int(parts[2]), int(parts[3]) if len(parts) > 3 else 0
    await db.delete_product(prod_id)
    await callback.answer("Товар удалён")
    await render_seller_products(bot, callback.from_user.id, cat_id, page)


async def render_edit_product_menu(bot: Bot, user_id: int, cat_id: int, prod_id: int):
    p = await db.get_product(prod_id)
    if not p:
        return
    old_txt = f"{p['old_price']} ₽ (акция)" if p["old_price"] and p["old_price"] > p["price"] else "нет"
    desc_txt = html.escape(p["description"]) if (p["description"] or "").strip() else "<i>не задано</i>"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✏️ Название", callback_data=f"s_pf:{cat_id}:{prod_id}:name"),
            InlineKeyboardButton(text="📝 Описание", callback_data=f"s_pf:{cat_id}:{prod_id}:description"),
        ],
        [
            InlineKeyboardButton(text="💰 Цена", callback_data=f"s_pf:{cat_id}:{prod_id}:price"),
            InlineKeyboardButton(text="🔥 Старая цена", callback_data=f"s_pf:{cat_id}:{prod_id}:old_price"),
        ],
        [InlineKeyboardButton(text="🎨 Вкусы / цвета", callback_data=f"s_pf:{cat_id}:{prod_id}:variants")],
        [InlineKeyboardButton(text="🔙 К товарам", callback_data=f"s_cat:{cat_id}")],
    ])
    text = (
        f"✏️ <b>Редактирование: {html.escape(p['name'])}</b>\n\n"
        f"📝 Описание: {desc_txt}\n💰 Цена: <b>{p['price']} ₽</b>\n"
        f"🔥 Старая цена: {old_txt}\n🎨 Вкусы/цвета: <i>{html.escape(p['variants'] or 'не заданы')}</i>"
    )
    await show_screen(bot, user_id, text, reply_markup=kb)


@seller_router.callback_query(F.data.startswith("s_edprod:"))
async def cb_edit_product_menu(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    _, cat_id, prod_id = callback.data.split(":")
    await render_edit_product_menu(bot, callback.from_user.id, int(cat_id), int(prod_id))
    await callback.answer()


@seller_router.callback_query(F.data.startswith("s_pf:"))
async def cb_edit_product_field(callback: CallbackQuery, state: FSMContext, bot: Bot):
    _, cat_id, prod_id, field = callback.data.split(":")
    await state.set_state(EditProductState.waiting_value)
    await state.update_data(cat_id=int(cat_id), prod_id=int(prod_id), field=field)
    prompts = {
        "name": "Введите новое <b>название</b>:",
        "description": "Введите <b>описание</b> (или <b>-</b> чтобы очистить):",
        "price": "Введите новую <b>цену в рублях</b> (число):",
        "old_price": "Введите <b>старую цену</b> для акции (или <b>0</b> чтобы убрать акцию):",
        "variants": "Введите список <b>вкусов/цветов</b> через запятую или с новой строки (или <b>-</b> чтобы очистить):",
    }
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=f"s_edprod:{cat_id}:{prod_id}")]])
    await show_screen(bot, callback.from_user.id, prompts[field], reply_markup=kb)
    await callback.answer()


@seller_router.message(EditProductState.waiting_value)
async def save_product_field(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    data = await state.get_data()
    field = data["field"]
    if field in ("price", "old_price"):
        if not val.isdigit():
            await show_screen(bot, message.from_user.id, "⚠️ Введите только цифры:")
            return
        val = int(val)
    elif field in ("variants", "description") and val == "-":
        val = ""
    elif not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите текст:")
        return
    await state.clear()
    await db.update_product_field(data["prod_id"], field, val)
    await render_edit_product_menu(bot, message.from_user.id, data["cat_id"], data["prod_id"])


# --- ДОБАВЛЕНИЕ ТОВАРА (5 ШАГОВ, БЕЗ ОПИСАНИЯ) ---
@seller_router.callback_query(F.data.startswith("s_add_prod:"))
async def start_add_prod(callback: CallbackQuery, state: FSMContext, bot: Bot):
    cat_id = int(callback.data.split(":")[1])
    await state.set_state(AddProductState.name)
    await state.update_data(cat_id=cat_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=f"s_cat:{cat_id}")]])
    await show_screen(bot, callback.from_user.id, "1/5. Введите <b>название товара</b>:", reply_markup=kb)
    await callback.answer()


@seller_router.message(AddProductState.name)
async def prod_name(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите название текстом:")
        return
    await state.update_data(name=val)
    await state.set_state(AddProductState.variants)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без выбора вкуса/цвета", callback_data="s_prod_novar")]])
    await show_screen(
        bot,
        message.from_user.id,
        "2/5. Перечислите <b>вкусы</b> или <b>цвета</b> (через запятую или каждый с новой строки):\n<i>Например:\nМанго\nАрбуз\nКлубника</i>",
        reply_markup=kb,
    )


@seller_router.callback_query(F.data == "s_prod_novar", AddProductState.variants)
async def prod_no_variants(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(variants="")
    await state.set_state(AddProductState.price)
    await show_screen(bot, callback.from_user.id, "3/5. Введите <b>цену в рублях</b> (только число):")
    await callback.answer()


@seller_router.message(AddProductState.variants)
async def prod_variants(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите список текстом:")
        return
    await state.update_data(variants=val)
    await state.set_state(AddProductState.price)
    await show_screen(bot, message.from_user.id, "3/5. Введите <b>цену в рублях</b> (только число):")


@seller_router.message(AddProductState.price)
async def prod_price(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val.isdigit():
        await show_screen(bot, message.from_user.id, "⚠️ Введите цену цифрами:")
        return
    await state.update_data(price=int(val))
    await state.set_state(AddProductState.old_price)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без скидки (обычная цена)", callback_data="s_prod_nosale")]])
    await show_screen(bot, message.from_user.id, "4/5. Если это <b>акция</b>, введите старую (зачёркнутую) цену цифрами, иначе нажмите кнопку ниже:", reply_markup=kb)


@seller_router.callback_query(F.data == "s_prod_nosale", AddProductState.old_price)
async def prod_no_sale(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(old_price=0)
    await state.set_state(AddProductState.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="s_prod_nophoto")]])
    await show_screen(bot, callback.from_user.id, "5/5. Отправьте <b>фото товара</b> или нажмите «Без фото»:", reply_markup=kb)
    await callback.answer()


@seller_router.message(AddProductState.old_price)
async def prod_old_price(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val.isdigit():
        await show_screen(bot, message.from_user.id, "⚠️ Введите старую цену цифрами (или 0):")
        return
    await state.update_data(old_price=int(val))
    await state.set_state(AddProductState.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="s_prod_nophoto")]])
    await show_screen(bot, message.from_user.id, "5/5. Отправьте <b>фото товара</b> или нажмите «Без фото»:", reply_markup=kb)


async def finish_add_product(bot: Bot, user_id: int, state: FSMContext, photo_id: str | None):
    data = await state.get_data()
    await state.clear()
    shop = await db.get_shop_by_owner(user_id)
    if shop:
        await db.add_product(
            shop["id"], data["cat_id"], data["name"], "",
            data["price"], photo_id, data.get("variants", ""), data.get("old_price", 0),
        )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить ещё в эту категорию", callback_data=f"s_add_prod:{data['cat_id']}")],
        [InlineKeyboardButton(text="📂 Выбрать другую категорию", callback_data="s_pick_cat_add")],
        [InlineKeyboardButton(text="🔙 К товарам категории", callback_data=f"s_cat:{data['cat_id']}")],
    ])
    await show_screen(bot, user_id, f"✅ Товар <b>{html.escape(data['name'])}</b> добавлен!", reply_markup=kb)


@seller_router.callback_query(F.data == "s_prod_nophoto", AddProductState.photo)
async def prod_no_photo(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await finish_add_product(bot, callback.from_user.id, state, None)
    await callback.answer()


@seller_router.message(AddProductState.photo, F.photo)
async def prod_with_photo(message: Message, state: FSMContext, bot: Bot):
    photo_id = message.photo[-1].file_id
    await delete_msg_safe(message)
    await finish_add_product(bot, message.from_user.id, state, photo_id)


@seller_router.message(AddProductState.photo)
async def prod_photo_invalid(message: Message, bot: Bot):
    await delete_msg_safe(message)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="s_prod_nophoto")]])
    await show_screen(bot, message.from_user.id, "⚠️ Отправьте именно <b>фотографию</b> или нажмите «Без фото»:", reply_markup=kb)


# --- ОБРАБОТКА ЗАЯВОК, ДВОЙНОЕ ПОДТВЕРЖДЕНИЕ И ОТЗЫВЫ ---
def rating_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"{i}⭐", callback_data=f"rate_pick:{order_id}:{i}") for i in range(1, 6)
    ]])


@seller_router.callback_query(F.data.startswith("ord_ok:") | F.data.startswith("ord_no:"))
async def handle_order_decision(callback: CallbackQuery, bot: Bot):
    action, order_id = callback.data.split(":")
    order_id = int(order_id)
    order = await db.get_order(order_id)
    if not order or order["status"] != "new":
        await callback.answer("Заявка уже обработана", show_alert=True)
        return
    shop = await db.get_shop_by_id(order["shop_id"])
    if action == "ord_ok":
        await db.update_order_status(order_id, "accepted")
        seller_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📦 Подтвердить выдачу товара", callback_data=f"ord_s_done:{order_id}")]])
        seller_url, seller_contact_html = get_seller_contact(shop)
        buyer_rows = [[InlineKeyboardButton(text="✅ Подтвердить получение товара", callback_data=f"ord_b_done:{order_id}")]]
        if seller_url:
            buyer_rows.append([InlineKeyboardButton(text="💬 Написать продавцу", url=seller_url)])
        buyer_kb = InlineKeyboardMarkup(inline_keyboard=buyer_rows)
        try:
            await callback.message.edit_text(callback.message.html_text + "\n\n✅ <b>Заявка ПРИНЯТА.</b>", reply_markup=seller_kb)
        except Exception:
            pass
        try:
            await bot.send_message(
                order["buyer_id"],
                f"✅ <b>Заявка #{order_id} подтверждена!</b>\nМагазин «{html.escape(shop['name'])}» (г. {html.escape(shop['city'])}) ждет вас.\n"
                f"👤 Продавец: {seller_contact_html}\n📍 {html.escape(shop['address'])}\n🕒 {html.escape(shop['work_hours'])}\n\n"
                f"<i>После получения заказа нажмите кнопку ниже:</i>",
                reply_markup=buyer_kb,
            )
        except Exception:
            pass
    else:
        await db.update_order_status(order_id, "declined")
        try:
            await callback.message.edit_text(callback.message.html_text + "\n\n❌ <b>Вы ОТКЛОНИЛИ заявку.</b>")
        except Exception:
            pass
        try:
            await bot.send_message(order["buyer_id"], f"❌ Магазин «{html.escape(shop['name'])}» отклонил заявку #{order_id}.")
        except Exception:
            pass
    await callback.answer("Статус обновлён")


@seller_router.callback_query(F.data.startswith("ord_s_done:"))
async def seller_confirm_handover(callback: CallbackQuery, bot: Bot):
    order_id = int(callback.data.split(":")[1])
    order = await db.get_order(order_id)
    if not order or order["status"] not in ("accepted", "completed") or order["seller_confirmed"]:
        await callback.answer("Уже подтверждено или недоступно", show_alert=True)
        return
    updated = await db.confirm_order_party(order_id, "seller")
    shop = await db.get_shop_by_id(order["shop_id"])
    if updated["status"] == "completed":
        try:
            await callback.message.edit_text(callback.message.html_text + "\n\n🎉 <b>Сделка завершена и учтена в статистике!</b>")
        except Exception:
            pass
        try:
            await bot.send_message(
                order["buyer_id"],
                f"🎉 <b>Сделка #{order_id} в «{html.escape(shop['name'])}» завершена!</b>\nОцените магазин:",
                reply_markup=rating_kb(order_id),
            )
        except Exception:
            pass
        await callback.answer("🎉 Сделка завершена!", show_alert=True)
    else:
        try:
            await callback.message.edit_text(callback.message.html_text + "\n\n📦 <b>Выдача подтверждена.</b> Ждём покупателя.")
        except Exception:
            pass
        try:
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Подтвердить получение товара", callback_data=f"ord_b_done:{order_id}")]])
            await bot.send_message(order["buyer_id"], f"📦 Продавец «{html.escape(shop['name'])}» подтвердил выдачу заказа #{order_id}. Подтвердите получение:", reply_markup=kb)
        except Exception:
            pass
        await callback.answer("Выдача подтверждена")


@buyer_router.callback_query(F.data.startswith("ord_b_done:"))
async def buyer_confirm_receipt(callback: CallbackQuery, bot: Bot):
    order_id = int(callback.data.split(":")[1])
    order = await db.get_order(order_id)
    if not order or order["status"] not in ("accepted", "completed") or order["buyer_confirmed"]:
        await callback.answer("Уже подтверждено или недоступно", show_alert=True)
        return
    updated = await db.confirm_order_party(order_id, "buyer")
    shop = await db.get_shop_by_id(order["shop_id"])
    if updated["status"] == "completed":
        try:
            await callback.message.edit_text(
                callback.message.html_text + "\n\n🎉 <b>Сделка завершена! Оцените магазин:</b>",
                reply_markup=rating_kb(order_id),
            )
        except Exception:
            pass
        for uid in await db.get_shop_notify_ids(shop["id"]):
            try:
                await bot.send_message(uid, f"🎉 <b>Сделка #{order_id} ({order['total_price']} ₽) завершена и добавлена в статистику!</b>")
            except Exception:
                pass
        await callback.answer("🎉 Сделка завершена!", show_alert=True)
    else:
        try:
            await callback.message.edit_text(callback.message.html_text + "\n\n✅ <b>Получение подтверждено.</b> Ждём продавца.")
        except Exception:
            pass
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📦 Подтвердить выдачу товара", callback_data=f"ord_s_done:{order_id}")]])
        for uid in await db.get_shop_notify_ids(shop["id"]):
            try:
                await bot.send_message(uid, f"✅ Покупатель подтвердил получение заказа #{order_id}. Подтвердите выдачу:", reply_markup=kb)
            except Exception:
                pass
        await callback.answer("Получение подтверждено")


@buyer_router.callback_query(F.data.startswith("rate_pick:"))
async def cb_rate_pick(callback: CallbackQuery, state: FSMContext, bot: Bot):
    _, order_id, stars = callback.data.split(":")
    order_id, stars = int(order_id), int(stars)
    order = await db.get_order(order_id)
    if not order or order["rated"]:
        await callback.answer("Вы уже оценили этот заказ", show_alert=True)
        return
    await state.set_state(ReviewState.waiting_text)
    await state.update_data(order_id=order_id, shop_id=order["shop_id"], rating=stars)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Отправить без комментария", callback_data="rate_skip")]])
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await show_screen(bot, callback.from_user.id, f"⭐ Вы поставили <b>{stars}/5</b>.\nНапишите короткий отзыв о магазине или нажмите кнопку ниже:", reply_markup=kb)
    await callback.answer()


@buyer_router.callback_query(F.data == "rate_skip", ReviewState.waiting_text)
async def cb_rate_skip(callback: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    name = f"@{callback.from_user.username}" if callback.from_user.username else callback.from_user.full_name
    await db.add_review(data["shop_id"], data["order_id"], callback.from_user.id, name, data["rating"], "")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏠 Главное меню", callback_data="start_menu")]])
    await show_screen(bot, callback.from_user.id, "✅ Спасибо! Ваша оценка сохранена.", reply_markup=kb)
    await callback.answer()


@buyer_router.message(ReviewState.waiting_text)
async def msg_rate_text(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    data = await state.get_data()
    await state.clear()
    name = f"@{message.from_user.username}" if message.from_user.username else message.from_user.full_name
    await db.add_review(data["shop_id"], data["order_id"], message.from_user.id, name, data["rating"], (message.text or "").strip())
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏠 Главное меню", callback_data="start_menu")]])
    await show_screen(bot, message.from_user.id, "✅ Спасибо! Ваш отзыв опубликован.", reply_markup=kb)


# ==========================================
# «ХОЧУ КУПИТЬ» (ПО ГОРОДУ ПОКУПАТЕЛЯ)
# ==========================================
@buyer_router.callback_query(F.data == "want:new")
async def cb_want_new(callback: CallbackQuery, state: FSMContext, bot: Bot):
    city_disp, city_norm = await db.get_user_city(callback.from_user.id)
    if not city_norm:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📍 Выбрать мой город", callback_data="city:menu:0")],
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
        ])
        await show_screen(bot, callback.from_user.id, "📍 Чтобы отправить запрос «Хочу купить», сначала выберите ваш город — тогда запрос получат именно магазины рядом с вами.", reply_markup=kb)
        await callback.answer()
        return

    await state.set_state(WantBuyState.waiting_text)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="start_menu")]])
    await show_screen(
        bot,
        callback.from_user.id,
        f"📣 <b>Запрос «Хочу купить» в магазины г. {html.escape(city_disp)}</b>\n\n"
        f"Напишите, что вы ищете (например: <i>Картридж XROS 0.6 Ом</i>). Продавцы с наличием сами пришлют вам цену!",
        reply_markup=kb,
    )
    await callback.answer()


@buyer_router.message(WantBuyState.waiting_text)
async def process_want_query(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    q = (message.text or "").strip()
    if len(q) < 3:
        await show_screen(bot, message.from_user.id, "⚠️ Опишите чуть подробнее, что вы ищете:")
        return
    await state.clear()
    city_disp, city_norm = await db.get_user_city(message.from_user.id)
    shops = await db.get_active_shops(city_norm)
    if not shops:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏠 Главное меню", callback_data="start_menu")]])
        await show_screen(bot, message.from_user.id, f"😔 В г. {html.escape(city_disp)} сейчас нет открытых магазинов.", reply_markup=kb)
        return

    uname = f"@{message.from_user.username}" if message.from_user.username else message.from_user.full_name
    req_id = await db.create_want_request(message.from_user.id, uname, city_disp, q)

    sent_shops = 0
    for s in shops:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Есть в наличии (ответить)", callback_data=f"want_reply:{req_id}:{s['id']}")]])
        delivered = False
        for uid in await db.get_shop_notify_ids(s["id"]):
            try:
                await bot.send_message(
                    uid,
                    f"📣 <b>Покупатель из г. {html.escape(city_disp)} ищет товар (запрос #{req_id})!</b>\n\n"
                    f"🔎 Ищет: <b>{html.escape(q)}</b>\n\nЕсли товар есть в «{html.escape(s['name'])}», нажмите кнопку ниже:",
                    reply_markup=kb,
                )
                delivered = True
            except Exception:
                pass
        if delivered:
            sent_shops += 1

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏠 Главное меню", callback_data="start_menu")]])
    await show_screen(bot, message.from_user.id, f"✅ <b>Запрос отправлен в {sent_shops} магазинов г. {html.escape(city_disp)}!</b>\nОжидайте предложения с ценами.", reply_markup=kb)


@seller_router.callback_query(F.data.startswith("want_reply:"))
async def cb_want_reply(callback: CallbackQuery, state: FSMContext, bot: Bot):
    _, req_id, shop_id = callback.data.split(":")
    await state.set_state(WantReplyState.waiting_offer)
    await state.update_data(req_id=int(req_id), shop_id=int(shop_id))
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await show_screen(bot, callback.from_user.id, "💬 Напишите ваше предложение покупателю (укажите цену, вкус/цвет и наличие):", reply_markup=kb)
    await callback.answer()


@seller_router.message(WantReplyState.waiting_offer)
async def process_want_offer(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    offer = (message.text or "").strip()
    if not offer:
        await show_screen(bot, message.from_user.id, "⚠️ Напишите предложение текстом:")
        return
    data = await state.get_data()
    await state.clear()
    req = await db.get_want_request(data["req_id"])
    shop = await db.get_shop_by_id(data["shop_id"])
    if req and shop:
        seller_url, seller_contact_html = get_seller_contact(shop)
        rows = [[InlineKeyboardButton(text=f"🏪 Открыть «{shop['name']}»", callback_data=f"b_shop:{shop['id']}")]]
        if seller_url:
            rows.append([InlineKeyboardButton(text="💬 Написать продавцу", url=seller_url)])
        try:
            await bot.send_message(
                req["buyer_id"],
                f"🎯 <b>Ответ на ваш запрос «{html.escape(req['query_text'])}»!</b>\n\n"
                f"🏪 Магазин: <b>{html.escape(shop['name'])}</b> ({html.escape(shop['city'])})\n"
                f"👤 Продавец: {seller_contact_html}\n📍 {html.escape(shop['address'])}\n💬 {html.escape(offer)}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
            )
        except Exception:
            pass
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏪 В кабинет", callback_data="role:seller")]])
    await show_screen(bot, message.from_user.id, "✅ Ваше предложение отправлено покупателю!", reply_markup=kb)


# ==========================================
# ПОКУПАТЕЛЬ (РЯДОМ, МАГАЗИНЫ, АКЦИИ, ИЗБРАННОЕ, ПОИСК, КОРЗИНА)
# ==========================================
@buyer_router.callback_query(F.data == "b_nearby")
async def cb_nearby(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(NearbyState.waiting_location)
    geo_kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📍 Отправить мою геолокацию", request_location=True)],
            [KeyboardButton(text="🏠 Главное меню")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await drop_old_screen(bot, callback.from_user.id)
    msg = await bot.send_message(
        callback.from_user.id,
        "📡 <b>Поиск ближайших магазинов</b>\n\nНажмите кнопку <b>«📍 Отправить мою геолокацию»</b> внизу — бот покажет ближайшие точки и расстояние до них:",
        reply_markup=geo_kb,
    )
    USER_LAST_MSG[callback.from_user.id] = msg.message_id
    await callback.answer()


@buyer_router.message(NearbyState.waiting_location, F.location)
async def process_nearby_location(message: Message, state: FSMContext, bot: Bot):
    lat, lon = message.location.latitude, message.location.longitude
    await delete_msg_safe(message)
    await state.clear()
    await reset_anchor(bot, message.from_user.id)
    await drop_old_screen(bot, message.from_user.id)

    found = await db.get_nearby_shops(lat, lon, max_km=50.0)
    rows = []
    for dist, s in found[:10]:
        ver = "✅ " if s["is_verified"] else ""
        rows.append([InlineKeyboardButton(
            text=f"📍 {format_distance(dist)} — {ver}{s['name']} ({s['address']})",
            callback_data=f"b_shop:{s['id']}",
        )])
    rows.append([InlineKeyboardButton(text="🏙 Выбрать город вручную", callback_data="city:menu:0")])
    rows.append([InlineKeyboardButton(text="🏠 Главное меню", callback_data="start_menu")])
    text = (
        "📡 <b>Ближайшие магазины (в радиусе 50 км):</b>"
        if found else "😔 Рядом (в радиусе 50 км) нет магазинов с указанной геометкой. Попробуйте поиск по городу."
    )
    await show_screen(bot, message.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@buyer_router.callback_query(F.data.startswith("b_discounts:"))
async def cb_discounts(callback: CallbackQuery, bot: Bot):
    page = int(callback.data.split(":")[1])
    city_disp, city_norm = await db.get_user_city(callback.from_user.id)
    prods = await db.get_discount_products(city_norm)
    page_items, page, total_pages = paginate(prods, page, per_page=8)

    rows = []
    for p in page_items:
        vip = "⭐ " if p["is_vip"] else ""
        c_txt = f" [{p['shop_city']}]" if not city_norm else ""
        rows.append([InlineKeyboardButton(
            text=f"🔥 {vip}{p['name']} — {p['price']} ₽ (было {p['old_price']} ₽){c_txt}",
            callback_data=f"b_prod:{p['id']}",
        )])
    add_nav_row(rows, "b_discounts", page, total_pages)
    rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])
    scope = f"в г. {html.escape(city_disp)}" if city_disp else "по всей России"
    text = f"🔥 <b>Акции и скидки дня ({scope}):</b>" if prods else f"😔 Сейчас нет активных акций ({scope})."
    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@buyer_router.callback_query(F.data == "fav:menu")
async def cb_fav_menu(callback: CallbackQuery, bot: Bot):
    shops = await db.get_user_favorite_shops(callback.from_user.id)
    prods = await db.get_user_favorite_products(callback.from_user.id)
    rows = []
    for s in shops:
        rows.append([InlineKeyboardButton(text=f"🏪 {s['name']} ({s['city']})", callback_data=f"b_shop:{s['id']}")])
    for p in prods:
        mark = "🟢" if p["in_stock"] else "🔴"
        rows.append([InlineKeyboardButton(text=f"{mark} {p['name']} — {p['price']} ₽ ({p['shop_name']})", callback_data=f"b_prod:{p['id']}")])
    rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])
    text = (
        "❤️ <b>Ваше избранное</b>\n<i>Если товар снова появится в наличии — бот пришлёт уведомление!</i>"
        if (shops or prods) else "❤️ В избранном пока пусто. Добавляйте магазины и товары кнопкой ❤️."
    )
    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("fav_tog:"))
async def cb_fav_toggle(callback: CallbackQuery, bot: Bot):
    _, item_type, item_id = callback.data.split(":")
    item_id = int(item_id)
    added = await db.toggle_favorite(callback.from_user.id, item_type, item_id)
    await callback.answer("❤️ Добавлено в избранное!" if added else "💔 Удалено из избранного")
    if item_type == "shop":
        await render_shop(bot, callback.from_user.id, item_id)
    else:
        await render_product(bot, callback.from_user.id, item_id)


@buyer_router.callback_query(F.data == "b_search")
async def cb_start_search(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(SearchState.waiting_query)
    city_disp, _ = await db.get_user_city(callback.from_user.id)
    scope = f"в г. {html.escape(city_disp)}" if city_disp else "по всей России"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 Назад", callback_data="role:buyer:0")]])
    await show_screen(bot, callback.from_user.id, f"🔍 <b>Поиск товаров ({scope})</b>\nВведите название, бренд, вкус или цвет:", reply_markup=kb)
    await callback.answer()


@buyer_router.message(SearchState.waiting_query)
async def process_search_query(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    query = (message.text or "").strip()
    await state.clear()
    if len(query) < 2:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔍 Попробовать снова", callback_data="b_search")]])
        await show_screen(bot, message.from_user.id, "⚠️ Введите минимум 2 символа.", reply_markup=kb)
        return
    city_disp, city_norm = await db.get_user_city(message.from_user.id)
    results = await db.search_active_products(query, city_norm)
    rows = []
    if results:
        for r in results[:20]:
            vip = "⭐ " if r["is_vip"] else ""
            c_txt = f" [{r['shop_city']}]" if not city_norm else ""
            rows.append([InlineKeyboardButton(text=f"{vip}{r['name']} — {r['price']} ₽ ({r['shop_name']}){c_txt}", callback_data=f"b_prod:{r['id']}")])
        scope = f"в г. {html.escape(city_disp)}" if city_disp else "по РФ"
        text = f"🔍 <b>Результаты «{html.escape(query)}» ({scope})</b> — найдено {len(results)}:"
    else:
        text = f"😔 По запросу «{html.escape(query)}» ничего не найдено.\nОтправьте запрос <b>«📣 Хочу купить»</b> — продавцы сами ответят!"
        rows.append([InlineKeyboardButton(text="📣 Отправить запрос «Хочу купить»", callback_data="want:new")])
        if city_norm:
            rows.append([InlineKeyboardButton(text="🇷🇺 Искать по всей России", callback_data="city:all")])
    rows.append([InlineKeyboardButton(text="🔍 Новый поиск", callback_data="b_search")])
    rows.append([InlineKeyboardButton(text="🏙 Все магазины", callback_data="role:buyer:0")])
    await show_screen(bot, message.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@buyer_router.callback_query(F.data.startswith("role:buyer"))
async def show_shops_list(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    parts = callback.data.split(":")
    page = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 0
    city_disp, city_norm = await db.get_user_city(callback.from_user.id)
    shops = await db.get_active_shops(city_norm)
    scope = f"г. {html.escape(city_disp)}" if city_disp else "🇷🇺 Вся Россия"

    if not shops:
        rows = [[InlineKeyboardButton(text="📍 Выбрать другой город", callback_data="city:menu:0")]]
        if city_norm:
            rows.append([InlineKeyboardButton(text="🇷🇺 Показать всю Россию", callback_data="city:all")])
        rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])
        await show_screen(bot, callback.from_user.id, f"😔 В регионе <b>{scope}</b> пока нет открытых магазинов.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
        await callback.answer()
        return

    page_items, page, total_pages = paginate(shops, page, per_page=8)
    rows = [[
        InlineKeyboardButton(text="🔍 Поиск", callback_data="b_search"),
        InlineKeyboardButton(text="📍 Сменить город", callback_data="city:menu:0"),
    ]]
    for s in page_items:
        prefix = ("⭐" if s["is_vip"] else "") + ("✅" if s["is_verified"] else "")
        prefix = (prefix + " ") if prefix else "🏪 "
        rat = f" • {s['avg_rating']}★" if s["reviews_cnt"] else ""
        loc = s["address"] if city_norm else f"{s['city']}, {s['address']}"
        rows.append([InlineKeyboardButton(text=f"{prefix}{s['name']}{rat} | {loc}", callback_data=f"b_shop:{s['id']}")])
    add_nav_row(rows, "role:buyer", page, total_pages)
    rows.append([InlineKeyboardButton(text="🏠 Главное меню", callback_data="start_menu")])
    await show_screen(bot, callback.from_user.id, f"🏙 <b>Вейп-шопы ({scope})</b> — всего {len(shops)}:\nВыберите магазин:", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


async def render_shop(bot: Bot, user_id: int, shop_id: int) -> bool:
    shop = await db.get_shop_by_id(shop_id)
    if not shop:
        return False
    cats = await db.get_buyer_categories(shop_id)
    cnt, total = await db.get_cart_summary(user_id, shop_id)
    avg_r, r_cnt = await db.get_shop_rating(shop_id)
    is_fav = await db.is_favorite(user_id, "shop", shop_id)

    rows = []
    if cnt > 0:
        rows.append([InlineKeyboardButton(text=f"🛒 Корзина ({cnt} шт. • {total} ₽)", callback_data=f"cart_view:{shop_id}")])
    for c in cats:
        rows.append([InlineKeyboardButton(text=c["name"], callback_data=f"b_cat:{shop_id}:{c['id']}:0")])

    rows.append([
        InlineKeyboardButton(text=f"⭐ Отзывы ({r_cnt})", callback_data=f"b_rev:{shop_id}"),
        InlineKeyboardButton(text="💔 Убрать из ❤️" if is_fav else "❤️ В избранное", callback_data=f"fav_tog:shop:{shop_id}"),
    ])
    if is_valid_url(shop["map_url"]):
        rows.append([InlineKeyboardButton(text="🗺 Открыть на карте", url=shop["map_url"].strip())])
    rows.append([InlineKeyboardButton(text="🔙 К списку магазинов", callback_data="role:buyer:0")])

    badges = (" ⭐ VIP" if shop["is_vip"] else "") + (" ✅" if shop["is_verified"] else "")
    rat_line = f"🌟 Рейтинг: <b>{avg_r} / 5</b> ({r_cnt} отз.)\n" if r_cnt else "🌟 Рейтинг: <i>пока нет отзывов</i>\n"
    deliv_line = f"🚚 Доставка: {DELIVERY_LABELS.get(shop['delivery'] or '', 'Только самовывоз')}\n"
    text = (
        f"🏪 <b>{html.escape(shop['name'])}{badges}</b>\n"
        f"{rat_line}"
        f"🏙 Город: <b>{html.escape(shop['city'])}</b>\n"
        f"📍 Адрес: {html.escape(shop['address'])}\n"
        f"🕒 График: {html.escape(shop['work_hours'])}\n"
        f"{deliv_line}\n"
    )
    text += "Выберите категорию:" if cats else "<i>В этом магазине пока нет товаров в наличии.</i>"
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    return True


@buyer_router.callback_query(F.data.startswith("b_shop:"))
async def open_shop(callback: CallbackQuery, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    await db.increment_shop_views(shop_id)
    if not await render_shop(bot, callback.from_user.id, shop_id):
        await callback.answer("Магазин не найден.", show_alert=True)
        return
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("b_rev:"))
async def open_shop_reviews(callback: CallbackQuery, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    shop = await db.get_shop_by_id(shop_id)
    revs = await db.get_shop_reviews(shop_id)
    lines = [f"⭐ <b>Отзывы о «{html.escape(shop['name'])}»</b>\n"]
    if revs:
        for r in revs:
            txt = f"\n💬 {html.escape(r['text'])}" if r["text"] else ""
            lines.append(f"• {'⭐' * r['rating']} от {html.escape(r['buyer_name'])}{txt}")
    else:
        lines.append("<i>Отзывов пока нет. Оставьте первый после покупки!</i>")
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 В магазин", callback_data=f"b_shop:{shop_id}")]])
    await show_screen(bot, callback.from_user.id, "\n".join(lines), reply_markup=kb)
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("b_cat:"))
async def open_category(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    shop_id, cat_id, page = int(parts[1]), int(parts[2]), int(parts[3]) if len(parts) > 3 else 0
    prods = await db.get_products(cat_id, only_in_stock=True)
    page_items, page, total_pages = paginate(prods, page, per_page=10)
    cnt, total = await db.get_cart_summary(callback.from_user.id, shop_id)

    rows = []
    if cnt > 0:
        rows.append([InlineKeyboardButton(text=f"🛒 Корзина ({cnt} шт. • {total} ₽)", callback_data=f"cart_view:{shop_id}")])
    for p in page_items:
        sale = "🔥 " if (p["old_price"] and p["old_price"] > p["price"]) else ""
        rows.append([InlineKeyboardButton(text=f"{sale}{p['name']} — {p['price']} ₽", callback_data=f"b_prod:{p['id']}")])
    add_nav_row(rows, f"b_cat:{shop_id}:{cat_id}", page, total_pages)
    rows.append([InlineKeyboardButton(text="🔙 К категориям", callback_data=f"b_shop:{shop_id}")])
    text = f"📦 <b>Товары в наличии ({len(prods)}):</b>" if prods else "😔 В этой категории пока нет товаров в наличии."
    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


def build_product_kb(prod, cnt: int, total: int, is_fav: bool) -> InlineKeyboardMarkup:
    variants = parse_variants(prod["variants"])
    rows = []
    if prod["in_stock"]:
        if variants:
            row = []
            for idx, var in enumerate(variants):
                btn = InlineKeyboardButton(text=f"➕ {var}", callback_data=f"cart_add:{prod['shop_id']}:{prod['id']}:{idx}")
                if len(var) > 16:
                    if row:
                        rows.append(row)
                        row = []
                    rows.append([btn])
                else:
                    row.append(btn)
                    if len(row) == 2:
                        rows.append(row)
                        row = []
            if row:
                rows.append(row)
        else:
            rows.append([InlineKeyboardButton(text=f"➕ В корзину ({prod['price']} ₽)", callback_data=f"cart_add:{prod['shop_id']}:{prod['id']}:-1")])
    if cnt > 0:
        rows.append([InlineKeyboardButton(text=f"🛒 Корзина ({cnt} шт. • {total} ₽)", callback_data=f"cart_view:{prod['shop_id']}")])
    rows.append([InlineKeyboardButton(text="💔 Убрать из избранного" if is_fav else "❤️ В избранное (уведомить о наличии)", callback_data=f"fav_tog:product:{prod['id']}")])
    rows.append([
        InlineKeyboardButton(text="🔙 К товарам", callback_data=f"b_cat:{prod['shop_id']}:{prod['category_id']}:0"),
        InlineKeyboardButton(text="🏪 В магазин", callback_data=f"b_shop:{prod['shop_id']}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def render_product(bot: Bot, user_id: int, prod_id: int) -> bool:
    prod = await db.get_product(prod_id)
    if not prod:
        return False
    shop = await db.get_shop_by_id(prod["shop_id"])
    cnt, total = await db.get_cart_summary(user_id, prod["shop_id"])
    is_fav = await db.is_favorite(user_id, "product", prod_id)
    variants = parse_variants(prod["variants"])

    price_line = (
        f"🔥 Акция: <s>{prod['old_price']} ₽</s> <b>{prod['price']} ₽</b>"
        if prod["old_price"] and prod["old_price"] > prod["price"]
        else f"💰 Цена: <b>{prod['price']} ₽</b>"
    )
    stock_line = "" if prod["in_stock"] else "\n🔴 <b>Сейчас нет в наличии</b> (добавьте в ❤️, чтобы получить уведомление)"
    desc_block = f"\n\n{html.escape(prod['description'])}" if (prod["description"] or "").strip() else ""
    caption = (
        f"💨 <b>{html.escape(prod['name'])}</b>\n"
        f"🏪 {html.escape(shop['name'])} (г. {html.escape(shop['city'])})"
        f"{desc_block}\n\n"
        f"{price_line}{stock_line}"
    )
    if prod["in_stock"] and variants:
        caption += "\n\n👇 <b>Выберите вкус или цвет:</b>"
    kb = build_product_kb(prod, cnt, total, is_fav)
    await show_screen(bot, user_id, caption, reply_markup=kb, photo_id=prod["photo_id"])
    return True


@buyer_router.callback_query(F.data.startswith("b_prod:"))
async def open_product(callback: CallbackQuery, bot: Bot):
    if not await render_product(bot, callback.from_user.id, int(callback.data.split(":")[1])):
        await callback.answer("Товар не найден.", show_alert=True)
        return
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("cart_add:"))
async def add_item_to_cart(callback: CallbackQuery):
    _, shop_id, prod_id, var_idx = callback.data.split(":")
    shop_id, prod_id, var_idx = int(shop_id), int(prod_id), int(var_idx)
    prod = await db.get_product(prod_id)
    if not prod or not prod["in_stock"]:
        await callback.answer("Товар недоступен", show_alert=True)
        return
    variant = ""
    if var_idx >= 0:
        variants = parse_variants(prod["variants"])
        if var_idx < len(variants):
            variant = variants[var_idx]
    await db.add_to_cart(callback.from_user.id, shop_id, prod_id, variant)
    await callback.answer(f"✅ Добавлено{f' ({variant})' if variant else ''}!")
    cnt, total = await db.get_cart_summary(callback.from_user.id, shop_id)
    is_fav = await db.is_favorite(callback.from_user.id, "product", prod_id)
    try:
        await callback.message.edit_reply_markup(reply_markup=build_product_kb(prod, cnt, total, is_fav))
    except Exception:
        pass


async def render_cart(bot: Bot, user_id: int, shop_id: int):
    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(user_id, shop_id)
    if not items:
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔙 В магазин", callback_data=f"b_shop:{shop_id}")]])
        await show_screen(bot, user_id, "🛒 Ваша корзина в этом магазине пуста.", reply_markup=kb)
        return
    lines = [f"🛒 <b>Корзина — {html.escape(shop['name'])}</b>\n"]
    total = 0
    rows = []
    for i in items:
        sub = i["qty"] * i["price"]
        total += sub
        var_txt = f" [{i['variant']}]" if i["variant"] else ""
        full_name = f"{i['name']}{var_txt}"
        lines.append(f"• {html.escape(full_name)} — {i['qty']} шт. × {i['price']} ₽ = <b>{sub} ₽</b>")
        rows.append([
            InlineKeyboardButton(text="➖", callback_data=f"cart_dec:{shop_id}:{i['cart_id']}"),
            InlineKeyboardButton(text=f"{full_name[:16]} ({i['qty']})", callback_data="noop"),
            InlineKeyboardButton(text="➕", callback_data=f"cart_inc:{shop_id}:{i['cart_id']}"),
            InlineKeyboardButton(text="❌", callback_data=f"cart_del:{shop_id}:{i['cart_id']}"),
        ])
    lines.append(f"\n💰 <b>Итого: {total} ₽</b>")
    rows.append([InlineKeyboardButton(text="✅ Отправить заявку продавцу", callback_data=f"checkout:{shop_id}")])
    rows.append([
        InlineKeyboardButton(text="🗑 Очистить всё", callback_data=f"cart_clr:{shop_id}"),
        InlineKeyboardButton(text="➕ Добавить ещё", callback_data=f"b_shop:{shop_id}"),
    ])
    await show_screen(bot, user_id, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@buyer_router.callback_query(F.data.startswith("cart_view:"))
async def view_cart(callback: CallbackQuery, bot: Bot):
    await render_cart(bot, callback.from_user.id, int(callback.data.split(":")[1]))
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("cart_inc:") | F.data.startswith("cart_dec:"))
async def change_cart_qty(callback: CallbackQuery, bot: Bot):
    action, shop_id, cart_id = callback.data.split(":")
    await db.update_cart_qty_by_id(callback.from_user.id, int(cart_id), 1 if action == "cart_inc" else -1)
    await render_cart(bot, callback.from_user.id, int(shop_id))
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("cart_del:"))
async def remove_item_from_cart(callback: CallbackQuery, bot: Bot):
    _, shop_id, cart_id = callback.data.split(":")
    await db.remove_cart_item(callback.from_user.id, int(cart_id))
    await callback.answer("Товар удалён")
    await render_cart(bot, callback.from_user.id, int(shop_id))


@buyer_router.callback_query(F.data.startswith("cart_clr:"))
async def clear_user_cart(callback: CallbackQuery, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    await db.clear_cart(callback.from_user.id, shop_id)
    await callback.answer("Корзина очищена")
    await render_shop(bot, callback.from_user.id, shop_id)


@buyer_router.callback_query(F.data.startswith("checkout:"))
async def start_checkout(callback: CallbackQuery, state: FSMContext, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    if not await db.get_cart_items(callback.from_user.id, shop_id):
        await callback.answer("Корзина пуста!", show_alert=True)
        return
    await state.set_state(CheckoutState.waiting_comment)
    await state.update_data(shop_id=shop_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➡️ Отправить без комментария", callback_data="checkout_skip")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cart_view:{shop_id}")],
    ])
    await show_screen(bot, callback.from_user.id, "📝 Напишите комментарий к заявке (телефон, доставка или во сколько заберёте):", reply_markup=kb)
    await callback.answer()


async def finalize_order(user, shop_id: int, comment: str, bot: Bot):
    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(user.id, shop_id)
    if not items or not shop:
        await show_screen(bot, user.id, "Ошибка оформления: корзина пуста.")
        return
    lines, total = [], 0
    for i in items:
        sub = i["qty"] * i["price"]
        total += sub
        var_txt = f" [{i['variant']}]" if i["variant"] else ""
        lines.append(f"• {i['name']}{var_txt} × {i['qty']} шт. ({sub} ₽)")
    items_text = "\n".join(lines)
    username = f"@{user.username}" if user.username else f"<a href='tg://user?id={user.id}'>{html.escape(user.full_name)}</a>"
    order_id = await db.create_order(shop_id, user.id, username, items_text, total, comment)
    await db.clear_cart(user.id, shop_id)

    seller_rows = [[
        InlineKeyboardButton(text="✅ Принять заявку", callback_data=f"ord_ok:{order_id}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"ord_no:{order_id}"),
    ]]
    if user.username:
        seller_rows.append([InlineKeyboardButton(text="💬 Написать покупателю", url=f"https://t.me/{user.username}")])
    seller_kb = InlineKeyboardMarkup(inline_keyboard=seller_rows)

    seller_msg = (
        f"🔔 <b>Новая заявка #{order_id}!</b>\n👤 Покупатель: {username}\n\n"
        f"<b>Состав:</b>\n{html.escape(items_text)}\n\n💰 Сумма: <b>{total} ₽</b>\n💬 Комментарий: {html.escape(comment)}"
    )
    for uid in await db.get_shop_notify_ids(shop_id):
        try:
            await bot.send_message(uid, seller_msg, reply_markup=seller_kb)
        except Exception:
            pass

    seller_url, seller_contact_html = get_seller_contact(shop)
    buyer_rows = []
    if seller_url:
        buyer_rows.append([InlineKeyboardButton(text="💬 Написать продавцу", url=seller_url)])
    buyer_rows.append([InlineKeyboardButton(text="🏪 Вернуться в магазин", callback_data=f"b_shop:{shop_id}")])
    buyer_rows.append([InlineKeyboardButton(text="🏙 Все магазины", callback_data="role:buyer:0")])

    await show_screen(
        bot,
        user.id,
        f"✅ <b>Заявка #{order_id} отправлена в «{html.escape(shop['name'])}»!</b>\n\n"
        f"👤 Продавец: {seller_contact_html}\n"
        f"🏙 Город: {html.escape(shop['city'])}\n"
        f"📍 Адрес: {html.escape(shop['address'])}\n"
        f"🕒 График: {html.escape(shop['work_hours'])}\n\n"
        f"Вы можете сразу написать продавцу для уточнения деталей или дождаться подтверждения.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buyer_rows),
    )


@buyer_router.callback_query(F.data == "checkout_skip", CheckoutState.waiting_comment)
async def checkout_skip(callback: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    await finalize_order(callback.from_user, data["shop_id"], "Без комментария", bot)
    await callback.answer()


@buyer_router.message(CheckoutState.waiting_comment)
async def checkout_with_comment(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    data = await state.get_data()
    await state.clear()
    await finalize_order(message.from_user, data["shop_id"], (message.text or "").strip() or "Без комментария", bot)


@buyer_router.callback_query(F.data == "noop")
async def noop_cb(callback: CallbackQuery):
    await callback.answer()


# ==========================================
# ВЕЙП-БАРАХОЛКА (Б/У ПО ГОРОДУ И РФ, С ДОСТАВКОЙ)
# ==========================================
FLEA_CATS = {"device": "🔋 Устройства / POD", "liquid": "💧 Жидкости", "other": "⚙️ Комплектующие / Другое"}


async def render_flea_menu(bot: Bot, user_id: int):
    city_disp, city_norm = await db.get_user_city(user_id)
    scope = f"г. {html.escape(city_disp)}" if city_disp else "🇷🇺 Вся Россия"
    all_items = await db.get_flea_items("all", city_norm, limit=100)
    my_items = await db.get_user_flea_items(user_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📋 Все объявления ({len(all_items)})", callback_data="flea:list:all:0")],
        [
            InlineKeyboardButton(text="🔋 Устройства", callback_data="flea:list:device:0"),
            InlineKeyboardButton(text="💧 Жидкости", callback_data="flea:list:liquid:0"),
        ],
        [InlineKeyboardButton(text="⚙️ Комплектующие / Другое", callback_data="flea:list:other:0")],
        [InlineKeyboardButton(text="➕ Подать объявление", callback_data="flea:add")],
        [InlineKeyboardButton(text=f"🗂 Мои объявления ({len(my_items)})", callback_data="flea:my")],
        [InlineKeyboardButton(text="📍 Сменить город", callback_data="city:menu:0")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
    ])
    await show_screen(bot, user_id, f"♻️ <b>Вейп-барахолка ({scope})</b>\nПродавайте и покупайте б/у устройства и жидкости напрямую:", reply_markup=kb)


@flea_router.callback_query(F.data == "flea:menu")
async def cb_flea_menu(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await render_flea_menu(bot, callback.from_user.id)
    await callback.answer()


async def render_flea_list(bot: Bot, user_id: int, category: str, page: int = 0):
    city_disp, city_norm = await db.get_user_city(user_id)
    items = await db.get_flea_items(category, city_norm)
    page_items, page, total_pages = paginate(items, page, per_page=8)
    title = "Все объявления" if category == "all" else FLEA_CATS.get(category, "Объявления")
    rows = []
    for it in page_items:
        c_txt = f" [{it['city']}]" if not city_norm else ""
        dlv = "📦" if it["delivery"] in ("rf", "both") else ""
        rows.append([InlineKeyboardButton(text=f"{dlv}{it['title'][:22]} — {it['price']} ₽{c_txt}", callback_data=f"flea:view:{it['id']}:{category}")])
    add_nav_row(rows, f"flea:list:{category}", page, total_pages)
    rows.append([InlineKeyboardButton(text="➕ Подать объявление", callback_data="flea:add")])
    rows.append([InlineKeyboardButton(text="🔙 В барахолку", callback_data="flea:menu")])
    scope = f"г. {html.escape(city_disp)}" if city_disp else "РФ"
    text = f"♻️ <b>Барахолка ({scope}) — {title}</b>" if items else f"😔 В разделе «{title}» ({scope}) пока нет объявлений."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@flea_router.callback_query(F.data.startswith("flea:list:"))
async def cb_flea_list(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    cat, page = parts[2], int(parts[3]) if len(parts) > 3 else 0
    await render_flea_list(bot, callback.from_user.id, cat, page)
    await callback.answer()


async def render_flea_my(bot: Bot, user_id: int):
    items = await db.get_user_flea_items(user_id)
    rows = [[InlineKeyboardButton(text=f"{it['title'][:24]} — {it['price']} ₽ ({it['city']})", callback_data=f"flea:view:{it['id']}:my")] for it in items]
    rows.append([InlineKeyboardButton(text="➕ Подать объявление", callback_data="flea:add")])
    rows.append([InlineKeyboardButton(text="🔙 В барахолку", callback_data="flea:menu")])
    await show_screen(bot, user_id, "🗂 <b>Ваши объявления:</b>" if items else "У вас нет активных объявлений.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@flea_router.callback_query(F.data == "flea:my")
async def cb_flea_my(callback: CallbackQuery, bot: Bot):
    await render_flea_my(bot, callback.from_user.id)
    await callback.answer()


@flea_router.callback_query(F.data.startswith("flea:view:"))
async def cb_flea_view(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    item_id, back_to = int(parts[2]), (parts[3] if len(parts) > 3 else "all")
    it = await db.get_flea_item(item_id)
    if not it:
        await callback.answer("Объявление удалено.", show_alert=True)
        await render_flea_menu(bot, callback.from_user.id)
        return
    caption = (
        f"♻️ <b>{html.escape(it['title'])}</b>\n"
        f"🏙 Город: <b>{html.escape(it['city'])}</b>\n"
        f"🚚 Доставка: {DELIVERY_LABELS.get(it['delivery'] or '', 'Только самовывоз')}\n"
        f"📂 {FLEA_CATS.get(it['category'], 'Б/У')}\n\n"
        f"{html.escape(it['description'])}\n\n💰 Цена: <b>{it['price']} ₽</b>\n"
        f"📞 Контакт: <b>{html.escape(it['contact_info'])}</b>"
    )
    rows = []
    uname = (it["seller_username"] or "").strip().lstrip("@")
    if uname and " " not in uname:
        rows.append([InlineKeyboardButton(text="💬 Написать продавцу", url=f"https://t.me/{uname}")])
    if callback.from_user.id == it["seller_id"] or is_admin(callback.from_user.id):
        rows.append([InlineKeyboardButton(text="🗑 Снять с продажи", callback_data=f"flea:del:{it['id']}:{back_to}")])
    rows.append([
        InlineKeyboardButton(text="🔙 Назад", callback_data="flea:my" if back_to == "my" else f"flea:list:{back_to}:0"),
        InlineKeyboardButton(text="♻️ В барахолку", callback_data="flea:menu"),
    ])
    await show_screen(bot, callback.from_user.id, caption, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), photo_id=it["photo_id"])
    await callback.answer()


@flea_router.callback_query(F.data.startswith("flea:del:"))
async def cb_flea_del(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    item_id, back_to = int(parts[2]), (parts[3] if len(parts) > 3 else "all")
    it = await db.get_flea_item(item_id)
    if not it or (callback.from_user.id != it["seller_id"] and not is_admin(callback.from_user.id)):
        await callback.answer("Недоступно", show_alert=True)
        return
    await db.delete_flea_item(item_id)
    await callback.answer("✅ Снято с продажи")
    if back_to == "my":
        await render_flea_my(bot, callback.from_user.id)
    else:
        await render_flea_list(bot, callback.from_user.id, back_to, 0)


@flea_router.callback_query(F.data == "flea:add")
async def flea_add_start(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(AddFleaState.city)
    cur_city, _ = await db.get_user_city(callback.from_user.id)
    rows = []
    if cur_city:
        rows.append([InlineKeyboardButton(text=f"✅ {cur_city}", callback_data="flea_use_city")])
    rows.append([InlineKeyboardButton(text="❌ Отмена", callback_data="flea:menu")])
    await show_screen(bot, callback.from_user.id, "1/8. Укажите ваш <b>город</b> (или нажмите кнопку ниже):", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


async def _ask_flea_delivery(bot: Bot, user_id: int, state: FSMContext):
    await state.set_state(AddFleaState.delivery)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🤝 Только личная встреча", callback_data="flea_dlv:")],
        [InlineKeyboardButton(text="📦 Отправка по РФ (СДЭК / Почта)", callback_data="flea_dlv:rf")],
        [InlineKeyboardButton(text="🚚 По городу и 📦 по РФ", callback_data="flea_dlv:both")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="flea:menu")],
    ])
    await show_screen(bot, user_id, "2/8. Возможна ли <b>доставка / отправка</b>?", reply_markup=kb)


@flea_router.callback_query(F.data == "flea_use_city", AddFleaState.city)
async def flea_use_city(callback: CallbackQuery, state: FSMContext, bot: Bot):
    cur_city, _ = await db.get_user_city(callback.from_user.id)
    await state.update_data(city=cur_city or "Москва")
    await _ask_flea_delivery(bot, callback.from_user.id, state)
    await callback.answer()


@flea_router.message(AddFleaState.city)
async def flea_city_text(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    disp, norm = db.normalize_city(message.text or "")
    if len(norm) < 2:
        await show_screen(bot, message.from_user.id, "⚠️ Введите название города:")
        return
    await state.update_data(city=disp)
    await _ask_flea_delivery(bot, message.from_user.id, state)


@flea_router.callback_query(F.data.startswith("flea_dlv:"), AddFleaState.delivery)
async def flea_add_dlv(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(delivery=callback.data.split(":", 1)[1])
    await state.set_state(AddFleaState.category)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔋 Устройства / POD", callback_data="flea_cat:device")],
        [InlineKeyboardButton(text="💧 Жидкости", callback_data="flea_cat:liquid")],
        [InlineKeyboardButton(text="⚙️ Комплектующие / Другое", callback_data="flea_cat:other")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="flea:menu")],
    ])
    await show_screen(bot, callback.from_user.id, "3/8. Выберите <b>категорию</b>:", reply_markup=kb)
    await callback.answer()


@flea_router.callback_query(F.data.startswith("flea_cat:"), AddFleaState.category)
async def flea_add_cat(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(category=callback.data.split(":")[1])
    await state.set_state(AddFleaState.title)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="flea:menu")]])
    await show_screen(bot, callback.from_user.id, "4/8. Введите <b>название</b>:", reply_markup=kb)
    await callback.answer()


@flea_router.message(AddFleaState.title)
async def flea_add_title(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите название текстом:")
        return
    await state.update_data(title=val)
    await state.set_state(AddFleaState.description)
    await show_screen(bot, message.from_user.id, "5/8. Опишите <b>состояние и детали</b>:")


@flea_router.message(AddFleaState.description)
async def flea_add_desc(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите описание текстом:")
        return
    await state.update_data(description=val)
    await state.set_state(AddFleaState.price)
    await show_screen(bot, message.from_user.id, "6/8. Укажите <b>цену в рублях</b> (число):")


@flea_router.message(AddFleaState.price)
async def flea_add_price(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val.isdigit():
        await show_screen(bot, message.from_user.id, "⚠️ Введите цену цифрами:")
        return
    await state.update_data(price=int(val))
    await state.set_state(AddFleaState.contact)
    uname = message.from_user.username
    rows = []
    if uname:
        rows.append([InlineKeyboardButton(text=f"✅ Использовать @{uname}", callback_data="flea_use_tg")])
        prompt = f"7/8. Нажмите кнопку ниже для <b>@{uname}</b> или напишите телефон/контакт:"
    else:
        prompt = "7/8. У вас нет @username. Напишите <b>номер телефона или контакт</b>:"
    rows.append([InlineKeyboardButton(text="❌ Отмена", callback_data="flea:menu")])
    await show_screen(bot, message.from_user.id, prompt, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@flea_router.callback_query(F.data == "flea_use_tg", AddFleaState.contact)
async def flea_contact_tg(callback: CallbackQuery, state: FSMContext, bot: Bot):
    uname = callback.from_user.username or ""
    await state.update_data(contact_info=f"@{uname}" if uname else "ЛС")
    await state.set_state(AddFleaState.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="flea_nophoto")]])
    await show_screen(bot, callback.from_user.id, "8/8. Отправьте <b>фото товара</b> или нажмите «Без фото»:", reply_markup=kb)
    await callback.answer()


@flea_router.message(AddFleaState.contact)
async def flea_contact_text(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Напишите контакт текстом:")
        return
    await state.update_data(contact_info=val)
    await state.set_state(AddFleaState.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="flea_nophoto")]])
    await show_screen(bot, message.from_user.id, "8/8. Отправьте <b>фото товара</b> или нажмите «Без фото»:", reply_markup=kb)


async def finish_flea_add(bot: Bot, user, state: FSMContext, photo_id: str | None):
    data = await state.get_data()
    await state.clear()
    await db.add_flea_item(
        user.id, user.username or "", data["contact_info"], data["city"], data.get("delivery", ""),
        data["category"], data["title"], data["description"], data["price"], photo_id,
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗂 Мои объявления", callback_data="flea:my")],
        [InlineKeyboardButton(text="♻️ В барахолку", callback_data="flea:menu")],
    ])
    await show_screen(bot, user.id, f"✅ Объявление <b>«{html.escape(data['title'])}»</b> опубликовано!", reply_markup=kb)


@flea_router.callback_query(F.data == "flea_nophoto", AddFleaState.photo)
async def flea_no_photo(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await finish_flea_add(bot, callback.from_user, state, None)
    await callback.answer()


@flea_router.message(AddFleaState.photo, F.photo)
async def flea_with_photo(message: Message, state: FSMContext, bot: Bot):
    photo_id = message.photo[-1].file_id
    await delete_msg_safe(message)
    await finish_flea_add(bot, message.from_user, state, photo_id)


@flea_router.message(AddFleaState.photo)
async def flea_photo_invalid(message: Message, bot: Bot):
    await delete_msg_safe(message)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="flea_nophoto")]])
    await show_screen(bot, message.from_user.id, "⚠️ Отправьте именно <b>фотографию</b> или нажмите «Без фото»:", reply_markup=kb)


# ==========================================
# ФОНОВЫЙ КОНТРОЛЬ ПОДПИСОК (3 ДНЯ, 24 ЧАСА, ИСТЕЧЕНИЕ)
# ==========================================
async def subscription_watcher(bot: Bot):
    while True:
        try:
            for s in await db.get_shops_expiring_soon(3 * 86400, "notified_3d"):
                await db.mark_shop_reminder(s["id"], "notified_3d")
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💳 Продлить подписку", callback_data="s_pay")]])
                try:
                    await bot.send_message(s["owner_id"], f"⏰ <b>Напоминание:</b> доступ к магазину «{html.escape(s['name'])}» закончится менее чем через <b>3 дня</b>.", reply_markup=kb)
                except Exception:
                    pass

            for s in await db.get_shops_expiring_soon(86400, "notified_1d"):
                await db.mark_shop_reminder(s["id"], "notified_1d")
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="💳 Продлить подписку", callback_data="s_pay")]])
                try:
                    await bot.send_message(s["owner_id"], f"⚠️ <b>Срочно:</b> доступ к магазину «{html.escape(s['name'])}» истекает менее чем через <b>24 часа</b>!", reply_markup=kb)
                except Exception:
                    pass

            for s in await db.get_newly_expired_shops():
                await db.mark_shop_notified(s["id"])
                rows = [[InlineKeyboardButton(text="💳 Оплатить подписку", callback_data="s_pay")]]
                add_admin_contact_btn(rows)
                try:
                    await bot.send_message(s["owner_id"], f"⏳ <b>Срок доступа к магазину «{html.escape(s['name'])}» истёк!</b>\nМагазин скрыт от покупателей до продления подписки.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
                except Exception:
                    pass
        except Exception as e:
            logging.error(f"Watcher error: {e}")
        await asyncio.sleep(300)


async def main():
    logging.basicConfig(level=logging.INFO)
    await db.init_db()

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()

    @dp.callback_query.outer_middleware()
    async def sync_screen_position(handler, event: CallbackQuery, data: dict):
        uid = event.from_user.id
        old_id = USER_LAST_MSG.get(uid)
        if event.message and old_id and old_id < event.message.message_id:
            try:
                await event.bot.delete_message(uid, old_id)
            except Exception:
                pass
            USER_LAST_MSG.pop(uid, None)
        return await handler(event, data)

    dp.include_router(common_router)
    dp.include_router(admin_router)
    dp.include_router(seller_router)
    dp.include_router(buyer_router)
    dp.include_router(flea_router)

    asyncio.create_task(subscription_watcher(bot))
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())