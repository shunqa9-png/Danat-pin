import asyncio
import json
import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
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
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://your-miniapp-domain.example/index.html")
API_HOST = os.getenv("HOST", "0.0.0.0")
API_PORT = int(os.getenv("PORT", "8080"))

BASE_DIR = Path(__file__).parent
MEDIA_DIR = BASE_DIR / "media"
DATA_FILE = BASE_DIR / "db.json"

for sub in ["banners", "payments", "games", "currencies", "music", "bg", "stars", "news"]:
    (MEDIA_DIR / sub).mkdir(parents=True, exist_ok=True)


# =========================================================
# BAZA (db.json)
# =========================================================
DEFAULT_DB = {
    "users": {},          # uid -> {first_name, username, last_seen, visits_today, last_day}
    "payments": [],       # [{amount_uzs, method, ts}]
    "orders": [],         # [{user_id, game, pack, amount_uzs, api_cost_usd, player_id, ts}]
    "news": [],           # [{title, text, ts}]
    "api": {
        "active": True,
        "balance_usd": 0.0,
        "alert_threshold_usd": 1.0,
        "alert_sent": False,
    },
    "app_config": {
        "banners": [None, None, None],
        "payment_images": {"card": None, "atm": None},
        "games": [],          # Boshida bo'sh — admin bittalab qo'shadi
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
    return data


def save_db(data: dict) -> None:
    tmp = DATA_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(DATA_FILE)


db = load_db()


def touch_user(message: Message) -> None:
    u = message.from_user
    if not u:
        return
    uid = str(u.id)
    today = datetime.now().strftime("%Y-%m-%d")
    entry = db["users"].get(uid) or {
        "id": u.id,
        "first_name": u.first_name or "",
        "username": u.username or "",
        "joined_at": int(time.time()),
        "visits_today": 0,
        "last_day": today,
    }
    entry["first_name"] = u.first_name or entry["first_name"]
    entry["username"] = u.username or entry["username"]
    entry["last_seen"] = int(time.time())
    if entry.get("last_day") != today:
        entry["last_day"] = today
        entry["visits_today"] = 1
    else:
        entry["visits_today"] = entry.get("visits_today", 0) + 1
    db["users"][uid] = entry
    save_db(db)


def is_admin(user_id: int) -> bool:
    return user_id == ADMIN_ID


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

    # O'yin qo'shish (5 bosqich)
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
            [InlineKeyboardButton(text="🛍 Do‘konga", web_app=WebAppInfo(url=WEBAPP_URL))],
            [
                InlineKeyboardButton(text="🛡 Admin", callback_data="user_admin"),
                InlineKeyboardButton(text="📰 Yangiliklar", callback_data="user_news"),
            ],
        ]
    )


def admin_kb() -> InlineKeyboardMarkup:
    api = db["api"]
    api_status = "🟢 Faol" if api["active"] else "🔴 O‘chirilgan"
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
                InlineKeyboardButton(text="10. Stars rasm", callback_data="adm_stars"),
            ],
            [InlineKeyboardButton(text="📰 Yangilik qo‘shish", callback_data="adm_news_add")],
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
    photo = message.photo[-1]
    file = await bot.get_file(photo.file_id)
    await bot.download_file(file.file_path, destination=dest)
    return f"/media/{dest.relative_to(MEDIA_DIR).as_posix()}"


