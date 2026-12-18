import asyncio
import html
import logging
import os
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
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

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
# УТИЛИТЫ И АВТООЧИСТКА ЧАТА
# ==========================================
USER_LAST_MSG: dict[int, int] = {}
USER_ANCHOR_MSG: dict[int, int] = {}


def add_admin_contact_btn(
    rows: list[list[InlineKeyboardButton]],
    text: str = "💬 Связь с админом",
):
    if ADMIN_CONTACT_URL:
        rows.append([InlineKeyboardButton(text=text, url=ADMIN_CONTACT_URL)])


def main_reply_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🏠 Главное меню"), KeyboardButton(text="🔍 Поиск товаров")]
        ],
        resize_keyboard=True,
        is_persistent=True,
    )


def parse_variants(variants_str: str | None) -> list[str]:
    if not variants_str:
        return []
    return [v.strip() for v in variants_str.split(",") if v.strip()]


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


async def delete_msg_safe(message: Message):
    try:
        await message.delete()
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
        "💨 <b>VapeРадар Воткинск</b> — быстрое меню всегда доступно внизу 👇",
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
            await bot.edit_message_text(
                chat_id=user_id,
                message_id=old_id,
                text=text,
                reply_markup=reply_markup,
            )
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


class CheckoutState(StatesGroup):
    waiting_comment = State()


class SearchState(StatesGroup):
    waiting_query = State()


class ShopApplyState(StatesGroup):
    name = State()
    address = State()
    work_hours = State()


class EditHoursState(StatesGroup):
    waiting_value = State()


class AddCategoryState(StatesGroup):
    waiting_name = State()


class AddProductState(StatesGroup):
    name = State()
    description = State()
    variants = State()
    price = State()
    photo = State()


class EditVariantsState(StatesGroup):
    waiting_variants = State()


class AdminEditShopState(StatesGroup):
    waiting_value = State()


class AdminRequisitesState(StatesGroup):
    waiting_text = State()


class AddFleaState(StatesGroup):
    category = State()
    title = State()
    description = State()
    price = State()
    contact = State()
    photo = State()


# ==========================================
# ОБЩАЯ НАВИГАЦИЯ И СТАТИСТИКА (ПРИОРИТЕТНАЯ)
# ==========================================
def start_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🛍 Я покупатель (магазины)", callback_data="role:buyer")],
        [InlineKeyboardButton(text="🔍 Поиск товара по всем магазинам", callback_data="b_search")],
        [InlineKeyboardButton(text="♻️ Вейп-барахолка (Б/У)", callback_data="flea:menu")],
        [InlineKeyboardButton(text="🏪 Я продавец (мой магазин)", callback_data="role:seller")],
        [InlineKeyboardButton(text="📊 Статистика продаж (24ч)", callback_data="stats:24h")],
    ]
    add_admin_contact_btn(rows)
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(text="👑 Админ-панель", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def show_main_menu(bot: Bot, user_id: int):
    users_cnt = await db.get_users_count()
    active_shops = await db.get_active_shops()
    text = (
        "💨 <b>Добро пожаловать в VapeРадар Воткинск!</b>\n"
        "<i>Единая онлайн-витрина вейп-шопов и барахолка города прямо в Telegram.</i>\n\n"
        "<b>Почему это удобно:</b>\n"
        "🏙 <b>Все магазины в одном месте</b> — актуальные адреса, график работы и наличие без лишних поездок.\n"
        "🔍 <b>Умный поиск по городу</b> — находи нужный вкус, жижу, одноразку или цвет устройства сразу во всех точках.\n"
        "🛒 <b>Удобная корзина и бронь</b> — выбирай конкретный вкус или цвет и отправляй заказ напрямую продавцу.\n"
        "♻️ <b>Вейп-барахолка (Б/У)</b> — продавай и покупай б/у устройства и жидкости напрямую у жителей города.\n"
        "📊 <b>Прозрачная статистика</b> — реальные подтверждённые продажи магазинов за последние 24 часа.\n"
        "🏪 <b>Для продавцов</b> — свой онлайн-магазин в боте, быстрое обновление витрины и поток новых клиентов.\n\n"
        f"👥 Участников в боте: <b>{users_cnt}</b>\n"
        f"🏪 Открытых магазинов: <b>{len(active_shops)}</b>\n\n"
        "🔞 <i>Продолжая пользоваться ботом, вы подтверждаете, что вам исполнилось 18 лет.</i>\n"
        "Выберите нужный раздел:"
    )
    await show_screen(bot, user_id, text, reply_markup=start_keyboard(user_id))


@common_router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, bot: Bot):
    await db.register_user(message.from_user.id, message.from_user.username)
    await state.clear()
    await delete_msg_safe(message)
    await reset_anchor(bot, message.from_user.id)
    await show_main_menu(bot, message.from_user.id)


@common_router.message(F.text == "🏠 Главное меню")
async def reply_main_menu(message: Message, state: FSMContext, bot: Bot):
    await db.register_user(message.from_user.id, message.from_user.username)
    await state.clear()
    await delete_msg_safe(message)
    await show_main_menu(bot, message.from_user.id)


@common_router.message(F.text == "🔍 Поиск товаров")
async def reply_search(message: Message, state: FSMContext, bot: Bot):
    await db.register_user(message.from_user.id, message.from_user.username)
    await state.clear()
    await delete_msg_safe(message)
    await state.set_state(SearchState.waiting_query)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]
    ])
    await show_screen(
        bot,
        message.from_user.id,
        "🔍 <b>Поиск по всем магазинам города</b>\n\n"
        "Введите название товара, бренд, вкус или цвет (например: <i>XROS</i>, <i>HQD</i> или <i>манго</i>):",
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
    total_orders, total_rev, rows = await db.get_sales_stats_24h()

    lines = [
        "📊 <b>Общая статистика продаж за 24 часа</b>\n",
        f"👥 Участников в боте: <b>{users_cnt}</b>",
        f"✅ Завершённых сделок: <b>{total_orders}</b>",
        f"💰 Общая сумма продаж: <b>{total_rev} ₽</b>\n",
    ]
    if rows:
        lines.append("<b>По магазинам:</b>")
        for idx, r in enumerate(rows, 1):
            lines.append(f"{idx}. {html.escape(r['shop_name'])} — {r['orders_cnt']} шт. на <b>{r['total_sum']} ₽</b>")
    else:
        lines.append("<i>За последние 24 часа подтверждённых продаж пока нет.</i>")

    lines.append("\n<i>Учитываются заказы, подтверждённые и продавцом, и покупателем.</i>")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="stats:24h")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
    ])
    await show_screen(bot, callback.from_user.id, "\n".join(lines), reply_markup=kb)
    await callback.answer()


# ==========================================
# АДМИН-ПАНЕЛЬ
# ==========================================
def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


async def render_admin_menu(bot: Bot, user_id: int):
    users_cnt = await db.get_users_count()
    pending = await db.get_pending_shops()
    all_shops = await db.get_all_approved_shops()
    active = await db.get_active_shops()
    pay_reqs = await db.get_pending_payment_requests()

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📩 Заявки на открытие ({len(pending)})", callback_data="adm:pending")],
        [InlineKeyboardButton(text=f"💰 Заявки на оплату ({len(pay_reqs)})", callback_data="adm:payments")],
        [InlineKeyboardButton(text=f"🏪 Все магазины и подписки ({len(all_shops)})", callback_data="adm:shops")],
        [InlineKeyboardButton(text="💳 Реквизиты для оплаты", callback_data="adm:requisites")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
    ])
    text = (
        f"👑 <b>Админ-панель</b>\n\n"
        f"• Участников в боте: <b>{users_cnt}</b>\n"
        f"• Активных (оплаченных) магазинов: <b>{len(active)}</b>\n"
        f"• Всего одобрено магазинов: <b>{len(all_shops)}</b>\n"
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
    await render_admin_menu(bot, message.from_user.id)


@admin_router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await state.clear()
    await render_admin_menu(bot, callback.from_user.id)
    await callback.answer()


# --- РЕКВИЗИТЫ ДЛЯ ОПЛАТЫ ---
async def render_admin_requisites(bot: Bot, user_id: int):
    req = await db.get_setting("payment_details", "")
    text = (
        "💳 <b>Реквизиты для оплаты подписки продавцами</b>\n\n"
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
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="❌ Отмена", callback_data="adm:requisites")]
    ])
    await show_screen(
        bot,
        callback.from_user.id,
        "✏️ Отправьте текст реквизитов для оплаты подписки (номер карты / СБП, банк, получатель, стоимость за месяц):",
        reply_markup=kb,
    )
    await callback.answer()


