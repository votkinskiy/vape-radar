import asyncio
import html
import logging
import os
import time

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    PreCheckoutQuery,
    ReplyKeyboardRemove,
    WebAppInfo,
)

import database as db
from webapp_server import send_autopost, start_webapp_server, sync_all_moysklad_shops

# ==========================================
# КОНФИГУРАЦИЯ (из переменных окружения bothost.ru)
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

WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()


def is_valid_url(url: str | None) -> bool:
    u = (url or "").strip()
    return (u.startswith("https://") or u.startswith("http://")) and " " not in u


def get_seller_contact(shop) -> tuple[str, str]:
    uname = (shop["owner_username"] or "").strip().lstrip("@")
    if uname and not uname.isdigit() and " " not in uname:
        return f"https://t.me/{uname}", f"@{html.escape(uname)}"
    return "", f"<a href='tg://user?id={shop['owner_id']}'>Написать в Telegram</a>"


def format_time_left(expires_at: int) -> str:
    left = expires_at - int(time.time())
    if left <= 0:
        return "🔴 Истёк"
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


def webapp_launch_kb(shop_id: int = 0, chat_id: int = 0, btn_text: str = "🚀 Открыть приложение VapeРадар") -> InlineKeyboardMarkup | None:
    if not is_valid_url(WEBAPP_URL):
        return None
    url = WEBAPP_URL
    if shop_id:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}shop={shop_id}"
    elif chat_id:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}chat={chat_id}"
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=btn_text, web_app=WebAppInfo(url=url))
    ]])


def rating_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"{i}⭐", callback_data=f"rate_pick:{order_id}:{i}")
        for i in range(1, 6)
    ]])


router = Router()


class WantReplyState(StatesGroup):
    waiting_offer = State()


class ReviewState(StatesGroup):
    waiting_text = State()


# ==========================================
# ОПЛАТА В TELEGRAM STARS (АВТОМАТИЧЕСКАЯ АКТИВАЦИЯ)
# ==========================================
@router.pre_checkout_query()
async def on_pre_checkout(pre_checkout_query: PreCheckoutQuery):
    await pre_checkout_query.answer(ok=True)


@router.message(F.successful_payment)
async def on_successful_payment(message: Message, bot: Bot):
    sp = message.successful_payment
    payload = (sp.invoice_payload or "").strip()
    parts = payload.split(":")

    if len(parts) == 3 and parts[0] == "flea_vip":
        item_id, days = int(parts[1]), int(parts[2])
        it = await db.get_flea_item(item_id)
        if it:
            await db.boost_flea_item(item_id, days)
            await message.answer(
                f"⭐ <b>Оплата прошла!</b>\n"
                f"Объявление <b>«{html.escape(it['title'])}»</b> закреплено в ТОПе барахолки на <b>{days} дн.</b>!",
                reply_markup=webapp_launch_kb(),
            )
            if await db.get_setting("autopost_flea", "1") == "1":
                await send_autopost(
                    bot,
                    f"⚡ <b>ТОП-объявление барахолки ({html.escape(it['city'])})!</b>\n\n"
                    f"📌 <b>{html.escape(it['title'])}</b> — <b>{it['price']} ₽</b>\n"
                    f"💬 {html.escape(it['description'])}\n📞 {html.escape(it['contact_info'])}",
                    webapp_url=WEBAPP_URL,
                )
            try:
                await bot.send_message(
                    ADMIN_ID,
                    f"⭐ <b>Оплата Stars ({sp.total_amount} XTR):</b> поднятие барахолки #{item_id} ({html.escape(it['title'])}) на {days} дн.",
                )
            except Exception:
                pass
        return

    if len(parts) == 3 and parts[0] == "shop_vip":
        shop_id, days = int(parts[1]), int(parts[2])
        shop = await db.get_shop_by_id(shop_id)
        if shop:
            await db.set_shop_vip(shop_id, 1)
            await db.extend_shop_days(shop_id, days)
            await message.answer(
                f"⭐ <b>Оплата Stars прошла!</b>\n"
                f"Магазин <b>«{html.escape(shop['name'])}»</b> получил статус <b>⭐ VIP</b> и <b>+{days} дн.</b> доступа!",
                reply_markup=webapp_launch_kb(shop_id=shop_id, btn_text=f"🏪 Открыть «{shop['name']}»"),
            )
            try:
                await bot.send_message(
                    ADMIN_ID,
                    f"⭐ <b>Оплата Stars ({sp.total_amount} XTR):</b> VIP-статус для «{html.escape(shop['name'])}» (+{days} дн.).",
                )
            except Exception:
                pass
        return

    await message.answer("✅ Оплата получена! Спасибо за поддержку VapeРадар.", reply_markup=webapp_launch_kb())


