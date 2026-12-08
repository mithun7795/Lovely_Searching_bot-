
import os
import sqlite3
import threading
from datetime import datetime

from flask import Flask
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

# SETTINGS
TOKEN = os.getenv("BOT_TOKEN")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0"))
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

JOIN_REQUEST_LINK = "https://t.me/+m7_5IB4WiE43ZDI1"

if not TOKEN or not CHANNEL_ID or not ADMIN_ID:
    raise RuntimeError("Set BOT_TOKEN, CHANNEL_ID and ADMIN_ID")

bot = telebot.TeleBot(TOKEN)
app = Flask(__name__)

# DATABASE
db = sqlite3.connect("movies.db", check_same_thread=False)
db_lock = threading.Lock()
admin_steps = {}

with db_lock:
    db.execute("""
    CREATE TABLE IF NOT EXISTS movies (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_id TEXT NOT NULL,
        file_type TEXT NOT NULL
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS saved_links (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        file_type TEXT NOT NULL,
        file_id TEXT,
        text_content TEXT,
        caption TEXT,
        file_name TEXT,
        created_at TEXT
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS channel_posts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        photo TEXT NOT NULL,
        caption TEXT,
        link_id INTEGER,
        channel_message_id INTEGER
    )
    """)

    columns = [
        row[1] for row in
        db.execute("PRAGMA table_info(channel_posts)").fetchall()
    ]

    if "link_id" not in columns:
        db.execute(
            "ALTER TABLE channel_posts ADD COLUMN link_id INTEGER"
        )

    if "channel_message_id" not in columns:
        db.execute(
            "ALTER TABLE channel_posts ADD COLUMN channel_message_id INTEGER"
        )

    db.commit()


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


NOTICE = (
    "This message will be deleted after 5 minutes. Please forward it.\n"
    "ಈ ಮೆಸೇಜ್ 5 ನಿಮಿಷಗಳ ನಂತರ ಡಿಲೀಟ್ ಆಗುತ್ತದೆ. ಫಾರ್ವರ್ಡ್ ಮಾಡಿಕೊಳ್ಳಿ."
)


def is_channel_member(user_id):
    try:
        member = bot.get_chat_member(CHANNEL_ID, user_id)
        return member.status in ("member", "administrator", "creator")
    except Exception:
        return False


def send_join_message(chat_id):
    keyboard = InlineKeyboardMarkup()
    keyboard.add(
        InlineKeyboardButton(
            "FIRST JOIN REQUEST 👇",
            url=JOIN_REQUEST_LINK
        )
    )

    bot.send_message(
        chat_id,
        "First Join Request & Wait for Approval.\n"
        "ಚಾನೆಲ್‌ಗೆ Join Request ಕಳುಹಿಸಿ. ಅಡ್ಮಿನ್ ಅನುಮತಿ ನೀಡಿದ ನಂತರ Download ಮಾಡಿ.",
        reply_markup=keyboard
    )


@app.route("/")
def home():
    return "Movie Bot is running!"


# SEND FILE CONNECTED TO THIS POST
def send_post_file(chat_id, post_id, user_id):

    # Check channel membership first
    if not is_channel_member(user_id):
        send_join_message(chat_id)
        return

    with db_lock:
        row = db.execute("""
            SELECT s.file_type, s.file_id, s.text_content
            FROM channel_posts p
            JOIN saved_links s ON p.link_id = s.id
            WHERE p.id = ?
        """, (post_id,)).fetchone()

    if not row:
        bot.send_message(chat_id, "File not found for this post.")
        return

    file_type, file_id, text_content = row

    try:
        if file_type == "text":
            sent = bot.send_message(
                chat_id,
                (text_content or "") + "\n\n" + NOTICE,
                disable_web_page_preview=True
            )

        elif file_type == "document":
            sent = bot.send_document(
                chat_id, file_id, caption=NOTICE
            )

        elif file_type == "video":
            sent = bot.send_video(
                chat_id, file_id, caption=NOTICE
            )

        elif file_type == "audio":
            sent = bot.send_audio(
                chat_id, file_id, caption=NOTICE
            )

        elif file_type == "animation":
            sent = bot.send_animation(
                chat_id, file_id, caption=NOTICE
            )

        elif file_type == "voice":
            sent = bot.send_voice(
                chat_id, file_id, caption=NOTICE
            )

        elif file_type == "photo":
            sent = bot.send_photo(
                chat_id, file_id, caption=NOTICE
            )

        elif file_type == "video_note":
            sent = bot.send_video_note(chat_id, file_id)
            notice_msg = bot.send_message(chat_id, NOTICE)

            delete_after_5_minutes(chat_id, sent.message_id)
            delete_after_5_minutes(chat_id, notice_msg.message_id)
            return

        else:
            bot.send_message(chat_id, "Unsupported file type.")
            return

        delete_after_5_minutes(chat_id, sent.message_id)

    except Exception:
        bot.send_message(chat_id, "Could not send the saved file.")