@admin_router.message(AdminRequisitesState.waiting_text)
async def save_admin_requisites(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    if not is_admin(message.from_user.id):
        return
    text_val = (message.text or "").strip()
    if not text_val:
        await show_screen(bot, message.from_user.id, "⚠️ Отправьте реквизиты текстовым сообщением:")
        return
    await state.clear()
    await db.set_setting("payment_details", text_val)
    await render_admin_requisites(bot, message.from_user.id)


# --- ЗАЯВКИ НА ОПЛАТУ ПОДПИСКИ ---
async def render_admin_payments(bot: Bot, user_id: int):
    reqs = await db.get_pending_payment_requests()
    rows = []
    for r in reqs:
        rows.append([InlineKeyboardButton(
            text=f"💰 {r['shop_name']} ({r['owner_username']})",
            callback_data=f"adm_payview:{r['id']}",
        )])
    rows.append([InlineKeyboardButton(text="🔙 В админ-панель", callback_data="adm:menu")])
    text = (
        "💰 <b>Заявки на подтверждение оплаты подписки:</b>\nНажмите на заявку, чтобы подтвердить или отклонить."
        if reqs else "Новых заявок на подтверждение оплаты нет."
    )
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
        f"🏪 Магазин: <b>{html.escape(req['shop_name'])}</b>\n"
        f"👤 Продавец: {html.escape(req['owner_username'])} (ID: <code>{req['owner_id']}</code>)\n"
        f"📌 Статус: {req['status']}"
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
                f"Доступ продлён на <b>30 дней</b>.\n"
                f"Текущий статус: {format_time_left(new_exp)}",
            )
        except Exception:
            pass
        await callback.answer("✅ Оплата подтверждена (+30 дн.)", show_alert=True)
    else:
        await db.update_payment_request_status(req_id, "rejected")
        try:
            rows = []
            add_admin_contact_btn(rows)
            kb = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
            await bot.send_message(
                req["owner_id"],
                f"❌ <b>Заявка на оплату подписки для «{html.escape(req['shop_name'])}» отклонена.</b>\n"
                f"Платёж не найден. Пожалуйста, свяжитесь с администратором.",
                reply_markup=kb,
            )
        except Exception:
            pass
        await callback.answer("❌ Оплата отклонена", show_alert=True)

    if callback.message.message_id != USER_LAST_MSG.get(callback.from_user.id):
        try:
            mark = "✅ Оплата подтверждена (+30 дн.)" if action == "adm_pay_ok" else "❌ Оплата отклонена"
            await callback.message.edit_text(callback.message.html_text + f"\n\n<b>{mark}</b>")
        except Exception:
            pass
    else:
        await render_admin_payments(bot, callback.from_user.id)


# --- ЗАЯВКИ НА ОТКРЫТИЕ И УПРАВЛЕНИЕ МАГАЗИНАМИ ---
async def render_admin_pending_list(bot: Bot, user_id: int):
    pending = await db.get_pending_shops()
    rows = []
    for s in pending:
        rows.append([InlineKeyboardButton(
            text=f"⏳ {s['name']} ({s['owner_username']})",
            callback_data=f"adm_shop:{s['id']}",
        )])
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="adm:menu")])
    text = "📩 <b>Заявки на открытие магазинов:</b>" if pending else "Новых заявок пока нет."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data == "adm:pending")
async def adm_pending_list(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await render_admin_pending_list(bot, callback.from_user.id)
    await callback.answer()


async def render_admin_shops_list(bot: Bot, user_id: int):
    shops = await db.get_all_approved_shops()
    rows = []
    for s in shops:
        icon = "🟢" if "Активен" in format_time_left(s["expires_at"]) else "🔴"
        rows.append([InlineKeyboardButton(
            text=f"{icon} {s['name']} ({s['owner_username']})",
            callback_data=f"adm_shop:{s['id']}",
        )])
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="adm:menu")])
    text = "🏪 <b>Управление магазинами и подписками:</b>" if shops else "Одобренных магазинов пока нет."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data == "adm:shops")
