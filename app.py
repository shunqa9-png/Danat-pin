import asyncio
import json
import os
import time
from datetime import datetime
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from PIL import Image, ImageFilter

# =========================================================
# SOZLAMALAR
# =========================================================
BOT_TOKEN = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "7651404790"))
BASE_WEBAPP_URL = os.getenv("WEBAPP_URL", "https://danat-pin.onrender.com").rstrip("/")
API_HOST = os.getenv("HOST", "0.0.0.0")
API_PORT = int(os.getenv("PORT", "8080"))

BASE_DIR = Path(__file__).parent
MEDIA_DIR = BASE_DIR / "media"
DATA_FILE = BASE_DIR / "db.json"
INDEX_FILE = BASE_DIR / "index.html"

for sub in ["banners", "payments", "games", "currencies", "music", "bg", "stars", "news", "start", "receipts"]:
    (MEDIA_DIR / sub).mkdir(parents=True, exist_ok=True)

DEFAULT_DB = {
    "users": {},
    "payments": [],
    "pending_topups": {},
    "promos": {},
    "orders": [],
    "news": [],
    "api": {"active": True, "balance_usd": 0.0, "alert_threshold_usd": 1.0, "alert_sent": False},
    "app_config": {
        "build_version": str(int(time.time())),
        "start_image": None,
        "banners": [None, None, None],
        "payment_images": {"card": None, "atm": None},
        "games": [],
        "music": None,
        "background": {"type": "none", "url": None},
        "stars_image": None,
    },
}


def load_db() -> dict:
    if not DATA_FILE.exists():
        save_db(DEFAULT_DB)
        return json.loads(json.dumps(DEFAULT_DB))
    with open(DATA_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    for k, v in DEFAULT_DB.items():
        if k not in data:
            data[k] = v
    for k, v in DEFAULT_DB["app_config"].items():
        if k not in data["app_config"]:
            data["app_config"][k] = v
    if not data["app_config"].get("build_version"):
        data["app_config"]["build_version"] = str(int(time.time()))
    return data


def save_db(data: dict) -> None:
    tmp = DATA_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(DATA_FILE)


db = load_db()


def get_webapp_url() -> str:
    ver = db["app_config"].get("build_version") or str(int(time.time()))
    sep = "&" if "?" in BASE_WEBAPP_URL else "?"
    return f"{BASE_WEBAPP_URL}{sep}v={ver}"


def bump_build_version() -> None:
    db["app_config"]["build_version"] = str(int(time.time()))


def get_or_create_user(uid: int, first_name: str = "", username: str = "") -> dict:
    key = str(uid)
    today = datetime.now().strftime("%Y-%m-%d")
    entry = db["users"].get(key)
    if not entry:
        entry = {
            "id": uid,
            "first_name": first_name,
            "username": username,
            "balance": 0,
            "donated_total": 0,
            "joined_at": int(time.time()),
            "visits_today": 1,
            "last_day": today,
            "last_seen": int(time.time()),
        }
        db["users"][key] = entry
    else:
        if first_name:
            entry["first_name"] = first_name
        if username:
            entry["username"] = username
        entry.setdefault("balance", 0)
        entry.setdefault("donated_total", 0)
        entry["last_seen"] = int(time.time())
        if entry.get("last_day") != today:
            entry["last_day"] = today
            entry["visits_today"] = 1
        else:
            entry["visits_today"] = entry.get("visits_today", 0) + 1
    save_db(db)
    return entry


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


def resolve_media_path(url_or_rel: str | None) -> Path | None:
    if not url_or_rel:
        return None
    clean = url_or_rel.split("?", 1)[0]
    if clean.startswith("/media/"):
        clean = clean[len("/media/"):]
    p = MEDIA_DIR / clean
    return p if p.exists() else None


# =========================================================
# FSM HOLATLARI
# =========================================================
class AdminStates(StatesGroup):
    banner_1 = State()
    banner_2 = State()
    banner_3 = State()
    payment_card = State()
    payment_atm = State()
    api_add_usd = State()
    music_upload = State()
    broadcast_msg = State()
    bg_photo = State()
    bg_video = State()
    stars_photo = State()
    news_post = State()
    promo_add = State()

    game_photo = State()
    game_name = State()
    game_currency_name = State()
    game_currency_photo = State()
    game_packages = State()


# =========================================================
# KLAVIATURALAR
# =========================================================
def start_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🛍 Do‘konga", web_app=WebAppInfo(url=get_webapp_url()))],
            [
                InlineKeyboardButton(text="💬 Admin", url="https://t.me/x7fan"),
                InlineKeyboardButton(text="📰 Yangiliklar", url="https://t.me/danatpinuz"),
            ],
        ]
    )


