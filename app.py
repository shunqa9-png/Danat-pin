import os
import json
import sqlite3
import threading
import time
import urllib.request
import urllib.parse
from datetime import datetime
from flask import Flask, request, jsonify, send_from_directory, Response

# =========================================================
# SOZLAMALAR (RENDER ENVIRONMENT VARIABLES)
# =========================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "7651404790"))
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip()
DB_PATH = os.getenv("DB_PATH", "danat_pin.db")
UPLOAD_DIR = "uploads"

os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__, static_folder=".", static_url_path="")

# =========================================================
# SQLITE BAZA
# =========================================================
DB_LOCK = threading.Lock()


def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with DB_LOCK:
        conn = get_db()
        cur = conn.cursor()

        cur.execute("""
            CREATE TABLE IF NOT EXISTS state_data (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                username TEXT DEFAULT '@x7fan',
                full_name TEXT DEFAULT 'zohir',
                balance INTEGER DEFAULT 0,
                donated_total INTEGER DEFAULT 0,
                invited_count INTEGER DEFAULT 0,
                referral_earned INTEGER DEFAULT 0
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                game TEXT NOT NULL,
                pack TEXT NOT NULL,
                amount INTEGER NOT NULL,
                player_id TEXT NOT NULL,
                player_nick TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
        """)

        cur.execute("""
            CREATE TABLE IF NOT EXISTS topups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                method TEXT NOT NULL,
                amount INTEGER NOT NULL,
                receipt_path TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
        """)

        default_config = {
            "music_url": "",
            "music_title": "",
            "card_number": "8600 1204 5589 7710",
            "card_holder": "Zohir Q",
            "card_img": "",
            "atm_img": "",
            "p2p_enabled": False,
            "p2p_card": "8600 1204 5589 7710",
            "p2p_holder": "Zohir Q",
            "banners": [
                {"title": "1-BANNER", "sub": "To'ldirish uchun bosing", "img": ""},
                {"title": "2-BANNER", "sub": "24/7 tezkor xizmat", "img": ""},
                {"title": "3-BANNER", "sub": "Karta va Bankomat", "img": ""},
            ],
            "games": [],
        }

        cur.execute(
            "INSERT OR IGNORE INTO state_data (key, value) VALUES (?, ?)",
            ("config", json.dumps(default_config, ensure_ascii=False)),
        )
        cur.execute(
            "INSERT OR IGNORE INTO users (user_id, username, full_name, balance) VALUES (?, ?, ?, ?)",
            ("7651404790", "@x7fan", "zohir", 0),
        )
        conn.commit()
        conn.close()


def load_config() -> dict:
    with DB_LOCK:
        conn = get_db()
        row = conn.execute("SELECT value FROM state_data WHERE key='config'").fetchone()
        conn.close()
    if not row:
        return {}
    return json.loads(row["value"])


def save_config(cfg: dict):
    with DB_LOCK:
        conn = get_db()
        conn.execute(
            "INSERT OR REPLACE INTO state_data (key, value) VALUES (?, ?)",
            ("config", json.dumps(cfg, ensure_ascii=False)),
        )
        conn.commit()
        conn.close()


def get_or_create_user(user_id: str, username: str = "@x7fan", full_name: str = "zohir") -> dict:
    uid = str(user_id or "7651404790")
    with DB_LOCK:
        conn = get_db()
        row = conn.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO users (user_id, username, full_name, balance) VALUES (?, ?, ?, 0)",
                (uid, username, full_name),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE user_id=?", (uid,)).fetchone()
        conn.close()
    return dict(row)