# ADMIN POST LIST
def send_links_list(chat_id, message_id=None):

    with db_lock:
        rows = db.execute("""
            SELECT p.id, p.caption, p.link_id
            FROM channel_posts p
            ORDER BY p.id DESC
        """).fetchall()

    if not rows:
        text = "No channel posts."

        if message_id:
            try:
                bot.edit_message_text(text, chat_id, message_id)
                return
            except Exception:
                pass

        bot.send_message(chat_id, text)
        return

    keyboard = InlineKeyboardMarkup()
    lines = ["Your Channel Posts:"]

    for post_id, caption, link_id in rows:
        title = (caption or "").strip()

        if not title:
            title = "No caption"

        title = title.replace("\n", " ")[:55]

        if link_id:
            lines.append(title)
        else:
            lines.append(f"{title} (File not saved)")

        keyboard.add(
            InlineKeyboardButton(
                f"Delete - {title[:35]}",
                callback_data=f"delete_post_{post_id}"
            )
        )

    text = "\n".join(lines)

    if message_id:
        try:
            bot.edit_message_text(
                text,
                chat_id,
                message_id,
                reply_markup=keyboard
            )
            return
        except Exception:
            pass

    bot.send_message(
        chat_id,
        text,
        reply_markup=keyboard
    )


# START
@bot.message_handler(commands=["start"])
def start(message):

    parts = message.text.split(maxsplit=1)

    if len(parts) > 1:
        payload = parts[1]

        if payload.startswith("post_"):
            try:
                post_id = int(payload.replace("post_", ""))
                send_post_file(
                    message.chat.id,
                    post_id,
                    message.from_user.id
                )
            except Exception:
                bot.send_message(message.chat.id, "Invalid post.")
            return

        if payload.startswith("movie_"):
            try:
                movie_id = int(payload.replace("movie_", ""))

                if not is_channel_member(message.from_user.id):
                    send_join_message(message.chat.id)
                    return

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
                    sent = bot.send_video(
                        message.chat.id, file_id, caption=NOTICE
                    )
                else:
                    sent = bot.send_document(
                        message.chat.id, file_id, caption=NOTICE
                    )

                delete_after_5_minutes(
                    message.chat.id, sent.message_id
                )

            except Exception:
                bot.send_message(
                    message.chat.id,
                    "Could not send the movie."
                )
            return

    if is_admin(message.from_user.id):
        bot.send_message(message.chat.id, "Welcome Admin.")
    else:
        bot.send_message(message.chat.id, "Welcome")


# ADMIN POST LIST BUTTON CALLBACK
@bot.callback_query_handler(
    func=lambda call: call.data == "admin_post_list"
)
def admin_post_list(call):

    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Admin only.")
        return

    bot.answer_callback_query(call.id)
    send_links_list(call.message.chat.id)


# CANCEL
@bot.message_handler(commands=["cancel"])
def cancel(message):

    if not is_admin(message.from_user.id):
        return

    admin_steps.pop(message.from_user.id, None)
    bot.reply_to(message, "Cancelled.")


# RECEIVE PHOTO + CAPTION
@bot.message_handler(content_types=["photo"])
def receive_photo(message):

    if not is_admin(message.from_user.id):
        return

    admin_steps.setdefault(message.from_user.id, {})

    admin_steps[message.from_user.id]["pending_photo"] = {
        "file_id": message.photo[-1].file_id,
        "caption": message.caption or ""
    }


# RECEIVE FILE
@bot.message_handler(
    content_types=[
        "document",
        "video",
        "audio",
        "animation",
        "voice",
        "video_note"
    ]
)
def receive_file(message):

    if not is_admin(message.from_user.id):
        return

    file_type = message.content_type
    media = getattr(message, file_type, None)
    file_id = getattr(media, "file_id", None)

    if not file_id:
        return

    admin_steps.setdefault(message.from_user.id, {})

    admin_steps[message.from_user.id]["pending_link"] = {
        "file_type": file_type,
        "file_id": file_id,
        "text_content": None,
        "caption": message.caption or "",
        "file_name": getattr(media, "file_name", None)
    }


# RECEIVE TEXT LINK
@bot.message_handler(
    content_types=["text"],
    func=lambda m: (
        m.from_user.id == ADMIN_ID
        and not m.text.startswith("/")
    )
)
def receive_text(message):

    admin_steps.setdefault(message.from_user.id, {})

    admin_steps[message.from_user.id]["pending_link"] = {
        "file_type": "text",
        "file_id": None,
        "text_content": message.text.strip(),
        "caption": "",
        "file_name": None
    }


