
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

if not TOKEN or not CHANNEL_ID or not ADMIN_ID:
    raise RuntimeError("Set BOT_TOKEN, CHANNEL_ID and ADMIN_ID")

bot = telebot.TeleBot(TOKEN)
app = Flask(__name__)

# DATABASE
db = sqlite3.connect("movies.db", check_same_thread=False)
db.execute("""
CREATE TABLE IF NOT EXISTS movies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    file_id TEXT NOT NULL,
    file_type TEXT NOT NULL
)
""")
db.commit()

# Admin broadcast steps
admin_steps = {}

def is_admin(user_id):
    return user_id == ADMIN_ID

@app.route("/")
def home():
    return "Movie Bot is running!"

@bot.message_handler(commands=["start"])
def start(message):
    parts = message.text.split(maxsplit=1)

    if len(parts) > 1 and parts[1].startswith("movie_"):
        try:
            movie_id = int(parts[1].replace("movie_", ""))
            row = db.execute(
                "SELECT file_id, file_type FROM movies WHERE id=?",
                (movie_id,)
            ).fetchone()

            if not row:
                bot.reply_to(message, "Movie not found.")
                return

            file_id, file_type = row

            if file_type == "video":
                sent = bot.send_video(message.chat.id, file_id)
            else:
                sent = bot.send_document(message.chat.id, file_id)

            # Delete the delivered file after 5 minutes
            threading.Timer(
                300,
                lambda: delete_file(message.chat.id, sent.message_id)
            ).start()

        except Exception as e:
            bot.reply_to(message, "Could not send the movie.")
        return

    bot.reply_to(
        message,
        "Welcome! Use the movie DOWNLOAD button from our channel."
    )

def delete_file(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass

@bot.message_handler(commands=["broadcast"])
def broadcast(message):
    if not is_admin(message.from_user.id):
        return

    admin_steps[message.from_user.id] = "poster"
    bot.reply_to(
        message,
        "Send the movie poster with Title and Year in its caption."
    )

@bot.message_handler(
    content_types=["photo"],
    func=lambda m: m.from_user.id in admin_steps
)
def receive_poster(message):
    if not is_admin(message.from_user.id):
        return

    if admin_steps.get(message.from_user.id) != "poster":
        return

    admin_steps[message.from_user.id] = {
        "step": "file",
        "photo": message.photo[-1].file_id,
        "caption": message.caption or "New Movie"
    }

    bot.reply_to(message, "Poster saved. Now send the movie file.")

@bot.message_handler(
    content_types=["video", "document"],
    func=lambda m: m.from_user.id in admin_steps
)
def receive_movie(message):
    if not is_admin(message.from_user.id):
        return

    state = admin_steps.get(message.from_user.id)

    if not isinstance(state, dict) or state.get("step") != "file":
        return

    if message.video:
        file_id = message.video.file_id
        file_type = "video"
    else:
        file_id = message.document.file_id
        file_type = "document"

    cursor = db.execute(
        "INSERT INTO movies (file_id, file_type) VALUES (?, ?)",
        (file_id, file_type)
    )
    movie_id = cursor.lastrowid
    db.commit()

    bot_info = bot.get_me()
    movie_link = f"https://t.me/{bot_info.username}?start=movie_{movie_id}"

    keyboard = InlineKeyboardMarkup()
    keyboard.add(
        InlineKeyboardButton("DOWNLOAD", url=movie_link)
    )

    try:
        bot.send_photo(
            CHANNEL_ID,
            state["photo"],
            caption=state["caption"],
            reply_markup=keyboard
        )

        admin_steps.pop(message.from_user.id, None)
        bot.reply_to(message, "Movie posted to channel successfully!")

    except Exception:
        db.execute("DELETE FROM movies WHERE id=?", (movie_id,))
        db.commit()
        bot.reply_to(
            message,
            "Could not post to channel. Check bot admin permission and CHANNEL_ID."
        )

if __name__ == "__main__":
    threading.Thread(
        target=lambda: app.run(
            host="0.0.0.0",
            port=int(os.getenv("PORT", "10000"))
        ),
        daemon=True
    ).start()

    bot.infinity_polling(skip_pending=True)
