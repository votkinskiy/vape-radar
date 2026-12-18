import html
from aiogram import Router, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton

import database as db
from config import ADMIN_ID, ADMIN_USERNAME
from utils import format_time_left, safe_edit

router = Router()


class ShopApplyState(StatesGroup):
    name = State()
    address = State()
    work_hours = State()


class EditShopState(StatesGroup):
    waiting_value = State()


class AddCategoryState(StatesGroup):
    waiting_name = State()


class AddProductState(StatesGroup):
    name = State()
    description = State()
    price = State()
    photo = State()


def seller_dashboard_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📦 Категории и товары", callback_data="s_cats")],
        [
            InlineKeyboardButton(text="✏️ Название", callback_data="s_edit:name"),
            InlineKeyboardButton(text="📍 Адрес", callback_data="s_edit:address"),
        ],
        [InlineKeyboardButton(text="🕒 Время работы", callback_data="s_edit:work_hours")],
        [InlineKeyboardButton(text="💳 Оплатить / Продлить доступ", url=f"https://t.me/{ADMIN_USERNAME}")],
        [InlineKeyboardButton(text="🔄 Сменить роль", callback_data="start_menu")]
    ])


async def render_seller_dashboard(user_id: int, edit_func):
    shop = await db.get_shop_by_owner(user_id)
    if not shop:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📝 Подать заявку на открытие магазина", callback_data="s_apply")],
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]
        ])
        await edit_func(
            "🏪 <b>Кабинет продавца</b>\n\n"
            "Чтобы разместить свой вейп-шоп в боте, подайте заявку. "
            "После одобрения администратором вам откроется доступ на <b>24 часа</b> для настройки и оплаты подписки.",
            reply_markup=kb
        )
        return

    if shop["status"] == "pending":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="💬 Написать администратору", url=f"https://t.me/{ADMIN_USERNAME}")],
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]
        ])
        await edit_func(
            f"⏳ <b>Ваша заявка на магазин «{html.escape(shop['name'])}» на рассмотрении.</b>\n"
            "Как только администратор одобрит её, вам придет уведомление.",
            reply_markup=kb
        )
        return

    if shop["status"] == "rejected":
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="📝 Подать заявку повторно", callback_data="s_apply")],
            [InlineKeyboardButton(text="🔙 В главное меню", callback_data="start_menu")]
        ])
        await edit_func(
            "❌ <b>Ваша заявка была отклонена администратором.</b>\n"
            "Вы можете уточнить причину у администратора или подать заявку заново.",
            reply_markup=kb
        )
        return

    status_line = format_time_left(shop["expires_at"])
    text = (
        f"🏪 <b>Мой магазин: {html.escape(shop['name'])}</b>\n"
        f"📍 Адрес: {html.escape(shop['address'])}\n"
        f"🕒 Время работы: {html.escape(shop['work_hours'])}\n\n"
        f"⏳ <b>Доступ:</b> {status_line}\n"
        f"<i>После окончания времени магазин автоматически скрывается от покупателей до продления подписки.</i>"
    )
    await edit_func(text, reply_markup=seller_dashboard_kb())


@router.callback_query(F.data == "role:seller")
async def open_seller_cabinet(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await render_seller_dashboard(
        callback.from_user.id,
        lambda t, reply_markup=None: safe_edit(callback, t, reply_markup)
    )
    await callback.answer()


# --- ПОДАЧА ЗАЯВКИ НА МАГАЗИН ---
@router.callback_query(F.data == "s_apply")
async def start_apply(callback: CallbackQuery, state: FSMContext):
    await state.set_state(ShopApplyState.name)
    await safe_edit(callback, "1/3. Введите <b>название</b> вашего вейп-шопа:")
    await callback.answer()


@router.message(ShopApplyState.name)
async def apply_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip())
    await state.set_state(ShopApplyState.address)
    await message.answer("2/3. Введите <b>адрес</b> магазина (например: ул. Ленина, 15, ТЦ Центральный):")


@router.message(ShopApplyState.address)
async def apply_address(message: Message, state: FSMContext):
    await state.update_data(address=message.text.strip())
    await state.set_state(ShopApplyState.work_hours)
    await message.answer("3/3. Укажите <b>время работы</b> (например: Ежедневно 10:00–22:00):")


