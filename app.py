import os
import json
import sqlite3
import asyncio
from datetime import datetime
from typing import Optional

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    WebAppInfo,
)
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup

# =========================================================
# SOZLAMALAR (RENDER ENVIRONMENT VARIABLES ORQALI BERILADI)
# =========================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
ADMIN_ID = int(os.getenv("ADMIN_ID", "7651404790"))
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://your-app.onrender.com")
DB_PATH = os.getenv("DB_PATH", "danat_pin.db")
UPLOAD_DIR = "uploads"

os.makedirs(UPLOAD_DIR, exist_ok=True)


# =========================================================
# SQLITE BAZA
# =========================================================
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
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
        "games": [],  # Boshida bo'sh — /admin orqali qo'shiladi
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
    conn = get_db()
    row = conn.execute("SELECT value FROM state_data WHERE key='config'").fetchone()
    conn.close()
    if not row:
        return {}
    return json.loads(row["value"])


def save_config(cfg: dict):
    conn = get_db()
    conn.execute(
        "INSERT OR REPLACE INTO state_data (key, value) VALUES (?, ?)",
        ("config", json.dumps(cfg, ensure_ascii=False)),
    )
    conn.commit()
    conn.close()


def get_or_create_user(user_id: str, username: str = "@x7fan", full_name: str = "zohir") -> dict:
    uid = str(user_id or "7651404790")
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
# FASTAPI SERVER
# =========================================================
app = FastAPI(title="Danat Pin Backend")
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


class OrderPayload(BaseModel):
    user_id: str = "7651404790"
    game: str
    pack: str
    amount: int
    player_id: str
    player_nick: str


class CardTopupPayload(BaseModel):
    user_id: str = "7651404790"
    amount: int
    method: str = "card"


class ReferralPayload(BaseModel):
    user_id: str = "7651404790"


@app.on_event("startup")
async def on_startup():
    init_db()
    if BOT_TOKEN and BOT_TOKEN != "YOUR_BOT_TOKEN_HERE":
        asyncio.create_task(start_bot_polling())


@app.get("/", response_class=HTMLResponse)
async def serve_index():
    with open("index.html", "r", encoding="utf-8") as f:
        return HTMLResponse(content=f.read())


@app.get("/api/state")
async def api_state(user_id: str = "7651404790"):
    cfg = load_config()
    user = get_or_create_user(user_id)

    conn = get_db()
    order_rows = conn.execute(
        "SELECT game, pack, amount, player_id, player_nick, created_at FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 50",
        (str(user_id),),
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
        for r in order_rows
    ]

    return {
        "config": cfg,
        "user": user,
        "orders": orders_list,
    }


@app.post("/api/order")
async def api_create_order(payload: OrderPayload):
    if payload.amount <= 0:
        raise HTTPException(status_code=400, detail="Noto'g'ri summa")

    user = get_or_create_user(payload.user_id)
    if user["balance"] < payload.amount:
        raise HTTPException(status_code=400, detail="Balans yetarli emas")

    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    conn = get_db()
    conn.execute(
        "UPDATE users SET balance = balance - ?, donated_total = donated_total + ? WHERE user_id=?",
        (payload.amount, payload.amount, payload.user_id),
    )
    conn.execute(
        "INSERT INTO orders (user_id, game, pack, amount, player_id, player_nick, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            payload.user_id,
            payload.game,
            payload.pack,
            payload.amount,
            payload.player_id,
            payload.player_nick,
            now_str,
        ),
    )
    conn.commit()
    conn.close()

    return {"ok": True}