async def adm_shops_list(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await render_admin_shops_list(bot, callback.from_user.id)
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
        rows.append([InlineKeyboardButton(text="💳 Продлить на 1 месяц (+30 дн.)", callback_data=f"adm_ext30:{shop_id}")])
        rows.append([InlineKeyboardButton(text="⏱ Дать +24 часа", callback_data=f"adm_ext1:{shop_id}")])
        rows.append([
            InlineKeyboardButton(text="✏️ Название", callback_data=f"adm_edit:{shop_id}:name"),
            InlineKeyboardButton(text="📍 Адрес", callback_data=f"adm_edit:{shop_id}:address"),
            InlineKeyboardButton(text="🕒 График", callback_data=f"adm_edit:{shop_id}:work_hours"),
        ])
        rows.append([InlineKeyboardButton(text="⛔️ Скрыть (отключить доступ)", callback_data=f"adm_stop:{shop_id}")])
        rows.append([InlineKeyboardButton(text="🗑 Удалить магазин", callback_data=f"adm_del:{shop_id}")])

    rows.append([InlineKeyboardButton(text="🔙 К списку", callback_data="adm:shops")])

    text = (
        f"🏪 <b>{html.escape(s['name'])}</b>\n"
        f"👤 Владелец: {html.escape(s['owner_username'])} (ID: <code>{s['owner_id']}</code>)\n"
        f"📍 Адрес: {html.escape(s['address'])}\n"
        f"🕒 График: {html.escape(s['work_hours'])}\n"
        f"📌 Статус: {s['status']}\n"
        f"⏳ Доступ: {format_time_left(s['expires_at'])}"
    )
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@admin_router.callback_query(F.data.startswith("adm_shop:"))
async def adm_shop_card(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    await state.clear()
    shop_id = int(callback.data.split(":")[1])
    await render_admin_shop_card(bot, callback.from_user.id, shop_id)
    await callback.answer()


@admin_router.callback_query(F.data.startswith("adm_edit:"))
async def adm_start_edit(callback: CallbackQuery, state: FSMContext, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    _, shop_id, field = callback.data.split(":")
    labels = {"name": "новое название магазина", "address": "новый адрес", "work_hours": "новое время работы"}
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
    try:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🏪 Открыть мой магазин", callback_data="role:seller")]
        ])
        await bot.send_message(
            s["owner_id"],
            f"🎉 <b>Ваша заявка на магазин «{html.escape(s['name'])}» одобрена!</b>\n\n"
            f"У вас есть <b>24 часа</b>, чтобы заполнить ассортимент и оплатить подписку в кабинете продавца, "
            f"иначе магазин автоматически скроется из бота.",
            reply_markup=kb,
        )
    except Exception:
        pass
    await callback.answer("✅ Одобрено на 24 часа!", show_alert=True)

    if callback.message.message_id != USER_LAST_MSG.get(callback.from_user.id):
        try:
            await callback.message.edit_text(callback.message.html_text + "\n\n<b>✅ Заявка одобрена (выдано 24ч)</b>")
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
            await callback.message.edit_text(callback.message.html_text + "\n\n<b>❌ Заявка отклонена</b>")
        except Exception:
            pass
    else:
        await render_admin_pending_list(bot, callback.from_user.id)


@admin_router.callback_query(F.data.startswith("adm_ext30:") | F.data.startswith("adm_ext1:"))
async def adm_extend(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    action, shop_id = callback.data.split(":")
    shop_id = int(shop_id)
    days = 30 if action == "adm_ext30" else 1
    s = await db.get_shop_by_id(shop_id)
    if not s:
        return
    new_exp = await db.extend_shop_days(shop_id, days)
    try:
        await bot.send_message(
            s["owner_id"],
            f"✅ <b>Доступ к магазину «{html.escape(s['name'])}» продлён на {days} дн.!</b>\n"
            f"Текущий статус: {format_time_left(new_exp)}",
        )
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
            await bot.send_message(s["owner_id"], "⛔️ Доступ к вашему магазину приостановлен администратором. Магазин скрыт от покупателей.")
        except Exception:
            pass
    await callback.answer("Доступ отключен")
    await render_admin_shop_card(bot, callback.from_user.id, shop_id)


@admin_router.callback_query(F.data.startswith("adm_del:"))
async def adm_del(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    shop_id = int(callback.data.split(":")[1])
    await db.delete_shop(shop_id)
    await callback.answer("Магазин удалён")
    await render_admin_shops_list(bot, callback.from_user.id)


# ==========================================
# КАБИНЕТ ПРОДАВЦА
# ==========================================
def seller_dashboard_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="📦 Категории и товары", callback_data="s_cats")],
        [InlineKeyboardButton(text="🕒 Изменить время работы", callback_data="s_edit_hours")],
        [InlineKeyboardButton(text="💳 Оплатить / Продлить подписку", callback_data="s_pay")],
    ]
    add_admin_contact_btn(rows)
    rows.append([InlineKeyboardButton(text="🔄 Сменить роль", callback_data="start_menu")])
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
            "🏪 <b>Кабинет продавца</b>\n\n"
            "Чтобы разместить свой вейп-шоп в боте, подайте заявку. "
            "После одобрения администратором вам откроется доступ на <b>24 часа</b> для настройки и оплаты подписки.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    if shop["status"] == "pending":
        rows = []
        add_admin_contact_btn(rows, "💬 Написать администратору")
        rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])
        await show_screen(
            bot,
            user_id,
            f"⏳ <b>Ваша заявка на магазин «{html.escape(shop['name'])}» на рассмотрении.</b>\n"
            "Как только администратор одобрит её, вам придет уведомление.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    if shop["status"] == "rejected":
        rows = [[InlineKeyboardButton(text="📝 Подать заявку повторно", callback_data="s_apply")]]
        add_admin_contact_btn(rows)
        rows.append([InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")])
        await show_screen(
            bot,
            user_id,
            "❌ <b>Ваша заявка была отклонена администратором.</b>\n"
            "Вы можете уточнить причину у администратора или подать заявку заново.",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        )
        return

    status_line = format_time_left(shop["expires_at"])
    text = (
        f"🏪 <b>Мой магазин: {html.escape(shop['name'])}</b>\n"
        f"📍 Адрес: {html.escape(shop['address'])}\n"
        f"🕒 Время работы: {html.escape(shop['work_hours'])}\n\n"
        f"⏳ <b>Доступ:</b> {status_line}\n"
        f"<i>Для смены названия или адреса магазина обратитесь к администратору.</i>"
    )
    await show_screen(bot, user_id, text, reply_markup=seller_dashboard_kb())


@seller_router.callback_query(F.data == "role:seller")
async def open_seller_cabinet(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await render_seller_dashboard(bot, callback.from_user.id)
    await callback.answer()


# --- ОПЛАТА ПОДПИСКИ ПО РЕКВИЗИТАМ ---
@seller_router.callback_query(F.data == "s_pay")
async def seller_pay_screen(callback: CallbackQuery, bot: Bot):
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if not shop:
        await callback.answer("Магазин не найден", show_alert=True)
        return
    req_text = await db.get_setting("payment_details", "")
    rows = []
    if req_text:
        text = (
            f"💳 <b>Оплата подписки для «{html.escape(shop['name'])}»</b>\n\n"
            f"<b>Реквизиты для перевода:</b>\n{html.escape(req_text)}\n\n"
            f"После перевода нажмите кнопку <b>«✅ Подписка оплачена»</b> — администратор проверит платёж и продлит доступ на 30 дней."
        )
        rows.append([InlineKeyboardButton(text="✅ Подписка оплачена", callback_data="s_paid_confirm")])
    else:
        text = (
            "💳 <b>Оплата подписки</b>\n\n"
            "Реквизиты ещё не добавлены администратором. Напишите администратору напрямую для получения реквизитов."
        )
    add_admin_contact_btn(rows)
    rows.append([InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")])
    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@seller_router.callback_query(F.data == "s_paid_confirm")
async def seller_paid_confirm(callback: CallbackQuery, bot: Bot):
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if not shop:
        await callback.answer("Магазин не найден", show_alert=True)
        return

    req_id = await db.create_payment_request(shop["id"], callback.from_user.id)
    if req_id is None:
        await callback.answer("Вы уже отправили заявку на проверку оплаты. Ожидайте подтверждения.", show_alert=True)
        return

    adm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Подтвердить оплату (+30 дн.)", callback_data=f"adm_pay_ok:{req_id}")],
        [InlineKeyboardButton(text="❌ Отклонить оплату", callback_data=f"adm_pay_no:{req_id}")],
    ])
    try:
        await bot.send_message(
            ADMIN_ID,
            f"💰 <b>Продавец отметил подписку как оплаченную!</b>\n\n"
            f"🏪 Магазин: <b>{html.escape(shop['name'])}</b>\n"
            f"👤 Продавец: {html.escape(shop['owner_username'])} (ID: <code>{shop['owner_id']}</code>)\n"
            f"Заявка на оплату #{req_id} также доступна в админ-панели.",
            reply_markup=adm_kb,
        )
    except Exception:
        pass

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")]
    ])
    await show_screen(
        bot,
        callback.from_user.id,
        "✅ <b>Заявка об оплате отправлена администратору!</b>\n\n"
        "Как только администратор подтвердит перевод, ваш доступ автоматически продлится на 30 дней и вам придёт уведомление.",
        reply_markup=kb,
    )
    await callback.answer()


# --- ПОДАЧА ЗАЯВКИ НА ОТКРЫТИЕ МАГАЗИНА ---
@seller_router.callback_query(F.data == "s_apply")
async def start_apply(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(ShopApplyState.name)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await show_screen(bot, callback.from_user.id, "1/3. Введите <b>название</b> вашего вейп-шопа (после одобрения его сможет менять только админ):", reply_markup=kb)
    await callback.answer()


@seller_router.message(ShopApplyState.name)
async def apply_name(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите название магазина текстом:")
        return
    await state.update_data(name=val)
    await state.set_state(ShopApplyState.address)
    await show_screen(bot, message.from_user.id, "2/3. Введите <b>адрес</b> магазина (например: ул. Ленина, 15, ТЦ Центральный):")


@seller_router.message(ShopApplyState.address)
async def apply_address(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите адрес магазина текстом:")
        return
    await state.update_data(address=val)
    await state.set_state(ShopApplyState.work_hours)
    await show_screen(bot, message.from_user.id, "3/3. Укажите <b>время работы</b> (например: Ежедневно 10:00–22:00):")


@seller_router.message(ShopApplyState.work_hours)
async def apply_hours(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Укажите время работы текстом:")
        return
    data = await state.get_data()
    await state.clear()
    username = f"@{message.from_user.username}" if message.from_user.username else str(message.from_user.id)
    shop_id = await db.create_shop_request(
        message.from_user.id, username, data["name"], data["address"], val
    )

    adm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Одобрить (дать 24ч)", callback_data=f"adm_app:{shop_id}")],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"adm_rej:{shop_id}")],
    ])
    try:
        await bot.send_message(
            ADMIN_ID,
            f"📩 <b>Новая заявка на открытие магазина!</b>\n\n"
            f"🏪 Название: {html.escape(data['name'])}\n"
            f"📍 Адрес: {html.escape(data['address'])}\n"
            f"🕒 График: {html.escape(val)}\n"
            f"👤 Продавец: {username} (ID: <code>{message.from_user.id}</code>)",
            reply_markup=adm_kb,
        )
    except Exception:
        pass

    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🏠 В главное меню", callback_data="start_menu")]])
    await show_screen(
        bot,
        message.from_user.id,
        "✅ <b>Заявка отправлена администратору!</b>\n"
        "Ожидайте подтверждения — вам придет уведомление прямо в этот бот.",
        reply_markup=kb,
    )


@seller_router.callback_query(F.data == "s_edit_hours")
async def start_edit_hours(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(EditHoursState.waiting_value)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await show_screen(bot, callback.from_user.id, "🕒 Введите новое время работы магазина:", reply_markup=kb)
    await callback.answer()


@seller_router.message(EditHoursState.waiting_value)
async def save_edit_hours(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите время работы текстом:")
        return
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.update_shop_field(shop["id"], "work_hours", val)
    await render_seller_dashboard(bot, message.from_user.id)


# --- КАТЕГОРИИ И ТОВАРЫ ПРОДАВЦА ---
async def render_seller_categories(bot: Bot, user_id: int):
    shop = await db.get_shop_by_owner(user_id)
    if not shop:
        return
    cats = await db.get_categories(shop["id"])
    rows = [[InlineKeyboardButton(text="➕ Добавить категорию", callback_data="s_add_cat")]]
    for c in cats:
        rows.append([
            InlineKeyboardButton(text=f"📂 {c['name']}", callback_data=f"s_cat:{c['id']}"),
            InlineKeyboardButton(text="🗑", callback_data=f"s_del_cat:{c['id']}"),
        ])
    rows.append([InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")])

    await show_screen(
        bot,
        user_id,
        "📦 <b>Категории вашего магазина</b>\nНажмите на категорию, чтобы управлять товарами внутри неё:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@seller_router.callback_query(F.data == "s_cats")
async def seller_categories(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await render_seller_categories(bot, callback.from_user.id)
    await callback.answer()


@seller_router.callback_query(F.data == "s_add_cat")
async def start_add_cat(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(AddCategoryState.waiting_name)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="s_cats")]])
    await show_screen(bot, callback.from_user.id, "Введите название новой категории (например: <i>Жидкости, Одноразки, POD-системы</i>):", reply_markup=kb)
    await callback.answer()


@seller_router.message(AddCategoryState.waiting_name)
async def save_add_cat(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите название категории текстом:")
        return
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.add_category(shop["id"], val)
    await render_seller_categories(bot, message.from_user.id)


@seller_router.callback_query(F.data.startswith("s_del_cat:"))
async def del_cat(callback: CallbackQuery, bot: Bot):
    cat_id = int(callback.data.split(":")[1])
    await db.delete_category(cat_id)
    await callback.answer("Категория и товары в ней удалены")
    await render_seller_categories(bot, callback.from_user.id)


async def render_seller_products(bot: Bot, user_id: int, cat_id: int):
    prods = await db.get_products(cat_id, only_in_stock=False)
    rows = [[InlineKeyboardButton(text="➕ Добавить товар", callback_data=f"s_add_prod:{cat_id}")]]
    for p in prods:
        mark = "🟢" if p["in_stock"] else "🔴"
        rows.append([
            InlineKeyboardButton(text=f"{mark} {p['name']} ({p['price']} ₽)", callback_data=f"s_tog:{cat_id}:{p['id']}"),
            InlineKeyboardButton(text="✏️", callback_data=f"s_edvar:{cat_id}:{p['id']}"),
            InlineKeyboardButton(text="🗑", callback_data=f"s_del_prod:{cat_id}:{p['id']}"),
        ])
    rows.append([InlineKeyboardButton(text="🔙 К категориям", callback_data="s_cats")])

    await show_screen(
        bot,
        user_id,
        "💨 <b>Товары в категории</b>\n"
        "<i>• Нажмите на название — переключить наличие (🟢/🔴)\n"
        "• ✏️ — изменить список вкусов/цветов\n"
        "• 🗑 — удалить товар</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@seller_router.callback_query(F.data.startswith("s_cat:"))
async def seller_products(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    cat_id = int(callback.data.split(":")[1])
    await render_seller_products(bot, callback.from_user.id, cat_id)
    await callback.answer()


@seller_router.callback_query(F.data.startswith("s_tog:"))
async def toggle_stock(callback: CallbackQuery, bot: Bot):
    _, cat_id, prod_id = callback.data.split(":")
    await db.toggle_product_stock(int(prod_id))
    await render_seller_products(bot, callback.from_user.id, int(cat_id))
    await callback.answer()


@seller_router.callback_query(F.data.startswith("s_del_prod:"))
async def del_prod(callback: CallbackQuery, bot: Bot):
    _, cat_id, prod_id = callback.data.split(":")
    await db.delete_product(int(prod_id))
    await callback.answer("Товар удалён")
    await render_seller_products(bot, callback.from_user.id, int(cat_id))


@seller_router.callback_query(F.data.startswith("s_edvar:"))
async def start_edit_variants(callback: CallbackQuery, state: FSMContext, bot: Bot):
    _, cat_id, prod_id = callback.data.split(":")
    prod = await db.get_product(int(prod_id))
    if not prod:
        await callback.answer("Товар не найден", show_alert=True)
        return
    await state.set_state(EditVariantsState.waiting_variants)
    await state.update_data(cat_id=int(cat_id), prod_id=int(prod_id))
    current = prod["variants"] or "не заданы"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Очистить (убрать выбор)", callback_data="s_edvar_clear")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"s_cat:{cat_id}")],
    ])
    await show_screen(
        bot,
        callback.from_user.id,
        f"✏️ <b>Вкусы / цвета для «{html.escape(prod['name'])}»</b>\n"
        f"Текущие: <i>{html.escape(current)}</i>\n\n"
        f"Отправьте новый список через запятую (например: <i>Манго, Клубника, Кола</i>):",
        reply_markup=kb,
    )
    await callback.answer()


@seller_router.callback_query(F.data == "s_edvar_clear", EditVariantsState.waiting_variants)
async def clear_variants(callback: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    await db.update_product_variants(data["prod_id"], "")
    await callback.answer("Список вариантов очищен")
    await render_seller_products(bot, callback.from_user.id, data["cat_id"])


@seller_router.message(EditVariantsState.waiting_variants)
async def save_edit_variants(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Отправьте список вкусов/цветов текстом через запятую:")
        return
    data = await state.get_data()
    await state.clear()
    await db.update_product_variants(data["prod_id"], val)
    await render_seller_products(bot, message.from_user.id, data["cat_id"])


@seller_router.callback_query(F.data.startswith("s_add_prod:"))
async def start_add_prod(callback: CallbackQuery, state: FSMContext, bot: Bot):
    cat_id = int(callback.data.split(":")[1])
    await state.set_state(AddProductState.name)
    await state.update_data(cat_id=cat_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=f"s_cat:{cat_id}")]])
    await show_screen(bot, callback.from_user.id, "1/5. Введите <b>название товара</b> (например: <i>Vaporesso XROS 4</i> или <i>Жидкость Hotspot</i>):", reply_markup=kb)
    await callback.answer()


@seller_router.message(AddProductState.name)
async def prod_name(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите название товара текстом:")
        return
    await state.update_data(name=val)
    await state.set_state(AddProductState.description)
    await show_screen(bot, message.from_user.id, "2/5. Введите <b>описание</b> (крепость, объем, характеристики):")


@seller_router.message(AddProductState.description)
async def prod_desc(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите описание товара текстом:")
        return
    await state.update_data(description=val)
    await state.set_state(AddProductState.variants)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➡️ Без выбора вкуса/цвета", callback_data="s_prod_novar")]
    ])
    await show_screen(
        bot,
        message.from_user.id,
        "3/5. Перечислите доступные <b>вкусы</b> (для жиж/одноразок) или <b>цвета</b> (для вейпов) через запятую:\n"
        "<i>Например: Манго, Арбуз, Мята — или: Черный, Серебро, Синий</i>",
        reply_markup=kb,
    )


@seller_router.callback_query(F.data == "s_prod_novar", AddProductState.variants)
async def prod_no_variants(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.update_data(variants="")
    await state.set_state(AddProductState.price)
    await show_screen(bot, callback.from_user.id, "4/5. Введите <b>цену в рублях</b> (только число, например: <i>1200</i>):")
    await callback.answer()


@seller_router.message(AddProductState.variants)
async def prod_variants(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Перечислите вкусы/цвета текстом через запятую:")
        return
    await state.update_data(variants=val)
    await state.set_state(AddProductState.price)
    await show_screen(bot, message.from_user.id, "4/5. Введите <b>цену в рублях</b> (только число, например: <i>1200</i>):")


@seller_router.message(AddProductState.price)
async def prod_price(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val.isdigit():
        await show_screen(bot, message.from_user.id, "⚠️ Введите цену только цифрами (например: <i>950</i>):")
        return
    await state.update_data(price=int(val))
    await state.set_state(AddProductState.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="s_prod_nophoto")]])
    await show_screen(bot, message.from_user.id, "5/5. Отправьте <b>фото товара</b> или нажмите «Без фото»:", reply_markup=kb)


async def finish_add_product(bot: Bot, user_id: int, state: FSMContext, photo_id: str | None):
    data = await state.get_data()
    await state.clear()
    shop = await db.get_shop_by_owner(user_id)
    if shop:
        await db.add_product(
            shop["id"], data["cat_id"], data["name"], data["description"],
            data["price"], photo_id, data.get("variants", ""),
        )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить ещё товар", callback_data=f"s_add_prod:{data['cat_id']}")],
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


# --- ОБРАБОТКА ЗАЯВОК И ДВОЙНОЕ ПОДТВЕРЖДЕНИЕ СДЕЛКИ ---
@seller_router.callback_query(F.data.startswith("ord_ok:") | F.data.startswith("ord_no:"))
async def handle_order_decision(callback: CallbackQuery, bot: Bot):
    action, order_id = callback.data.split(":")
    order_id = int(order_id)
    order = await db.get_order(order_id)
    if not order:
        await callback.answer("Заявка не найдена", show_alert=True)
        return
    if order["status"] != "new":
        await callback.answer("Заявка уже обработана", show_alert=True)
        return

    shop = await db.get_shop_by_id(order["shop_id"])
    if action == "ord_ok":
        await db.update_order_status(order_id, "accepted")
        seller_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📦 Подтвердить выдачу товара", callback_data=f"ord_s_done:{order_id}")]
        ])
        buyer_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="✅ Подтвердить получение товара", callback_data=f"ord_b_done:{order_id}")]
        ])
        try:
            await callback.message.edit_text(
                callback.message.html_text + "\n\n✅ <b>Заявка ПРИНЯТА.</b>\n<i>После передачи заказа нажмите кнопку ниже:</i>",
                reply_markup=seller_kb,
            )
        except Exception:
            pass
        try:
            await bot.send_message(
                order["buyer_id"],
                f"✅ <b>Заявка #{order_id} подтверждена!</b>\n"
                f"Магазин «{html.escape(shop['name'])}» ждет вас.\n"
                f"📍 Адрес: {html.escape(shop['address'])}\n"
                f"🕒 График: {html.escape(shop['work_hours'])}\n\n"
                f"<i>После получения заказа нажмите кнопку ниже:</i>",
                reply_markup=buyer_kb,
            )
        except Exception:
            pass
    else:
        await db.update_order_status(order_id, "declined")
        try:
            await callback.message.edit_text(callback.message.html_text + "\n\n❌ <b>Вы ОТКЛОНИЛИ эту заявку.</b>")
        except Exception:
            pass
        try:
            await bot.send_message(
                order["buyer_id"],
                f"❌ К сожалению, магазин «{html.escape(shop['name'])}» отклонил заявку #{order_id} (возможно, товара нет в наличии).",
            )
        except Exception:
            pass
    await callback.answer("Статус заявки обновлён")


@seller_router.callback_query(F.data.startswith("ord_s_done:"))
async def seller_confirm_handover(callback: CallbackQuery, bot: Bot):
    order_id = int(callback.data.split(":")[1])
    order = await db.get_order(order_id)
    if not order or order["status"] not in ("accepted", "completed"):
        await callback.answer("Заявка недоступна для подтверждения", show_alert=True)
        return
    if order["seller_confirmed"]:
        await callback.answer("Вы уже подтвердили выдачу", show_alert=True)
        return

    updated = await db.confirm_order_party(order_id, "seller")
    shop = await db.get_shop_by_id(order["shop_id"])

    if updated["status"] == "completed":
        try:
            await callback.message.edit_text(
                callback.message.html_text + "\n\n🎉 <b>Товар выдан и получен! Сделка завершена и учтена в статистике.</b>"
            )
        except Exception:
            pass
        try:
            await bot.send_message(
                order["buyer_id"],
                f"🎉 <b>Сделка по заявке #{order_id} в «{html.escape(shop['name'])}» успешно завершена!</b> Спасибо за покупку.",
            )
        except Exception:
            pass
        await callback.answer("🎉 Сделка завершена!", show_alert=True)
    else:
        try:
            await callback.message.edit_text(
                callback.message.html_text + "\n\n📦 <b>Вы подтвердили выдачу.</b> Ожидаем подтверждения получения от покупателя."
            )
        except Exception:
            pass
        try:
            buyer_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="✅ Подтвердить получение товара", callback_data=f"ord_b_done:{order_id}")]
            ])
            await bot.send_message(
                order["buyer_id"],
                f"📦 Продавец «{html.escape(shop['name'])}» отметил, что товар по заявке #{order_id} выдан.\n"
                f"Пожалуйста, подтвердите получение заказа:",
                reply_markup=buyer_kb,
            )
        except Exception:
            pass
        await callback.answer("Выдача подтверждена. Ждём покупателя.")


