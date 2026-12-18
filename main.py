import asyncio
import logging
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import database as db
from config import BOT_TOKEN, ADMIN_USERNAME
import handlers_buyer
import handlers_seller
import handlers_admin


async def subscription_watcher(bot: Bot):
    """Каждые 5 минут проверяет истекшие доступы и уведомляет продавцов."""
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
                        f"⏳ <b>Срок доступа к магазину «{s['name']}» истёк!</b>\n\n"
                        f"Ваш магазин скрыт из списка для покупателей. "
                        f"Чтобы вернуть его в выдачу, продлите подписку у администратора.",
                        reply_markup=kb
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

    dp.include_router(handlers_admin.router)
    dp.include_router(handlers_seller.router)
    dp.include_router(handlers_buyer.router)

    asyncio.create_task(subscription_watcher(bot))
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())