@router.message(ShopApplyState.work_hours)
async def apply_hours(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    await state.clear()
    username = f"@{message.from_user.username}" if message.from_user.username else str(message.from_user.id)
    shop_id = await db.create_shop_request(
        message.from_user.id, username, data["name"], data["address"], message.text.strip()
    )

    # Уведомляем админа
    adm_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Одобрить (дать 24ч)", callback_data=f"adm_app:{shop_id}")],
        [InlineKeyboardButton(text="❌ Отклонить", callback_data=f"adm_rej:{shop_id}")]
    ])
    try:
        await bot.send_message(
            ADMIN_ID,
            f"📩 <b>Новая заявка на открытие магазина!</b>\n\n"
            f"🏪 Название: {html.escape(data['name'])}\n"
            f"📍 Адрес: {html.escape(data['address'])}\n"
            f"🕒 График: {html.escape(message.text.strip())}\n"
            f"👤 Продавец: {username} (ID: <code>{message.from_user.id}</code>)",
            reply_markup=adm_kb
        )
    except Exception:
        pass

    await message.answer(
        "✅ <b>Заявка отправлена администратору!</b>\n"
        "Ожидайте подтверждения — вам придет уведомление прямо в этот бот."
    )


# --- РЕДАКТИРОВАНИЕ ИНФО МАГАЗИНА ---
@router.callback_query(F.data.startswith("s_edit:"))
async def start_edit_field(callback: CallbackQuery, state: FSMContext):
    field = callback.data.split(":")[1]
    labels = {"name": "новое название магазина", "address": "новый адрес", "work_hours": "новое время работы"}
    await state.set_state(EditShopState.waiting_value)
    await state.update_data(field=field)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="role:seller")]])
    await safe_edit(callback, f"✏️ Введите {labels[field]}:", reply_markup=kb)
    await callback.answer()


@router.message(EditShopState.waiting_value)
async def save_edit_field(message: Message, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.update_shop_field(shop["id"], data["field"], message.text.strip())
    await message.answer("✅ Данные обновлены!")
    await render_seller_dashboard(message.from_user.id, message.answer)


# --- КАТЕГОРИИ И ТОВАРЫ ---
@router.callback_query(F.data == "s_cats")
async def seller_categories(callback: CallbackQuery):
    shop = await db.get_shop_by_owner(callback.from_user.id)
    if not shop:
        await callback.answer("Магазин не найден", show_alert=True)
        return
    cats = await db.get_categories(shop["id"])
    rows = [[InlineKeyboardButton(text="➕ Добавить категорию", callback_data="s_add_cat")]]
    for c in cats:
        rows.append([
            InlineKeyboardButton(text=f"📂 {c['name']}", callback_data=f"s_cat:{c['id']}"),
            InlineKeyboardButton(text="🗑", callback_data=f"s_del_cat:{c['id']}")
        ])
    rows.append([InlineKeyboardButton(text="🔙 В кабинет", callback_data="role:seller")])

    await safe_edit(
        callback,
        "📦 <b>Категории вашего магазина</b>\nНажмите на категорию, чтобы управлять товарами внутри неё:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )
    await callback.answer()


@router.callback_query(F.data == "s_add_cat")
async def start_add_cat(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AddCategoryState.waiting_name)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data="s_cats")]])
    await safe_edit(callback, "Введите название новой категории (например: <i>Жидкости, Одноразки, POD-системы</i>):", reply_markup=kb)
    await callback.answer()


@router.message(AddCategoryState.waiting_name)
async def save_add_cat(message: Message, state: FSMContext):
    await state.clear()
    shop = await db.get_shop_by_owner(message.from_user.id)
    if shop:
        await db.add_category(shop["id"], message.text.strip())
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📦 К категориям", callback_data="s_cats")]])
    await message.answer(f"✅ Категория «{html.escape(message.text.strip())}» добавлена!", reply_markup=kb)


@router.callback_query(F.data.startswith("s_del_cat:"))
async def del_cat(callback: CallbackQuery):
    cat_id = int(callback.data.split(":")[1])
    await db.delete_category(cat_id)
    await callback.answer("Категория и товары в ней удалены")
    await seller_categories(callback)