@buyer_router.callback_query(F.data.startswith("ord_b_done:"))
async def buyer_confirm_receipt(callback: CallbackQuery, bot: Bot):
    order_id = int(callback.data.split(":")[1])
    order = await db.get_order(order_id)
    if not order or order["status"] not in ("accepted", "completed"):
        await callback.answer("Заявка недоступна для подтверждения", show_alert=True)
        return
    if order["buyer_confirmed"]:
        await callback.answer("Вы уже подтвердили получение", show_alert=True)
        return

    updated = await db.confirm_order_party(order_id, "buyer")
    shop = await db.get_shop_by_id(order["shop_id"])

    if updated["status"] == "completed":
        try:
            await callback.message.edit_text(
                callback.message.html_text + "\n\n🎉 <b>Получение подтверждено! Сделка завершена.</b>"
            )
        except Exception:
            pass
        try:
            await bot.send_message(
                shop["owner_id"],
                f"🎉 <b>Сделка по заявке #{order_id} ({order['total_price']} ₽) полностью подтверждена и добавлена в статистику!</b>",
            )
        except Exception:
            pass
        await callback.answer("🎉 Сделка завершена!", show_alert=True)
    else:
        try:
            await callback.message.edit_text(
                callback.message.html_text + "\n\n✅ <b>Вы подтвердили получение.</b> Ожидаем подтверждения выдачи от продавца."
            )
        except Exception:
            pass
        try:
            seller_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="📦 Подтвердить выдачу товара", callback_data=f"ord_s_done:{order_id}")]
            ])
            await bot.send_message(
                shop["owner_id"],
                f"✅ Покупатель подтвердил получение заказа #{order_id}.\n"
                f"Подтвердите выдачу товара, чтобы закрыть сделку и учесть её в статистике:",
                reply_markup=seller_kb,
            )
        except Exception:
            pass
        await callback.answer("Получение подтверждено. Ждём продавца.")


