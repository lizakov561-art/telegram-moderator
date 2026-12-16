import sqlite3
import re
from datetime import datetime, timedelta, timezone
import os
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler

from telegram import Update, ChatPermissions
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

# =====================================
# НАСТРОЙКИ
# =====================================

TOKEN = os.getenv("TOKEN")

DB_NAME = "bot_database.db"

# =====================================
# БАЗА ДАННЫХ
# =====================================

db = sqlite3.connect(DB_NAME, check_same_thread=False)
cursor = db.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER,
    user_id INTEGER,
    username TEXT,
    date TEXT
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS warns (
    chat_id INTEGER,
    user_id INTEGER,
    count INTEGER DEFAULT 0,
    PRIMARY KEY (chat_id, user_id)
)
""")

db.commit()


# =====================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# =====================================

def now():
    return datetime.now(timezone.utc)


def save_message(chat_id, user):
    cursor.execute(
        """
        INSERT INTO messages
        (chat_id, user_id, username, date)
        VALUES (?, ?, ?, ?)
        """,
        (
            chat_id,
            user.id,
            user.username or user.first_name,
            now().isoformat()
        )
    )
    db.commit()


def get_stats(chat_id, user_id, days):
    start = now() - timedelta(days=days)

    cursor.execute(
        """
        SELECT COUNT(*) FROM messages
        WHERE chat_id = ?
        AND user_id = ?
        AND date >= ?
        """,
        (chat_id, user_id, start.isoformat())
    )

    return cursor.fetchone()[0]


def get_warns(chat_id, user_id):
    cursor.execute(
        """
        SELECT count FROM warns
        WHERE chat_id = ? AND user_id = ?
        """,
        (chat_id, user_id)
    )

    result = cursor.fetchone()
    return result[0] if result else 0


def add_warn(chat_id, user_id):
    cursor.execute(
        """
        INSERT INTO warns (chat_id, user_id, count)
        VALUES (?, ?, 1)
        ON CONFLICT(chat_id, user_id)
        DO UPDATE SET count = count + 1
        """,
        (chat_id, user_id)
    )
    db.commit()


async def is_admin(update, context):
    user = update.effective_user
    chat = update.effective_chat

    member = await context.bot.get_chat_member(
        chat.id, user.id
    )

    return member.status in ("administrator", "creator")


def get_target(update):
    if update.message.reply_to_message:
        return update.message.reply_to_message.from_user

    return None


def parse_duration(text):
    match = re.search(r"(\d+)\s*(m|h|d)", text.lower())

    if not match:
        return 600

    number = int(match.group(1))
    unit = match.group(2)

    if unit == "m":
        return number * 60
    elif unit == "h":
        return number * 3600
    elif unit == "d":
        return number * 86400

    return 600


# =====================================
# УЧЕТ СООБЩЕНИЙ
# =====================================

async def count_messages(update, context):
    message = update.effective_message
    user = update.effective_user
    chat = update.effective_chat

    if not message or not user or user.is_bot:
        return

    if chat.type not in ("group", "supergroup"):
        return

    save_message(chat.id, user)


# =====================================
# BAN
# =====================================

async def ban_command(update, context):
    if not await is_admin(update, context):
        return await update.message.reply_text(
            "❌ Только администраторы могут использовать эту команду."
        )

    target = get_target(update)

    if not target:
        return await update.message.reply_text(
            "Ответь на сообщение пользователя командой /ban"
        )

    if target.id == update.effective_user.id:
        return await update.message.reply_text(
            "Нельзя забанить самого себя."
        )

    await context.bot.ban_chat_member(
        update.effective_chat.id,
        target.id
    )

    await update.message.reply_text(
        f"🔨 Пользователь {target.first_name} получил бан."
    )


# =====================================
# WARN
# =====================================

async def warn_command(update, context):
    if not await is_admin(update, context):
        return await update.message.reply_text(
            "❌ Только администраторы могут использовать эту команду."
        )

    target = get_target(update)

    if not target:
        return await update.message.reply_text(
            "Ответь на сообщение пользователя командой /warn"
        )

    add_warn(update.effective_chat.id, target.id)

    warns = get_warns(update.effective_chat.id, target.id)

    await update.message.reply_text(
        f"⚠️ Пользователь {target.first_name} получил предупреждение!\n"
        f"Всего предупреждений: {warns}"
    )


# =====================================
# MUTE
# =====================================

async def mute_command(update, context):
    if not await is_admin(update, context):
        return await update.message.reply_text(
            "❌ Только администраторы могут использовать эту команду."
        )

    target = get_target(update)

    if not target:
        return await update.message.reply_text(
            "Ответь на сообщение пользователя командой /mute"
        )

    text = update.message.text or ""
    duration = parse_duration(text)

    until = now() + timedelta(seconds=duration)

    permissions = ChatPermissions(
        can_send_messages=False,
        can_send_audios=False,
        can_send_documents=False,
        can_send_photos=False,
        can_send_videos=False,
        can_send_video_notes=False,
        can_send_voice_notes=False,
        can_send_polls=False,
        can_send_other_messages=False,
        can_add_web_page_previews=False
    )

    await context.bot.restrict_chat_member(
        chat_id=update.effective_chat.id,
        user_id=target.id,
        permissions=permissions,
        until_date=until
    )

    await update.message.reply_text(
        f"🔇 Пользователь {target.first_name} получил мут."
    )


# =====================================
# ИНФОРМАЦИЯ О ПОЛЬЗОВАТЕЛЕ
# =====================================

async def info_command(update, context):
    user = update.effective_user
    chat = update.effective_chat

    if chat.type not in ("group", "supergroup"):
        return

    members = await context.bot.get_chat_member_count(chat.id)

    today = get_stats(chat.id, user.id, 1)
    week = get_stats(chat.id, user.id, 7)
    month = get_stats(chat.id, user.id, 30)

    warns = get_warns(chat.id, user.id)

    await update.message.reply_text(
        f"👤 ИНФОРМАЦИЯ О ПОЛЬЗОВАТЕЛЕ\n\n"
        f"Имя: {user.first_name}\n"
        f"ID: {user.id}\n\n"
        f"👥 Участников группы: {members}\n\n"
        f"📊 СТАТИСТИКА СООБЩЕНИЙ\n"
        f"Сегодня: {today}\n"
        f"За 7 дней: {week}\n"
        f"За 30 дней: {month}\n\n"
        f"⚠️ Предупреждений: {warns}"
    )


# =====================================
# СТАТИСТИКА ЗА УКАЗАННЫЙ ПЕРИОД
# =====================================

async def stats_command(update, context):
    user = update.effective_user
    chat = update.effective_chat

    if chat.type not in ("group", "supergroup"):
        return

    days = 7

    if context.args:
        try:
            days = int(context.args[0])
        except ValueError:
            return await update.message.reply_text(
                "Укажи количество дней числом."
            )

    if days < 1 or days > 3650:
        return await update.message.reply_text(
            "Период должен быть от 1 до 3650 дней."
        )

    messages = get_stats(chat.id, user.id, days)

    await update.message.reply_text(
        f"📊 ТВОЯ СТАТИСТИКА\n\n"
        f"👤 Пользователь: {user.first_name}\n"
        f"📅 Период: {days} дней\n"
        f"💬 Написано сообщений: {messages}"
    )


# =====================================
# ОБРАБОТКА ТЕКСТОВЫХ КОМАНД
# =====================================

async def text_commands(update, context):
    if not update.message or not update.message.text:
        return

    text = update.message.text.lower().strip()

    if text in ("инфо", "моя информация"):
        await info_command(update, context)

    elif text == "мои стата":
        await stats_command(update, context)

    elif text.startswith("мои стата "):
        context.args = text.split()[2:]
        await stats_command(update, context)


# =====================================
# ЗАПУСК
# =====================================

def main():
    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("ban", ban_command))
    app.add_handler(CommandHandler("warn", warn_command))
    app.add_handler(CommandHandler("mute", mute_command))
    app.add_handler(CommandHandler("info", info_command))
    app.add_handler(CommandHandler("stats", stats_command))

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            count_messages
        ),
        group=1
    )

    app.add_handler(
        MessageHandler(
            filters.TEXT & ~filters.COMMAND,
            text_commands
        ),
        group=2
    )

    print("Бот успешно запущен!")

    app.run_polling()

class HealthCheckHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Bot is running!")


def run_web_server():
    port = int(os.environ.get("PORT", 8000))
    server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
    server.serve_forever()


threading.Thread(target=run_web_server, daemon=True).start()
if __name__ == "__main__":
    main()
