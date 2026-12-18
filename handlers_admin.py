import html
from aiogram import Router, F, Bot
from aiogram.filters import Command
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

import database as db
from config import ADMIN_ID
from utils import format_time_left, safe_edit

router = Router()


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


async def render_admin_menu(send_func):
    pending = await db.get_pending_shops()
    all_shops = await db.get_all_approved_shops()
    active = await db.get_active_shops()

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"📩 Заявки на модерацию ({len(pending)})", callback_data="adm:pending")],
        [InlineKeyboardButton(text=f"🏪 Все магазины и подписки ({len(all_shops)})", callback_data="adm:shops")],
        [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]
    ])
    text = (
        f"👑 <b>Админ-панель</b>\n\n"
        f"• Активных (оплаченных) магазинов: <b>{len(active)}</b>\n"
        f"• Всего одобрено магазинов: <b>{len(all_shops)}</b>\n"
        f"• Ждут модерации: <b>{len(pending)}</b>"
    )
    await send_func(text, reply_markup=kb)


@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        return
    await render_admin_menu(message.answer)


@router.callback_query(F.data == "adm:menu")
async def cb_admin_menu(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        await callback.answer("Нет доступа", show_alert=True)
        return
    await render_admin_menu(lambda t, reply_markup=None: safe_edit(callback, t, reply_markup))
    await callback.answer()


@router.callback_query(F.data == "adm:pending")
async def adm_pending_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    pending = await db.get_pending_shops()
    rows = []
    for s in pending:
        rows.append([InlineKeyboardButton(
            text=f"⏳ {s['name']} ({s['owner_username']})",
            callback_data=f"adm_shop:{s['id']}"
        )])
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="adm:menu")])
    text = "📩 <b>Заявки на открытие магазинов:</b>" if pending else "Новых заявок пока нет."
    await safe_edit(callback, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data == "adm:shops")
async def adm_shops_list(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    shops = await db.get_all_approved_shops()
    rows = []
    for s in shops:
        icon = "🟢" if "Активен" in format_time_left(s["expires_at"]) else "🔴"
        rows.append([InlineKeyboardButton(
            text=f"{icon} {s['name']} ({s['owner_username']})",
            callback_data=f"adm_shop:{s['id']}"
        )])
    rows.append([InlineKeyboardButton(text="🔙 Назад", callback_data="adm:menu")])
    text = "🏪 <b>Управление магазинами и подписками:</b>" if shops else "Одобренных магазинов пока нет."
    await safe_edit(callback, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("adm_shop:"))
async def adm_shop_card(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    shop_id = int(callback.data.split(":")[1])
    s = await db.get_shop_by_id(shop_id)
    if not s:
        await callback.answer("Магазин не найден", show_alert=True)
        return

    rows = []
    if s["status"] == "pending":
        rows.append([InlineKeyboardButton(text="✅ Одобрить (дать 24ч)", callback_data=f"adm_app:{shop_id}")])
        rows.append([InlineKeyboardButton(text="❌ Отклонить", callback_data=f"adm_rej:{shop_id}")])
    else:
        rows.append([InlineKeyboardButton(text="💳 Продлить на 1 месяц (+30 дн.)", callback_data=f"adm_ext30:{shop_id}")])
        rows.append([InlineKeyboardButton(text="⏱ Дать +24 часа", callback_data=f"adm_ext1:{shop_id}")])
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
    await safe_edit(callback, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("adm_app:"))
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
            reply_markup=kb
        )
    except Exception:
        pass
    await callback.answer("✅ Одобрено на 24 часа!", show_alert=True)
    callback.data = f"adm_shop:{shop_id}"
    await adm_shop_card(callback)


@router.callback_query(F.data.startswith("adm_rej:"))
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
    await adm_pending_list(callback)


@router.callback_query(F.data.startswith("adm_ext30:") | F.data.startswith("adm_ext1:"))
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
            f"Текущий статус: {format_time_left(new_exp)}"
        )
    except Exception:
        pass
    await callback.answer(f"Продлено на {days} дн.", show_alert=True)
    callback.data = f"adm_shop:{shop_id}"
    await adm_shop_card(callback)


@router.callback_query(F.data.startswith("adm_stop:"))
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
    callback.data = f"adm_shop:{shop_id}"
    await adm_shop_card(callback)


@router.callback_query(F.data.startswith("adm_del:"))
async def adm_del(callback: CallbackQuery):
    if not is_admin(callback.from_user.id):
        return
    shop_id = int(callback.data.split(":")[1])
    await db.delete_shop(shop_id)
    await callback.answer("Магазин удалён")
    await adm_shops_list(callback)