@app.post("/api/topup/card")
async def api_topup_card(payload: CardTopupPayload):
    if payload.amount < 1000:
        raise HTTPException(status_code=400, detail="Minimal summa 1 000 so'm")

    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")
    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO topups (user_id, method, amount, status, created_at) VALUES (?, ?, ?, 'pending', ?)",
        (payload.user_id, payload.method, payload.amount, now_str),
    )
    topup_id = cur.lastrowid
    conn.commit()
    conn.close()

    if BOT_TOKEN and BOT_TOKEN != "YOUR_BOT_TOKEN_HERE":
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"approve_topup:{topup_id}"),
                    InlineKeyboardButton(text="❌ Rad etish", callback_data=f"reject_topup:{topup_id}"),
                ]
            ]
        )
        try:
            await bot.send_message(
                ADMIN_ID,
                f"💳 Yangi to'lov so'rovi #{topup_id}\n"
                f"👤 User ID: {payload.user_id}\n"
                f"💰 Summa: {payload.amount:,} so'm\n"
                f"📌 Usul: {payload.method.upper()}",
                reply_markup=kb,
            )
        except Exception:
            pass

    return {"ok": True, "topup_id": topup_id}


@app.post("/api/topup/atm")
async def api_topup_atm(
    user_id: str = Form("7651404790"),
    amount: int = Form(...),
    receipt: UploadFile = File(...),
):
    if amount < 1000:
        raise HTTPException(status_code=400, detail="Minimal summa 1 000 so'm")

    ext = os.path.splitext(receipt.filename or "chek.jpg")[1] or ".jpg"
    now_str = datetime.now().strftime("%d.%m.%Y %H:%M")

    conn = get_db()
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO topups (user_id, method, amount, status, created_at) VALUES (?, 'atm', ?, 'pending', ?)",
        (user_id, amount, now_str),
    )
    topup_id = cur.lastrowid
    file_path = os.path.join(UPLOAD_DIR, f"receipt_{topup_id}{ext}")
    content = await receipt.read()
    with open(file_path, "wb") as out:
        out.write(content)
    cur.execute("UPDATE topups SET receipt_path=? WHERE id=?", (file_path, topup_id))
    conn.commit()
    conn.close()

    if BOT_TOKEN and BOT_TOKEN != "YOUR_BOT_TOKEN_HERE":
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"approve_topup:{topup_id}"),
                    InlineKeyboardButton(text="❌ Rad etish", callback_data=f"reject_topup:{topup_id}"),
                ]
            ]
        )
        try:
            from aiogram.types import FSInputFile

            await bot.send_photo(
                ADMIN_ID,
                photo=FSInputFile(file_path),
                caption=f"🏧 Bankomat cheki #{topup_id}\n"
                f"👤 User ID: {user_id}\n"
                f"💰 Summa: {amount:,} so'm",
                reply_markup=kb,
            )
        except Exception:
            pass

    return {"ok": True, "topup_id": topup_id}


@app.post("/api/referral/add")
async def api_referral_add(payload: ReferralPayload):
    reward = 300
    conn = get_db()
    conn.execute(
        "UPDATE users SET balance = balance + ?, invited_count = invited_count + 1, referral_earned = referral_earned + ? WHERE user_id=?",
        (reward, reward, payload.user_id),
    )
    conn.commit()
    conn.close()
    return {"ok": True, "reward": reward}


# =========================================================
# TELEGRAM BOT (/admin FAQAT 7651404790 UCHUN)
# =========================================================
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


class AdminStates(StatesGroup):
    waiting_music = State()
    waiting_banner_img = State()
    waiting_card_img = State()
    waiting_atm_img = State()
    waiting_card_number = State()
    waiting_p2p_card = State()
    waiting_game_data = State()
    waiting_game_img = State()
    waiting_curr_img = State()


def is_admin(user_id: int) -> bool:
    return int(user_id) == ADMIN_ID


