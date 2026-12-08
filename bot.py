
import os
import sqlite3
import threading

from flask import Flask
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

# SETTINGS
TOKEN = os.getenv("BOT_TOKEN")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0"))
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

BUTTON_TEXT = "CLICK THIS DOWNLOAD"

if not TOKEN or not CHANNEL_ID or not ADMIN_ID:
    raise RuntimeError("Set BOT_TOKEN, CHANNEL_ID and ADMIN_ID")

bot = telebot.TeleBot(TOKEN)
app = Flask(__name__)

# DATABASE
db = sqlite3.connect("movies.db", check_same_thread=False)
db_lock = threading.Lock()

db.execute("""
CREATE TABLE IF NOT EXISTS movies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id TEXT NOT NULL,
    file_type TEXT NOT NULL
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS bot_settings (
    setting TEXT PRIMARY KEY,
    value TEXT NOT NULL
)
""")

db.execute("""
CREATE TABLE IF NOT EXISTS channel_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo TEXT NOT NULL,
    caption TEXT,
    bot_text TEXT NOT NULL
)
""")

db.commit()

admin_steps = {}


def is_admin(user_id):
    return user_id == ADMIN_ID


def delete_message(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass


def delete_after_5_minutes(chat_id, message_id):
    timer = threading.Timer(
        300,
        delete_message,
        args=(chat_id, message_id)
    )
    timer.daemon = True
    timer.start()


@app.route("/")
def home():
    return "Movie Bot is running!"


# START COMMAND
@bot.message_handler(commands=["start"])
def start(message):
    parts = message.text.split(maxsplit=1)

    if len(parts) > 1:
        payload = parts[1]

        # CHANNEL POST DOWNLOAD
        if payload.startswith("post_"):
            try:
                post_id = int(payload.replace("post_", ""))

                with db_lock:
                    row = db.execute(
                        "SELECT bot_text FROM channel_posts WHERE id=?",
                        (post_id,)
                    ).fetchone()

                if not row:
                    bot.send_message(message.chat.id, "Link not found.")
                    return

                text = (
                    row[0]
                    + "\n\n"
                    + "This message will be deleted after 5 minutes. Please forward it."
                    + "\n"
                    + "ಈ ಮೆಸೇಜ್ 5 ನಿಮಿಷಗಳ ನಂತರ ಡಿಲೀಟ್ ಆಗುತ್ತದೆ. ಫಾರ್ವರ್ಡ್ ಮಾಡಿಕೊಳ್ಳಿ."
                )

                sent = bot.send_message(
                    message.chat.id,
                    text,
                    disable_web_page_preview=True
                )

                delete_after_5_minutes(
                    message.chat.id,
                    sent.message_id
                )

            except Exception:
                bot.send_message(message.chat.id, "Could not load link.")

            return

        # OLD MOVIE DOWNLOAD
        if payload.startswith("movie_"):
            try:
                movie_id = int(payload.replace("movie_", ""))

                with db_lock:
                    row = db.execute(
                        "SELECT file_id, file_type FROM movies WHERE id=?",
                        (movie_id,)
                    ).fetchone()

                if not row:
                    bot.send_message(message.chat.id, "Movie not found.")
                    return

                file_id, file_type = row

                if file_type == "video":
                    sent = bot.send_video(message.chat.id, file_id)
                else:
                    sent = bot.send_document(message.chat.id, file_id)

                delete_after_5_minutes(
                    message.chat.id,
                    sent.message_id
                )

            except Exception:
                bot.send_message(message.chat.id, "Could not send the movie.")

            return

    bot.reply_to(message, "Welcome")


# CANCEL
@bot.message_handler(commands=["cancel"])
def cancel(message):
    if not is_admin(message.from_user.id):
        return

    admin_steps.pop(message.from_user.id, None)
    bot.reply_to(message, "Cancelled.")


# BOT SEND - SAVE LINK
@bot.message_handler(commands=["bot"])
def bot_send(message):
    if not is_admin(message.from_user.id):
        return

    admin_steps[message.from_user.id] = {
        "step": "save_link"
    }

    bot.reply_to(
        message,
        "Send the link or text to show in the bot.\n\n"
        "Use /cancel to cancel."
    )


# CHANNEL SEND - POST PHOTO
@bot.message_handler(commands=["channel"])
def channel_send(message):
    if not is_admin(message.from_user.id):
        return

    with db_lock:
        row = db.execute(
            "SELECT value FROM bot_settings WHERE setting='bot_text'"
        ).fetchone()

    if not row:
        bot.reply_to(
            message,
            "First use /bot and save your link."
        )
        return

    admin_steps[message.from_user.id] = {
        "step": "poster"
    }

    bot.reply_to(
        message,
        "Send your photo with caption.\n\n"
        "It will be posted to the channel.\n\n"
        "Use /cancel to cancel."
    )


# RECEIVE PHOTO
@bot.message_handler(
    content_types=["photo"],
    func=lambda m: m.from_user.id in admin_steps
)
def receive_photo(message):
    if not is_admin(message.from_user.id):
        return

    state = admin_steps.get(message.from_user.id)

    if not isinstance(state, dict):
        return

    if state.get("step") != "poster":
        return

    photo = message.photo[-1].file_id
    caption = message.caption or ""

    try:
        with db_lock:
            row = db.execute(
                "SELECT value FROM bot_settings WHERE setting='bot_text'"
            ).fetchone()

            if not row:
                bot.reply_to(message, "First save a link using /bot.")
                admin_steps.pop(message.from_user.id, None)
                return

            bot_text = row[0]

            cursor = db.execute(
                """
                INSERT INTO channel_posts (photo, caption, bot_text)
                VALUES (?, ?, ?)
                """,
                (photo, caption, bot_text)
            )

            post_id = cursor.lastrowid
            db.commit()

        bot_info = bot.get_me()
        bot_link = (
            f"https://t.me/{bot_info.username}?start=post_{post_id}"
        )

        keyboard = InlineKeyboardMarkup()
        keyboard.add(
            InlineKeyboardButton(
                BUTTON_TEXT,
                url=bot_link
            )
        )

        bot.send_photo(
            CHANNEL_ID,
            photo,
            caption=caption,
            reply_markup=keyboard
        )

        admin_steps.pop(message.from_user.id, None)

        bot.reply_to(
            message,
            "Channel post sent successfully!"
        )

    except Exception:
        bot.reply_to(
            message,
            "Could not post to channel. Check bot admin permission and CHANNEL_ID."
        )


# RECEIVE LINK OR TEXT
@bot.message_handler(
    content_types=["text"],
    func=lambda m: m.from_user.id in admin_steps
)
def receive_text(message):
    if not is_admin(message.from_user.id):
        return

    state = admin_steps.get(message.from_user.id)

    if not isinstance(state, dict):
        return

    if state.get("step") != "save_link":
        return

    bot_text = message.text.strip()

    if not bot_text:
        bot.reply_to(message, "Please send a valid link or text.")
        return

    try:
        with db_lock:
            db.execute(
                """
                INSERT OR REPLACE INTO bot_settings (setting, value)
                VALUES ('bot_text', ?)
                """,
                (bot_text,)
            )
            db.commit()

        admin_steps.pop(message.from_user.id, None)

        bot.reply_to(
            message,
            "Link saved successfully!"
        )

    except Exception:
        bot.reply_to(message, "Could not save the link.")


if __name__ == "__main__":
    threading.Thread(
        target=lambda: app.run(
            host="0.0.0.0",
            port=int(os.getenv("PORT", "10000"))
        ),
        daemon=True
    ).start()

    bot.infinity_polling(skip_pending=True)