# =========================================================
# TELEGRAM HTTP API YORDAMCHI FUNKSIYALARI
# =========================================================
def tg_call(method: str, payload: dict = None):
    if not BOT_TOKEN:
        return None
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"
    data = json.dumps(payload or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def tg_send_message(chat_id, text: str, reply_markup: dict = None, parse_mode: str = None):
    body = {"chat_id": chat_id, "text": text}
    if reply_markup:
        body["reply_markup"] = reply_markup
    if parse_mode:
        body["parse_mode"] = parse_mode
    return tg_call("sendMessage", body)


def tg_send_photo(chat_id, photo_path: str, caption: str = "", reply_markup: dict = None):
    if not BOT_TOKEN:
        return None
    boundary = "----DanatPinBoundary7651404790"
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
    parts = []

    def add_field(name, value):
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
        )

    add_field("chat_id", str(chat_id))
    if caption:
        add_field("caption", caption)
    if reply_markup:
        add_field("reply_markup", json.dumps(reply_markup, ensure_ascii=False))

    filename = os.path.basename(photo_path)
    with open(photo_path, "rb") as f:
        file_bytes = f.read()

    header = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"{filename}\"\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8")
    parts.append(header + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def tg_download_file(file_id: str, dest_path: str) -> bool:
    info = tg_call("getFile", {"file_id": file_id})
    if not info or not info.get("ok"):
        return False
    file_path = info["result"].get("file_path")
    if not file_path:
        return False
    dl_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_path}"
    try:
        with urllib.request.urlopen(dl_url, timeout=20) as resp:
            with open(dest_path, "wb") as out:
                out.write(resp.read())
        return True
    except Exception:
        return False


# =========================================================
# WEB ROUTES & API
# =========================================================
@app.route("/")
def index():
    with open("index.html", "r", encoding="utf-8") as f:
        return Response(f.read(), mimetype="text/html; charset=utf-8")


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/api/state")
def api_state():
    uid = request.args.get("user_id", "7651404790")
    cfg = load_config()
    user = get_or_create_user(uid)

    with DB_LOCK:
        conn = get_db()
        rows = conn.execute(
            "SELECT game, pack, amount, player_id, player_nick, created_at FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 50",
            (str(uid),),
        ).fetchall()
        conn.close()

    orders_list = [
        {
            "game": r["game"],
            "pack": r["pack"],
            "amount": r["amount"],
            "playerId": r["player_id"],
            "nick": r["player_nick"],
            "time": r["created_at"],
        }
        for r in rows
    ]
    return jsonify({"config": cfg, "user": user, "orders": orders_list})


@app.route("/api/order", methods=["POST"])
def api_order():
    data = request.get_json(force=True) or {}
    uid = str(data.get("user_id", "7651404790"))
    amount = int(data.get("amount", 0))
    if amount <= 0:
        return jsonify({"detail": "Noto'g'ri summa"}), 400

    user = get_or_create_user(uid)
    if user["balance"] < amount:
        return jsonify({"detail": "Balans yetarli emas"}), 400

    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    with DB_LOCK:
        conn = get_db()
        conn.execute(
            "UPDATE users SET balance = balance - ?, donated_total = donated_total + ? WHERE user_id=?",
            (amount, amount, uid),
        )
        conn.execute(
            "INSERT INTO orders (user_id, game, pack, amount, player_id, player_nick, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                uid,
                str(data.get("game", "")),
                str(data.get("pack", "")),
                amount,
                str(data.get("player_id", "")),
                str(data.get("player_nick", "")),
                now_str,
            ),
        )
        conn.commit()
        conn.close()
    return jsonify({"ok": True})


@app.route("/api/topup/card", methods=["POST"])
def api_topup_card():
    data = request.get_json(force=True) or {}
    uid = str(data.get("user_id", "7651404790"))
    amount = int(data.get("amount", 0))
    method = str(data.get("method", "card"))
    if amount < 1000:
        return jsonify({"detail": "Minimal summa 1 000 so'm"}), 400

    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    with DB_LOCK:
        conn = get_db()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO topups (user_id, method, amount, status, created_at) VALUES (?, ?, ?, 'pending', ?)",
            (uid, method, amount, now_str),
        )
        topup_id = cur.lastrowid
        conn.commit()
        conn.close()

    kb = {
        "inline_keyboard": [
            [
                {"text": "✅ Tasdiqlash", "callback_data": f"approve_topup:{topup_id}"},
                {"text": "❌ Rad etish", "callback_data": f"reject_topup:{topup_id}"},
            ]
        ]
    }
    tg_send_message(
        ADMIN_ID,
        f"💳 Yangi to'lov so'rovi #{topup_id}\n👤 User ID: {uid}\n💰 Summa: {amount:,} so'm\n📌 Usul: {method.upper()}",
        reply_markup=kb,
    )
    return jsonify({"ok": True, "topup_id": topup_id})


