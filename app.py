import os, json, hmac, hashlib, urllib.parse, sqlite3, threading
from datetime import datetime, timezone
from flask import Flask, request, jsonify, send_from_directory, abort
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from telegram.ext import Application, CommandHandler, ContextTypes

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
PUBLIC_URL = os.getenv("PUBLIC_URL", "").rstrip("/")
DB_PATH = os.getenv("DB_PATH", "data.db")

if not BOT_TOKEN:
    raise RuntimeError("Set BOT_TOKEN in environment variables before starting.")

app = Flask(__name__, static_folder="static")
bot_app = Application.builder().token(BOT_TOKEN).build()

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS profiles(
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL,
            name TEXT NOT NULL, username TEXT NOT NULL, avatar TEXT NOT NULL,
            created_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS channels(
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id TEXT NOT NULL,
            profile_id INTEGER, title TEXT NOT NULL, description TEXT DEFAULT '',
            avatar TEXT DEFAULT '📣', members INTEGER DEFAULT 0,
            created_at TEXT NOT NULL)""")
        c.execute("""CREATE TABLE IF NOT EXISTS posts(
            id INTEGER PRIMARY KEY AUTOINCREMENT, channel_id INTEGER NOT NULL,
            text TEXT NOT NULL, created_at TEXT NOT NULL)""")

def verify_init_data(init_data):
    if not init_data:
        return None
    try:
        vals = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
        received_hash = vals.pop("hash", None)
        if not received_hash:
            return None
        check_string = "\n".join(f"{k}={v}" for k, v in sorted(vals.items()))
        secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calculated = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated, received_hash):
            return None
        user = json.loads(vals.get("user", "{}"))
        return user if user.get("id") else None
    except Exception:
        return None

def current_user():
    data = request.headers.get("X-Telegram-Init-Data", "")
    user = verify_init_data(data)
    if not user:
        abort(401, "Открой приложение через Telegram-бота.")
    return str(user["id"]), user

def now():
    return datetime.now(timezone.utc).isoformat()

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not PUBLIC_URL.startswith("https://"):
        await update.message.reply_text(
            "Приложение ещё не опубликовано. Добавь HTTPS-ссылку в переменную PUBLIC_URL и перезапусти проект."
        )
        return
    keyboard = [[InlineKeyboardButton("Открыть Awe Telegram", web_app=WebAppInfo(url=PUBLIC_URL))]]
    await update.message.reply_text(
        "Добро пожаловать! Это твоя виртуальная Telegram-платформа. "
        "Создавай профили и каналы, а участников используй как вымышленных персонажей.",
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

bot_app.add_handler(CommandHandler("start", start))

@app.get("/")
def index():
    return send_from_directory("static", "index.html")

@app.get("/health")
def health():
    return {"ok": True}

@app.get("/api/data")
def get_data():
    owner, user = current_user()
    with db() as c:
        profiles = [dict(x) for x in c.execute(
            "SELECT id,name,username,avatar FROM profiles WHERE owner_id=? ORDER BY id DESC", (owner,))]
        channels = [dict(x) for x in c.execute(
            "SELECT id,profile_id,title,description,avatar,members FROM channels WHERE owner_id=? ORDER BY id DESC", (owner,))]
    return jsonify({"user": {"first_name": user.get("first_name", "Пользователь")}, "profiles": profiles, "channels": channels})

@app.post("/api/profiles")
def create_profile():
    owner, _ = current_user()
    body = request.get_json(force=True)
    name = str(body.get("name", "")).strip()[:40]
    username = str(body.get("username", "")).strip().lstrip("@")[:32]
    avatar = str(body.get("avatar", "🙂"))[:300]
    if not name or not username:
        return jsonify(error="Укажи имя и ник."), 400
    with db() as c:
        cur = c.execute("INSERT INTO profiles(owner_id,name,username,avatar,created_at) VALUES(?,?,?,?,?)",
                        (owner,name,username,avatar,now()))
        pid = cur.lastrowid
    return jsonify(id=pid, name=name, username=username, avatar=avatar)

@app.post("/api/channels")
def create_channel():
    owner, _ = current_user()
    body = request.get_json(force=True)
    title = str(body.get("title", "")).strip()[:70]
    description = str(body.get("description", "")).strip()[:300]
    avatar = str(body.get("avatar", "📣"))[:300]
    profile_id = body.get("profile_id")
    try:
        profile_id = int(profile_id) if profile_id else None
    except Exception:
        profile_id = None
    if not title:
        return jsonify(error="Введи название канала."), 400
    with db() as c:
        if profile_id and not c.execute("SELECT id FROM profiles WHERE id=? AND owner_id=?", (profile_id,owner)).fetchone():
            return jsonify(error="Профиль не найден."), 404
        cur = c.execute("""INSERT INTO channels(owner_id,profile_id,title,description,avatar,members,created_at)
                           VALUES(?,?,?,?,?,0,?)""", (owner,profile_id,title,description,avatar,now()))
        cid = cur.lastrowid
    return jsonify(id=cid, title=title, description=description, avatar=avatar, members=0)

@app.post("/api/channels/<int:channel_id>/members")
def add_demo_members(channel_id):
    owner, _ = current_user()
    body = request.get_json(force=True)
    count = max(0, min(int(body.get("count", 0)), 100000))
    with db() as c:
        row = c.execute("SELECT id,members FROM channels WHERE id=? AND owner_id=?", (channel_id,owner)).fetchone()
        if not row:
            return jsonify(error="Канал не найден."), 404
        # This is explicitly a fictional/demo counter, not real Telegram subscribers.
        total = min(1000000, row["members"] + count)
        c.execute("UPDATE channels SET members=? WHERE id=?", (total,channel_id))
    return jsonify(members=total)

@app.get("/api/channels/<int:channel_id>/posts")
def get_posts(channel_id):
    owner, _ = current_user()
    with db() as c:
        ch = c.execute("SELECT id FROM channels WHERE id=? AND owner_id=?", (channel_id,owner)).fetchone()
        if not ch: return jsonify(error="Канал не найден."), 404
        posts = [dict(x) for x in c.execute("SELECT id,text,created_at FROM posts WHERE channel_id=? ORDER BY id DESC", (channel_id,))]
    return jsonify(posts=posts)

@app.post("/api/channels/<int:channel_id>/posts")
def add_post(channel_id):
    owner, _ = current_user()
    body = request.get_json(force=True)
    text = str(body.get("text", "")).strip()[:2000]
    if not text: return jsonify(error="Напиши текст публикации."), 400
    with db() as c:
        ch = c.execute("SELECT id FROM channels WHERE id=? AND owner_id=?", (channel_id,owner)).fetchone()
        if not ch: return jsonify(error="Канал не найден."), 404
        cur = c.execute("INSERT INTO posts(channel_id,text,created_at) VALUES(?,?,?)", (channel_id,text,now()))
    return jsonify(id=cur.lastrowid,text=text)

def run_bot():
    bot_app.run_polling(drop_pending_updates=True, stop_signals=None)

if __name__ == "__main__":
    init_db()
    threading.Thread(target=run_bot, daemon=True).start()
    port = int(os.getenv("PORT", "8080"))
    app.run(host="0.0.0.0", port=port)