def admin_kb() -> InlineKeyboardMarkup:
    api_status = "🟢 Faol" if db["api"]["active"] else "🔴 O‘chirilgan"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="1. Banner (1-2-3)", callback_data="adm_banners"),
                InlineKeyboardButton(text="2. To‘lovlar", callback_data="adm_payments"),
            ],
            [
                InlineKeyboardButton(text="3. Balans rasmlari", callback_data="adm_pay_imgs"),
                InlineKeyboardButton(text=f"4. API ({api_status})", callback_data="adm_api"),
            ],
            [
                InlineKeyboardButton(text="5. O‘yinlar", callback_data="adm_games"),
                InlineKeyboardButton(text="6. Musiqa", callback_data="adm_music"),
            ],
            [
                InlineKeyboardButton(text="7. Reklama", callback_data="adm_broadcast"),
                InlineKeyboardButton(text="8. Statistika", callback_data="adm_stats"),
            ],
            [
                InlineKeyboardButton(text="9. Orqa fon", callback_data="adm_bg"),
                InlineKeyboardButton(text="10. Start rasm", callback_data="adm_stars"),
            ],
            [
                InlineKeyboardButton(text="11. Promokodlar", callback_data="adm_promos"),
                InlineKeyboardButton(text="📰 Yangilik qo‘shish", callback_data="adm_news_add"),
            ],
            [InlineKeyboardButton(text="🔄 App keshini yangilash", callback_data="adm_bump_ver")],
        ]
    )


# =========================================================
# BOT ROUTER
# =========================================================
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
router = Router()
dp.include_router(router)


async def save_tg_photo(message: Message, dest: Path) -> str:
    file = await bot.get_file(message.photo[-1].file_id)
    await bot.download_file(file.file_path, destination=dest)
    return f"/media/{dest.relative_to(MEDIA_DIR).as_posix()}"