def apply_blur_30(src: Path, dst: Path) -> str:
    with Image.open(src) as img:
        img = img.convert("RGB")
        # 25-35% blur effektiga mos radius
        radius = max(8, min(img.size) // 32)
        blurred = img.filter(ImageFilter.GaussianBlur(radius=radius))
        blurred.save(dst, format="JPEG", quality=88)
    return f"/media/{dst.relative_to(MEDIA_DIR).as_posix()}"


@router.message(CommandStart())
async def cmd_start(message: Message):
    touch_user(message)
    caption = (
        "✨ <b>Danat Pin</b> botiga xush kelibsiz!\n\n"
        "Kerakli bo‘limni tanlang:"
    )
    banner_1 = db["app_config"]["banners"][0]
    if banner_1 and (MEDIA_DIR / banner_1.replace("/media/", "")).exists():
        photo = FSInputFile(MEDIA_DIR / banner_1.replace("/media/", ""))
        await message.answer_photo(photo=photo, caption=caption, reply_markup=start_kb(), parse_mode="HTML")
    else:
        await message.answer(caption, reply_markup=start_kb(), parse_mode="HTML")


@router.callback_query(F.data == "user_admin")
async def cb_user_admin(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Bu bo‘lim faqat admin uchun.", show_alert=True)
        return
    await call.message.answer("🛡 <b>Admin panel</b>", reply_markup=admin_kb(), parse_mode="HTML")
    await call.answer()


@router.callback_query(F.data == "user_news")
async def cb_user_news(call: CallbackQuery):
    news = db["news"][-5:]
    if not news:
        await call.answer("Hozircha yangiliklar yo‘q.", show_alert=True)
        return
    text = "📰 <b>So‘nggi yangiliklar:</b>\n\n" + "\n\n".join(
        f"• <b>{n['title']}</b>\n{n['text']}" for n in reversed(news)
    )
    await call.message.answer(text, parse_mode="HTML")
    await call.answer()


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return  # Boshqalarga umuman javob bermaydi
    await state.clear()
    await message.answer("🛡 <b>Danat Pin — Admin panel</b>", reply_markup=admin_kb(), parse_mode="HTML")


# ---------------------------------------------------------
# 1. BANNER (1-2-3 alohida)
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_banners")
async def adm_banners(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.banner_1)
    await call.message.answer("1️⃣ <b>1-banner</b> rasmini yuboring:", parse_mode="HTML")
    await call.answer()


@router.message(AdminStates.banner_1, F.photo)
async def got_banner_1(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    url = await save_tg_photo(message, MEDIA_DIR / "banners" / "banner_1.jpg")
    db["app_config"]["banners"][0] = f"{url}?v={int(time.time())}"
    save_db(db)
    await state.set_state(AdminStates.banner_2)
    await message.answer("✅ 1-banner saqlandi. Endi <b>2-banner</b> rasmini yuboring:", parse_mode="HTML")


@router.message(AdminStates.banner_2, F.photo)
async def got_banner_2(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    url = await save_tg_photo(message, MEDIA_DIR / "banners" / "banner_2.jpg")
    db["app_config"]["banners"][1] = f"{url}?v={int(time.time())}"
    save_db(db)
    await state.set_state(AdminStates.banner_3)
    await message.answer("✅ 2-banner saqlandi. Endi <b>3-banner</b> rasmini yuboring:", parse_mode="HTML")


@router.message(AdminStates.banner_3, F.photo)
async def got_banner_3(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    url = await save_tg_photo(message, MEDIA_DIR / "banners" / "banner_3.jpg")
    db["app_config"]["banners"][2] = f"{url}?v={int(time.time())}"
    save_db(db)
    await state.clear()
    await message.answer("✅ Barcha 3 ta banner Mini App’da yangilandi!", reply_markup=admin_kb())


# ---------------------------------------------------------
# 2. TO'LOVLAR STATISTIKASI
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_payments")
async def adm_payments(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    now = int(time.time())
    day_ago = now - 86400
    week_ago = now - 7 * 86400
    month_ago = now - 30 * 86400

    pays = db["payments"]
    day_sum = sum(p["amount_uzs"] for p in pays if p["ts"] >= day_ago)
    week_sum = sum(p["amount_uzs"] for p in pays if p["ts"] >= week_ago)
    month_sum = sum(p["amount_uzs"] for p in pays if p["ts"] >= month_ago)
    total_sum = sum(p["amount_uzs"] for p in pays)

    text = (
        "💎 <b>TO‘LOVLAR STATISTIKASI</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"☀️ <b>Kunlik:</b> <code>{day_sum:,}</code> so‘m\n"
        f"📅 <b>Haftalik:</b> <code>{week_sum:,}</code> so‘m\n"
        f"🗓 <b>Oylik:</b> <code>{month_sum:,}</code> so‘m\n"
        f"💰 <b>Jami tushum:</b> <code>{total_sum:,}</code> so‘m\n"
        f"🧾 <b>Tranzaksiyalar:</b> <code>{len(pays)}</code> ta"
    ).replace(",", " ")
    await call.message.answer(text, parse_mode="HTML", reply_markup=admin_kb())
    await call.answer()


# ---------------------------------------------------------
# 3. BALANS MENYUSI (KARTA & BANKOMAT RASMI)
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_pay_imgs")
async def adm_pay_imgs(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.payment_card)
    await call.message.answer("💳 <b>Karta</b> rasmini yuboring:", parse_mode="HTML")
    await call.answer()


@router.message(AdminStates.payment_card, F.photo)
async def got_card_img(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    url = await save_tg_photo(message, MEDIA_DIR / "payments" / "card.jpg")
    db["app_config"]["payment_images"]["card"] = f"{url}?v={int(time.time())}"
    save_db(db)
    await state.set_state(AdminStates.payment_atm)
    await message.answer("✅ Karta rasmi saqlandi. Endi <b>Bankomat</b> rasmini yuboring:", parse_mode="HTML")


@router.message(AdminStates.payment_atm, F.photo)
async def got_atm_img(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    url = await save_tg_photo(message, MEDIA_DIR / "payments" / "atm.jpg")
    db["app_config"]["payment_images"]["atm"] = f"{url}?v={int(time.time())}"
    save_db(db)
    await state.clear()
    await message.answer("✅ Karta va Bankomat rasmlari saqlandi!", reply_markup=admin_kb())


# ---------------------------------------------------------
# 4. API BALANS & OGOHLANTIRISH (< $1)
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_api")
async def adm_api(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    api = db["api"]
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🔴 O‘chirish" if api["active"] else "🟢 Yoqish",
                    callback_data="api_toggle",
                ),
                InlineKeyboardButton(text="💵 Balans qo‘shish ($)", callback_data="api_add"),
            ],
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="adm_back")],
        ]
    )
    await call.message.answer(
        f"🔌 <b>API HOLATI</b>\n"
        f"Holat: {'Faol' if api['active'] else 'O‘chirilgan'}\n"
        f"Qolgan balans: <b>${api['balance_usd']:.2f}</b>\n"
        f"Ogohlantirish chegarasi: <b>${api['alert_threshold_usd']:.2f}</b>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await call.answer()


@router.callback_query(F.data == "api_toggle")
async def api_toggle(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    db["api"]["active"] = not db["api"]["active"]
    save_db(db)
    await adm_api(call)


@router.callback_query(F.data == "api_add")
async def api_add(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.api_add_usd)
    await call.message.answer("Necha $ qo‘shmoqchisiz? Masalan: <code>2</code> yoki <code>5.5</code>", parse_mode="HTML")
    await call.answer()


@router.message(AdminStates.api_add_usd)
async def got_api_usd(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    try:
        amount = float(message.text.replace(",", ".").strip())
        if amount <= 0:
            raise ValueError()
    except Exception:
        await message.answer("Noto‘g‘ri son. Masalan: <code>2</code>", parse_mode="HTML")
        return
    db["api"]["balance_usd"] = round(db["api"]["balance_usd"] + amount, 4)
    db["api"]["alert_sent"] = db["api"]["balance_usd"] < db["api"]["alert_threshold_usd"]
    save_db(db)
    await state.clear()
    await message.answer(
        f"✅ API balansiga <b>+${amount:.2f}</b> qo‘shildi.\nJoriy balans: <b>${db['api']['balance_usd']:.2f}</b>",
        parse_mode="HTML",
        reply_markup=admin_kb(),
    )


async def deduct_api_balance(cost_usd: float) -> None:
    api = db["api"]
    api["balance_usd"] = round(max(0.0, api["balance_usd"] - cost_usd), 4)
    if api["balance_usd"] < api["alert_threshold_usd"] and not api["alert_sent"]:
        api["alert_sent"] = True
        save_db(db)
        await bot.send_message(
            ADMIN_ID,
            f"⚠️ <b>API balansi kam qoldi!</b>\n"
            f"Qolgan mablag‘: <b>${api['balance_usd']:.2f}</b> (1$ dan kam).\n"
            f"Iltimos, API hisobini to‘ldirib qo‘ying.",
            parse_mode="HTML",
        )
    else:
        save_db(db)


# ---------------------------------------------------------
# 5. O'YINLAR (BO'SH BOSHLANADI, WIZARD 1-5)
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_games")
async def adm_games(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    games = db["app_config"]["games"]
    rows = [[InlineKeyboardButton(text="➕ O‘yin qo‘shish", callback_data="game_add")]]
    for idx, g in enumerate(games):
        rows.append([InlineKeyboardButton(text=f"🗑 {g['name']} (o‘chirish)", callback_data=f"game_del_{idx}")])
    rows.append([InlineKeyboardButton(text="⬅️ Orqaga", callback_data="adm_back")])
    await call.message.answer(
        f"🎮 <b>O‘YINLAR</b> ({len(games)} ta)",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )
    await call.answer()


@router.callback_query(F.data.startswith("game_del_"))
async def game_del(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    idx = int(call.data.split("_")[-1])
    games = db["app_config"]["games"]
    if 0 <= idx < len(games):
        removed = games.pop(idx)
        save_db(db)
        await call.answer(f"{removed['name']} o‘chirildi")
    await adm_games(call)


@router.callback_query(F.data == "game_add")
async def game_add(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.game_photo)
    await call.message.answer("1️⃣ <b>O‘yin rasmi</b>ni yuboring:", parse_mode="HTML")
    await call.answer()


@router.message(AdminStates.game_photo, F.photo)
async def got_game_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    fname = f"game_{int(time.time())}.jpg"
    url = await save_tg_photo(message, MEDIA_DIR / "games" / fname)
    await state.update_data(game_image=url)
    await state.set_state(AdminStates.game_name)
    await message.answer("2️⃣ <b>O‘yin nomi</b>ni yozing (masalan: <code>PUBG MOBILE</code>):", parse_mode="HTML")


@router.message(AdminStates.game_name)
async def got_game_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.update_data(game_name=message.text.strip())
    await state.set_state(AdminStates.game_currency_name)
    await message.answer("3️⃣ <b>O‘yin valyutasi nomi</b>ni yozing (masalan: <code>UC</code>):", parse_mode="HTML")


@router.message(AdminStates.game_currency_name)
async def got_game_currency_name(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    await state.update_data(currency_name=message.text.strip())
    await state.set_state(AdminStates.game_currency_photo)
    await message.answer("4️⃣ <b>Valyuta rasmi</b>ni yuboring:", parse_mode="HTML")


@router.message(AdminStates.game_currency_photo, F.photo)
async def got_game_currency_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    fname = f"curr_{int(time.time())}.jpg"
    url = await save_tg_photo(message, MEDIA_DIR / "currencies" / fname)
    await state.update_data(currency_image=url)
    await state.set_state(AdminStates.game_packages)
    await message.answer(
        "5️⃣ <b>Paketlar</b>ni yuboring (har birini yangi qatorda, bir nechta birdaniga):\n\n"
        "Masalan:\n"
        "<code>60 UC = 11000\n325 UC = 58000\n660 UC = 115000</code>",
        parse_mode="HTML",
    )


@router.message(AdminStates.game_packages)
async def got_game_packages(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    packages = []
    for line in message.text.splitlines():
        if "=" not in line:
            continue
        left, right = line.split("=", 1)
        qty = left.strip()
        price_digits = "".join(ch for ch in right if ch.isdigit())
        if qty and price_digits:
            packages.append({"qty": qty, "price": int(price_digits)})

    if not packages:
        await message.answer("Kamida bitta paketni <code>60 UC = 11000</code> ko‘rinishida kiriting.", parse_mode="HTML")
        return

    data = await state.get_data()
    new_game = {
        "name": data["game_name"],
        "badge": data["currency_name"],
        "image": data["game_image"],
        "currency_image": data["currency_image"],
        "rating": "5",
        "packages": packages,
    }
    db["app_config"]["games"].append(new_game)
    save_db(db)
    await state.clear()
    await message.answer(
        f"✅ <b>{new_game['name']}</b> qo‘shildi ({len(packages)} ta paket)!",
        parse_mode="HTML",
        reply_markup=admin_kb(),
    )


# ---------------------------------------------------------
# 6. MUSIQA (MINI APP'DA 50% OVOZ)
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_music")
async def adm_music(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.music_upload)
    await call.message.answer("🎵 Hohlagan musiqa faylini yuboring (Mini App’da 50% ovozda chalinadi):")
    await call.answer()


@router.message(AdminStates.music_upload, F.audio | F.voice | F.document)
async def got_music(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    tg_file = message.audio or message.voice or message.document
    file = await bot.get_file(tg_file.file_id)
    ext = Path(file.file_path).suffix or ".mp3"
    dest = MEDIA_DIR / "music" / f"bg_music{ext}"
    await bot.download_file(file.file_path, destination=dest)
    db["app_config"]["music"] = {
        "url": f"/media/music/{dest.name}?v={int(time.time())}",
        "volume": 0.5,
    }
    save_db(db)
    await state.clear()
    await message.answer("✅ Musiqa serverga yuklandi (50% ovoz).", reply_markup=admin_kb())


# ---------------------------------------------------------
# 7. REKLAMA (RASM, OVOZ, MATN, PREMIUM EMOJI/ENTITIES)
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_broadcast")
async def adm_broadcast(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.broadcast_msg)
    await call.message.answer(
        "📣 Reklama xabarini yuboring (rasm+matn, faqat rasm, ovoz, video, oddiy matn yoki Premium emoji)."
    )
    await call.answer()


@router.message(AdminStates.broadcast_msg)
async def got_broadcast(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    user_ids = [int(uid) for uid in db["users"].keys()]
    sent, failed = 0, 0
    for uid in user_ids:
        try:
            await bot.copy_message(chat_id=uid, from_chat_id=message.chat.id, message_id=message.message_id)
            sent += 1
            await asyncio.sleep(0.04)
        except Exception:
            failed += 1
    await state.clear()
    await message.answer(
        f"✅ Reklama yuborildi.\nYetib bordi: <b>{sent}</b>\nXato: <b>{failed}</b>",
        parse_mode="HTML",
        reply_markup=admin_kb(),
    )


# ---------------------------------------------------------
# 8. STATISTIKA
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_stats")
async def adm_stats(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    now = int(time.time())
    today = datetime.now().strftime("%Y-%m-%d")
    users = list(db["users"].values())
    total_users = len(users)
    live_users = sum(1 for u in users if now - u.get("last_seen", 0) <= 86400)
    today_entered = sum(1 for u in users if u.get("last_day") == today)

    donor_totals = {}
    for o in db["orders"]:
        donor_totals[o["user_id"]] = donor_totals.get(o["user_id"], 0) + o["amount_uzs"]
    top_donors = sorted(donor_totals.items(), key=lambda x: x[1], reverse=True)[:5]
    top_text = "\n".join(
        f"  {i+1}. ID <code>{uid}</code> — <b>{amt:,}</b> so‘m".replace(",", " ")
        for i, (uid, amt) in enumerate(top_donors)
    ) or "  Hali yo‘q"

    text = (
        "📊 <b>STATISTIKA</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        f"👥 Jami foydalanuvchilar: <b>{total_users}</b>\n"
        f"🟢 Jonli (24 soat): <b>{live_users}</b>\n"
        f"🚪 Bugun kirganlar: <b>{today_entered}</b>\n"
        f"🛒 Buyurtmalar: <b>{len(db['orders'])}</b>\n\n"
        f"🏆 <b>Faol donaterlar:</b>\n{top_text}"
    )
    await call.message.answer(text, parse_mode="HTML", reply_markup=admin_kb())
    await call.answer()


# ---------------------------------------------------------
# 9. ORQA FON (RASM 25-35% BLUR / VIDEO 3-4s)
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_bg")
async def adm_bg(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        return
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🖼 Rasm (Blur)", callback_data="bg_photo"),
                InlineKeyboardButton(text="🎬 Video (3-4s)", callback_data="bg_video"),
            ],
            [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="adm_back")],
        ]
    )
    await call.message.answer("🎨 Orqa fon turini tanlang:", reply_markup=kb)
    await call.answer()


@router.callback_query(F.data == "bg_photo")
async def bg_photo(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.bg_photo)
    await call.message.answer("Orqa fon uchun rasm yuboring (avtomatik ~30% blur qo‘yiladi):")
    await call.answer()


@router.message(AdminStates.bg_photo, F.photo)
async def got_bg_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    raw = MEDIA_DIR / "bg" / "raw_bg.jpg"
    blurred = MEDIA_DIR / "bg" / "blurred_bg.jpg"
    await save_tg_photo(message, raw)
    url = apply_blur_30(raw, blurred)
    db["app_config"]["background"] = {"type": "image", "url": f"{url}?v={int(time.time())}"}
    save_db(db)
    await state.clear()
    await message.answer("✅ Blur qo‘yilgan orqa fon rasm saqlandi!", reply_markup=admin_kb())


@router.callback_query(F.data == "bg_video")
async def bg_video(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.bg_video)
    await call.message.answer("3–4 soniyalik qayta aylanuvchi (loop) video yuboring:")
    await call.answer()


@router.message(AdminStates.bg_video, F.video | F.animation)
async def got_bg_video(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    vid = message.video or message.animation
    file = await bot.get_file(vid.file_id)
    dest = MEDIA_DIR / "bg" / "bg_loop.mp4"
    await bot.download_file(file.file_path, destination=dest)
    db["app_config"]["background"] = {"type": "video", "url": f"/media/bg/bg_loop.mp4?v={int(time.time())}"}
    save_db(db)
    await state.clear()
    await message.answer("✅ Orqa fon video saqlandi!", reply_markup=admin_kb())


# ---------------------------------------------------------
# 10. STARS RASM
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_stars")
async def adm_stars(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.stars_photo)
    await call.message.answer("⭐️ Stars bo‘limi uchun yangi rasm yuboring:")
    await call.answer()


@router.message(AdminStates.stars_photo, F.photo)
async def got_stars_photo(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    url = await save_tg_photo(message, MEDIA_DIR / "stars" / "stars.jpg")
    db["app_config"]["stars_image"] = f"{url}?v={int(time.time())}"
    save_db(db)
    await state.clear()
    await message.answer("✅ Stars rasmi yangilandi!", reply_markup=admin_kb())


# ---------------------------------------------------------
# YANGILIK QO'SHISH
# ---------------------------------------------------------
@router.callback_query(F.data == "adm_news_add")
async def adm_news_add(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.set_state(AdminStates.news_post)
    await call.message.answer("Yangilikni <code>Sarlavha | Matn</code> ko‘rinishida yuboring:", parse_mode="HTML")
    await call.answer()


@router.message(AdminStates.news_post)
async def got_news_post(message: Message, state: FSMContext):
    if not is_admin(message.from_user.id):
        return
    if "|" in message.text:
        title, text = [x.strip() for x in message.text.split("|", 1)]
    else:
        title, text = "Yangilik", message.text.strip()
    db["news"].append({"title": title, "text": text, "ts": int(time.time())})
    save_db(db)
    await state.clear()
    await message.answer("✅ Yangilik qo‘shildi!", reply_markup=admin_kb())


@router.callback_query(F.data == "adm_back")
async def adm_back(call: CallbackQuery, state: FSMContext):
    if not is_admin(call.from_user.id):
        return
    await state.clear()
    await call.message.edit_text("🛡 <b>Danat Pin — Admin panel</b>", parse_mode="HTML", reply_markup=admin_kb())
    await call.answer()


# =========================================================
# MINI APP REST API (aiohttp)
# =========================================================
async def api_config(request: web.Request):
    return web.json_response(db["app_config"], headers={"Access-Control-Allow-Origin": "*"})


async def api_record_payment(request: web.Request):
    data = await request.json()
    amount_uzs = int(data.get("amount_uzs", 0))
    method = str(data.get("method", "card"))
    if amount_uzs > 0:
        db["payments"].append({"amount_uzs": amount_uzs, "method": method, "ts": int(time.time())})
        save_db(db)
    return web.json_response({"ok": True}, headers={"Access-Control-Allow-Origin": "*"})


async def api_record_order(request: web.Request):
    data = await request.json()
    cost_usd = float(data.get("api_cost_usd", 0.0))
    order = {
        "user_id": int(data.get("user_id", 0)),
        "game": str(data.get("game", "")),
        "pack": str(data.get("pack", "")),
        "amount_uzs": int(data.get("amount_uzs", 0)),
        "api_cost_usd": cost_usd,
        "player_id": str(data.get("player_id", "")),
        "ts": int(time.time()),
    }
    db["orders"].append(order)
    if cost_usd > 0:
        await deduct_api_balance(cost_usd)
    else:
        save_db(db)
    return web.json_response({"ok": True, "api_balance_usd": db["api"]["balance_usd"]}, headers={"Access-Control-Allow-Origin": "*"})


async def main():
    app = web.Application()
    app.router.add_get("/api/config", api_config)
    app.router.add_post("/api/payments", api_record_payment)
    app.router.add_post("/api/orders", api_record_order)
    app.router.add_static("/media", MEDIA_DIR)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, API_HOST, API_PORT)
    await site.start()

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
