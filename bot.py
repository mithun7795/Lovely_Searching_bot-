import os
import sqlite3
import threading
from datetime import datetime

from flask import Flask
import telebot
from telebot.types import InlineKeyboardMarkup, InlineKeyboardButton

# ================= SETTINGS =================

TOKEN = os.getenv("BOT_TOKEN")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0"))
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))

JOIN_REQUEST_LINK = "https://t.me/+m7_5IB4WiE43ZDI1"

if not TOKEN or not CHANNEL_ID or not ADMIN_ID:
    raise RuntimeError("Set BOT_TOKEN, CHANNEL_ID and ADMIN_ID")

bot = telebot.TeleBot(TOKEN)
app = Flask(__name__)

# ================= DATABASE =================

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

    db.execute("""
    CREATE TABLE IF NOT EXISTS join_requests (
        user_id INTEGER PRIMARY KEY,
        requested_at TEXT
    )
    """)

    # Stores which post a user wants while they send a join request.
    db.execute("""
    CREATE TABLE IF NOT EXISTS pending_downloads (
        user_id INTEGER PRIMARY KEY,
        post_id INTEGER NOT NULL,
        created_at TEXT NOT NULL
    )
    """)

    db.execute("""
    CREATE TABLE IF NOT EXISTS bot_users (
        user_id INTEGER PRIMARY KEY,
        first_seen TEXT NOT NULL
    )
    """)

    columns = [
        row[1] for row in
        db.execute("PRAGMA table_info(channel_posts)").fetchall()
    ]
    if "link_id" not in columns:
        db.execute("ALTER TABLE channel_posts ADD COLUMN link_id INTEGER")
    if "channel_message_id" not in columns:
        db.execute(
            "ALTER TABLE channel_posts ADD COLUMN channel_message_id INTEGER"
        )
    db.commit()


# ================= COMMON FUNCTIONS =================

def is_admin(user_id):
    return user_id == ADMIN_ID