# ==========================================
# ПОКУПАТЕЛЬ (ПОИСК, КАТАЛОГ, КОРЗИНА)
# ==========================================
@buyer_router.callback_query(F.data == "b_search")
async def cb_start_search(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(SearchState.waiting_query)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data="role:buyer")]
    ])
    await show_screen(
        bot,
        callback.from_user.id,
        "🔍 <b>Поиск по всем магазинам города</b>\n\n"
        "Введите название товара, бренд, вкус или цвет (например: <i>XROS</i>, <i>HQD</i> или <i>манго</i>):",
        reply_markup=kb,
    )
    await callback.answer()


@buyer_router.message(SearchState.waiting_query)
async def process_search_query(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    query = (message.text or "").strip()
    await state.clear()

    if len(query) < 2:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔍 Попробовать снова", callback_data="b_search")],
            [InlineKeyboardButton(text="🏠 Главное меню", callback_data="start_menu")],
        ])
        await show_screen(bot, message.from_user.id, "⚠️ Введите минимум 2 символа для поиска.", reply_markup=kb)
        return

    results = await db.search_active_products(query)
    rows = []
    if results:
        for r in results:
            rows.append([InlineKeyboardButton(
                text=f"{r['name']} — {r['price']} ₽ ({r['shop_name']})",
                callback_data=f"b_prod:{r['id']}",
            )])
        text = (
            f"🔍 <b>Результаты по запросу «{html.escape(query)}»</b>\n"
            f"Найдено вариантов: <b>{len(results)}</b>. Выберите нужный:"
        )
    else:
        text = f"😔 По запросу «{html.escape(query)}» ничего не найдено в открытых магазинах."

    rows.append([InlineKeyboardButton(text="🔍 Новый поиск", callback_data="b_search")])
    rows.append([InlineKeyboardButton(text="🏙 Все магазины", callback_data="role:buyer")])
    await show_screen(bot, message.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@buyer_router.callback_query(F.data == "role:buyer")
async def show_shops_list(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    shops = await db.get_active_shops()
    if not shops:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]
        ])
        await show_screen(bot, callback.from_user.id, "😔 В городе пока нет открытых магазинов. Загляните позже!", reply_markup=kb)
        await callback.answer()
        return

    rows = [[InlineKeyboardButton(text="🔍 Поиск товара по всем магазинам", callback_data="b_search")]]
    for s in shops:
        rows.append([InlineKeyboardButton(
            text=f"🏪 {s['name']} | {s['address']}",
            callback_data=f"b_shop:{s['id']}",
        )])
    rows.append([InlineKeyboardButton(text="🔄 Сменить роль", callback_data="start_menu")])

    await show_screen(
        bot,
        callback.from_user.id,
        "🏙 <b>Вейп-шопы города</b>\nВыберите магазин или воспользуйтесь общим поиском:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await callback.answer()


async def render_shop(bot: Bot, user_id: int, shop_id: int) -> bool:
    shop = await db.get_shop_by_id(shop_id)
    if not shop:
        return False

    cats = await db.get_categories(shop_id)
    cnt, total = await db.get_cart_summary(user_id, shop_id)

    rows = []
    if cnt > 0:
        rows.append([InlineKeyboardButton(
            text=f"🛒 Корзина ({cnt} шт. • {total} ₽)",
            callback_data=f"cart_view:{shop_id}",
        )])

    for c in cats:
        rows.append([InlineKeyboardButton(text=f"📂 {c['name']}", callback_data=f"b_cat:{shop_id}:{c['id']}")])

    rows.append([InlineKeyboardButton(text="🔙 К списку магазинов", callback_data="role:buyer")])

    text = (
        f"🏪 <b>{html.escape(shop['name'])}</b>\n"
        f"📍 Адрес: {html.escape(shop['address'])}\n"
        f"🕒 График: {html.escape(shop['work_hours'])}\n\n"
    )
    text += "Выберите категорию:" if cats else "<i>Продавец пока не добавил категории товаров.</i>"

    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    return True


@buyer_router.callback_query(F.data.startswith("b_shop:"))
async def open_shop(callback: CallbackQuery, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    ok = await render_shop(bot, callback.from_user.id, shop_id)
    if not ok:
        await callback.answer("Магазин не найден.", show_alert=True)
        return
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("b_cat:"))
async def open_category(callback: CallbackQuery, bot: Bot):
    _, shop_id, cat_id = callback.data.split(":")
    shop_id, cat_id = int(shop_id), int(cat_id)
    prods = await db.get_products(cat_id, only_in_stock=True)
    cnt, total = await db.get_cart_summary(callback.from_user.id, shop_id)

    rows = []
    if cnt > 0:
        rows.append([InlineKeyboardButton(
            text=f"🛒 Корзина ({cnt} шт. • {total} ₽)",
            callback_data=f"cart_view:{shop_id}",
        )])

    for p in prods:
        rows.append([InlineKeyboardButton(
            text=f"{p['name']} — {p['price']} ₽",
            callback_data=f"b_prod:{p['id']}",
        )])

    rows.append([InlineKeyboardButton(text="🔙 К категориям", callback_data=f"b_shop:{shop_id}")])

    text = "📦 <b>Товары в наличии:</b>" if prods else "😔 В этой категории пока нет товаров в наличии."
    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


def build_product_kb(prod, cnt: int, total: int) -> InlineKeyboardMarkup:
    variants = parse_variants(prod["variants"])
    rows = []
    if variants:
        row = []
        for idx, var in enumerate(variants):
            row.append(InlineKeyboardButton(
                text=f"➕ {var}",
                callback_data=f"cart_add:{prod['shop_id']}:{prod['id']}:{idx}",
            ))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
    else:
        rows.append([InlineKeyboardButton(
            text=f"➕ Добавить в корзину ({prod['price']} ₽)",
            callback_data=f"cart_add:{prod['shop_id']}:{prod['id']}:-1",
        )])

    if cnt > 0:
        rows.append([InlineKeyboardButton(
            text=f"🛒 Перейти в корзину ({cnt} шт. • {total} ₽)",
            callback_data=f"cart_view:{prod['shop_id']}",
        )])
    rows.append([
        InlineKeyboardButton(text="🔙 К товарам", callback_data=f"b_cat:{prod['shop_id']}:{prod['category_id']}"),
        InlineKeyboardButton(text="🏪 В магазин", callback_data=f"b_shop:{prod['shop_id']}"),
    ])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@buyer_router.callback_query(F.data.startswith("b_prod:"))
async def open_product(callback: CallbackQuery, bot: Bot):
    prod_id = int(callback.data.split(":")[1])
    prod = await db.get_product(prod_id)
    if not prod:
        await callback.answer("Товар не найден.", show_alert=True)
        return

    shop = await db.get_shop_by_id(prod["shop_id"])
    cnt, total = await db.get_cart_summary(callback.from_user.id, prod["shop_id"])
    variants = parse_variants(prod["variants"])

    caption = (
        f"💨 <b>{html.escape(prod['name'])}</b>\n"
        f"🏪 Магазин: {html.escape(shop['name'])}\n\n"
        f"{html.escape(prod['description'])}\n\n"
        f"💰 Цена: <b>{prod['price']} ₽</b>"
    )
    if variants:
        caption += "\n\n👇 <b>Выберите вкус или цвет, чтобы добавить в корзину:</b>"

    kb = build_product_kb(prod, cnt, total)
    await show_screen(bot, callback.from_user.id, caption, reply_markup=kb, photo_id=prod["photo_id"])
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("cart_add:"))
async def add_item_to_cart(callback: CallbackQuery):
    _, shop_id, prod_id, var_idx = callback.data.split(":")
    shop_id, prod_id, var_idx = int(shop_id), int(prod_id), int(var_idx)
    prod = await db.get_product(prod_id)
    if not prod:
        await callback.answer("Товар недоступен", show_alert=True)
        return

    variant = ""
    if var_idx >= 0:
        variants = parse_variants(prod["variants"])
        if var_idx < len(variants):
            variant = variants[var_idx]

    await db.add_to_cart(callback.from_user.id, shop_id, prod_id, variant)
    label = f" ({variant})" if variant else ""
    await callback.answer(f"✅ Добавлено в корзину{label}!", show_alert=False)

    cnt, total = await db.get_cart_summary(callback.from_user.id, shop_id)
    kb = build_product_kb(prod, cnt, total)
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        pass