@app.route("/api/topup/atm", methods=["POST"])
def api_topup_atm():
    uid = str(request.form.get("user_id", "7651404790"))
    amount = int(request.form.get("amount", 0))
    receipt = request.files.get("receipt")
    if amount < 1000 or not receipt:
        return jsonify({"detail": "Ma'lumot to'liq emas"}), 400

    ext = os.path.splitext(receipt.filename or "chek.jpg")[1] or ".jpg"
    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    with DB_LOCK:
        conn = get_db()
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO topups (user_id, method, amount, status, created_at) VALUES (?, 'atm', ?, 'pending', ?)",
            (uid, amount, now_str),
        )
        topup_id = cur.lastrowid
        file_path = os.path.join(UPLOAD_DIR, f"receipt_{topup_id}{ext}")
        receipt.save(file_path)
        cur.execute("UPDATE topups SET receipt_path=? WHERE id=?", (file_path, topup_id))
        conn.commit()
        conn.close()

    kb = {
        "inline_keyboard": [
            [
                {"text": "✅ Tasdiqlash", "callback_data": f"approve_topup:{topup_id}"},
                {"text": "❌ Rad etish", "callback_data": f"reject_topup:{topup_id}"},
            ]
        ]
    }
    tg_send_photo(
        ADMIN_ID,
        file_path,
        caption=f"🏧 Bankomat cheki #{topup_id}\n👤 User ID: {uid}\n💰 Summa: {amount:,} so'm",
        reply_markup=kb,
    )
    return jsonify({"ok": True, "topup_id": topup_id})


# =========================================================
# TELEGRAM BOT POLLING (/admin FAQAT 7651404790 UCHUN)
# =========================================================
ADMIN_STATES = {}


def admin_kb():
    cfg = load_config()
    p2p_txt = "🔄 P2P: YOQILGAN" if cfg.get("p2p_enabled") else "🔄 P2P: O'CHIQ"
    return {
        "inline_keyboard": [
            [{"text": "🎵 Musiqa qo'yish", "callback_data": "adm:music"}],
            [
                {"text": "🖼 1-Banner rasm", "callback_data": "adm:bimg:0"},
                {"text": "🖼 2-Banner rasm", "callback_data": "adm:bimg:1"},
                {"text": "🖼 3-Banner rasm", "callback_data": "adm:bimg:2"},
            ],
            [
                {"text": "💳 Karta rasmi", "callback_data": "adm:card_img"},
                {"text": "🏧 Bankomat rasmi", "callback_data": "adm:atm_img"},
            ],
            [{"text": "🔢 Karta raqami (Zohir Q)", "callback_data": "adm:card_num"}],
            [
                {"text": p2p_txt, "callback_data": "adm:toggle_p2p"},
                {"text": "💳 P2P karta", "callback_data": "adm:p2p_card"},
            ],
            [{"text": "🎮 O'yin + Valyuta qo'shish", "callback_data": "adm:add_game"}],
            [{"text": "🖼 O'yin rasmi", "callback_data": "adm:game_img"}],
            [{"text": "💎 Valyuta rasmi", "callback_data": "adm:curr_img"}],
        ]
    }