def delete_message(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception as exc:
        print("Delete message error:", exc)


def delete_after_5_minutes(chat_id, message_id):
    timer = threading.Timer(
        300, delete_message, args=(chat_id, message_id)
    )
    timer.daemon = True
    timer.start()


def send_temporary_message(chat_id, text, **kwargs):
    sent = bot.send_message(chat_id, text, **kwargs)
    delete_after_5_minutes(chat_id, sent.message_id)
    return sent


NOTICE = (
    "⚡ ಫಾರ್ವರ್ಡ್ ಮಾಡಿಕೊಳ್ಳಿ 📩\n"
    "⏳ 5 ನಿಮಿಷದ ನಂತರ ಡಿಲೀಟ್ ಆಗುತ್ತದೆ.\n\n"
    "🔥 Please Forward It 📩\n"
    "⏳ This post will be deleted after 5 minutes."
)


def has_sent_join_request(user_id):
    with db_lock:
        row = db.execute(
            "SELECT user_id FROM join_requests WHERE user_id=?",
            (user_id,)
        ).fetchone()
    return row is not None


def save_pending_download(user_id, post_id):
    with db_lock:
        db.execute("""
            INSERT OR REPLACE INTO pending_downloads
            (user_id, post_id, created_at)
            VALUES (?, ?, ?)
        """, (user_id, post_id, datetime.utcnow().isoformat()))
        db.commit()


def send_join_request_button(chat_id):
    keyboard = InlineKeyboardMarkup()
    keyboard.add(
        InlineKeyboardButton("JOIN REQUEST", url=JOIN_REQUEST_LINK)
    )
    # Telegram requires non-empty message text. This invisible character
    # leaves only the button visibly displayed.
    sent = bot.send_message(
        chat_id,
        "\u2063",
        reply_markup=keyboard
    )
    delete_after_5_minutes(chat_id, sent.message_id)


def register_user(user_id):
    with db_lock:
        db.execute("""
            INSERT OR IGNORE INTO bot_users (user_id, first_seen)
            VALUES (?, ?)
        """, (user_id, datetime.utcnow().isoformat()))
        db.commit()


def broadcast_message(source_message):
    with db_lock:
        user_rows = db.execute(
            "SELECT user_id FROM bot_users"
        ).fetchall()

    success = 0
    failed = 0

    for (user_id,) in user_rows:
        try:
            bot.copy_message(
                chat_id=user_id,
                from_chat_id=source_message.chat.id,
                message_id=source_message.message_id
            )
            success += 1
        except Exception as exc:
            print("Broadcast failed for", user_id, ":", exc)
            failed += 1

    admin_steps.setdefault(ADMIN_ID, {}).pop("broadcast_mode", None)
    send_temporary_message(
        source_message.chat.id,
        f"Broadcast completed.\nSent: {success}\nFailed: {failed}"
    )


# ================= FLASK =================

@app.route("/")
def home():
    return "Movie Bot is running!", 200


# ================= SEND SAVED FILE =================

def send_post_file(chat_id, post_id):
    with db_lock:
        row = db.execute("""
            SELECT s.file_type, s.file_id, s.text_content, s.caption
            FROM channel_posts p
            JOIN saved_links s ON p.link_id = s.id
            WHERE p.id = ?
        """, (post_id,)).fetchone()

    if not row:
        send_temporary_message(chat_id, "File not found for this post.")
        return

    file_type, file_id, text_content, caption = row
    caption = caption or ""

    try:
        # Notice first, then immediately send the saved file/link.
        send_temporary_message(chat_id, NOTICE)

        if file_type == "text":
            sent = bot.send_message(
                chat_id,
                text_content or "",
                disable_web_page_preview=True
            )
        elif file_type == "document":
            sent = bot.send_document(chat_id, file_id, caption=caption[:1024] or None)
        elif file_type == "video":
            sent = bot.send_video(chat_id, file_id, caption=caption[:1024] or None)
        elif file_type == "audio":
            sent = bot.send_audio(chat_id, file_id, caption=caption[:1024] or None)
        elif file_type == "animation":
            sent = bot.send_animation(chat_id, file_id, caption=caption[:1024] or None)
        elif file_type == "voice":
            sent = bot.send_voice(chat_id, file_id, caption=caption[:1024] or None)
        elif file_type == "photo":
            sent = bot.send_photo(chat_id, file_id, caption=caption[:1024] or None)
        elif file_type == "video_note":
            sent = bot.send_video_note(chat_id, file_id)
        else:
            send_temporary_message(chat_id, "Unsupported file type.")
            return

        delete_after_5_minutes(chat_id, sent.message_id)

    except Exception as exc:
        print("File sending error:", exc)
        send_temporary_message(chat_id, "Could not send the saved file.")


# ================= JOIN REQUEST RECEIVER =================

@bot.chat_join_request_handler()
def receive_join_request(request):
    try:
        if request.chat.id != CHANNEL_ID:
            return

        user_id = request.from_user.id

        with db_lock:
            db.execute("""
                INSERT OR REPLACE INTO join_requests
                (user_id, requested_at)
                VALUES (?, ?)
            """, (user_id, datetime.utcnow().isoformat()))

            pending = db.execute("""
                SELECT post_id FROM pending_downloads
                WHERE user_id = ?
            """, (user_id,)).fetchone()
            db.commit()

        print("Join request received from:", user_id)

        # Send only the post that this user requested.
        if pending:
            with db_lock:
                db.execute(
                    "DELETE FROM pending_downloads WHERE user_id=?",
                    (user_id,)
                )
                db.commit()
            send_post_file(user_id, pending[0])
        else:
            print("No pending post found for join requester:", user_id)

    except Exception as exc:
        print("Join request error:", exc)


# ================= ADMIN POST LIST =================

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
        title = (caption or "").strip() or "No caption"
        title = title.replace("\n", " ")[:55]
        lines.append(title if link_id else f"{title} (File not saved)")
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
                text, chat_id, message_id, reply_markup=keyboard
            )
            return
        except Exception:
            pass

    bot.send_message(chat_id, text, reply_markup=keyboard)