# ==========================================
# ВХОД В БОТ — КНОПКА ЗАПУСКА ПРИЛОЖЕНИЯ, UTM И ДИПЛИНКИ
# ==========================================
@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    ref_id = 0
    shop_id = 0
    chat_id = 0
    utm_source = ""
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1:
        arg = parts[1].strip()
        if arg.startswith("ref_") and arg[4:].isdigit():
            ref_id = int(arg[4:])
        elif arg.startswith("shop_") and arg[5:].isdigit():
            shop_id = int(arg[5:])
        elif arg.startswith("chat_") and arg[5:].isdigit():
            chat_id = int(arg[5:])
        elif arg.startswith("ad_") and len(arg) > 3:
            utm_source = arg[3:]
        elif arg.startswith("utm_") and len(arg) > 4:
            utm_source = arg[4:]

    await db.register_user(
        message.from_user.id,
        message.from_user.username,
        referred_by=ref_id,
        utm_source=utm_source,
    )
    await state.clear()

    if message.from_user.id != ADMIN_ID and await db.is_user_banned(message.from_user.id):
        await message.answer("⛔️ Ваш аккаунт заблокирован администратором VapeРадар.")
        return

    try:
        tmp = await message.answer("💨", reply_markup=ReplyKeyboardRemove())
        await tmp.delete()
    except Exception:
        pass

    if chat_id:
        kb = webapp_launch_kb(chat_id=chat_id, btn_text="💬 Открыть чат в VapeРадар")
        await message.answer(
            "💬 <b>Переход в чат VapeРадар</b>\nНажмите кнопку ниже, чтобы открыть диалог:",
            reply_markup=kb,
        )
        return

    if shop_id:
        shop = await db.get_shop_by_id(shop_id)
        if shop:
            kb = webapp_launch_kb(shop_id=shop_id, btn_text=f"🏪 Открыть «{shop['name']}»")
            await message.answer(
                f"💨 <b>{html.escape(shop['name'])}</b> (г. {html.escape(shop['city'])})\n"
                f"📍 {html.escape(shop['address'])}\n🕒 {html.escape(shop['work_hours'])}\n\n"
                f"Нажмите кнопку ниже, чтобы открыть витрину магазина в VapeРадар 👇",
                reply_markup=kb,
            )
            return

    text = (
        "💨 <b>Добро пожаловать в VapeРадар!</b>\n\n"
        "Все магазины, оптовые поставщики, карта точек, рейтинг вкусов, подбор картриджей, "
        "колесо удачи, барахолка и кабинет продавца работают внутри удобного Telegram-приложения.\n\n"
        "🔞 <i>Открывая приложение, вы подтверждаете, что вам исполнилось 18 лет.</i>"
    )
    kb = webapp_launch_kb()
    if kb:
        await message.answer(text, reply_markup=kb)
    else:
        await message.answer(
            text + "\n\n⚠️ <i>WEBAPP_URL не задан в переменных окружения bothost.ru.</i>"
        )