def process_callback(cq):
    cq_id = cq["id"]
    from_id = int(cq["from"]["id"])
    data = cq.get("data", "")

    if data.startswith("approve_topup:") or data.startswith("reject_topup:"):
        if from_id != ADMIN_ID:
            tg_call("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Ruxsat yo'q", "show_alert": True})
            return
        action, tid_str = data.split(":")
        tid = int(tid_str)
        with DB_LOCK:
            conn = get_db()
            row = conn.execute("SELECT * FROM topups WHERE id=?", (tid,)).fetchone()
            if row and row["status"] == "pending":
                if action == "approve_topup":
                    conn.execute("UPDATE topups SET status='approved' WHERE id=?", (tid,))
                    conn.execute(
                        "UPDATE users SET balance = balance + ? WHERE user_id=?",
                        (row["amount"], row["user_id"]),
                    )
                else:
                    conn.execute("UPDATE topups SET status='rejected' WHERE id=?", (tid,))
                conn.commit()
            conn.close()
        msg_txt = "✅ Tasdiqlandi va balansga o'tkazildi!" if action == "approve_topup" else "❌ Rad etildi"
        tg_call("answerCallbackQuery", {"callback_query_id": cq_id, "text": msg_txt, "show_alert": True})
        return

    if from_id != ADMIN_ID:
        tg_call("answerCallbackQuery", {"callback_query_id": cq_id, "text": "Ruxsat yo'q", "show_alert": True})
        return

    parts = data.split(":")
    act = parts[1] if len(parts) > 1 else ""

    if act == "music":
        ADMIN_STATES[from_id] = {"step": "music"}
        tg_send_message(from_id, "🎵 Musiqa (audio/MP3) yuboring:")
    elif act == "bimg":
        idx = int(parts[2])
        ADMIN_STATES[from_id] = {"step": "bimg", "idx": idx}
        tg_send_message(from_id, f"🖼 {idx + 1}-banner uchun rasm yuboring:")
    elif act == "card_img":
        ADMIN_STATES[from_id] = {"step": "card_img"}
        tg_send_message(from_id, "💳 Karta rasmini yuboring:")
    elif act == "atm_img":
        ADMIN_STATES[from_id] = {"step": "atm_img"}
        tg_send_message(from_id, "🏧 Bankomat rasmini yuboring:")
    elif act == "card_num":
        ADMIN_STATES[from_id] = {"step": "card_num"}
        tg_send_message(from_id, "🔢 Karta raqamini yozing:")
    elif act == "toggle_p2p":
        cfg = load_config()
        cfg["p2p_enabled"] = not bool(cfg.get("p2p_enabled"))
        save_config(cfg)
        tg_send_message(from_id, "⚙️ P2P holati yangilandi:", reply_markup=admin_kb())
    elif act == "p2p_card":
        ADMIN_STATES[from_id] = {"step": "p2p_card"}
        tg_send_message(from_id, "💳 P2P karta raqamini yozing:")
    elif act == "add_game":
        ADMIN_STATES[from_id] = {"step": "add_game"}
        tg_send_message(from_id, "🎮 Format: O'yin Nomi | Valyuta | 60 dona narxi\nMasalan: PUBG MOBILE | UC | 12000")
    elif act == "game_img":
        ADMIN_STATES[from_id] = {"step": "game_img"}
        tg_send_message(from_id, "🖼 O'yin rasmini yuboring (caption ga o'yin nomini yozing):")
    elif act == "curr_img":
        ADMIN_STATES[from_id] = {"step": "curr_img"}
        tg_send_message(from_id, "💎 Valyuta rasmini yuboring (caption ga valyuta nomini yozing):")

    tg_call("answerCallbackQuery", {"callback_query_id": cq_id})


