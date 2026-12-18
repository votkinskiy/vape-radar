import html
from aiogram import Router, F, Bot
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

import database as db
from config import ADMIN_ID
from utils import safe_edit

router = Router()


class CheckoutState(StatesGroup):
    waiting_comment = State()


def start_keyboard(user_id: int) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🛍 Я покупатель (смотреть магазины)", callback_data="role:buyer")],
        [InlineKeyboardButton(text="🏪 Я продавец (мой магазин)", callback_data="role:seller")],
    ]
    if user_id == ADMIN_ID:
        rows.append([InlineKeyboardButton(text="👑 Админ-панель", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "🔞 <b>Добро пожаловать в агрегатор вейп-шопов города!</b>\n\n"
        "Продолжая, вы подтверждаете, что вам исполнилось 18 лет.\n"
        "Выберите вашу роль:",
        reply_markup=start_keyboard(message.from_user.id)
    )


@router.callback_query(F.data == "start_menu")
async def cb_start_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await safe_edit(
        callback,
        "🔞 <b>Главное меню</b>\nВыберите вашу роль:",
        reply_markup=start_keyboard(callback.from_user.id)
    )
    await callback.answer()


@router.callback_query(F.data == "role:buyer")
async def show_shops_list(callback: CallbackQuery):
    shops = await db.get_active_shops()
    if not shops:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]
        ])
        await safe_edit(callback, "😔 В городе пока нет открытых магазинов. Загляните позже!", reply_markup=kb)
        await callback.answer()
        return

    rows = []
    for s in shops:
        rows.append([InlineKeyboardButton(
            text=f"🏪 {s['name']} | {s['address']}",
            callback_data=f"b_shop:{s['id']}"
        )])
    rows.append([InlineKeyboardButton(text="🔄 Сменить роль", callback_data="start_menu")])

    await safe_edit(
        callback,
        "🏙 <b>Вейп-шопы города</b>\nВыберите магазин, чтобы посмотреть ассортимент и собрать заказ:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("b_shop:"))
async def open_shop(callback: CallbackQuery):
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
            callback_data=f"cart_view:{shop_id}"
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

    await safe_edit(callback, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("b_cat:"))
async def open_category(callback: CallbackQuery):
    _, shop_id, cat_id = callback.data.split(":")
    shop_id, cat_id = int(shop_id), int(cat_id)
    prods = await db.get_products(cat_id, only_in_stock=True)
    cnt, total = await db.get_cart_summary(callback.from_user.id, shop_id)

    rows = []
    if cnt > 0:
        rows.append([InlineKeyboardButton(
            text=f"🛒 Корзина ({cnt} шт. • {total} ₽)",
            callback_data=f"cart_view:{shop_id}"
        )])

    for p in prods:
        rows.append([InlineKeyboardButton(
            text=f"{p['name']} — {p['price']} ₽",
            callback_data=f"b_prod:{p['id']}"
        )])

    rows.append([InlineKeyboardButton(text="🔙 К категориям", callback_data=f"b_shop:{shop_id}")])

    text = "📦 <b>Товары в наличии:</b>" if prods else "😔 В этой категории пока нет товаров в наличии."
    await safe_edit(callback, text, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("b_prod:"))
async def open_product(callback: CallbackQuery):
    prod_id = int(callback.data.split(":")[1])
    prod = await db.get_product(prod_id)
    if not prod:
        await callback.answer("Товар не найден.", show_alert=True)
        return

    cnt, total = await db.get_cart_summary(callback.from_user.id, prod["shop_id"])
    rows = [
        [InlineKeyboardButton(text=f"➕ Добавить в корзину ({prod['price']} ₽)", callback_data=f"cart_add:{prod['shop_id']}:{prod['id']}")]
    ]
    if cnt > 0:
        rows.append([InlineKeyboardButton(
            text=f"🛒 Перейти в корзину ({cnt} шт. • {total} ₽)",
            callback_data=f"cart_view:{prod['shop_id']}"
        )])
    rows.append([InlineKeyboardButton(text="🔙 Назад к товарам", callback_data=f"b_cat:{prod['shop_id']}:{prod['category_id']}")])

    caption = (
        f"💨 <b>{html.escape(prod['name'])}</b>\n\n"
        f"{html.escape(prod['description'])}\n\n"
        f"💰 Цена: <b>{prod['price']} ₽</b>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=rows)

    if prod["photo_id"]:
        try:
            await callback.message.delete()
        except Exception:
            pass
        await callback.message.answer_photo(photo=prod["photo_id"], caption=caption, reply_markup=kb)
    else:
        await safe_edit(callback, caption, reply_markup=kb)
    await callback.answer()


@router.callback_query(F.data.startswith("cart_add:"))
async def add_item_to_cart(callback: CallbackQuery):
    _, shop_id, prod_id = callback.data.split(":")
    shop_id, prod_id = int(shop_id), int(prod_id)
    await db.add_to_cart(callback.from_user.id, shop_id, prod_id)
    await callback.answer("✅ Добавлено в корзину!", show_alert=False)

    # Обновляем кнопку корзины на карточке
    prod = await db.get_product(prod_id)
    cnt, total = await db.get_cart_summary(callback.from_user.id, shop_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"➕ Добавить ещё ({prod['price']} ₽)", callback_data=f"cart_add:{shop_id}:{prod_id}")],
        [InlineKeyboardButton(text=f"🛒 Перейти в корзину ({cnt} шт. • {total} ₽)", callback_data=f"cart_view:{shop_id}")],
        [InlineKeyboardButton(text="🔙 Назад к товарам", callback_data=f"b_cat:{shop_id}:{prod['category_id']}")]
    ])
    try:
        await callback.message.edit_reply_markup(reply_markup=kb)
    except Exception:
        pass


