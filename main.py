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
# КОНФИГУРАЦИЯ (из переменных окружения)
# ==========================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise ValueError("Не задана переменная окружения BOT_TOKEN")

_admin_id = os.getenv("ADMIN_ID", "").strip()
if not _admin_id.isdigit():
    raise ValueError("Не задана или неверно указана переменная ADMIN_ID")
ADMIN_ID = int(_admin_id)

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "").strip().lstrip("@")

# ==========================================
# УТИЛИТЫ И АВТООЧИСТКА ЧАТА
# ==========================================
USER_LAST_MSG: dict[int, int] = {}
USER_ANCHOR_MSG: dict[int, int] = {}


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
        "💨 <b>ВейпБаза</b> — навигация всегда доступна внизу 👇",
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


# ==========================================
# ОБЩАЯ НАВИГАЦИЯ (ПРИОРИТЕТНАЯ)
# ==========================================
def start_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🛍 Я покупатель (магазины)", callback_data="role:buyer")],
        [InlineKeyboardButton(text="🔍 Поиск товара по всем магазинам", callback_data="b_search")],
        [InlineKeyboardButton(text="🏪 Я продавец (мой магазин)", callback_data="role:seller")],
    ]
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(text="👑 Админ-панель", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def show_main_menu(bot: Bot, user_id: int):
    await show_screen(
        bot,
        user_id,
        "🔞 <b>Добро пожаловать в агрегатор вейп-шопов города!</b>\n\n"
        "Продолжая, вы подтверждаете, что вам исполнилось 18 лет.\n"
        "Выберите действие:",
        reply_markup=start_keyboard(user_id),
    )


@common_router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    await delete_msg_safe(message)
    await reset_anchor(bot, message.from_user.id)
    await show_main_menu(bot, message.from_user.id)


@common_router.message(F.text == "🏠 Главное меню")
async def reply_main_menu(message: Message, state: FSMContext, bot: Bot):
    await state.clear()
    await delete_msg_safe(message)
    await show_main_menu(bot, message.from_user.id)


@common_router.message(F.text == "🔍 Поиск товаров")
async def reply_search(message: Message, state: FSMContext, bot: Bot):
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
    await state.clear()
    await show_main_menu(bot, callback.from_user.id)
    await callback.answer()


# ==========================================
# АДМИН-ПАНЕЛЬ
# ==========================================
def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


async def render_admin_menu(bot: Bot, user_id: int):
    pending = await db.get_pending_shops()
    all_shops = await db.get_all_approved_shops()
    active = await db.get_active_shops()

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📩 Заявки на модерацию ({len(pending)})", callback_data="adm:pending")],
        [InlineKeyboardButton(text=f"🏪 Все магазины и подписки ({len(all_shops)})", callback_data="adm:shops")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
    ])
    text = (
        f"👑 <b>Админ-панель</b>\n\n"
        f"• Активных (оплаченных) магазинов: <b>{len(active)}</b>\n"
        f"• Всего одобрено магазинов: <b>{len(all_shops)}</b>\n"
        f"• Ждут модерации: <b>{len(pending)}</b>"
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


@admin_router.callback_query(F.data == "adm:pending")
async def adm_pending_list(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
    pending = await db.get_pending_shops()
    rows = []
    for s in pending:
        rows.append([InlineKeyboardButton(
            text=f"⏳ {s['name']} ({s['owner_username']})",
            callback_data=f"adm_shop:{s['id']}",
        )])
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="adm:menu")])
    text = "📩 <b>Заявки на открытие магазинов:</b>" if pending else "Новых заявок пока нет."
    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@admin_router.callback_query(F.data == "adm:shops")
async def adm_shops_list(callback: CallbackQuery, bot: Bot):
    if not is_admin(callback.from_user.id):
        return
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
    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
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
    data = await state.get_data()
    await state.clear()
    await db.update_shop_field(data["shop_id"], data["field"], message.text.strip())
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
            f"У вас есть <b>24 часа</b>, чтобы заполнить ассортимент и оплатить доступ администратору, "
            f"иначе магазин автоматически скроется из бота.",
            reply_markup=kb,
        )
    except Exception:
        pass
    await callback.answer("✅ Одобрено на 24 часа!", show_alert=True)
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
    await adm_pending_list(callback, bot)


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
    await adm_shops_list(callback, bot)


# ==========================================
# КАБИНЕТ ПРОДАВЦА
# ==========================================
def seller_dashboard_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Категории и товары", callback_data="s_cats")],
        [InlineKeyboardButton(text="🕒 Изменить время работы", callback_data="s_edit_hours")],
        [InlineKeyboardButton(text="💳 Оплатить / Продлить доступ", url=f"https://t.me/{ADMIN_USERNAME}")],
        [InlineKeyboardButton(text="🔄 Сменить роль", callback_data="start_menu")],
    ])