def apply_blur_30(src: Path, dst: Path) -> str:
    with Image.open(src) as img:
        img = img.convert("RGB")
        radius = max(8, min(img.size) // 32)
        img.filter(ImageFilter.GaussianBlur(radius=radius)).save(dst, format="JPEG", quality=88)
    return f"/media/{dst.relative_to(MEDIA_DIR).as_posix()}"


@router.message(CommandStart())
async def cmd_start(message: Message):
    get_or_create_user(message.from_user.id, message.from_user.first_name or "", message.from_user.username or "")
    caption = "✨ <b>Danat Pin</b> botiga xush kelibsiz!\n\nKerakli bo‘limni tanlang:"
    cfg = db["app_config"]
    start_path = resolve_media_path(cfg.get("start_image")) or resolve_media_path(cfg.get("stars_image"))
    if start_path:
        await message.answer_photo(photo=FSInputFile(start_path), caption=caption, reply_markup=start_kb(), parse_mode="HTML")
    else:
        await message.answer(caption, reply_markup=start_kb(), parse_mode="HTML")


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.clear()
    await message.answer("🛡 <b>Danat Pin — Admin panel</b>", reply_markup=admin_kb(), parse_mode="HTML")


@router.callback_query(F.data == "adm_bump_ver")
async def adm_bump_ver(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    bump_build_version()
    save_db(db)
    await call.answer("App versiyasi yangilandi!", show_alert=True)
    await call.message.answer(f"🔄 Yangi URL: <code>{get_webapp_url()}</code>", parse_mode="HTML", reply_markup=start_kb())


# --- CHEKNI TASDIQLASH / BEKOR QILISH ---
@router.callback_query(F.data.startswith("topup_ok_"))
async def topup_approve(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    req_id = call.data.replace("topup_ok_", "")
    req = db["pending_topups"].pop(req_id, None)
    if not req:
        await call.answer("Bu so‘rov allaqachon ko‘rilgan.", show_alert=True)
        return

    user = get_or_create_user(req["user_id"], req.get("full_name", ""), req.get("username", ""))
    user["balance"] = int(user.get("balance", 0)) + int(req["amount_uzs"])
    db["payments"].append({"user_id": req["user_id"], "amount_uzs": req["amount_uzs"], "method": req["method"], "ts": int(time.time())})
    save_db(db)

    try:
        await bot.send_message(
            req["user_id"],
            f"✅ <b>To‘lovingiz tasdiqlandi!</b>\nBalansingizga <b>{req['amount_uzs']:,} so‘m</b> qo‘shildi.".replace(",", " "),
            parse_mode="HTML",
        )
    except Exception:
        pass

    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("✅ Tasdiqlandi va balansga qo‘shildi!")


@router.callback_query(F.data.startswith("topup_no_"))
async def topup_reject(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    req_id = call.data.replace("topup_no_", "")
    req = db["pending_topups"].pop(req_id, None)
    if not req:
        await call.answer("Bu so‘rov allaqachon ko‘rilgan.", show_alert=True)
        return
    save_db(db)

    try:
        await bot.send_message(
            req["user_id"],
            "❌ <b>Chek xato yoki soxta.</b>\nIltimos, admin bilan bog‘laning: @x7fan",
            parse_mode="HTML",
        )
    except Exception:
        pass

    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("❌ Bekor qilindi!")


# --- 1. BANNER ---
@router.callback_query(F.data == "adm_banners")
async def adm_banners(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.banner_1)
    await call.message.answer("1️⃣ <b>1-banner</b> rasmini yuboring:", parse_mode="HTML")
    await call.answer()

@router.message(AdminStates.banner_1, F.photo)
async def got_b1(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    url = await save_tg_photo(message, MEDIA_DIR / "banners" / "banner_1.jpg")
    db["app_config"]["banners"][0] = f"{url}?v={int(time.time())}"
    bump_build_version()
    save_db(db)
    await state.set_state(AdminStates.banner_2)
    await message.answer("✅ 1-banner saqlandi. Endi <b>2-banner</b> rasmini yuboring:", parse_mode="HTML")

@router.message(AdminStates.banner_2, F.photo)
async def got_b2(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    url = await save_tg_photo(message, MEDIA_DIR / "banners" / "banner_2.jpg")
    db["app_config"]["banners"][1] = f"{url}?v={int(time.time())}"
    bump_build_version()
    save_db(db)
    await state.set_state(AdminStates.banner_3)
    await message.answer("✅ 2-banner saqlandi. Endi <b>3-banner</b> rasmini yuboring:", parse_mode="HTML")

@router.message(AdminStates.banner_3, F.photo)
async def got_b3(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    url = await save_tg_photo(message, MEDIA_DIR / "banners" / "banner_3.jpg")
    db["app_config"]["banners"][2] = f"{url}?v={int(time.time())}"
    bump_build_version()
    save_db(db)
    await state.clear()
    await message.answer("✅ Barcha 3 ta banner yangilandi!", reply_markup=admin_kb())


# --- 2. TO'LOVLAR ---
@router.callback_query(F.data == "adm_payments")
async def adm_payments(call: CallbackQuery):
    if not is_admin(call.from_user.id): return
    now = int(time.time())
    pays = db["payments"]
    d = sum(p["amount_uzs"] for p in pays if p["ts"] >= now - 86400)
    w = sum(p["amount_uzs"] for p in pays if p["ts"] >= now - 7 * 86400)
    m = sum(p["amount_uzs"] for p in pays if p["ts"] >= now - 30 * 86400)
    t = sum(p["amount_uzs"] for p in pays)
    txt = (
        "💎 <b>TO‘LOVLAR STATISTIKASI</b>\n"
        f"☀️ Kunlik: <code>{d:,}</code> so‘m\n📅 Haftalik: <code>{w:,}</code> so‘m\n"
        f"🗓 Oylik: <code>{m:,}</code> so‘m\n💰 Jami: <code>{t:,}</code> so‘m\n🧾 Soni: <b>{len(pays)}</b> ta"
    ).replace(",", " ")
    await call.message.answer(txt, parse_mode="HTML", reply_markup=admin_kb())
    await call.answer()


# --- 3. BALANS RASMLARI ---
@router.callback_query(F.data == "adm_pay_imgs")
async def adm_pay_imgs(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.payment_card)
    await call.message.answer("💳 <b>Karta</b> rasmini yuboring:", parse_mode="HTML")
    await call.answer()

@router.message(AdminStates.payment_card, F.photo)
async def got_card(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    url = await save_tg_photo(message, MEDIA_DIR / "payments" / "card.jpg")
    db["app_config"]["payment_images"]["card"] = f"{url}?v={int(time.time())}"
    bump_build_version()
    save_db(db)
    await state.set_state(AdminStates.payment_atm)
    await message.answer("✅ Karta rasmi saqlandi. Endi <b>Bankomat</b> rasmini yuboring:", parse_mode="HTML")

@router.message(AdminStates.payment_atm, F.photo)
async def got_atm(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    url = await save_tg_photo(message, MEDIA_DIR / "payments" / "atm.jpg")
    db["app_config"]["payment_images"]["atm"] = f"{url}?v={int(time.time())}"
    bump_build_version()
    save_db(db)
    await state.clear()
    await message.answer("✅ Balans rasmlari saqlandi!", reply_markup=admin_kb())


# --- 4. API ---
@router.callback_query(F.data == "adm_api")
async def adm_api(call: CallbackQuery):
    if not is_admin(call.from_user.id): return
    api = db["api"]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔴 O‘chirish" if api["active"] else "🟢 Yoqish", callback_data="api_toggle"),
         InlineKeyboardButton(text="💵 Balans qo‘shish ($)", callback_data="api_add")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="adm_back")],
    ])
    await call.message.answer(f"🔌 <b>API</b>\nHolat: {'Faol' if api['active'] else 'O‘chirilgan'}\nBalans: <b>${api['balance_usd']:.2f}</b>", parse_mode="HTML", reply_markup=kb)
    await call.answer()

@router.callback_query(F.data == "api_toggle")
async def api_toggle(call: CallbackQuery):
    if not is_admin(call.from_user.id): return
    db["api"]["active"] = not db["api"]["active"]
    save_db(db)
    await adm_api(call)

@router.callback_query(F.data == "api_add")
async def api_add(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.api_add_usd)
    await call.message.answer("Necha $ qo‘shasiz? Masalan: <code>2</code>", parse_mode="HTML")
    await call.answer()

@router.message(AdminStates.api_add_usd)
async def got_api_usd(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    try:
        amt = float(message.text.replace(",", ".").strip())
        if amt <= 0: raise ValueError()
    except Exception:
        await message.answer("Noto‘g‘ri son.")
        return
    db["api"]["balance_usd"] = round(db["api"]["balance_usd"] + amt, 4)
    db["api"]["alert_sent"] = db["api"]["balance_usd"] < db["api"]["alert_threshold_usd"]
    save_db(db)
    await state.clear()
    await message.answer(f"✅ API balansi: <b>${db['api']['balance_usd']:.2f}</b>", parse_mode="HTML", reply_markup=admin_kb())


async def deduct_api_balance(cost_usd: float) -> None:
    api = db["api"]
    api["balance_usd"] = round(max(0.0, api["balance_usd"] - cost_usd), 4)
    if api["balance_usd"] < api["alert_threshold_usd"] and not api["alert_sent"]:
        api["alert_sent"] = True
        save_db(db)
        await bot.send_message(
            ADMIN_ID,
            f"⚠️ <b>API balansi kam qoldi!</b>\nQolgan mablag‘: <b>${api['balance_usd']:.2f}</b> (1$ dan kam).",
            parse_mode="HTML",
        )
    else:
        save_db(db)


# --- 5. O'YINLAR ---
@router.callback_query(F.data == "adm_games")
async def adm_games(call: CallbackQuery):
    if not is_admin(call.from_user.id): return
    games = db["app_config"]["games"]
    rows = [[InlineKeyboardButton(text="➕ O‘yin qo‘shish", callback_data="game_add")]]
    for idx, g in enumerate(games):
        rows.append([InlineKeyboardButton(text=f"🗑 {g['name']}", callback_data=f"game_del_{idx}")])
    rows.append([InlineKeyboardButton(text="⬅️ Orqaga", callback_data="adm_back")])
    await call.message.answer(f"🎮 <b>O‘YINLAR</b> ({len(games)} ta)", parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await call.answer()

@router.callback_query(F.data.startswith("game_del_"))
async def game_del(call: CallbackQuery):
    if not is_admin(call.from_user.id): return
    idx = int(call.data.split("_")[-1])
    if 0 <= idx < len(db["app_config"]["games"]):
        db["app_config"]["games"].pop(idx)
        bump_build_version()
        save_db(db)
    await adm_games(call)

@router.callback_query(F.data == "game_add")
async def game_add(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.game_photo)
    await call.message.answer("1️⃣ O‘yin rasmini yuboring:")
    await call.answer()

@router.message(AdminStates.game_photo, F.photo)
async def got_g_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    url = await save_tg_photo(message, MEDIA_DIR / "games" / f"game_{int(time.time())}.jpg")
    await state.update_data(game_image=url)
    await state.set_state(AdminStates.game_name)
    await message.answer("2️⃣ O‘yin nomini yozing:")

@router.message(AdminStates.game_name)
async def got_g_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await state.update_data(game_name=message.text.strip())
    await state.set_state(AdminStates.game_currency_name)
    await message.answer("3️⃣ Valyuta nomini yozing (masalan: UC):")

@router.message(AdminStates.game_currency_name)
async def got_g_curr_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    await state.update_data(currency_name=message.text.strip())
    await state.set_state(AdminStates.game_currency_photo)
    await message.answer("4️⃣ Valyuta rasmini yuboring:")

@router.message(AdminStates.game_currency_photo, F.photo)
async def got_g_curr_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    url = await save_tg_photo(message, MEDIA_DIR / "currencies" / f"curr_{int(time.time())}.jpg")
    await state.update_data(currency_image=url)
    await state.set_state(AdminStates.game_packages)
    await message.answer("5️⃣ Paketlarni yuboring:\n<code>60 UC = 11000\n325 UC = 58000</code>", parse_mode="HTML")

@router.message(AdminStates.game_packages)
async def got_g_packs(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    packs = []
    for line in message.text.splitlines():
        if "=" not in line: continue
        left, right = line.split("=", 1)
        qty = left.strip()
        price = "".join(c for c in right if c.isdigit())
        if qty and price:
            packs.append({"qty": qty, "price": int(price)})
    if not packs:
        await message.answer("<code>60 UC = 11000</code> ko‘rinishida yozing.", parse_mode="HTML")
        return
    data = await state.get_data()
    db["app_config"]["games"].append({
        "name": data["game_name"],
        "badge": data["currency_name"],
        "image": data["game_image"],
        "currency_image": data["currency_image"],
        "rating": "5",
        "packages": packs,
    })
    bump_build_version()
    save_db(db)
    await state.clear()
    await message.answer(f"✅ <b>{data['game_name']}</b> qo‘shildi!", parse_mode="HTML", reply_markup=admin_kb())


# --- 6. MUSIQA ---
@router.callback_query(F.data == "adm_music")
async def adm_music(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.music_upload)
    await call.message.answer("🎵 Musiqa faylini yuboring (50% ovozda qo‘yiladi):")
    await call.answer()

@router.message(AdminStates.music_upload, F.audio | F.voice | F.document)
async def got_music(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    tg_file = message.audio or message.voice or message.document
    file = await bot.get_file(tg_file.file_id)
    ext = Path(file.file_path).suffix or ".mp3"
    dest = MEDIA_DIR / "music" / f"bg_music{ext}"
    await bot.download_file(file.file_path, destination=dest)
    db["app_config"]["music"] = {"url": f"/media/music/{dest.name}?v={int(time.time())}", "volume": 0.5}
    bump_build_version()
    save_db(db)
    await state.clear()
    await message.answer("✅ Musiqa yuklandi!", reply_markup=admin_kb())


# --- 7. REKLAMA ---
@router.callback_query(F.data == "adm_broadcast")
async def adm_broadcast(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.broadcast_msg)
    await call.message.answer("📣 Reklama xabarini yuboring (rasm, matn, ovoz, video, stiker, Premium emoji):")
    await call.answer()

@router.message(AdminStates.broadcast_msg, F.photo | F.voice | F.audio | F.video | F.sticker | F.animation | F.document | F.text)
async def got_broadcast(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    sent, failed = 0, 0
    for uid in [int(k) for k in db["users"].keys()]:
        try:
            await bot.copy_message(chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id)
            sent += 1
            await asyncio.sleep(0.04)
        except Exception:
            failed += 1
    await state.clear()
    await message.answer(f"✅ Yuborildi: <b>{sent}</b> | Xato: <b>{failed}</b>", parse_mode="HTML", reply_markup=admin_kb())


# --- 8. STATISTIKA ---
@router.callback_query(F.data == "adm_stats")
async def adm_stats(call: CallbackQuery):
    if not is_admin(call.from_user.id): return
    now = int(time.time())
    today = datetime.now().strftime("%Y-%m-%d")
    users = list(db["users"].values())
    live = sum(1 for u in users if now - u.get("last_seen", 0) <= 86400)
    entered = sum(1 for u in users if u.get("last_day") == today)
    await call.message.answer(
        f"📊 <b>STATISTIKA</b>\n👥 Jami: <b>{len(users)}</b>\n🟢 Jonli (24s): <b>{live}</b>\n"
        f"🚪 Bugun kirganlar: <b>{entered}</b>\n🛒 Buyurtmalar: <b>{len(db['orders'])}</b>",
        parse_mode="HTML",
        reply_markup=admin_kb(),
    )
    await call.answer()


# --- 9. ORQA FON ---
@router.callback_query(F.data == "adm_bg")
async def adm_bg(call: CallbackQuery):
    if not is_admin(call.from_user.id): return
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🖼 Rasm (Blur)", callback_data="bg_photo"),
         InlineKeyboardButton(text="🎬 Video (3-4s)", callback_data="bg_video")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="adm_back")],
    ])
    await call.message.answer("🎨 Orqa fon turini tanlang:", reply_markup=kb)
    await call.answer()

@router.callback_query(F.data == "bg_photo")
async def bg_photo(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.bg_photo)
    await call.message.answer("Orqa fon rasmini yuboring:")
    await call.answer()

@router.message(AdminStates.bg_photo, F.photo)
async def got_bg_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    raw = MEDIA_DIR / "bg" / "raw_bg.jpg"
    blurred = MEDIA_DIR / "bg" / "blurred_bg.jpg"
    await save_tg_photo(message, raw)
    url = apply_blur_30(raw, blurred)
    db["app_config"]["background"] = {"type": "image", "url": f"{url}?v={int(time.time())}"}
    bump_build_version()
    save_db(db)
    await state.clear()
    await message.answer("✅ Orqa fon (blur) saqlandi!", reply_markup=admin_kb())

@router.callback_query(F.data == "bg_video")
async def bg_video(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.bg_video)
    await call.message.answer("3-4 soniyalik loop video yuboring:")
    await call.answer()

@router.message(AdminStates.bg_video, F.video | F.animation)
async def got_bg_video(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    vid = message.video or message.animation
    file = await bot.get_file(vid.file_id)
    dest = MEDIA_DIR / "bg" / "bg_loop.mp4"
    await bot.download_file(file.file_path, destination=dest)
    db["app_config"]["background"] = {"type": "video", "url": f"/media/bg/bg_loop.mp4?v={int(time.time())}"}
    bump_build_version()
    save_db(db)
    await state.clear()
    await message.answer("✅ Orqa fon video saqlandi!", reply_markup=admin_kb())


# --- 10. START RASM ---
@router.callback_query(F.data == "adm_stars")
async def adm_stars(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.stars_photo)
    await call.message.answer("⭐️ /start uchun yangi rasm yuboring:")
    await call.answer()

@router.message(AdminStates.stars_photo, F.photo)
async def got_stars_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    url = await save_tg_photo(message, MEDIA_DIR / "start" / "start_photo.jpg")
    v = f"{url}?v={int(time.time())}"
    db["app_config"]["start_image"] = v
    db["app_config"]["stars_image"] = v
    save_db(db)
    await state.clear()
    await message.answer("✅ /start rasmi yangilandi!", reply_markup=admin_kb())


# --- 11. PROMOKODLAR ---
@router.callback_query(F.data == "adm_promos")
async def adm_promos(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    promos = db["promos"]
    plist = "\n".join(f"• <code>{k}</code> — {v['reward_uzs']:,} so‘m ({len(v['used_by'])} ta)".replace(",", " ") for k, v in promos.items()) or "Hali yo‘q"
    await state.set_state(AdminStates.promo_add)
    await call.message.answer(
        f"🎟 <b>PROMOKODLAR</b>\n{plist}\n\nYangi promokod qo‘shish:\n<code>SALOM = 5000</code>",
        parse_mode="HTML",
    )
    await call.answer()

@router.message(AdminStates.promo_add)
async def got_promo_add(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    if "=" not in message.text:
        await message.answer("Masalan: <code>SALOM = 5000</code>", parse_mode="HTML")
        return
    left, right = message.text.split("=", 1)
    code = left.strip().upper()
    reward = "".join(c for c in right if c.isdigit())
    if not code or not reward:
        await message.answer("Noto‘g‘ri format.")
        return
    db["promos"][code] = {"reward_uzs": int(reward), "used_by": []}
    save_db(db)
    await state.clear()
    await message.answer(f"✅ Promokod <code>{code}</code> ({int(reward):,} so‘m) qo‘shildi!".replace(",", " "), parse_mode="HTML", reply_markup=admin_kb())


# --- YANGILIK ---
@router.callback_query(F.data == "adm_news_add")
async def adm_news_add(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.set_state(AdminStates.news_post)
    await call.message.answer("<code>Sarlavha | Matn</code> ko‘rinishida yuboring:", parse_mode="HTML")
    await call.answer()

@router.message(AdminStates.news_post)
async def got_news(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id): return
    title, text = ([x.strip() for x in message.text.split("|", 1)] if "|" in message.text else ("Yangilik", message.text.strip()))
    db["news"].append({"title": title, "text": text, "ts": int(time.time())})
    save_db(db)
    await state.clear()
    await message.answer("✅ Yangilik qo‘shildi!", reply_markup=admin_kb())

@router.callback_query(F.data == "adm_back")
async def adm_back(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id): return
    await state.clear()
    await call.message.edit_text("🛡 <b>Danat Pin — Admin panel</b>", parse_mode="HTML", reply_markup=admin_kb())
    await call.answer()


# =========================================================
# REST API (aiohttp)
# =========================================================
NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}


async def serve_index(request: web.Request):
    if not INDEX_FILE.exists():
        return web.Response(status=404, text="index.html topilmadi", headers=NO_CACHE_HEADERS)
    html = INDEX_FILE.read_text(encoding="utf-8")
    ver = db["app_config"].get("build_version") or str(int(time.time()))
    html = html.replace("</head>", f'<meta name="app-build" content="{ver}" /></head>', 1)
    return web.Response(text=html, content_type="text/html", charset="utf-8", headers=NO_CACHE_HEADERS)


async def api_config(request: web.Request):
    return web.json_response(db["app_config"], headers={**NO_CACHE_HEADERS, "Access-Control-Allow-Origin": "*"})


async def api_user(request: web.Request):
    uid = int(request.match_info["uid"])
    u = get_or_create_user(uid)
    user_orders = [o for o in db["orders"] if o.get("user_id") == uid]
    return web.json_response(
        {
            "id": uid,
            "balance": u.get("balance", 0),
            "donated_total": u.get("donated_total", 0),
            "orders": user_orders[-30:][::-1],
        },
        headers={**NO_CACHE_HEADERS, "Access-Control-Allow-Origin": "*"},
    )


async def api_topup_request(request: web.Request):
    reader = await request.multipart()
    fields = {}
    receipt_bytes = None
    receipt_name = "chek.jpg"

    async for part in reader:
        if part.name == "receipt":
            receipt_name = part.filename or "chek.jpg"
            receipt_bytes = await part.read()
        else:
            fields[part.name] = await part.text()

    uid = int(fields.get("user_id", 0))
    full_name = fields.get("full_name", "Noma'lum")
    username = fields.get("username", "")
    amount_uzs = int(fields.get("amount_uzs", 0))
    method = fields.get("method", "Karta (P2P)")

    if amount_uzs < 1000:
        return web.json_response({"ok": False, "error": "Minimal summa 1 000 so'm"}, status=400)

    req_id = f"{uid}_{int(time.time())}"
    now_str = datetime.now().strftime("%d.%m.%Y %H:%M:%S")
    db["pending_topups"][req_id] = {
        "user_id": uid,
        "full_name": full_name,
        "username": username,
        "amount_uzs": amount_uzs,
        "method": method,
        "ts": int(time.time()),
    }
    save_db(db)

    caption = (
        f"💳 <b>YANGI TO‘LOV SO‘ROVI</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>Ism:</b> {full_name}\n"
        f"🔗 <b>User:</b> {'@' + username if username else 'yo‘q'}\n"
        f"🆔 <b>ID:</b> <code>{uid}</code>\n"
        f"💰 <b>Summa:</b> <code>{amount_uzs:,}</code> so‘m\n"
        f"📌 <b>Usul:</b> {method}\n"
        f"🕒 <b>Vaqt:</b> {now_str}"
    ).replace(",", " ")

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Tasdiqlash", callback_data=f"topup_ok_{req_id}"),
                InlineKeyboardButton(text="❌ Bekor qilish", callback_data=f"topup_no_{req_id}"),
            ]
        ]
    )

    if receipt_bytes:
        await bot.send_photo(ADMIN_ID, BufferedInputFile(receipt_bytes, filename=receipt_name), caption=caption, reply_markup=kb, parse_mode="HTML")
    else:
        await bot.send_message(ADMIN_ID, caption, reply_markup=kb, parse_mode="HTML")

    return web.json_response({"ok": True}, headers={"Access-Control-Allow-Origin": "*"})


async def api_promo_apply(request: web.Request):
    data = await request.json()
    uid = int(data.get("user_id", 0))
    code = str(data.get("code", "")).strip().upper()
    promo = db["promos"].get(code)
    if not promo:
        return web.json_response({"ok": False, "error": "Promokod topilmadi"}, status=404)
    if uid in promo["used_by"]:
        return web.json_response({"ok": False, "error": "Bu promokoddan foydalangansiz"}, status=400)

    user = get_or_create_user(uid)
    reward = int(promo["reward_uzs"])
    user["balance"] = int(user.get("balance", 0)) + reward
    promo["used_by"].append(uid)
    save_db(db)
    return web.json_response({"ok": True, "reward": reward, "balance": user["balance"]}, headers={"Access-Control-Allow-Origin": "*"})


async def api_record_order(request: web.Request):
    data = await request.json()
    uid = int(data.get("user_id", 0))
    amount_uzs = int(data.get("amount_uzs", 0))
    cost_usd = float(data.get("api_cost_usd", 0.0))
    user = get_or_create_user(uid)
    if user.get("balance", 0) < amount_uzs:
        return web.json_response({"ok": False, "error": "Balans yetarli emas"}, status=400)

    user["balance"] -= amount_uzs
    user["donated_total"] = int(user.get("donated_total", 0)) + amount_uzs
    order = {
        "user_id": uid,
        "game": str(data.get("game", "")),
        "pack": str(data.get("pack", "")),
        "amount_uzs": amount_uzs,
        "player_id": str(data.get("player_id", "")),
        "time": datetime.now().strftime("%d.%m.%Y %H:%M"),
        "ts": int(time.time()),
    }
    db["orders"].append(order)
    if cost_usd > 0:
        await deduct_api_balance(cost_usd)
    else:
        save_db(db)
    return web.json_response({"ok": True, "balance": user["balance"]}, headers={"Access-Control-Allow-Origin": "*"})


async def main():
    bump_build_version()
    save_db(db)

    app = web.Application(client_max_size=25 * 1024 * 1024)
    app.router.add_get("/", serve_index)
    app.router.add_get("/index.html", serve_index)
    app.router.add_get("/api/config", api_config)
    app.router.add_get("/api/user/{uid}", api_user)
    app.router.add_post("/api/topup-request", api_topup_request)
    app.router.add_post("/api/promo/apply", api_promo_apply)
    app.router.add_post("/api/orders", api_record_order)
    app.router.add_static("/media", MEDIA_DIR)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, API_HOST, API_PORT).start()
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