async def render_cart(bot: Bot, user_id: int, shop_id: int):
    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(user_id, shop_id)

    if not items:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 В магазин", callback_data=f"b_shop:{shop_id}")]
        ])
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
    lines.append("<i>Нажмите ❌ напротив товара, чтобы убрать его из корзины.</i>")
    rows.append([InlineKeyboardButton(text="✅ Отправить заявку продавцу", callback_data=f"checkout:{shop_id}")])
    rows.append([
        InlineKeyboardButton(text="🗑 Очистить всё", callback_data=f"cart_clr:{shop_id}"),
        InlineKeyboardButton(text="➕ Добавить ещё", callback_data=f"b_shop:{shop_id}"),
    ])

    await show_screen(bot, user_id, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@buyer_router.callback_query(F.data.startswith("cart_view:"))
async def view_cart(callback: CallbackQuery, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    await render_cart(bot, callback.from_user.id, shop_id)
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("cart_inc:") | F.data.startswith("cart_dec:"))
async def change_cart_qty(callback: CallbackQuery, bot: Bot):
    action, shop_id, cart_id = callback.data.split(":")
    delta = 1 if action == "cart_inc" else -1
    await db.update_cart_qty_by_id(callback.from_user.id, int(cart_id), delta)
    await render_cart(bot, callback.from_user.id, int(shop_id))
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("cart_del:"))
async def remove_item_from_cart(callback: CallbackQuery, bot: Bot):
    _, shop_id, cart_id = callback.data.split(":")
    await db.remove_cart_item(callback.from_user.id, int(cart_id))
    await callback.answer("Товар удалён из корзины")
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
    items = await db.get_cart_items(callback.from_user.id, shop_id)
    if not items:
        await callback.answer("Корзина пуста!", show_alert=True)
        return

    await state.set_state(CheckoutState.waiting_comment)
    await state.update_data(shop_id=shop_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➡️ Отправить без комментария", callback_data="checkout_skip")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cart_view:{shop_id}")],
    ])
    await show_screen(
        bot,
        callback.from_user.id,
        "📝 Напишите комментарий к заявке (например, телефон или во сколько заберете заказ), либо нажмите кнопку ниже:",
        reply_markup=kb,
    )
    await callback.answer()