# ==========================================
# ОБРАБОТКА УВЕДОМЛЕНИЙ О ЗАКАЗАХ И ОТЗЫВАХ
# ==========================================
@router.callback_query(F.data.startswith("ord_ok:") | F.data.startswith("ord_no:"))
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
        seller_kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📦 Подтвердить выдачу товара", callback_data=f"ord_s_done:{order_id}")
        ]])
        seller_url, seller_contact_html = get_seller_contact(shop)
        buyer_rows = [[
            InlineKeyboardButton(text="✅ Подтвердить получение товара", callback_data=f"ord_b_done:{order_id}")
        ]]
        if seller_url:
            buyer_rows.append([InlineKeyboardButton(text="💬 Написать продавцу", url=seller_url)])
        try:
            await callback.message.edit_text(
                callback.message.html_text + "\n\n✅ <b>Заявка ПРИНЯТА.</b>",
                reply_markup=seller_kb,
            )
        except Exception:
            pass
        try:
            await bot.send_message(
                order["buyer_id"],
                f"✅ <b>Заявка #{order_id} подтверждена!</b>\n"
                f"Магазин «{html.escape(shop['name'])}» (г. {html.escape(shop['city'])}) ждёт вас.\n"
                f"👤 Продавец: {seller_contact_html}\n"
                f"📍 {html.escape(shop['address'])}\n"
                f"🕒 {html.escape(shop['work_hours'])}\n\n"
                f"<i>После получения заказа нажмите кнопку ниже:</i>",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buyer_rows),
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
            await bot.send_message(
                order["buyer_id"],
                f"❌ Магазин «{html.escape(shop['name'])}» отклонил заявку #{order_id}.",
            )
        except Exception:
            pass
    await callback.answer("Статус обновлён")


@router.callback_query(F.data.startswith("ord_s_done:"))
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
            await callback.message.edit_text(
                callback.message.html_text + "\n\n🎉 <b>Сделка завершена и учтена в статистике!</b>"
            )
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
            await callback.message.edit_text(
                callback.message.html_text + "\n\n📦 <b>Выдача подтверждена.</b> Ждём покупателя."
            )
        except Exception:
            pass
        try:
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ Подтвердить получение товара", callback_data=f"ord_b_done:{order_id}")
            ]])
            await bot.send_message(
                order["buyer_id"],
                f"📦 Продавец «{html.escape(shop['name'])}» подтвердил выдачу заказа #{order_id}. Подтвердите получение:",
                reply_markup=kb,
            )
        except Exception:
            pass
        await callback.answer("Выдача подтверждена")


@router.callback_query(F.data.startswith("ord_b_done:"))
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
                await bot.send_message(
                    uid,
                    f"🎉 <b>Сделка #{order_id} ({order['total_price']} ₽) завершена и добавлена в статистику!</b>",
                )
            except Exception:
                pass
        await callback.answer("🎉 Сделка завершена!", show_alert=True)
    else:
        try:
            await callback.message.edit_text(
                callback.message.html_text + "\n\n✅ <b>Получение подтверждено.</b> Ждём продавца."
            )
        except Exception:
            pass
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="📦 Подтвердить выдачу товара", callback_data=f"ord_s_done:{order_id}")
        ]])
        for uid in await db.get_shop_notify_ids(shop["id"]):
            try:
                await bot.send_message(
                    uid,
                    f"✅ Покупатель подтвердил получение заказа #{order_id}. Подтвердите выдачу:",
                    reply_markup=kb,
                )
            except Exception:
                pass
        await callback.answer("Получение подтверждено")


@router.callback_query(F.data.startswith("rate_pick:"))
async def cb_rate_pick(callback: CallbackQuery, state: FSMContext):
    _, order_id, stars = callback.data.split(":")
    order_id, stars = int(order_id), int(stars)
    order = await db.get_order(order_id)
    if not order or order["rated"]:
        await callback.answer("Вы уже оценили этот заказ", show_alert=True)
        return
    await state.set_state(ReviewState.waiting_text)
    await state.update_data(order_id=order_id, shop_id=order["shop_id"], rating=stars)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="➡️ Отправить без комментария", callback_data="rate_skip")
    ]])
    try:
        await callback.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await callback.message.answer(
        f"⭐ Вы поставили <b>{stars}/5</b>.\nНапишите короткий отзыв о магазине или нажмите кнопку ниже:",
        reply_markup=kb,
    )
    await callback.answer()