# ================= START =================

@bot.message_handler(commands=["start"])
def start(message):
    register_user(message.from_user.id)
    parts = message.text.split(maxsplit=1)

    if len(parts) > 1:
        payload = parts[1]

        if payload.startswith("post_"):
            try:
                post_id = int(payload.replace("post_", "", 1))
                with db_lock:
                    exists = db.execute(
                        "SELECT id FROM channel_posts WHERE id=?",
                        (post_id,)
                    ).fetchone()

                if not exists:
                    send_temporary_message(
                        message.chat.id, "This post is not available."
                    )
                    return

                save_pending_download(message.from_user.id, post_id)
                send_join_request_button(message.chat.id)

            except Exception as exc:
                print("Post start error:", exc)
                send_temporary_message(message.chat.id, "Invalid post.")
            return

        # OLD MOVIE LINK FEATURE
        if payload.startswith("movie_"):
            try:
                movie_id = int(payload.replace("movie_", "", 1))

                if not has_sent_join_request(message.from_user.id):
                    send_join_request_button(message.chat.id)
                    return

                with db_lock:
                    row = db.execute(
                        "SELECT file_id, file_type FROM movies WHERE id=?",
                        (movie_id,)
                    ).fetchone()

                if not row:
                    send_temporary_message(message.chat.id, "Movie not found.")
                    return

                file_id, file_type = row
                send_temporary_message(message.chat.id, NOTICE)

                if file_type == "video":
                    sent = bot.send_video(message.chat.id, file_id)
                else:
                    sent = bot.send_document(message.chat.id, file_id)

                delete_after_5_minutes(message.chat.id, sent.message_id)

            except Exception as exc:
                print("Movie error:", exc)
                send_temporary_message(
                    message.chat.id, "Could not send the movie."
                )
            return

    if is_admin(message.from_user.id):
        keyboard = InlineKeyboardMarkup()
        keyboard.add(
            InlineKeyboardButton(
                "Post List", callback_data="admin_post_list"
            )
        )
        send_temporary_message(
            message.chat.id, "Welcome Admin.", reply_markup=keyboard
        )
    else:
        send_temporary_message(message.chat.id, "Welcome")


# ================= ADMIN POST LIST BUTTON =================

@bot.callback_query_handler(func=lambda call: call.data == "admin_post_list")
def admin_post_list(call):
    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Admin only.")
        return
    bot.answer_callback_query(call.id)
    send_links_list(call.message.chat.id)


# ================= CANCEL =================

@bot.message_handler(commands=["cancel"])
def cancel(message):
    if not is_admin(message.from_user.id):
        return
    admin_steps.pop(message.from_user.id, None)
    send_temporary_message(message.chat.id, "Cancelled.")


# ================= ADMIN BROADCAST =================

@bot.message_handler(commands=["broadcast"])
def broadcast_start(message):
    if not is_admin(message.from_user.id):
        return

    admin_steps.setdefault(message.from_user.id, {})
    admin_steps[message.from_user.id]["broadcast_mode"] = True
    send_temporary_message(
        message.chat.id,
        "ಈಗ ಕಳುಹಿಸಬೇಕಾದ ಮೆಸೇಜ್, ಫೋಟೋ ಅಥವಾ ವಿಡಿಯೋ ಕಳುಹಿಸಿ.\n"
        "Send the text, photo or video you want to send to all bot users.\n"
        "ರದ್ದು ಮಾಡಲು /cancel ಕಳುಹಿಸಿ."
    )


@bot.message_handler(
    func=lambda m: (
        m.from_user.id == ADMIN_ID
        and admin_steps.get(ADMIN_ID, {}).get("broadcast_mode", False)
        and not (m.content_type == "text" and m.text.startswith("/"))
    ),
    content_types=[
        "text", "photo", "video", "document", "audio", "animation",
        "voice", "video_note", "sticker"
    ]
)
def broadcast_receive(message):
    broadcast_message(message)


# ================= RECEIVE PHOTO =================

