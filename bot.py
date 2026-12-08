import os
import sqlite3
import threading
import html
import time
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

bot = telebot.TeleBot(TOKEN, threaded=False)
app = Flask(__name__)

# ================= DATABASE =================

DB_PATH = os.getenv("DB_PATH", "movies.db")
db = sqlite3.connect(DB_PATH, check_same_thread=False)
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

    # Tracks users who have started the bot.
    db.execute("""
        CREATE TABLE IF NOT EXISTS bot_users (
            user_id INTEGER PRIMARY KEY,
            first_name TEXT,
            username TEXT,
            started_at TEXT
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS banned_users (
            user_id INTEGER PRIMARY KEY,
            banned_at TEXT NOT NULL
        )
    """)

    db.execute("""
        CREATE TABLE IF NOT EXISTS download_stats (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            item_type TEXT NOT NULL,
            item_id INTEGER NOT NULL,
            downloaded_at TEXT NOT NULL
        )
    """)

    # Stores which exact post/movie a user requested. This is essential:
    # when Telegram sends chat_join_request, the bot knows which file to deliver.
    db.execute("""
        CREATE TABLE IF NOT EXISTS pending_downloads (
            user_id INTEGER PRIMARY KEY,
            item_type TEXT NOT NULL,
            item_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            welcome_chat_id INTEGER,
            welcome_message_id INTEGER
        )
    """)

    # Upgrade an existing database created by an earlier version.
    pending_columns = [
        r[1] for r in db.execute("PRAGMA table_info(pending_downloads)").fetchall()
    ]
    if "welcome_chat_id" not in pending_columns:
        db.execute("ALTER TABLE pending_downloads ADD COLUMN welcome_chat_id INTEGER")
    if "welcome_message_id" not in pending_columns:
        db.execute("ALTER TABLE pending_downloads ADD COLUMN welcome_message_id INTEGER")

    columns = [r[1] for r in db.execute("PRAGMA table_info(channel_posts)").fetchall()]
    if "link_id" not in columns:
        db.execute("ALTER TABLE channel_posts ADD COLUMN link_id INTEGER")
    if "channel_message_id" not in columns:
        db.execute("ALTER TABLE channel_posts ADD COLUMN channel_message_id INTEGER")

    db.commit()

# ================= COMMON FUNCTIONS =================

def is_admin(user_id):
    return user_id == ADMIN_ID


def is_banned(user_id):
    with db_lock:
        return db.execute(
            "SELECT 1 FROM banned_users WHERE user_id=?", (user_id,)
        ).fetchone() is not None


def record_download(user_id, item_type, item_id):
    with db_lock:
        db.execute(
            "INSERT INTO download_stats (user_id, item_type, item_id, downloaded_at) VALUES (?, ?, ?, ?)",
            (user_id, item_type, item_id, datetime.utcnow().isoformat())
        )
        db.commit()