@router.callback_query(F.data.startswith("s_cat:"))
async def seller_products(callback: CallbackQuery):
    cat_id = int(callback.data.split(":")[1])
    prods = await db.get_products(cat_id, only_in_stock=False)
    rows = [[InlineKeyboardButton(text="➕ Добавить товар", callback_data=f"s_add_prod:{cat_id}")]]
    for p in prods:
        mark = "🟢" if p["in_stock"] else "🔴"
        rows.append([
            InlineKeyboardButton(text=f"{mark} {p['name']} ({p['price']} ₽)", callback_data=f"s_tog:{cat_id}:{p['id']}"),
            InlineKeyboardButton(text="🗑", callback_data=f"s_del_prod:{cat_id}:{p['id']}")
        ])
    rows.append([InlineKeyboardButton(text="🔙 К категориям", callback_data="s_cats")])

    await safe_edit(
        callback,
        "💨 <b>Товары в категории</b>\n<i>Нажмите на товар, чтобы переключить наличие (🟢 в наличии / 🔴 нет).</i>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )
    await callback.answer()


@router.callback_query(F.data.startswith("s_tog:"))
async def toggle_stock(callback: CallbackQuery):
    _, cat_id, prod_id = callback.data.split(":")
    await db.toggle_product_stock(int(prod_id))
    callback.data = f"s_cat:{cat_id}"
    await seller_products(callback)


@router.callback_query(F.data.startswith("s_del_prod:"))
async def del_prod(callback: CallbackQuery):
    _, cat_id, prod_id = callback.data.split(":")
    await db.delete_product(int(prod_id))
    await callback.answer("Товар удалён")
    callback.data = f"s_cat:{cat_id}"
    await seller_products(callback)


@router.callback_query(F.data.startswith("s_add_prod:"))
async def start_add_prod(callback: CallbackQuery, state: FSMContext):
    cat_id = int(callback.data.split(":")[1])
    await state.set_state(AddProductState.name)
    await state.update_data(cat_id=cat_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отмена", callback_data=f"s_cat:{cat_id}")]])
    await safe_edit(callback, "1/4. Введите <b>название товара</b> (например: <i>Vaporesso XROS 4</i>):", reply_markup=kb)
    await callback.answer()


@router.message(AddProductState.name)
async def prod_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip())
    await state.set_state(AddProductState.description)
    await message.answer("2/4. Введите <b>описание</b> (вкусы, крепость, характеристики):")


@router.message(AddProductState.description)
async def prod_desc(message: Message, state: FSMContext):
    await state.update_data(description=message.text.strip())
    await state.set_state(AddProductState.price)
    await message.answer("3/4. Введите <b>цену в рублях</b> (только число, например: <i>1200</i>):")


@router.message(AddProductState.price)
async def prod_price(message: Message, state: FSMContext):
    if not message.text.strip().isdigit():
        await message.answer("Введите цену цифрами (например: 950):")
        return
    await state.update_data(price=int(message.text.strip()))
    await state.set_state(AddProductState.photo)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="➡️ Без фото", callback_data="s_prod_nophoto")]])
    await message.answer("4/4. Отправьте <b>фото товара</b> или нажмите «Без фото»:", reply_markup=kb)


async def finish_add_product(user_id: int, state: FSMContext, photo_id: str | None, send_func):
    data = await state.get_data()
    await state.clear()
    shop = await db.get_shop_by_owner(user_id)
    if shop:
        await db.add_product(shop["id"], data["cat_id"], data["name"], data["description"], data["price"], photo_id)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить ещё товар", callback_data=f"s_add_prod:{data['cat_id']}")],
        [InlineKeyboardButton(text="🔙 К товарам категории", callback_data=f"s_cat:{data['cat_id']}")]
    ])
    await send_func(f"✅ Товар <b>{html.escape(data['name'])}</b> добавлен!", reply_markup=kb)


@router.callback_query(F.data == "s_prod_nophoto", AddProductState.photo)
async def prod_no_photo(callback: CallbackQuery, state: FSMContext):
    await finish_add_product(
        callback.from_user.id, state, None,
        lambda t, reply_markup=None: safe_edit(callback, t, reply_markup)
    )
    await callback.answer()


@router.message(AddProductState.photo, F.photo)
async def prod_with_photo(message: Message, state: FSMContext):
    photo_id = message.photo[-1].file_id
    await finish_add_product(message.from_user.id, state, photo_id, message.answer)


# --- ОБРАБОТКА ЗАЯВОК ОТ ПОКУПАТЕЛЕЙ ---
@router.callback_query(F.data.startswith("ord_ok:") | F.data.startswith("ord_no:"))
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