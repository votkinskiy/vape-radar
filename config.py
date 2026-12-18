import os

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
if not BOT_TOKEN:
    raise ValueError("Не задана переменная окружения BOT_TOKEN")

_admin_id = os.getenv("ADMIN_ID", "").strip()
if not _admin_id.isdigit():
    raise ValueError("Не задана или неверно указана переменная ADMIN_ID (нужен числовой Telegram ID)")
ADMIN_ID = int(_admin_id)

ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "").strip().lstrip("@")
DB_PATH = os.getenv("DB_PATH", "vape_shops.db")