def delete_message(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception as exc:
        print("Delete message error:", exc)


def delete_after_5_minutes(chat_id, message_id):
    timer = threading.Timer(300, delete_message, args=(chat_id, message_id))
    timer.daemon = True
    timer.start()


NOTICE = (
    "⚡ 𝙋𝙡𝙚𝙖𝙨𝙚 𝙁𝙤𝙧𝙬𝙖𝙧𝙙 𝙄𝙩 📩\n"
    "⏳ 𝘿𝙚𝙡𝙚𝙩𝙚𝙨 𝙄𝙣 𝟱 𝙈𝙞𝙣𝙪𝙩𝙚𝙨!"
)


def has_sent_join_request(user_id):
    with db_lock:
        row = db.execute(
            "SELECT 1 FROM join_requests WHERE user_id=?", (user_id,)
        ).fetchone()
    return row is not None


def remember_pending_download(user_id, item_type, item_id):
    with db_lock:
        db.execute("""
            INSERT OR REPLACE INTO pending_downloads
            (user_id, item_type, item_id, created_at, welcome_chat_id, welcome_message_id)
            VALUES (?, ?, ?, ?, NULL, NULL)
        """, (user_id, item_type, item_id, datetime.utcnow().isoformat()))
        db.commit()


def save_welcome_message(user_id, chat_id, message_id):
    with db_lock:
        db.execute("""
            UPDATE pending_downloads
            SET welcome_chat_id=?, welcome_message_id=?
            WHERE user_id=?
        """, (chat_id, message_id, user_id))
        db.commit()


def send_join_request_button(chat_id, user):
    keyboard = InlineKeyboardMarkup()
    keyboard.add(InlineKeyboardButton(
        "⚡ 𝙁𝙄𝙍𝙎𝙏 𝙅𝙊𝙄𝙉 𝙍𝙀𝙌𝙐𝙀𝙎𝙏 👑",
        url=JOIN_REQUEST_LINK
    ))

    first_name = html.escape(user.first_name or "User")
    welcome = (
        f'⚡ 𝙃𝙞𝙞, <a href="tg://user?id={user.id}">{first_name}</a> '
        "𝙒𝙚𝙡𝙘𝙤𝙢𝙚 👑"
    )
    return bot.send_message(
        chat_id,
        welcome,
        reply_markup=keyboard,
        parse_mode="HTML",
        disable_web_page_preview=True
    )


def send_download_notice(chat_id):
    notice = bot.send_message(chat_id, NOTICE)
    delete_after_5_minutes(chat_id, notice.message_id)
    return notice


def send_saved_link(chat_id, link_id):
    with db_lock:
        row = db.execute("""
            SELECT file_type, file_id, text_content, caption, file_name
            FROM saved_links WHERE id=?
        """, (link_id,)).fetchone()

    if not row:
        bot.send_message(chat_id, "Saved file or link not found.")
        return None

    file_type, file_id, text_content, caption, file_name = row
    if file_type == "text":
        sent = bot.send_message(
            chat_id,
            text_content or "",
            disable_web_page_preview=True
        )
    elif file_type == "document":
        sent = bot.send_document(chat_id, file_id, caption=caption or None)
    elif file_type == "video":
        sent = bot.send_video(chat_id, file_id, caption=caption or None)
    elif file_type == "audio":
        sent = bot.send_audio(chat_id, file_id, caption=caption or None)
    elif file_type == "animation":
        sent = bot.send_animation(chat_id, file_id, caption=caption or None)
    elif file_type == "voice":
        sent = bot.send_voice(chat_id, file_id, caption=caption or None)
    elif file_type == "photo":
        sent = bot.send_photo(chat_id, file_id, caption=caption or None)
    elif file_type == "video_note":
        sent = bot.send_video_note(chat_id, file_id)
    else:
        bot.send_message(chat_id, "Unsupported file type.")
        return None

    delete_after_5_minutes(chat_id, sent.message_id)
    record_download(chat_id, "post", link_id)
    return sent


def send_movie(chat_id, movie_id):
    with db_lock:
        row = db.execute(
            "SELECT file_id, file_type FROM movies WHERE id=?", (movie_id,)
        ).fetchone()
    if not row:
        bot.send_message(chat_id, "Movie not found.")
        return None

    file_id, file_type = row
    if file_type == "video":
        sent = bot.send_video(chat_id, file_id)
    else:
        sent = bot.send_document(chat_id, file_id)
    delete_after_5_minutes(chat_id, sent.message_id)
    record_download(chat_id, "movie", movie_id)
    return sent


def deliver_pending_download(user_id, chat_id):
    with db_lock:
        row = db.execute(
            "SELECT item_type, item_id FROM pending_downloads WHERE user_id=?",
            (user_id,)
        ).fetchone()

    if not row:
        print("No pending download for join requester:", user_id)
        return

    item_type, item_id = row
    try:
        # Notice first, then the exact file/link attached to the requested post.
        send_download_notice(chat_id)
        if item_type == "post":
            with db_lock:
                post = db.execute(
                    "SELECT link_id FROM channel_posts WHERE id=?", (item_id,)
                ).fetchone()
            if not post or not post[0]:
                bot.send_message(chat_id, "File or link is not saved for this post yet.")
                return
            send_saved_link(chat_id, post[0])
        elif item_type == "movie":
            send_movie(chat_id, item_id)
        else:
            bot.send_message(chat_id, "Unsupported download request.")
    except Exception as exc:
        print("Pending download delivery error:", exc)
        try:
            bot.send_message(chat_id, "Could not send the saved file or link.")
        except Exception:
            pass
    finally:
        with db_lock:
            db.execute("DELETE FROM pending_downloads WHERE user_id=?", (user_id,))
            db.commit()

# ================= FLASK =================

@app.route("/")
def home():
    return "Movie Bot is running!"

# ================= JOIN REQUEST RECEIVER =================

@bot.chat_join_request_handler()
def receive_join_request(request):
    try:
        # Accept join requests from any channel where this bot is an admin
        # with permission to invite users. CHANNEL_ID is used only for posting.
        user_id = request.from_user.id
        # Save the user's first request permanently so the JOIN REQUEST button
        # is never shown to this user again.
        with db_lock:
            db.execute("""
                INSERT OR IGNORE INTO join_requests (user_id, requested_at)
                VALUES (?, ?)
            """, (user_id, datetime.utcnow().isoformat()))
            pending = db.execute("""
                SELECT welcome_chat_id, welcome_message_id
                FROM pending_downloads WHERE user_id=?
            """, (user_id,)).fetchone()
            db.commit()

        # Remove the welcome + FIRST JOIN REQUEST button immediately after
        # Telegram confirms that this user's join request was received.
        if pending and pending[0] and pending[1]:
            delete_message(pending[0], pending[1])

        print("Join request received from:", user_id)
        deliver_pending_download(user_id, user_id)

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
        text_value = "No channel posts."
        if message_id:
            try:
                bot.edit_message_text(text_value, chat_id, message_id)
                return
            except Exception:
                pass
        bot.send_message(chat_id, text_value)
        return

    keyboard = InlineKeyboardMarkup()
    lines = ["Your Channel Posts:"]
    for post_id, caption, link_id in rows:
        title = (caption or "").strip() or "No caption"
        title = title.replace("\n", " ")[:55]
        lines.append(title if link_id else f"{title} (File not saved)")
        keyboard.add(InlineKeyboardButton(
            f"Delete - {title[:35]}",
            callback_data=f"delete_post_{post_id}"
        ))

    text_value = "\n".join(lines)
    if message_id:
        try:
            bot.edit_message_text(
                text_value, chat_id, message_id, reply_markup=keyboard
            )
            return
        except Exception:
            pass
    bot.send_message(chat_id, text_value, reply_markup=keyboard)

# ================= BOT USER COUNT =================

@bot.message_handler(commands=["users"])
def users_command(message):
    if not is_admin(message.from_user.id):
        return

    with db_lock:
        total = db.execute("SELECT COUNT(*) FROM bot_users").fetchone()[0]

    bot.reply_to(message, f"Total Bot Users: {total}")


@bot.message_handler(commands=["stats"])
def stats_command(message):
    if not is_admin(message.from_user.id):
        return
    with db_lock:
        users = db.execute("SELECT COUNT(*) FROM bot_users").fetchone()[0]
        joins = db.execute("SELECT COUNT(*) FROM join_requests").fetchone()[0]
        posts = db.execute("SELECT COUNT(*) FROM channel_posts").fetchone()[0]
        saved = db.execute("SELECT COUNT(*) FROM saved_links").fetchone()[0]
        downloads = db.execute("SELECT COUNT(*) FROM download_stats").fetchone()[0]
        today = datetime.utcnow().date().isoformat()
        today_downloads = db.execute(
            "SELECT COUNT(*) FROM download_stats WHERE downloaded_at LIKE ?", (today + "%",)
        ).fetchone()[0]
        banned = db.execute("SELECT COUNT(*) FROM banned_users").fetchone()[0]
    bot.reply_to(message,
        "BOT STATISTICS\n"
        f"Users: {users}\nJoin requests: {joins}\n"
        f"Channel posts: {posts}\nSaved files/links: {saved}\n"
        f"Successful sends: {downloads}\nToday's sends (UTC): {today_downloads}\n"
        f"Blocked users: {banned}"
    )


@bot.message_handler(commands=["broadcast"])
def broadcast_command(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(message, "Use: /broadcast Your message")
        return
    broadcast_text = parts[1].strip()
    with db_lock:
        user_ids = [r[0] for r in db.execute("SELECT user_id FROM bot_users").fetchall()]
    sent_count = 0
    failed_count = 0
    for uid in user_ids:
        if is_banned(uid):
            continue
        try:
            bot.send_message(uid, broadcast_text, disable_web_page_preview=True)
            sent_count += 1
            time.sleep(0.05)  # stay below Telegram broadcast rate limits
        except Exception as exc:
            failed_count += 1
            print("Broadcast failed for", uid, exc)
    bot.reply_to(message, f"Broadcast finished. Sent: {sent_count}, Failed: {failed_count}")


@bot.message_handler(commands=["ban"])
def ban_command(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].strip().isdigit():
        bot.reply_to(message, "Use: /ban USER_ID")
        return
    uid = int(parts[1].strip())
    if uid == ADMIN_ID:
        bot.reply_to(message, "Admin cannot be blocked.")
        return
    with db_lock:
        db.execute("INSERT OR REPLACE INTO banned_users (user_id, banned_at) VALUES (?, ?)",
                   (uid, datetime.utcnow().isoformat()))
        db.commit()
    bot.reply_to(message, f"User {uid} blocked.")


@bot.message_handler(commands=["unban"])
def unban_command(message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2 or not parts[1].strip().isdigit():
        bot.reply_to(message, "Use: /unban USER_ID")
        return
    uid = int(parts[1].strip())
    with db_lock:
        db.execute("DELETE FROM banned_users WHERE user_id=?", (uid,))
        db.commit()
    bot.reply_to(message, f"User {uid} unblocked.")


@bot.message_handler(commands=["search"])
def search_command(message):
    if is_banned(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip():
        bot.reply_to(message, "Use: /search movie name")
        return
    term = parts[1].strip().lower()
    with db_lock:
        rows = db.execute(
            "SELECT id, caption, link_id FROM channel_posts ORDER BY id DESC"
        ).fetchall()
    matches = [(pid, cap or "Untitled post", link_id) for pid, cap, link_id in rows
               if term in (cap or "").lower() and link_id]
    if not matches:
        bot.reply_to(message, "No matching saved posts found.")
        return
    me = bot.get_me()
    keyboard = InlineKeyboardMarkup()
    for pid, caption, _link_id in matches[:20]:
        title = caption.replace("\n", " ")[:50]
        keyboard.add(InlineKeyboardButton(title, url=f"https://t.me/{me.username}?start=post_{pid}"))
    bot.send_message(message.chat.id, f"Search results: {len(matches)}", reply_markup=keyboard)


@bot.message_handler(commands=["top"])
def top_downloads_command(message):
    if not is_admin(message.from_user.id):
        return
    with db_lock:
        rows = db.execute("""
            SELECT p.id, p.caption, COUNT(d.id) AS total
            FROM channel_posts p
            LEFT JOIN download_stats d
              ON d.item_type='post' AND d.item_id=p.link_id
            GROUP BY p.id
            HAVING total > 0
            ORDER BY total DESC, p.id DESC
            LIMIT 10
        """).fetchall()
    if not rows:
        bot.reply_to(message, "No downloads recorded yet.")
        return
    lines = ["TOP 10 DOWNLOADED POSTS"]
    for index, (post_id, caption, total) in enumerate(rows, 1):
        title = (caption or "Untitled post").replace("\n", " ")[:45]
        lines.append(f"{index}. {title} — {total}")
    bot.reply_to(message, "\n".join(lines))


@bot.message_handler(commands=["help"])
def help_command(message):
    if is_admin(message.from_user.id):
        help_text = (
            "ADMIN COMMANDS\n/users - Total users\n/stats - Bot statistics\n"
            "/broadcast MESSAGE - Message all users\n/ban USER_ID - Block user\n"
            "/unban USER_ID - Unblock user\n/links - Saved post list\n"
            "/search WORD - Search saved posts\n/top - Top 10 downloads\n"
            "/channel - Publish photo\n"
            "/bot - Save file/link to latest post\n/cancel - Cancel pending item"
        )
    else:
        help_text = "Use /search movie name to find saved posts."
    bot.reply_to(message, help_text)


# ================= START =================

@bot.message_handler(commands=["start"])
def start(message):
    # Save/update every user who starts the bot.
    user = message.from_user
    if is_banned(user.id):
        bot.send_message(message.chat.id, "You are blocked from using this bot.")
        return
    with db_lock:
        db.execute("""
            INSERT INTO bot_users (user_id, first_name, username, started_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                first_name=excluded.first_name,
                username=excluded.username
        """, (
            user.id,
            user.first_name or "",
            user.username or "",
            datetime.utcnow().isoformat()
        ))
        db.commit()
    parts = message.text.split(maxsplit=1)
    if len(parts) > 1:
        payload = parts[1]

        if payload.startswith("post_"):
            try:
                post_id = int(payload.replace("post_", "", 1))
                with db_lock:
                    exists = db.execute(
                        "SELECT 1 FROM channel_posts WHERE id=?", (post_id,)
                    ).fetchone()
                if not exists:
                    bot.send_message(message.chat.id, "Post not found.")
                    return

                if has_sent_join_request(message.from_user.id):
                    send_download_notice(message.chat.id)
                    with db_lock:
                        post = db.execute(
                            "SELECT link_id FROM channel_posts WHERE id=?", (post_id,)
                        ).fetchone()
                    if post and post[0]:
                        send_saved_link(message.chat.id, post[0])
                    else:
                        bot.send_message(message.chat.id, "File or link is not saved yet.")
                else:
                    remember_pending_download(message.from_user.id, "post", post_id)
                    welcome = send_join_request_button(message.chat.id, message.from_user)
                    save_welcome_message(message.from_user.id, message.chat.id, welcome.message_id)
            except Exception as exc:
                print("Post start error:", exc)
                bot.send_message(message.chat.id, "Invalid post link.")
            return

        # Existing movie_<id> deep-link feature is preserved.
        if payload.startswith("movie_"):
            try:
                movie_id = int(payload.replace("movie_", "", 1))
                with db_lock:
                    exists = db.execute(
                        "SELECT 1 FROM movies WHERE id=?", (movie_id,)
                    ).fetchone()
                if not exists:
                    bot.send_message(message.chat.id, "Movie not found.")
                    return
                if has_sent_join_request(message.from_user.id):
                    send_download_notice(message.chat.id)
                    send_movie(message.chat.id, movie_id)
                else:
                    remember_pending_download(message.from_user.id, "movie", movie_id)
                    welcome = send_join_request_button(message.chat.id, message.from_user)
                    save_welcome_message(message.from_user.id, message.chat.id, welcome.message_id)
            except Exception as exc:
                print("Movie start error:", exc)
                bot.send_message(message.chat.id, "Invalid movie link.")
            return

    if is_admin(message.from_user.id):
        keyboard = InlineKeyboardMarkup()
        keyboard.add(InlineKeyboardButton("Post List", callback_data="admin_post_list"))
        bot.send_message(message.chat.id, "Welcome Admin.", reply_markup=keyboard)
    else:
        bot.send_message(message.chat.id, "Welcome")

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
    bot.reply_to(message, "Cancelled.")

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

@bot.message_handler(content_types=[
    "document", "video", "audio", "animation", "voice", "video_note"
])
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
    func=lambda m: m.from_user.id == ADMIN_ID and not (m.text or "").startswith("/")
)
def receive_text(message):
    admin_steps.setdefault(message.from_user.id, {})
    admin_steps[message.from_user.id]["pending_link"] = {
        "file_type": "text",
        "file_id": None,
        "text_content": (message.text or "").strip(),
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
        bot.reply_to(message, "First send photo with caption, then /channel.")
        return

    try:
        with db_lock:
            cursor = db.execute(
                "INSERT INTO channel_posts (photo, caption) VALUES (?, ?)",
                (photo_data["file_id"], photo_data["caption"])
            )
            post_id = cursor.lastrowid
            db.commit()

        bot_info = bot.get_me()
        bot_link = f"https://t.me/{bot_info.username}?start=post_{post_id}"
        keyboard = InlineKeyboardMarkup()
        keyboard.add(InlineKeyboardButton("DOWNLOAD", url=bot_link))

        sent = bot.send_photo(
            CHANNEL_ID,
            photo_data["file_id"],
            caption=photo_data["caption"],
            reply_markup=keyboard
        )

        with db_lock:
            db.execute(
                "UPDATE channel_posts SET channel_message_id=? WHERE id=?",
                (sent.message_id, post_id)
            )
            db.commit()

        state.pop("pending_photo", None)
        bot.reply_to(message, "Channel post sent. Now send its link file and /bot.")

    except Exception as exc:
        print("Channel post error:", exc)
        bot.reply_to(message, "Could not post. Check bot admin permission and CHANNEL_ID.")

# ================= /BOT =================

@bot.message_handler(commands=["bot"])
def bot_save(message):
    if not is_admin(message.from_user.id):
        return
    state = admin_steps.get(message.from_user.id, {})
    item = state.get("pending_link")
    if not item:
        bot.reply_to(message, "First send the link file or link text, then /bot.")
        return

    try:
        with db_lock:
            post = db.execute("""
                SELECT id FROM channel_posts
                WHERE link_id IS NULL
                ORDER BY id DESC LIMIT 1
            """).fetchone()
            if not post:
                bot.reply_to(message, "First send photo and /channel.")
                return

            cursor = db.execute("""
                INSERT INTO saved_links
                (file_type, file_id, text_content, caption, file_name, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                item["file_type"], item["file_id"], item["text_content"],
                item["caption"], item["file_name"], datetime.utcnow().isoformat()
            ))
            link_id = cursor.lastrowid
            db.execute(
                "UPDATE channel_posts SET link_id=? WHERE id=?",
                (link_id, post[0])
            )
            db.commit()

        state.pop("pending_link", None)
        title = get_post_title(post[0])
        bot.reply_to(message, f"File saved successfully: {title}")
    except Exception as exc:
        print("Save error:", exc)
        bot.reply_to(message, "Could not save or connect the file.")


def get_post_title(post_id):
    with db_lock:
        row = db.execute(
            "SELECT caption FROM channel_posts WHERE id=?", (post_id,)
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

@bot.callback_query_handler(func=lambda call: call.data.startswith("delete_post_"))
def delete_post(call):
    if not is_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "Admin only.")
        return
    try:
        post_id = int(call.data.replace("delete_post_", "", 1))
        with db_lock:
            row = db.execute(
                "SELECT link_id FROM channel_posts WHERE id=?", (post_id,)
            ).fetchone()
            if not row:
                bot.answer_callback_query(call.id, "Post not found.")
                return
            link_id = row[0]
            if link_id:
                db.execute("DELETE FROM saved_links WHERE id=?", (link_id,))
            # Keep the channel post; disconnect only its saved file/link.
            db.execute(
                "UPDATE channel_posts SET link_id=NULL WHERE id=?", (post_id,)
            )
            db.commit()

        bot.answer_callback_query(call.id, "Saved file deleted. Channel post kept.")
        send_links_list(call.message.chat.id, call.message.message_id)
    except Exception as exc:
        print("Delete error:", exc)
        bot.answer_callback_query(call.id, "Could not delete saved file.")

# ================= RUN =================

if __name__ == "__main__":
    threading.Thread(
        target=lambda: app.run(
            host="0.0.0.0",
            port=int(os.getenv("PORT", "10000")),
            use_reloader=False
        ),
        daemon=True
    ).start()

    bot.infinity_polling(
        skip_pending=True,
        allowed_updates=["message", "callback_query", "chat_join_request"]
    )