async def finalize_order(user, shop_id: int, comment: str, bot: Bot):
    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(user.id, shop_id)
    if not items or not shop:
        await show_screen(bot, user.id, "Ошибка оформления: корзина пуста или магазин недоступен.")
        return

    items_lines = []
    total = 0
    for i in items:
        sub = i["qty"] * i["price"]
        total += sub
        var_txt = f" [{i['variant']}]" if i["variant"] else ""
        items_lines.append(f"• {i['name']}{var_txt} × {i['qty']} шт. ({sub} ₽)")
    items_text = "\n".join(items_lines)

    username = f"@{user.username}" if user.username else f"<a href='tg://user?id={user.id}'>{html.escape(user.full_name)}</a>"
    order_id = await db.create_order(shop_id, user.id, username, items_text, total, comment)
    await db.clear_cart(user.id, shop_id)

    seller_kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Принять заявку", callback_data=f"ord_ok:{order_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"ord_no:{order_id}"),
        ]
    ])
    seller_msg = (
        f"🔔 <b>Новая заявка #{order_id}!</b>\n"
        f"👤 Покупатель: {username}\n\n"
        f"<b>Состав заказа:</b>\n{html.escape(items_text)}\n\n"
        f"💰 Сумма: <b>{total} ₽</b>\n"
        f"💬 Комментарий: {html.escape(comment)}"
    )
    try:
        await bot.send_message(shop["owner_id"], seller_msg, reply_markup=seller_kb)
    except Exception:
        pass

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏪 Вернуться в магазин", callback_data=f"b_shop:{shop_id}")],
        [InlineKeyboardButton(text="🏙 Все магазины", callback_data="role:buyer")],
    ])
    await show_screen(
        bot,
        user.id,
        f"✅ <b>Заявка #{order_id} отправлена в «{html.escape(shop['name'])}»!</b>\n\n"
        f"📍 Адрес: {html.escape(shop['address'])}\n"
        f"🕒 График: {html.escape(shop['work_hours'])}\n\n"
        f"Ожидайте подтверждения от продавца.",
        reply_markup=kb,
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
# ВЕЙП-БАРАХОЛКА (Б/У ОТ ПОЛЬЗОВАТЕЛЕЙ)
# ==========================================
FLEA_CATS = {
    "device": "🔋 Устройства / POD",
    "liquid": "💧 Жидкости",
    "other": "⚙️ Комплектующие / Другое",
}


async def render_flea_menu(bot: Bot, user_id: int):
    all_items = await db.get_flea_items("all", limit=100)
    my_items = await db.get_user_flea_items(user_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📋 Все объявления ({len(all_items)})", callback_data="flea:list:all")],
        [
            InlineKeyboardButton(text="🔋 Устройства", callback_data="flea:list:device"),
            InlineKeyboardButton(text="💧 Жидкости", callback_data="flea:list:liquid"),
        ],
        [InlineKeyboardButton(text="⚙️ Комплектующие / Другое", callback_data="flea:list:other")],
        [InlineKeyboardButton(text="➕ Подать объявление", callback_data="flea:add")],
        [InlineKeyboardButton(text=f"🗂 Мои объявления ({len(my_items)})", callback_data="flea:my")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
    ])
    text = (
        "♻️ <b>Вейп-барахолка Воткинск (Б/У)</b>\n\n"
        "Здесь обычные пользователи продают и покупают б/у устройства, жидкости и комплектующие напрямую друг у друга.\n"
        "Выберите категорию или разместите своё объявление:"
    )
    await show_screen(bot, user_id, text, reply_markup=kb)


@flea_router.callback_query(F.data == "flea:menu")
async def cb_flea_menu(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.clear()
    await render_flea_menu(bot, callback.from_user.id)
    await callback.answer()


async def render_flea_list(bot: Bot, user_id: int, category: str):
    items = await db.get_flea_items(category)
    title = "Все объявления" if category == "all" else FLEA_CATS.get(category, "Объявления")
    rows = []
    for it in items:
        rows.append([InlineKeyboardButton(
            text=f"{it['title'][:26]} — {it['price']} ₽",
            callback_data=f"flea:view:{it['id']}:{category}",
        )])
    rows.append([InlineKeyboardButton(text="➕ Подать объявление", callback_data="flea:add")])
    rows.append([InlineKeyboardButton(text="🔙 В барахолку", callback_data="flea:menu")])

    text = f"♻️ <b>Барахолка — {title}</b>\nВыберите объявление:" if items else f"😔 В разделе «{title}» пока нет объявлений."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@flea_router.callback_query(F.data.startswith("flea:list:"))
async def cb_flea_list(callback: CallbackQuery, bot: Bot):
    category = callback.data.split(":")[2]
    await render_flea_list(bot, callback.from_user.id, category)
    await callback.answer()


async def render_flea_my(bot: Bot, user_id: int):
    items = await db.get_user_flea_items(user_id)
    rows = []
    for it in items:
        rows.append([InlineKeyboardButton(
            text=f"{it['title'][:26]} — {it['price']} ₽",
            callback_data=f"flea:view:{it['id']}:my",
        )])
    rows.append([InlineKeyboardButton(text="➕ Подать объявление", callback_data="flea:add")])
    rows.append([InlineKeyboardButton(text="🔙 В барахолку", callback_data="flea:menu")])

    text = "🗂 <b>Ваши объявления на барахолке:</b>\nНажмите на объявление, чтобы открыть или снять с продажи." if items else "У вас пока нет активных объявлений."
    await show_screen(bot, user_id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@flea_router.callback_query(F.data == "flea:my")
async def cb_flea_my(callback: CallbackQuery, bot: Bot):
    await render_flea_my(bot, callback.from_user.id)
    await callback.answer()


@flea_router.callback_query(F.data.startswith("flea:view:"))
async def cb_flea_view(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    item_id = int(parts[2])
    back_to = parts[3] if len(parts) > 3 else "all"

    it = await db.get_flea_item(item_id)
    if not it:
        await callback.answer("Объявление уже удалено.", show_alert=True)
        await render_flea_menu(bot, callback.from_user.id)
        return

    cat_label = FLEA_CATS.get(it["category"], "Б/У")
    caption = (
        f"♻️ <b>{html.escape(it['title'])}</b>\n"
        f"📂 Категория: {cat_label}\n\n"
        f"{html.escape(it['description'])}\n\n"
        f"💰 Цена: <b>{it['price']} ₽</b>\n"
        f"📞 Контакт продавца: <b>{html.escape(it['contact_info'])}</b>"
    )

    rows = []
    uname = (it["seller_username"] or "").strip().lstrip("@")
    if uname and " " not in uname:
        rows.append([InlineKeyboardButton(text="💬 Написать продавцу", url=f"https://t.me/{uname}")])

    if callback.from_user.id == it["seller_id"] or is_admin(callback.from_user.id):
        btn_txt = "🗑 Снять с продажи" if callback.from_user.id == it["seller_id"] else "🗑 Удалить (Админ)"
        rows.append([InlineKeyboardButton(text=btn_txt, callback_data=f"flea:del:{it['id']}:{back_to}")])

    back_cb = "flea:my" if back_to == "my" else f"flea:list:{back_to}"
    rows.append([
        InlineKeyboardButton(text="🔙 Назад", callback_data=back_cb),
        InlineKeyboardButton(text="♻️ В барахолку", callback_data="flea:menu"),
    ])

    await show_screen(bot, callback.from_user.id, caption, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), photo_id=it["photo_id"])
    await callback.answer()


@flea_router.callback_query(F.data.startswith("flea:del:"))
async def cb_flea_del(callback: CallbackQuery, bot: Bot):
    parts = callback.data.split(":")
    item_id = int(parts[2])
    back_to = parts[3] if len(parts) > 3 else "all"

    it = await db.get_flea_item(item_id)
    if not it:
        await callback.answer("Объявление уже удалено")
        await render_flea_menu(bot, callback.from_user.id)
        return
    if callback.from_user.id != it["seller_id"] and not is_admin(callback.from_user.id):
        await callback.answer("Нет прав на удаление", show_alert=True)
        return

    await db.delete_flea_item(item_id)
    await callback.answer("✅ Объявление снято с продажи")
    if back_to == "my":
        await render_flea_my(bot, callback.from_user.id)
    else:
        await render_flea_list(bot, callback.from_user.id, back_to)


@flea_router.callback_query(F.data == "flea:add")
async def flea_add_start(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(AddFleaState.category)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔋 Устройства / POD", callback_data="flea_cat:device")],
        [InlineKeyboardButton(text="💧 Жидкости", callback_data="flea_cat:liquid")],
        [InlineKeyboardButton(text="⚙️ Комплектующие / Другое", callback_data="flea_cat:other")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="flea:menu")],
    ])
    await show_screen(bot, callback.from_user.id, "1/6. Выберите <b>категорию</b> вашего объявления:", reply_markup=kb)
    await callback.answer()


@flea_router.callback_query(F.data.startswith("flea_cat:"), AddFleaState.category)
async def flea_add_cat(callback: CallbackQuery, state: FSMContext, bot: Bot):
    cat = callback.data.split(":")[1]
    await state.update_data(category=cat)
    await state.set_state(AddFleaState.title)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="flea:menu")]])
    await show_screen(bot, callback.from_user.id, "2/6. Введите <b>название</b> (например: <i>Vaporesso XROS 3 Mini</i> или <i>Жидкость Hotspot Манго</i>):", reply_markup=kb)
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
    await show_screen(bot, message.from_user.id, "3/6. Опишите <b>состояние и детали</b> (сколько б/у, комплектация, остаток жидкости, есть ли дефекты):")