@bot.message_handler(content_types=["photo"])
def receive_photo(message):
    if not is_admin(message.from_user.id):
        return

    admin_steps.setdefault(message.from_user.id, {})
    admin_steps[message.from_user.id]["pending_photo"] = {
        "file_id": message.photo[-1].file_id,
        "caption": message.caption or ""
    }


# ================= RECEIVE FILE =================

@bot.message_handler(
    content_types=[
        "document", "video", "audio", "animation",
        "voice", "video_note"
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


# ================= RECEIVE TEXT LINK =================

@bot.message_handler(
    content_types=["text"],
    func=lambda m: (
        m.from_user.id == ADMIN_ID and not m.text.startswith("/")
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


# ================= /CHANNEL =================

@bot.message_handler(commands=["channel"])
def channel_send(message):
    if not is_admin(message.from_user.id):
        return

    state = admin_steps.get(message.from_user.id, {})
    photo_data = state.get("pending_photo")

    if not photo_data:
        send_temporary_message(
            message.chat.id,
            "First send photo with caption, then /channel."
        )
        return

    try:
        with db_lock:
            cursor = db.execute("""
                INSERT INTO channel_posts (photo, caption)
                VALUES (?, ?)
            """, (photo_data["file_id"], photo_data["caption"]))
            post_id = cursor.lastrowid
            db.commit()

        bot_info = bot.get_me()
        bot_link = f"https://t.me/{bot_info.username}?start=post_{post_id}"

        # Channel post has only ONE button: DOWNLOAD.
        keyboard = InlineKeyboardMarkup()
        keyboard.add(
            InlineKeyboardButton("DOWNLOAD", url=bot_link)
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
        send_temporary_message(
            message.chat.id,
            "Channel post sent. Now send its file or link and /bot."
        )

    except Exception as exc:
        print("Channel post error:", exc)
        send_temporary_message(
            message.chat.id,
            "Could not post. Check bot admin permission and CHANNEL_ID."
        )


# ================= /BOT =================

@bot.message_handler(commands=["bot"])
def bot_save(message):
    if not is_admin(message.from_user.id):
        return

    state = admin_steps.get(message.from_user.id, {})
    item = state.get("pending_link")

    if not item:
        send_temporary_message(
            message.chat.id,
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
                send_temporary_message(
                    message.chat.id, "First send photo and /channel."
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
        send_temporary_message(
            message.chat.id, f"File saved successfully: {title}"
        )

    except Exception as exc:
        print("Save error:", exc)
        send_temporary_message(
            message.chat.id, "Could not save or connect the file."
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


# ================= /LINKS AND /AASS =================

@bot.message_handler(commands=["links", "aass"])
def links_command(message):
    if not is_admin(message.from_user.id):
        return
    send_links_list(message.chat.id)


# ================= DELETE SAVED FILE ONLY =================

@bot.callback_query_handler(
    func=lambda call: call.data.startswith("delete_post_")
)
def delete_post(call):
    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Admin only.")
        return

    try:
        post_id = int(call.data.replace("delete_post_", "", 1))

        with db_lock:
            row = db.execute("""
                SELECT link_id FROM channel_posts WHERE id=?
            """, (post_id,)).fetchone()

            if not row:
                bot.answer_callback_query(call.id, "Post not found.")
                return

            link_id = row[0]
            if link_id:
                db.execute("DELETE FROM saved_links WHERE id=?", (link_id,))

            # Keep the original channel post. Only disconnect its saved file.
            db.execute("""
                UPDATE channel_posts
                SET link_id = NULL
                WHERE id = ?
            """, (post_id,))
            db.commit()

        bot.answer_callback_query(
            call.id, "Saved file deleted. Channel post kept."
        )
        send_links_list(call.message.chat.id, call.message.message_id)

    except Exception as exc:
        print("Delete error:", exc)
        bot.answer_callback_query(call.id, "Could not delete saved file.")


# ================= RUN =================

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
        allowed_updates=[
            "message",
            "callback_query",
            "chat_join_request"
        ]
    )