@router.callback_query(F.data.startswith("cart_view:"))
async def view_cart(callback: CallbackQuery):
    shop_id = int(callback.data.split(":")[1])
    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(callback.from_user.id, shop_id)

    if not items:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔙 В магазин", callback_data=f"b_shop:{shop_id}")]
        ])
        await safe_edit(callback, "🛒 Ваша корзина в этом магазине пуста.", reply_markup=kb)
        await callback.answer()
        return

    lines = [f"🛒 <b>Корзина — {html.escape(shop['name'])}</b>\n"]
    total = 0
    rows = []
    for i in items:
        sub = i["qty"] * i["price"]
        total += sub
        lines.append(f"• {html.escape(i['name'])} — {i['qty']} шт. × {i['price']} ₽ = <b>{sub} ₽</b>")
        rows.append([
            InlineKeyboardButton(text="➖", callback_data=f"cart_dec:{shop_id}:{i['product_id']}"),
            InlineKeyboardButton(text=f"{i['name'][:18]} ({i['qty']})", callback_data="noop"),
            InlineKeyboardButton(text="➕", callback_data=f"cart_inc:{shop_id}:{i['product_id']}"),
        ])

    lines.append(f"\n💰 <b>Итого: {total} ₽</b>")
    rows.append([InlineKeyboardButton(text="✅ Отправить заявку продавцу", callback_data=f"checkout:{shop_id}")])
    rows.append([
        InlineKeyboardButton(text="🗑 Очистить", callback_data=f"cart_clr:{shop_id}"),
        InlineKeyboardButton(text="➕ Добавить ещё", callback_data=f"b_shop:{shop_id}")
    ])

    await safe_edit(callback, "\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await callback.answer()


@router.callback_query(F.data.startswith("cart_inc:") | F.data.startswith("cart_dec:"))
async def change_cart_qty(callback: CallbackQuery):
    action, shop_id, prod_id = callback.data.split(":")
    delta = 1 if action == "cart_inc" else -1
    await db.update_cart_qty(callback.from_user.id, int(prod_id), delta)
    # Перерисовываем корзину
    callback.data = f"cart_view:{shop_id}"
    await view_cart(callback)


@router.callback_query(F.data.startswith("cart_clr:"))
async def clear_user_cart(callback: CallbackQuery):
    shop_id = int(callback.data.split(":")[1])
    await db.clear_cart(callback.from_user.id, shop_id)
    await callback.answer("Корзина очищена")
    callback.data = f"b_shop:{shop_id}"
    await open_shop(callback)


@router.callback_query(F.data.startswith("checkout:"))
async def start_checkout(callback: CallbackQuery, state: FSMContext):
    shop_id = int(callback.data.split(":")[1])
    items = await db.get_cart_items(callback.from_user.id, shop_id)
    if not items:
        await callback.answer("Корзина пуста!", show_alert=True)
        return

    await state.set_state(CheckoutState.waiting_comment)
    await state.update_data(shop_id=shop_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➡️ Отправить без комментария", callback_data="checkout_skip")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"cart_view:{shop_id}")]
    ])
    await safe_edit(
        callback,
        "📝 Напишите комментарий к заявке (например, нужный вкус, телефон или во сколько заберете заказ), либо нажмите кнопку ниже:",
        reply_markup=kb
    )
    await callback.answer()


async def finalize_order(user, shop_id: int, comment: str, bot: Bot, send_func):
    shop = await db.get_shop_by_id(shop_id)
    items = await db.get_cart_items(user.id, shop_id)
    if not items or not shop:
        await send_func("Ошибка оформления: корзина пуста или магазин недоступен.")
        return

    items_lines = []
    total = 0
    for i in items:
        sub = i["qty"] * i["price"]
        total += sub
        items_lines.append(f"• {i['name']} × {i['qty']} шт. ({sub} ₽)")
    items_text = "\n".join(items_lines)

    username = f"@{user.username}" if user.username else f"<a href='tg://user?id={user.id}'>{html.escape(user.full_name)}</a>"
    order_id = await db.create_order(shop_id, user.id, username, items_text, total, comment)
    await db.clear_cart(user.id, shop_id)

    # Уведомление продавцу
    seller_kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="✅ Принять заявку", callback_data=f"ord_ok:{order_id}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"ord_no:{order_id}")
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
        [InlineKeyboardButton(text="🏙 Все магазины", callback_data="role:buyer")]
    ])
    await send_func(
        f"✅ <b>Заявка #{order_id} отправлена в «{html.escape(shop['name'])}»!</b>\n\n"
        f"📍 Адрес: {html.escape(shop['address'])}\n"
        f"🕒 График: {html.escape(shop['work_hours'])}\n\n"
        f"Ожидайте подтверждения от продавца.",
        reply_markup=kb
    )


@router.callback_query(F.data == "checkout_skip", CheckoutState.waiting_comment)
async def checkout_skip(callback: CallbackQuery, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    await finalize_order(
        callback.from_user,
        data["shop_id"],
        "Без комментария",
        bot,
        lambda text, reply_markup=None: safe_edit(callback, text, reply_markup)
    )
    await callback.answer()


@router.message(CheckoutState.waiting_comment)
async def checkout_with_comment(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    await finalize_order(
        message.from_user,
        data["shop_id"],
        message.text or "Без комментария",
        bot,
        message.answer
    )


@router.callback_query(F.data == "noop")
async def noop_cb(callback: CallbackQuery):
    await callback.answer()