def admin_keyboard() -> InlineKeyboardMarkup:
    cfg = load_config()
    p2p_label = "🔄 P2P: YOQILGAN" if cfg.get("p2p_enabled") else "🔄 P2P: O'CHIQ"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎵 Musiqa qo'yish", callback_data="adm:music")],
            [
                InlineKeyboardButton(text="🖼 1-Banner rasm", callback_data="adm:bimg:0"),
                InlineKeyboardButton(text="🖼 2-Banner rasm", callback_data="adm:bimg:1"),
                InlineKeyboardButton(text="🖼 3-Banner rasm", callback_data="adm:bimg:2"),
            ],
            [
                InlineKeyboardButton(text="💳 Karta rasmi", callback_data="adm:card_img"),
                InlineKeyboardButton(text="🏧 Bankomat rasmi", callback_data="adm:atm_img"),
            ],
            [InlineKeyboardButton(text="🔢 Karta raqami (Zohir Q)", callback_data="adm:card_num")],
            [
                InlineKeyboardButton(text=p2p_label, callback_data="adm:toggle_p2p"),
                InlineKeyboardButton(text="💳 P2P karta", callback_data="adm:p2p_card"),
            ],
            [InlineKeyboardButton(text="🎮 O'yin + Valyuta qo'shish", callback_data="adm:add_game")],
            [InlineKeyboardButton(text="🖼 O'yin rasmi", callback_data="adm:game_img")],
            [InlineKeyboardButton(text="💎 Valyuta rasmi", callback_data="adm:curr_img")],
        ]
    )


@dp.message(Command("start"))
async def cmd_start(msg: Message):
    uid = str(msg.from_user.id)
    uname = f"@{msg.from_user.username}" if msg.from_user.username else "@x7fan"
    fname = msg.from_user.full_name or "zohir"
    get_or_create_user(uid, uname, fname)

    # Agar referral parametri bilan kirgan bo'lsa, taklif qiluvchiga +300 so'm
    parts = (msg.text or "").split()
    if len(parts) > 1 and parts[1].startswith("ref_"):
        inviter_id = parts[1].replace("ref_", "").strip()
        if inviter_id and inviter_id != uid:
            conn = get_db()
            conn.execute(
                "UPDATE users SET balance = balance + 300, invited_count = invited_count + 1, referral_earned = referral_earned + 300 WHERE user_id=?",
                (inviter_id,),
            )
            conn.commit()
            conn.close()

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚀 Danat Pin ilovasini ochish", web_app=WebAppInfo(url=WEBAPP_URL))]
        ]
    )
    await msg.answer("Xush kelibsiz! Danat Pin ilovasini ochish uchun tugmani bosing:", reply_markup=kb)


