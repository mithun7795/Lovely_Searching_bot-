
import os
import sqlite3
import threading
import json
from urllib.parse import urlparse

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

db.execute("""
CREATE TABLE IF NOT EXISTS broadcast_posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    photo TEXT NOT NULL,
    caption TEXT,
    button_text TEXT NOT NULL,
    links TEXT NOT NULL
)
""")

db.commit()

admin_steps = {}


def is_admin(user_id):
    return user_id == ADMIN_ID


@app.route("/")
def home():
    return "Movie Bot is running!"


# START COMMAND
@bot.message_handler(commands=["start"])
def start(message):
    parts = message.text.split(maxsplit=1)

    if len(parts) > 1:
        payload = parts[1]

        # BROADCAST LINKS
        if payload.startswith("links_"):
            try:
                post_id = int(payload.replace("links_", ""))

                row = db.execute(
                    "SELECT links FROM broadcast_posts WHERE id=?",
                    (post_id,)
                ).fetchone()

                if not row:
                    bot.reply_to(message, "Links not found.")
                    return

                links = json.loads(row[0])

                keyboard = InlineKeyboardMarkup()

                for item in links:
                    keyboard.add(
                        InlineKeyboardButton(
                            item["name"],
                            url=item["url"]
                        )
                    )

                bot.send_message(
                    message.chat.id,
                    "Here are your links 👇",
                    reply_markup=keyboard
                )

            except Exception:
                bot.reply_to(message, "Could not load links.")

            return

        # OLD MOVIE DOWNLOAD
        if payload.startswith("movie_"):
            try:
                movie_id = int(payload.replace("movie_", ""))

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

                threading.Timer(
                    300,
                    lambda: delete_file(
                        message.chat.id,
                        sent.message_id
                    )
                ).start()

            except Exception:
                bot.reply_to(message, "Could not send the movie.")

            return

    bot.reply_to(message, "Welcome")


def delete_file(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass


# CANCEL
@bot.message_handler(commands=["cancel"])
def cancel(message):
    if not is_admin(message.from_user.id):
        return

    admin_steps.pop(message.from_user.id, None)
    bot.reply_to(message, "Broadcast cancelled.")


# BROADCAST COMMAND
@bot.message_handler(commands=["broadcast"])
def broadcast(message):
    if not is_admin(message.from_user.id):
        return

    admin_steps[message.from_user.id] = {
        "step": "poster"
    }

    bot.reply_to(
        message,
        "Send your poster with caption.\n\n"
        "Example: Movie Name | Year\n\n"
        "Use /cancel to cancel."
    )


# RECEIVE POSTER
@bot.message_handler(
    content_types=["photo"],
    func=lambda m: m.from_user.id in admin_steps
)
def receive_poster(message):
    if not is_admin(message.from_user.id):
        return

    state = admin_steps.get(message.from_user.id)

    if not isinstance(state, dict):
        return

    if state.get("step") != "poster":
        bot.reply_to(message, "Please follow the current step.")
        return

    state["photo"] = message.photo[-1].file_id
    state["caption"] = message.caption or ""
    state["step"] = "button"

    bot.reply_to(
        message,
        "Poster saved!\n\n"
        "Now send the Channel Button name.\n\n"
        "Example: GET LINKS 🎬"
    )


# RECEIVE BUTTON NAME AND LINKS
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

    if state["step"] == "button":
        button_text = message.text.strip()

        if not button_text:
            bot.reply_to(message, "Enter a button name.")
            return

        state["button_text"] = button_text
        state["step"] = "links"

        bot.reply_to(
            message,
            "Now send your links.\n\n"
            "One link per line, in this format:\n\n"
            "Google | https://google.com\n"
            "Telegram | https://t.me/telegram\n\n"
            "These links will appear inside your Bot."
        )
        return

    if state["step"] == "links":
        links = []

        for line in message.text.strip().splitlines():
            if "|" not in line:
                bot.reply_to(
                    message,
                    "Wrong format!\n\n"
                    "Use:\n"
                    "Button Name | https://example.com"
                )
                return

            name, url = line.split("|", 1)

            name = name.strip()
            url = url.strip()

            parsed = urlparse(url)

            if not name or parsed.scheme not in ("http", "https") or not parsed.netloc:
                bot.reply_to(
                    message,
                    "Invalid link format. Please send the links again."
                )
                return

            links.append({
                "name": name,
                "url": url
            })

        if not links:
            bot.reply_to(message, "Please send at least one link.")
            return

        # SAVE BROADCAST
        cursor = db.execute(
            """
            INSERT INTO broadcast_posts
            (photo, caption, button_text, links)
            VALUES (?, ?, ?, ?)
            """,
            (
                state["photo"],
                state["caption"],
                state["button_text"],
                json.dumps(links)
            )
        )

        post_id = cursor.lastrowid
        db.commit()

        try:
            bot_info = bot.get_me()

            bot_link = (
                f"https://t.me/{bot_info.username}"
                f"?start=links_{post_id}"
            )

            keyboard = InlineKeyboardMarkup()

            keyboard.add(
                InlineKeyboardButton(
                    state["button_text"],
                    url=bot_link
                )
            )

            bot.send_photo(
                CHANNEL_ID,
                state["photo"],
                caption=state["caption"],
                reply_markup=keyboard
            )

            admin_steps.pop(message.from_user.id, None)

            bot.reply_to(
                message,
                "✅ Broadcast posted successfully!\n\n"
                "Channel post contains your button.\n"
                "Clicking it opens your Bot and displays your links."
            )

        except Exception as e:
            db.execute(
                "DELETE FROM broadcast_posts WHERE id=?",
                (post_id,)
            )
            db.commit()

            bot.reply_to(
                message,
                "Could not post to channel.\n"
                "Check bot admin permission and CHANNEL_ID."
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