@flea_router.message(AddFleaState.description)
async def flea_add_desc(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Введите описание текстом:")
        return
    await state.update_data(description=val)
    await state.set_state(AddFleaState.price)
    await show_screen(bot, message.from_user.id, "4/6. Укажите <b>цену в рублях</b> (только число, например: <i>800</i>):")


@flea_router.message(AddFleaState.price)
async def flea_add_price(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val.isdigit():
        await show_screen(bot, message.from_user.id, "⚠️ Введите цену только цифрами (например: <i>800</i>):")
        return
    await state.update_data(price=int(val))
    await state.set_state(AddFleaState.contact)

    uname = message.from_user.username
    rows = []
    if uname:
        rows.append([InlineKeyboardButton(text=f"✅ Использовать @{uname}", callback_data="flea_use_tg")])
        prompt = f"5/6. Как с вами связаться покупателю?\nНажмите кнопку ниже, чтобы оставить ваш <b>@{uname}</b>, либо напишите номер телефона / другой контакт:"
    else:
        prompt = "5/6. У вашего аккаунта нет @username в Telegram.\nНапишите <b>номер телефона или контакт</b>, по которому покупатель сможет с вами связаться:"
    rows.append([InlineKeyboardButton(text="❌ Отмена", callback_data="flea:menu")])
    await show_screen(bot, message.from_user.id, prompt, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@flea_router.callback_query(F.data == "flea_use_tg", AddFleaState.contact)
async def flea_contact_tg(callback: CallbackQuery, state: FSMContext, bot: Bot):
    uname = callback.from_user.username or ""
    await state.update_data(contact_info=f"@{uname}" if uname else "Личные сообщения")
    await state.set_state(AddFleaState.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="flea_nophoto")]])
    await show_screen(bot, callback.from_user.id, "6/6. Отправьте <b>фото товара</b> (реальное фото помогает продать быстрее) или нажмите «Без фото»:", reply_markup=kb)
    await callback.answer()


@flea_router.message(AddFleaState.contact)
async def flea_contact_text(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    val = (message.text or "").strip()
    if not val:
        await show_screen(bot, message.from_user.id, "⚠️ Напишите контакт для связи текстом:")
        return
    await state.update_data(contact_info=val)
    await state.set_state(AddFleaState.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="flea_nophoto")]])
    await show_screen(bot, message.from_user.id, "6/6. Отправьте <b>фото товара</b> или нажмите «Без фото»:", reply_markup=kb)


async def finish_flea_add(bot: Bot, user, state: FSMContext, photo_id: str | None):
    data = await state.get_data()
    await state.clear()
    uname = user.username or ""
    await db.add_flea_item(
        user.id, uname, data["contact_info"], data["category"],
        data["title"], data["description"], data["price"], photo_id,
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗂 Мои объявления", callback_data="flea:my")],
        [InlineKeyboardButton(text="♻️ В барахолку", callback_data="flea:menu")],
    ])
    await show_screen(bot, user.id, f"✅ Объявление <b>«{html.escape(data['title'])}»</b> опубликовано на барахолке!", reply_markup=kb)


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
# ФОНОВЫЙ КОНТРОЛЬ ПОДПИСОК И ЗАПУСК
# ==========================================
async def subscription_watcher(bot: Bot):
    while True:
        try:
            expired = await db.get_newly_expired_shops()
            for s in expired:
                await db.mark_shop_notified(s["id"])
                rows = [[InlineKeyboardButton(text="💳 Оплатить подписку", callback_data="s_pay")]]
                add_admin_contact_btn(rows)
                try:
                    await bot.send_message(
                        s["owner_id"],
                        f"⏳ <b>Срок доступа к магазину «{html.escape(s['name'])}» истёк!</b>\n\n"
                        f"Ваш магазин скрыт из списка для покупателей. "
                        f"Чтобы вернуть его в выдачу, оплатите подписку по реквизитам в кабинете.",
                        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
                    )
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