# /CHANNEL - POST PHOTO WITH TWO BUTTONS
@bot.message_handler(commands=["channel"])
def channel_send(message):

    if not is_admin(message.from_user.id):
        return

    state = admin_steps.get(message.from_user.id, {})
    photo_data = state.get("pending_photo")

    if not photo_data:
        bot.reply_to(
            message,
            "First send photo with caption, then /channel."
        )
        return

    try:
        with db_lock:
            cursor = db.execute("""
                INSERT INTO channel_posts (photo, caption)
                VALUES (?, ?)
            """, (
                photo_data["file_id"],
                photo_data["caption"]
            ))

            post_id = cursor.lastrowid
            db.commit()

        bot_info = bot.get_me()

        bot_link = (
            f"https://t.me/{bot_info.username}?start=post_{post_id}"
        )

        keyboard = InlineKeyboardMarkup(row_width=2)

        keyboard.row(
            InlineKeyboardButton(
                "FIRST JOIN REQUEST 👇",
                url=JOIN_REQUEST_LINK
            ),
            InlineKeyboardButton(
                "START DOWNLOAD",
                url=bot_link
            )
        )

        sent = bot.send_photo(
            CHANNEL_ID,
            photo_data["file_id"],
            caption=photo_data["caption"],
            reply_markup=keyboard
        )

        with db_lock:
            db.execute("""
                UPDATE channel_posts
                SET channel_message_id = ?
                WHERE id = ?
            """, (sent.message_id, post_id))

            db.commit()

        state.pop("pending_photo", None)

        bot.reply_to(
            message,
            "Channel post sent. Now send its link file and /bot."
        )

    except Exception:
        bot.reply_to(
            message,
            "Could not post. Check bot admin permission and CHANNEL_ID."
        )


# /BOT - SAVE FILE AND CONNECT TO POST
@bot.message_handler(commands=["bot"])
def bot_save(message):

    if not is_admin(message.from_user.id):
        return

    state = admin_steps.get(message.from_user.id, {})
    item = state.get("pending_link")

    if not item:
        bot.reply_to(
            message,
            "First send the link file or link text, then /bot."
        )
        return

    try:
        with db_lock:

            post = db.execute("""
                SELECT id
                FROM channel_posts
                WHERE link_id IS NULL
                ORDER BY id DESC
                LIMIT 1
            """).fetchone()

            if not post:
                bot.reply_to(
                    message,
                    "First send photo and /channel."
                )
                return

            cursor = db.execute("""
                INSERT INTO saved_links
                (file_type, file_id, text_content, caption, file_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                item["file_type"],
                item["file_id"],
                item["text_content"],
                item["caption"],
                item["file_name"],
                datetime.utcnow().isoformat()
            ))

            link_id = cursor.lastrowid

            db.execute("""
                UPDATE channel_posts
                SET link_id = ?
                WHERE id = ?
            """, (link_id, post[0]))

            db.commit()

        state.pop("pending_link", None)

        title = get_post_title(post[0])

        bot.reply_to(
            message,
            f"File saved successfully: {title}"
        )

    except Exception:
        bot.reply_to(
            message,
            "Could not save or connect the file."
        )


def get_post_title(post_id):

    with db_lock:
        row = db.execute(
            "SELECT caption FROM channel_posts WHERE id=?",
            (post_id,)
        ).fetchone()

    if row and row[0]:
        return row[0]

    return "Untitled post"


# ADMIN POST LIST COMMANDS
@bot.message_handler(commands=["links", "aass"])
def links_command(message):

    if not is_admin(message.from_user.id):
        return

    send_links_list(message.chat.id)


# DELETE ONLY SAVED FILE RECORD
# CHANNEL POST IS NEVER DELETED
@bot.callback_query_handler(
    func=lambda call: call.data.startswith("delete_post_")
)
def delete_post(call):

    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Admin only.")
        return

    try:
        post_id = int(
            call.data.replace("delete_post_", "")
        )

        with db_lock:
            row = db.execute("""
                SELECT link_id
                FROM channel_posts
                WHERE id = ?
            """, (post_id,)).fetchone()

            if not row:
                bot.answer_callback_query(
                    call.id, "Post not found."
                )
                return

            link_id = row[0]

            if link_id:
                db.execute(
                    "DELETE FROM saved_links WHERE id=?",
                    (link_id,)
                )

            # Keep the channel post.
            # Only disconnect the saved file.
            db.execute("""
                UPDATE channel_posts
                SET link_id = NULL
                WHERE id = ?
            """, (post_id,))

            db.commit()

        bot.answer_callback_query(
            call.id, "Saved file deleted. Channel post kept."
        )

        send_links_list(
            call.message.chat.id,
            call.message.message_id
        )

    except Exception:
        bot.answer_callback_query(
            call.id, "Could not delete saved file."
        )


if __name__ == "__main__":

    threading.Thread(
        target=lambda: app.run(
            host="0.0.0.0",
            port=int(os.getenv("PORT", "10000"))
        ),
        daemon=True
    ).start()

    bot.infinity_polling(
        skip_pending=True,
        allowed_updates=["message", "callback_query"]
    )