@router.callback_query(F.data == "rate_skip", ReviewState.waiting_text)
async def cb_rate_skip(callback: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    name = f"@{callback.from_user.username}" if callback.from_user.username else callback.from_user.full_name
    await db.add_review(data["shop_id"], data["order_id"], callback.from_user.id, name, data["rating"], "")
    await callback.message.edit_text("✅ Спасибо! Ваша оценка сохранена.", reply_markup=webapp_launch_kb())
    await callback.answer()


@router.message(ReviewState.waiting_text)
async def msg_rate_text(message: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    name = f"@{message.from_user.username}" if message.from_user.username else message.from_user.full_name
    await db.add_review(data["shop_id"], data["order_id"], message.from_user.id, name, data["rating"], (message.text or "").strip())
    await message.answer("✅ Спасибо! Ваш отзыв опубликован.", reply_markup=webapp_launch_kb())


# ==========================================
# ОТВЕТ ПРОДАВЦА / ОПТОВИКА НА ЗАПРОС «ХОЧУ КУПИТЬ» / ТЕНДЕР
# ==========================================
@router.callback_query(F.data.startswith("want_reply:"))
async def cb_want_reply(callback: CallbackQuery, state: FSMContext):
    _, req_id, shop_id = callback.data.split(":")
    await state.set_state(WantReplyState.waiting_offer)
    await state.update_data(req_id=int(req_id), shop_id=int(shop_id))
    await callback.message.answer("💬 Напишите ваше предложение (цена, наличие, условия отгрузки):")
    await callback.answer()


@router.message(WantReplyState.waiting_offer)
async def process_want_offer(message: Message, state: FSMContext, bot: Bot):
    offer = (message.text or "").strip()
    if not offer:
        await message.answer("⚠️ Напишите предложение текстом:")
        return
    data = await state.get_data()
    await state.clear()
    req = await db.get_want_request(data["req_id"])
    shop = await db.get_shop_by_id(data["shop_id"])
    if req and shop:
        seller_url, seller_contact_html = get_seller_contact(shop)
        rows = []
        if seller_url:
            rows.append([InlineKeyboardButton(text="💬 Написать продавцу", url=seller_url)])
        kb_shop = webapp_launch_kb(shop_id=shop["id"], btn_text=f"🏪 Витрина «{shop['name']}»")
        if kb_shop:
            rows.extend(kb_shop.inline_keyboard)
        header = "📦 <b>Ответ поставщика на ваш оптовый тендер" if req["req_type"] == "wholesale" else "🎯 <b>Ответ на ваш запрос"
        try:
            await bot.send_message(
                req["buyer_id"],
                f"{header} «{html.escape(req['query_text'])}»!</b>\n\n"
                f"🏪 {html.escape(shop['name'])} ({html.escape(shop['city'])})\n"
                f"👤 Контакт: {seller_contact_html}\n"
                f"📍 {html.escape(shop['address'])}\n"
                f"💬 {html.escape(offer)}",
                reply_markup=InlineKeyboardMarkup(inline_keyboard=rows) if rows else None,
            )
        except Exception:
            pass
    await message.answer("✅ Ваше предложение отправлено!", reply_markup=webapp_launch_kb())


# ==========================================
# БЫСТРЫЕ КНОПКИ АДМИНА В УВЕДОМЛЕНИЯХ
# ==========================================
@router.callback_query(F.data.startswith("adm_app:") | F.data.startswith("adm_rej:"))
async def adm_quick_shop_decision(callback: CallbackQuery, bot: Bot):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return
    action, shop_id = callback.data.split(":")
    shop_id = int(shop_id)
    s = await db.get_shop_by_id(shop_id)
    if not s:
        await callback.answer("Магазин не найден", show_alert=True)
        return
    if action == "adm_app":
        await db.approve_shop_24h(shop_id)
        await db.ensure_default_categories(shop_id)
        try:
            await bot.send_message(
                s["owner_id"],
                f"🎉 <b>Ваша заявка на магазин «{html.escape(s['name'])}» (г. {html.escape(s['city'])}) одобрена!</b>\n"
                f"Выдано <b>24 часа</b> для настройки. Откройте приложение → Кабинет → Мой магазин.",
                reply_markup=webapp_launch_kb(),
            )
        except Exception:
            pass
        mark = "✅ Заявка одобрена (24ч)"
    else:
        await db.reject_shop(shop_id)
        try:
            await bot.send_message(s["owner_id"], "❌ Ваша заявка на открытие магазина отклонена администратором.")
        except Exception:
            pass
        mark = "❌ Заявка отклонена"
    try:
        await callback.message.edit_text(callback.message.html_text + f"\n\n<b>{mark}</b>")
    except Exception:
        pass
    await callback.answer(mark)


@router.callback_query(F.data.startswith("adm_pay_ok:") | F.data.startswith("adm_pay_no:"))
async def adm_quick_pay_decision(callback: CallbackQuery, bot: Bot):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return
    action, req_id = callback.data.split(":")
    req_id = int(req_id)
    req = await db.get_payment_request(req_id)
    if not req or req["status"] != "pending":
        await callback.answer("Заявка уже обработана", show_alert=True)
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
                        f"Магазин «{html.escape(req['shop_name'])}» оплатил подписку. "
                        f"Вашему магазину «{html.escape(ref_shop_name)}» начислено <b>+14 дней бесплатно</b>!\n"
                        f"Статус: {format_time_left(ref_exp)}",
                    )
            except Exception:
                pass
        mark = "✅ Оплата подтверждена (+30 дн.)"
    else:
        await db.update_payment_request_status(req_id, "rejected")
        try:
            await bot.send_message(
                req["owner_id"],
                f"❌ Заявка на оплату для «{html.escape(req['shop_name'])}» отклонена. Свяжитесь с администратором.",
            )
        except Exception:
            pass
        mark = "❌ Оплата отклонена"
    try:
        await callback.message.edit_text(callback.message.html_text + f"\n\n<b>{mark}</b>")
    except Exception:
        pass
    await callback.answer(mark)


@router.callback_query(F.data.startswith("adm_ver_ok:") | F.data.startswith("adm_ver_no:"))
async def adm_quick_verify_decision(callback: CallbackQuery, bot: Bot):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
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
            await bot.send_message(
                s["owner_id"],
                f"✅ <b>Магазин «{html.escape(s['name'])}» прошёл верификацию!</b> Значок «✅ Проверенный» активирован.",
            )
        except Exception:
            pass
        mark = "✅ Верификация одобрена"
    else:
        try:
            await bot.send_message(
                s["owner_id"],
                f"❌ Верификация «{html.escape(s['name'])}» отклонена. Загрузите более чёткое фото вывески.",
            )
        except Exception:
            pass
        mark = "❌ Верификация отклонена"
    try:
        await callback.message.edit_caption((callback.message.caption or "") + f"\n\n<b>{mark}</b>", reply_markup=None)
    except Exception:
        pass
    await callback.answer(mark)


@router.callback_query(F.data.startswith("adm_flea_vip:"))
async def adm_quick_flea_vip(callback: CallbackQuery, bot: Bot):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return
    _, item_id, days = callback.data.split(":")
    item_id, days = int(item_id), int(days)
    it = await db.get_flea_item(item_id)
    if not it:
        await callback.answer("Объявление не найдено", show_alert=True)
        return
    await db.boost_flea_item(item_id, days)
    try:
        await bot.send_message(
            it["seller_id"],
            f"⚡ <b>Ваше объявление «{html.escape(it['title'])}» поднято в ТОП барахолки на {days} дн.!</b>",
            reply_markup=webapp_launch_kb(),
        )
    except Exception:
        pass
    if await db.get_setting("autopost_flea", "1") == "1":
        await send_autopost(
            bot,
            f"⚡ <b>ТОП-объявление барахолки ({html.escape(it['city'])})!</b>\n\n"
            f"📌 <b>{html.escape(it['title'])}</b> — <b>{it['price']} ₽</b>\n"
            f"💬 {html.escape(it['description'])}\n📞 {html.escape(it['contact_info'])}",
            webapp_url=WEBAPP_URL,
        )
    try:
        await callback.message.edit_text(
            callback.message.html_text + f"\n\n<b>⚡ Поднято в ТОП на {days} дн.</b>"
        )
    except Exception:
        pass
    await callback.answer(f"⚡ Поднято на {days} дн.")


# ==========================================
# ФОНОВЫЕ ЗАДАЧИ: ПОДПИСКИ, ТАЙМЕР БРОНИ, МОЙСКЛАД
# ==========================================
async def background_watcher(bot: Bot):
    last_ms_sync = 0
    while True:
        try:
            kb = webapp_launch_kb()
            # 1. Контроль подписок магазинов
            for s in await db.get_shops_expiring_soon(3 * 86400, "notified_3d"):
                await db.mark_shop_reminder(s["id"], "notified_3d")
                try:
                    await bot.send_message(
                        s["owner_id"],
                        f"⏰ <b>Напоминание:</b> доступ к магазину «{html.escape(s['name'])}» закончится менее чем через <b>3 дня</b>.",
                        reply_markup=kb,
                    )
                except Exception:
                    pass

            for s in await db.get_shops_expiring_soon(86400, "notified_1d"):
                await db.mark_shop_reminder(s["id"], "notified_1d")
                try:
                    await bot.send_message(
                        s["owner_id"],
                        f"⚠️ <b>Срочно:</b> доступ к магазину «{html.escape(s['name'])}» истекает менее чем через <b>24 часа</b>!",
                        reply_markup=kb,
                    )
                except Exception:
                    pass

            for s in await db.get_newly_expired_shops():
                await db.mark_shop_notified(s["id"])
                try:
                    await bot.send_message(
                        s["owner_id"],
                        f"⏳ <b>Срок доступа к магазину «{html.escape(s['name'])}» истёк!</b>\n"
                        f"Магазин скрыт от покупателей до продления подписки в приложении.",
                        reply_markup=kb,
                    )
                except Exception:
                    pass

            # 2. Автоматическое снятие просроченной брони
            for o in await db.get_expired_reservations():
                await db.expire_order_reservation(o["id"])
                try:
                    await bot.send_message(
                        o["buyer_id"],
                        f"⌛ <b>Бронь по заказу #{o['id']} в «{html.escape(o['shop_name'] or 'магазине')}» истекла</b> и была автоматически снята.",
                        reply_markup=kb,
                    )
                except Exception:
                    pass
                for uid in await db.get_shop_notify_ids(o["shop_id"]):
                    try:
                        await bot.send_message(
                            uid,
                            f"⌛ <b>Бронь по заявке #{o['id']} истекла</b> — товар освобождён.",
                        )
                    except Exception:
                        pass

            # 3. Автосинхронизация с МойСклад раз в 60 минут
            now = int(time.time())
            if now - last_ms_sync >= 3600:
                last_ms_sync = now
                await sync_all_moysklad_shops()
        except Exception as e:
            logging.error(f"Watcher error: {e}")
        await asyncio.sleep(120)


@router.message()
async def fallback_open_app(message: Message):
    await db.register_user(message.from_user.id, message.from_user.username)
    if message.from_user.id != ADMIN_ID and await db.is_user_banned(message.from_user.id):
        await message.answer("⛔️ Ваш аккаунт заблокирован администратором VapeРадар.")
        return
    await message.answer(
        "💨 Все функции <b>VapeРадар</b> находятся внутри приложения — нажмите кнопку ниже:",
        reply_markup=webapp_launch_kb(),
    )


async def main():
    logging.basicConfig(level=logging.INFO)
    await db.init_db()

    bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(router)

    webapp_runner = await start_webapp_server(
        bot=bot,
        bot_token=BOT_TOKEN,
        admin_id=ADMIN_ID,
        admin_contact_url=ADMIN_CONTACT_URL,
        webapp_url=WEBAPP_URL,
    )

    if is_valid_url(WEBAPP_URL):
        try:
            await bot.set_chat_menu_button(
                menu_button=MenuButtonWebApp(
                    text="🚀 Приложение",
                    web_app=WebAppInfo(url=WEBAPP_URL),
                )
            )
        except Exception as e:
            logging.warning(f"Не удалось установить кнопку меню WebApp: {e}")

    asyncio.create_task(background_watcher(bot))
    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await dp.start_polling(bot)
    finally:
        await webapp_runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