async def render_seller_dashboard(bot: Bot, user_id: int):
    shop = await db.get_shop_by_owner(user_id)
    if not shop:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📝 Подать заявку на открытие магазина", callback_data="s_apply")],
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
        ])
        await show_screen(
            bot,
            user_id,
            "🏪 <b>Кабинет продавца</b>\n\n"
            "Чтобы разместить свой вейп-шоп в боте, подайте заявку. "
            "После одобрения администратором вам откроется доступ на <b>24 часа</b> для настройки и оплаты подписки.",
            reply_markup=kb,
        )
        return

    if shop["status"] == "pending":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💬 Написать администратору", url=f"https://t.me/{ADMIN_USERNAME}")],
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
        ])
        await show_screen(
            bot,
            user_id,
            f"⏳ <b>Ваша заявка на магазин «{html.escape(shop['name'])}» на рассмотрении.</b>\n"
            "Как только администратор одобрит её, вам придет уведомление.",
            reply_markup=kb,
        )
        return

    if shop["status"] == "rejected":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📝 Подать заявку повторно", callback_data="s_apply")],
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")],
        ])
        await show_screen(
            bot,
            user_id,
            "❌ <b>Ваша заявка была отклонена администратором.</b>\n"
            "Вы можете уточнить причину у администратора или подать заявку заново.",
            reply_markup=kb,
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


@seller_router.callback_query(F.data == "s_apply")
async def start_apply(callback: CallbackQuery, state: FSMContext, bot: Bot):
    await state.set_state(ShopApplyState.name)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await show_screen(bot, callback.from_user.id, "1/3. Введите <b>название</b> вашего вейп-шопа (после одобрения его сможет менять только админ):", reply_markup=kb)
    await callback.answer()


@seller_router.message(ShopApplyState.name)
async def apply_name(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    await state.update_data(name=message.text.strip())
    await state.set_state(ShopApplyState.address)
    await show_screen(bot, message.from_user.id, "2/3. Введите <b>адрес</b> магазина (например: ул. Ленина, 15, ТЦ Центральный):")


@seller_router.message(ShopApplyState.address)
async def apply_address(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    await state.update_data(address=message.text.strip())
    await state.set_state(ShopApplyState.work_hours)
    await show_screen(bot, message.from_user.id, "3/3. Укажите <b>время работы</b> (например: Ежедневно 10:00–22:00):")


@seller_router.message(ShopApplyState.work_hours)
async def apply_hours(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    data = await state.get_data()
    await state.clear()
    username = f"@{message.from_user.username}" if message.from_user.username else str(message.from_user.id)
    shop_id = await db.create_shop_request(
        message.from_user.id, username, data["name"], data["address"], message.text.strip()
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
            f"🕒 График: {html.escape(message.text.strip())}\n"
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
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.update_shop_field(shop["id"], "work_hours", message.text.strip())
    await render_seller_dashboard(bot, message.from_user.id)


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
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.add_category(shop["id"], message.text.strip())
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
    data = await state.get_data()
    await state.clear()
    await db.update_product_variants(data["prod_id"], message.text.strip())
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
    await state.update_data(name=message.text.strip())
    await state.set_state(AddProductState.description)
    await show_screen(bot, message.from_user.id, "2/5. Введите <b>описание</b> (крепость, объем, характеристики):")


@seller_router.message(AddProductState.description)
async def prod_desc(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    await state.update_data(description=message.text.strip())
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
    await state.update_data(variants=message.text.strip())
    await state.set_state(AddProductState.price)
    await show_screen(bot, message.from_user.id, "4/5. Введите <b>цену в рублях</b> (только число, например: <i>1200</i>):")


@seller_router.message(AddProductState.price)
async def prod_price(message: Message, state: FSMContext, bot: Bot):
    await delete_msg_safe(message)
    if not (message.text or "").strip().isdigit():
        await show_screen(bot, message.from_user.id, "⚠️ Введите цену только цифрами (например: <i>950</i>):")
        return
    await state.update_data(price=int(message.text.strip()))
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


@seller_router.callback_query(F.data.startswith("ord_ok:") | F.data.startswith("ord_no:"))
async def handle_order_decision(callback: CallbackQuery, bot: Bot):
    action, order_id = callback.data.split(":")
    order_id = int(order_id)
    order = await db.get_order(order_id)
    if not order:
        await callback.answer("Заявка не найдена", show_alert=True)
        return

    shop = await db.get_shop_by_id(order["shop_id"])
    if action == "ord_ok":
        await db.update_order_status(order_id, "accepted")
        status_txt = "\n\n✅ <b>Вы ПРИНЯЛИ эту заявку.</b>"
        buyer_msg = (
            f"✅ <b>Заявка #{order_id} подтверждена!</b>\n"
            f"Магазин «{html.escape(shop['name'])}» ждет вас.\n"
            f"📍 Адрес: {html.escape(shop['address'])}\n"
            f"🕒 График: {html.escape(shop['work_hours'])}"
        )
    else:
        await db.update_order_status(order_id, "declined")
        status_txt = "\n\n❌ <b>Вы ОТКЛОНИЛИ эту заявку.</b>"
        buyer_msg = f"❌ К сожалению, магазин «{html.escape(shop['name'])}» отклонил заявку #{order_id} (возможно, товара нет в наличии)."

    try:
        await callback.message.edit_text(callback.message.html_text + status_txt)
    except Exception:
        pass
    try:
        await bot.send_message(order["buyer_id"], buyer_msg)
    except Exception:
        pass
    await callback.answer("Статус заявки обновлён")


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


@buyer_router.callback_query(F.data.startswith("b_shop:"))
async def open_shop(callback: CallbackQuery, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    shop = await db.get_shop_by_id(shop_id)
    if not shop:
        await callback.answer("Магазин не найден.", show_alert=True)
        return

    cats = await db.get_categories(shop_id)
    cnt, total = await db.get_cart_summary(callback.from_user.id, shop_id)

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

    await show_screen(bot, callback.from_user.id, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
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


@buyer_router.callback_query(F.data.startswith("cart_view:"))
async def view_cart(callback: CallbackQuery, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(callback.from_user.id, shop_id)

    if not items:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 В магазин", callback_data=f"b_shop:{shop_id}")]
        ])
        await show_screen(bot, callback.from_user.id, "🛒 Ваша корзина в этом магазине пуста.", reply_markup=kb)
        await callback.answer()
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
            InlineKeyboardButton(text=f"{full_name[:20]} ({i['qty']})", callback_data="noop"),
            InlineKeyboardButton(text="➕", callback_data=f"cart_inc:{shop_id}:{i['cart_id']}"),
        ])

    lines.append(f"\n💰 <b>Итого: {total} ₽</b>")
    rows.append([InlineKeyboardButton(text="✅ Отправить заявку продавцу", callback_data=f"checkout:{shop_id}")])
    rows.append([
        InlineKeyboardButton(text="🗑 Очистить", callback_data=f"cart_clr:{shop_id}"),
        InlineKeyboardButton(text="➕ Добавить ещё", callback_data=f"b_shop:{shop_id}"),
    ])

    await show_screen(bot, callback.from_user.id, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@buyer_router.callback_query(F.data.startswith("cart_inc:") | F.data.startswith("cart_dec:"))
async def change_cart_qty(callback: CallbackQuery, bot: Bot):
    action, shop_id, cart_id = callback.data.split(":")
    delta = 1 if action == "cart_inc" else -1
    await db.update_cart_qty_by_id(callback.from_user.id, int(cart_id), delta)
    callback.data = f"cart_view:{shop_id}"
    await view_cart(callback, bot)


@buyer_router.callback_query(F.data.startswith("cart_clr:"))
async def clear_user_cart(callback: CallbackQuery, bot: Bot):
    shop_id = int(callback.data.split(":")[1])
    await db.clear_cart(callback.from_user.id, shop_id)
    await callback.answer("Корзина очищена")
    callback.data = f"b_shop:{shop_id}"
    await open_shop(callback, bot)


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
    await finalize_order(message.from_user, data["shop_id"], message.text or "Без комментария", bot)


@buyer_router.callback_query(F.data == "noop")
async def noop_cb(callback: CallbackQuery):
    await callback.answer()


# ==========================================
# ФОНОВЫЙ КОНТРОЛЬ ПОДПИСОК И ЗАПУСК
# ==========================================
async def subscription_watcher(bot: Bot):
    while True:
        try:
            expired = await db.get_newly_expired_shops()
            for s in expired:
                await db.mark_shop_notified(s["id"])
                kb = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="💳 Продлить доступ", url=f"https://t.me/{ADMIN_USERNAME}")]
                ])
                try:
                    await bot.send_message(
                        s["owner_id"],
                        f"⏳ <b>Срок доступа к магазину «{html.escape(s['name'])}» истёк!</b>\n\n"
                        f"Ваш магазин скрыт из списка для покупателей. "
                        f"Чтобы вернуть его в выдачу, продлите подписку у администратора.",
                        reply_markup=kb,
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

    asyncio.create_task(subscription_watcher(bot))
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())