def process_message(msg):
    chat_id = msg["chat"]["id"]
    from_user = msg.get("from", {})
    uid = int(from_user.get("id", 0))
    uname = f"@{from_user['username']}" if from_user.get("username") else "@x7fan"
    fname = from_user.get("first_name") or "zohir"
    get_or_create_user(str(uid), uname, fname)

    text = (msg.get("text") or "").strip()

    if text.startswith("/start"):
        parts = text.split()
        if len(parts) > 1 and parts[1].startswith("ref_"):
            inviter_id = parts[1].replace("ref_", "").strip()
            if inviter_id and inviter_id != str(uid):
                with DB_LOCK:
                    conn = get_db()
                    conn.execute(
                        "UPDATE users SET balance = balance + 300, invited_count = invited_count + 1, referral_earned = referral_earned + 300 WHERE user_id=?",
                        (inviter_id,),
                    )
                    conn.commit()
                    conn.close()
        kb = None
        if WEBAPP_URL:
            kb = {"inline_keyboard": [[{"text": "🚀 Danat Pin ilovasini ochish", "web_app": {"url": WEBAPP_URL}}]]}
        tg_send_message(chat_id, "Xush kelibsiz! Danat Pin ilovasini ochish:", reply_markup=kb)
        return

    if text == "/admin":
        if uid != ADMIN_ID:
            return
        ADMIN_STATES.pop(uid, None)
        tg_send_message(uid, "⚙️ ADMIN PANEL (7651404790)", reply_markup=admin_kb())
        return

    if uid == ADMIN_ID and uid in ADMIN_STATES:
        st = ADMIN_STATES[uid]
        step = st.get("step")
        cfg = load_config()

        if step == "music":
            audio_obj = msg.get("audio") or msg.get("voice") or msg.get("document")
            if audio_obj and audio_obj.get("file_id"):
                dest = os.path.join(UPLOAD_DIR, f"music_{audio_obj['file_unique_id']}.mp3")
                if tg_download_file(audio_obj["file_id"], dest):
                    cfg["music_url"] = "/" + dest.replace("\\", "/")
                    save_config(cfg)
                    ADMIN_STATES.pop(uid, None)
                    tg_send_message(uid, "✅ Musiqa saqlandi!", reply_markup=admin_kb())
                    return

        elif step in ("bimg", "card_img", "atm_img", "game_img", "curr_img"):
            photos = msg.get("photo") or []
            if photos:
                p = photos[-1]
                dest = os.path.join(UPLOAD_DIR, f"{step}_{p['file_unique_id']}.jpg")
                if tg_download_file(p["file_id"], dest):
                    url = "/" + dest.replace("\\", "/")
                    cap = (msg.get("caption") or "").strip().upper()
                    if step == "bimg":
                        idx = st.get("idx", 0)
                        cfg["banners"][idx]["img"] = url
                        if cap:
                            cfg["banners"][idx]["title"] = cap
                    elif step == "card_img":
                        cfg["card_img"] = url
                    elif step == "atm_img":
                        cfg["atm_img"] = url
                    elif step == "game_img" and cfg["games"]:
                        for g in cfg["games"]:
                            if not cap or g["name"] == cap:
                                g["gameImg"] = url
                                if cap:
                                    break
                    elif step == "curr_img" and cfg["games"]:
                        for g in cfg["games"]:
                            if not cap or g["badge"] == cap:
                                g["currImg"] = url
                    save_config(cfg)
                    ADMIN_STATES.pop(uid, None)
                    tg_send_message(uid, "✅ Rasm saqlandi!", reply_markup=admin_kb())
                    return

        elif step == "card_num" and text:
            cfg["card_number"] = text
            cfg["card_holder"] = "Zohir Q"
            save_config(cfg)
            ADMIN_STATES.pop(uid, None)
            tg_send_message(uid, "✅ Karta raqami saqlandi (Zohir Q)!", reply_markup=admin_kb())
            return

        elif step == "p2p_card" and text:
            cfg["p2p_card"] = text
            save_config(cfg)
            ADMIN_STATES.pop(uid, None)
            tg_send_message(uid, "✅ P2P karta saqlandi!", reply_markup=admin_kb())
            return

        elif step == "add_game" and text:
            parts = [x.strip() for x in text.split("|")]
            name = parts[0].upper()
            badge = parts[1].upper() if len(parts) > 1 and parts[1] else "COIN"
            price = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 12000
            cfg["games"].append(
                {"name": name, "badge": badge, "basePrice": price, "gameImg": "", "currImg": ""}
            )
            save_config(cfg)
            ADMIN_STATES.pop(uid, None)
            tg_send_message(uid, f"✅ {name} ({badge}) o'yini qo'shildi!", reply_markup=admin_kb())
            return


def bot_polling_loop():
    if not BOT_TOKEN:
        return
    offset = 0
    while True:
        res = tg_call("getUpdates", {"offset": offset, "timeout": 25})
        if res and res.get("ok"):
            for upd in res.get("result", []):
                offset = upd["update_id"] + 1
                if "message" in upd:
                    process_message(upd["message"])
                elif "callback_query" in upd:
                    process_callback(upd["callback_query"])
        time.sleep(1)


init_db()
if BOT_TOKEN:
    threading.Thread(target=bot_polling_loop, daemon=True).start()


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    app.run(host="0.0.0.0", port=port)