@dp.message(Command("admin"))
async def cmd_admin(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    await state.clear()
    await msg.answer("⚙️ <b>ADMIN PANEL</b> (ID: 7651404790)", parse_mode="HTML", reply_markup=admin_keyboard())


@dp.callback_query(F.data.startswith("adm:"))
async def adm_callbacks(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer("Ruxsat yo'q", show_alert=True)
        return

    parts = cb.data.split(":")
    action = parts[1]

    if action == "music":
        await state.set_state(AdminStates.waiting_music)
        await cb.message.answer("🎵 Musiqa faylini (audio/MP3) yuboring:")
    elif action == "bimg":
        idx = int(parts[2])
        await state.update_data(banner_idx=idx)
        await state.set_state(AdminStates.waiting_banner_img)
        await cb.message.answer(f"🖼 {idx + 1}-banner uchun rasm yuboring:")
    elif action == "card_img":
        await state.set_state(AdminStates.waiting_card_img)
        await cb.message.answer("💳 Karta tugmasi uchun rasm yuboring:")
    elif action == "atm_img":
        await state.set_state(AdminStates.waiting_atm_img)
        await cb.message.answer("🏧 Bankomat tugmasi uchun rasm yuboring:")
    elif action == "card_num":
        await state.set_state(AdminStates.waiting_card_number)
        await cb.message.answer("🔢 Karta raqamini kiriting (masalan: 8600 1204 5589 7710):")
    elif action == "toggle_p2p":
        cfg = load_config()
        cfg["p2p_enabled"] = not bool(cfg.get("p2p_enabled"))
        save_config(cfg)
        await cb.message.edit_reply_markup(reply_markup=admin_keyboard())
    elif action == "p2p_card":
        await state.set_state(AdminStates.waiting_p2p_card)
        await cb.message.answer("💳 P2P karta raqamini kiriting:")
    elif action == "add_game":
        await state.set_state(AdminStates.waiting_game_data)
        await cb.message.answer(
            "🎮 Formatda yuboring:\n"
            "<code>O'yin Nomi | Valyuta | 60 dona narxi</code>\n"
            "Masalan: <code>PUBG MOBILE | UC | 12000</code>",
            parse_mode="HTML",
        )
    elif action == "game_img":
        await state.set_state(AdminStates.waiting_game_img)
        await cb.message.answer("🖼 Qaysi o'yinga rasm qo'yamiz? O'yin nomini yozing yoki rasmga izoh (caption) qilib o'yin nomini yozib rasm yuboring:")
    elif action == "curr_img":
        await state.set_state(AdminStates.waiting_curr_img)
        await cb.message.answer("💎 Valyuta rasmi uchun rasm yuboring (caption ga valyuta nomini yozing, masalan: UC):")

    await cb.answer()


async def save_photo_from_msg(msg: Message, prefix: str) -> Optional[str]:
    if not msg.photo:
        return None
    photo = msg.photo[-1]
    file_path = os.path.join(UPLOAD_DIR, f"{prefix}_{photo.file_unique_id}.jpg")
    await bot.download(photo, destination=file_path)
    return "/" + file_path.replace("\\", "/")


@dp.message(AdminStates.waiting_music)
async def handle_admin_music(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    audio = msg.audio or msg.voice or msg.document
    if not audio:
        await msg.answer("Iltimos, audio fayl yuboring.")
        return
    ext = ".mp3"
    if getattr(audio, "file_name", None):
        ext = os.path.splitext(audio.file_name)[1] or ".mp3"
    file_path = os.path.join(UPLOAD_DIR, f"music_{audio.file_unique_id}{ext}")
    await bot.download(audio, destination=file_path)

    cfg = load_config()
    cfg["music_url"] = "/" + file_path.replace("\\", "/")
    cfg["music_title"] = getattr(audio, "file_name", None) or "Musiqa"
    save_config(cfg)
    await state.clear()
    await msg.answer("✅ Musiqa saqlandi va ilovaga ulandi!", reply_markup=admin_keyboard())


@dp.message(AdminStates.waiting_banner_img)
async def handle_banner_img(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    data = await state.get_data()
    idx = int(data.get("banner_idx", 0))
    url = await save_photo_from_msg(msg, f"banner_{idx}")
    if not url:
        await msg.answer("Rasm yuboring.")
        return
    cfg = load_config()
    cfg["banners"][idx]["img"] = url
    if msg.caption:
        cfg["banners"][idx]["title"] = msg.caption.strip()
    save_config(cfg)
    await state.clear()
    await msg.answer(f"✅ {idx + 1}-banner rasmi yangilandi!", reply_markup=admin_keyboard())


@dp.message(AdminStates.waiting_card_img)
async def handle_card_img(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    url = await save_photo_from_msg(msg, "card_method")
    if not url:
        await msg.answer("Rasm yuboring.")
        return
    cfg = load_config()
    cfg["card_img"] = url
    save_config(cfg)
    await state.clear()
    await msg.answer("✅ Karta rasmi saqlandi!", reply_markup=admin_keyboard())


@dp.message(AdminStates.waiting_atm_img)
async def handle_atm_img(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    url = await save_photo_from_msg(msg, "atm_method")
    if not url:
        await msg.answer("Rasm yuboring.")
        return
    cfg = load_config()
    cfg["atm_img"] = url
    save_config(cfg)
    await state.clear()
    await msg.answer("✅ Bankomat rasmi saqlandi!", reply_markup=admin_keyboard())


@dp.message(AdminStates.waiting_card_number)
async def handle_card_number(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    cfg = load_config()
    cfg["card_number"] = (msg.text or "").strip()
    cfg["card_holder"] = "Zohir Q"
    save_config(cfg)
    await state.clear()
    await msg.answer("✅ Karta raqami saqlandi (Zohir Q)!", reply_markup=admin_keyboard())


@dp.message(AdminStates.waiting_p2p_card)
async def handle_p2p_card(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    cfg = load_config()
    cfg["p2p_card"] = (msg.text or "").strip()
    save_config(cfg)
    await state.clear()
    await msg.answer("✅ P2P karta raqami saqlandi!", reply_markup=admin_keyboard())


@dp.message(AdminStates.waiting_game_data)
async def handle_game_data(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    parts = [p.strip() for p in (msg.text or "").split("|")]
    if len(parts) < 2:
        await msg.answer("Format noto'g'ri. Masalan: <code>PUBG MOBILE | UC | 12000</code>", parse_mode="HTML")
        return
    name = parts[0].upper()
    curr = parts[1].upper()
    base_price = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 12000

    cfg = load_config()
    cfg["games"].append(
        {
            "name": name,
            "badge": curr,
            "basePrice": base_price,
            "gameImg": "",
            "currImg": "",
            "rating": "5.0",
        }
    )
    save_config(cfg)
    await state.clear()
    await msg.answer(f"✅ {name} ({curr}) o'yini qo'shildi!", reply_markup=admin_keyboard())


@dp.message(AdminStates.waiting_game_img)
async def handle_game_img(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    url = await save_photo_from_msg(msg, "game_thumb")
    if not url:
        await msg.answer("Rasm yuboring.")
        return
    target_name = (msg.caption or "").strip().upper()
    cfg = load_config()
    if not cfg["games"]:
        await msg.answer("Avval o'yin qo'shing.")
        return
    updated = False
    for g in cfg["games"]:
        if not target_name or g["name"] == target_name:
            g["gameImg"] = url
            updated = True
            if target_name:
                break
    if not updated and cfg["games"]:
        cfg["games"][-1]["gameImg"] = url
    save_config(cfg)
    await state.clear()
    await msg.answer("✅ O'yin rasmi saqlandi!", reply_markup=admin_keyboard())


@dp.message(AdminStates.waiting_curr_img)
async def handle_curr_img(msg: Message, state: FSMContext):
    if not is_admin(msg.from_user.id):
        return
    url = await save_photo_from_msg(msg, "curr_icon")
    if not url:
        await msg.answer("Rasm yuboring.")
        return
    target_curr = (msg.caption or "").strip().upper()
    cfg = load_config()
    for g in cfg["games"]:
        if not target_curr or g["badge"] == target_curr:
            g["currImg"] = url
    save_config(cfg)
    await state.clear()
    await msg.answer("✅ Valyuta rasmi saqlandi!", reply_markup=admin_keyboard())


@dp.callback_query(F.data.startswith("approve_topup:"))
async def cb_approve_topup(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        return
    topup_id = int(cb.data.split(":")[1])
    conn = get_db()
    row = conn.execute("SELECT * FROM topups WHERE id=?", (topup_id,)).fetchone()
    if row and row["status"] == "pending":
        conn.execute("UPDATE topups SET status='approved' WHERE id=?", (topup_id,))
        conn.execute(
            "UPDATE users SET balance = balance + ? WHERE user_id=?",
            (row["amount"], row["user_id"]),
        )
        conn.commit()
    conn.close()
    await cb.message.edit_caption(caption=(cb.message.caption or cb.message.text or "") + "\n\n✅ TASDIQLANDI")
    await cb.answer("Balansga tushirildi!")


@dp.callback_query(F.data.startswith("reject_topup:"))
async def cb_reject_topup(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        return
    topup_id = int(cb.data.split(":")[1])
    conn = get_db()
    conn.execute("UPDATE topups SET status='rejected' WHERE id=?", (topup_id,))
    conn.commit()
    conn.close()
    await cb.message.edit_caption(caption=(cb.message.caption or cb.message.text or "") + "\n\n❌ RAD ETILDI")
    await cb.answer("Rad etildi")


async def start_bot_polling():
    await dp.start_polling(bot)
