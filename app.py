import asyncio
import logging
import random
import datetime
import json
import os
from typing import Dict, List, Optional

from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, WebAppInfo
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.exceptions import TelegramBadRequest

# ---------- НАСТРОЙКИ ----------
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = [123456789]  # замените на реальные Telegram ID админов
DATA_FILE = "bot_data.json"

# ---------- ЗАГРУЗКА / СОХРАНЕНИЕ ----------
def load_data() -> dict:
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}

def save_data(data: dict):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, default=str)

# Глобальные данные (в памяти)
data = load_data()
users = data.get("users", {})               # {user_id: {...}}
feedback_list = data.get("feedback", [])    # [{user_id, text, date}]
daily_quests = data.get("daily_quests", {}) # {user_id: {quests: [...], date: ...}}
settings = data.get("settings", {
    "total_clicks": 0,
    "jackpot": 1000,
    "jackpot_tickets": {},
    "last_jackpot_reset": str(datetime.date.today())
})

def persist():
    data["users"] = users
    data["feedback"] = feedback_list
    data["daily_quests"] = daily_quests
    data["settings"] = settings
    save_data(data)

# Инициализация нового пользователя
def init_user(user_id: int, name: str) -> dict:
    if str(user_id) not in users:
        users[str(user_id)] = {
            "name": name,
            "clicks": 0,
            "ref_count": 0,
            "ref_by": None,
            "balance": 0,
            "xp": 0,
            "level": 1,
            "daily_bonus_date": None,
            "roulette_wins": 0,
            "achievements": [],
            "shop_boost": None,   # например {"type": "double_daily", "end_date": ...}
            "ref_code": f"ref_{user_id}_{random.randint(1000,9999)}"
        }
        persist()
    return users[str(user_id)]

def get_user(user_id: int) -> dict:
    return users.get(str(user_id))

def update_user(user_id: int, **kwargs):
    u = get_user(user_id)
    if u:
        u.update(kwargs)
        persist()

# ---------- КАЗИНО (как в задании) ----------
CASINO_SITES = {
    "zooma": {"name": "ZOOMA", "url": "https://zref.pro/15996", "bonus": "100% до $500", "emoji": "🎰", "color": "🟡"},
    "trix": {"name": "TRIX", "url": "https://trx.social/refs/vumsabi500my3xkm", "bonus": "200% на депозит", "emoji": "🎲", "color": "🔵"},
    "randx": {"name": "RANDX", "url": "https://localscope.net/?i=917384", "bonus": "150₽ за подписку в ТГ", "emoji": "⭐", "color": "🟣"},
    "hotskins": {"name": "HOTSKINS", "url": "https://long-voyage.com/?i=1354221", "bonus": "Эксклюзивные скины", "emoji": "🔥", "color": "🔴"},
    "bublik": {"name": "BUBLIK", "url": "https://trackwindowroad.fun/?referral=354075", "bonus": "Кешбек 10%", "emoji": "🍩", "color": "🟠"},
    "luckyduck": {"name": "LUCKY DUCK", "url": "https://utms.me/cRRKj", "bonus": "100% бонус", "emoji": "🦆", "color": "🟢"}
}

# ---------- СОСТОЯНИЯ FSM ----------
class FeedbackState(StatesGroup):
    waiting_text = State()

class AdminBroadcast(StatesGroup):
    waiting_message = State()

class LotteryState(StatesGroup):
    choosing_tickets = State()

class PromoState(StatesGroup):
    entering_code = State()

# ---------- БОТ И ДИСПЕТЧЕР ----------
bot = Bot(token=BOT_TOKEN)
storage = MemoryStorage()
dp = Dispatcher(storage=storage)

# ---------- УРОВНИ И ОПЫТ ----------
def xp_for_next_level(level: int) -> int:
    return 50 * level  # 50, 100, 150...

def add_xp(user_id: int, amount: int):
    u = get_user(user_id)
    if not u:
        return
    u["xp"] += amount
    needed = xp_for_next_level(u["level"])
    while u["xp"] >= needed:
        u["xp"] -= needed
        u["level"] += 1
        needed = xp_for_next_level(u["level"])
        # Награда за уровень
        u["balance"] += 20 * u["level"]
    persist()

# ---------- ДОСТИЖЕНИЯ ----------
def check_achievements(user_id: int):
    u = get_user(user_id)
    if not u:
        return
    ach = u.setdefault("achievements", [])
    def add_if(achievement: str, condition: bool):
        if condition and achievement not in ach:
            ach.append(achievement)
            return True
        return False

    if add_if("novice", u["clicks"] >= 1):
        asyncio.create_task(bot.send_message(user_id, "🏅 Достижение: *Новичок* (1 переход)"))
    if add_if("gambler", u["clicks"] >= 10):
        asyncio.create_task(bot.send_message(user_id, "🎖️ Достижение: *Игрок* (10 переходов)"))
    if add_if("highroller", u["clicks"] >= 100):
        asyncio.create_task(bot.send_message(user_id, "👑 Достижение: *Хайроллер* (100 переходов)"))
    if add_if("referral_1", u["ref_count"] >= 1):
        asyncio.create_task(bot.send_message(user_id, "🤝 Достижение: *Друг* (1 реферал)"))
    if add_if("referral_10", u["ref_count"] >= 10):
        asyncio.create_task(bot.send_message(user_id, "🌟 Достижение: *Популярный* (10 рефералов)"))
    if add_if("roulette_win", u.get("roulette_wins", 0) >= 5):
        asyncio.create_task(bot.send_message(user_id, "🎰 Достижение: *Везунчик* (5 побед в рулетке)"))
    persist()

# ---------- ЕЖЕДНЕВНЫЕ КВЕСТЫ ----------
QUESTS_TEMPLATES = [
    {"desc": "Перейти в {casino}", "type": "click_casino", "target": 1},
    {"desc": "Сыграть в рулетку", "type": "roulette", "target": 2},
    {"desc": "Пригласить друга", "type": "referral", "target": 1},
    {"desc": "Перейти в казино {casino}", "type": "click_casino", "target": 1},
    {"desc": "Сыграть в рулетку", "type": "roulette", "target": 1},
]

def generate_daily_quests(user_id: int) -> List[dict]:
    today = str(datetime.date.today())
    if str(user_id) in daily_quests and daily_quests[str(user_id)].get("date") == today:
        return daily_quests[str(user_id)]["quests"]

    quests = []
    # Выбираем 2 случайных квеста
    for _ in range(2):
        template = random.choice(QUESTS_TEMPLATES)
        quest = template.copy()
        if "{casino}" in quest["desc"]:
            casino_key = random.choice(list(CASINO_SITES.keys()))
            quest["desc"] = quest["desc"].format(casino=CASINO_SITES[casino_key]["name"])
            quest["casino"] = casino_key
        quest["progress"] = 0
        quests.append(quest)

    daily_quests[str(user_id)] = {"quests": quests, "date": today, "completed": False}
    persist()
    return quests

def update_quest_progress(user_id: int, quest_type: str, casino_key: str = None):
    today = str(datetime.date.today())
    if str(user_id) not in daily_quests or daily_quests[str(user_id)]["date"] != today:
        generate_daily_quests(user_id)
    dq = daily_quests[str(user_id)]
    if dq["completed"]:
        return
    for q in dq["quests"]:
        if q["type"] == quest_type and q["progress"] < q["target"]:
            if quest_type == "click_casino":
                if casino_key and q.get("casino") == casino_key:
                    q["progress"] += 1
            else:
                q["progress"] += 1
    # Проверка выполнения всех
    if all(q["progress"] >= q["target"] for q in dq["quests"]) and not dq.get("completed"):
        dq["completed"] = True
        u = get_user(user_id)
        if u:
            u["balance"] += 150
            add_xp(user_id, 30)
            asyncio.create_task(bot.send_message(user_id, "🎯 Все ежедневные задания выполнены! +150 монет и опыт."))
    persist()

# ---------- МАГАЗИН (внутриигровые предметы) ----------
SHOP_ITEMS = {
    "double_daily": {"name": "Удвоение бонуса (24ч)", "price": 200, "desc": "Утраивает ежедневный бонус на 1 день."},
    "roulette_boost": {"name": "Шанс +10% в рулетке", "price": 300, "desc": "Повышает шанс победы на 10% (до конца дня)."},
    "xp_boost": {"name": "Ускорение опыта (24ч)", "price": 150, "desc": "Удваивает получаемый опыт на 24 часа."},
    "custom_ref": {"name": "Кастомная реф-ссылка", "price": 500, "desc": "Позволяет установить своё слово в реф-ссылке."},
}

# ---------- КЛАВИАТУРЫ ----------
def main_menu_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="🎰 Казино", callback_data="menu_casino")
    builder.button(text="🎁 Бонусы и задания", callback_data="menu_bonuses")
    builder.button(text="🎲 Мини-игры", callback_data="menu_games")
    builder.button(text="👥 Рефералы", callback_data="menu_referrals")
    builder.button(text="🏆 Лидеры", callback_data="menu_top")
    builder.button(text="💼 Профиль и магазин", callback_data="menu_profile")
    builder.button(text="📨 Поддержка", callback_data="menu_support")
    builder.button(text="ℹ️ О боте", callback_data="menu_about")
    builder.adjust(2)
    return builder.as_markup()

def casino_list_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for key, casino in CASINO_SITES.items():
        builder.button(text=f"{casino['emoji']} {casino['name']}", callback_data=f"casino_{key}")
    builder.adjust(2)
    builder.row(InlineKeyboardButton(text="◀️ Главное меню", callback_data="main_menu"))
    return builder.as_markup()

# ---------- ОБРАБОТЧИКИ КОМАНД ----------
@dp.message(Command("start"))
async def cmd_start(message: types.Message, command: CommandObject):
    user_id = message.from_user.id
    name = message.from_user.first_name
    init_user(user_id, name)

    # Реферальная обработка
    args = command.args
    if args and args.startswith("ref_"):
        ref_code = args
        for uid, u in users.items():
            if u.get("ref_code") == ref_code and int(uid) != user_id:
                u_ref_by = u.get("ref_by")
                if not u_ref_by:  # только один раз
                    update_user(user_id, ref_by=int(uid))
                    update_user(int(uid), ref_count=users[uid]["ref_count"] + 1)
                    # Бонусы рефереру 1-го уровня
                    update_user(int(uid), balance=users[uid]["balance"] + 25)
                    await bot.send_message(int(uid), f"🎉 Новый реферал 1-го уровня! +25 монет.")
                    # Бонус рефереру 2-го уровня (если есть)
                    u2_ref_by = users[uid].get("ref_by")
                    if u2_ref_by and u2_ref_by != user_id:
                        update_user(u2_ref_by, balance=users[str(u2_ref_by)]["balance"] + 10)
                        await bot.send_message(u2_ref_by, f"🎉 Реферал вашего реферала пришёл! +10 монет.")
                    break

    await message.answer(
        f"🌟 <b>ДОБРО ПОЖАЛОВАТЬ, {name}!</b> 🌟\n\n"
        f"🎰 Лучшие онлайн-казино США 2026\n"
        f"✅ Все площадки проверены\n"
        f"🔥 Максимальные бонусы\n"
        f"💎 Мгновенные выплаты\n\n"
        f"<i>Нажми на кнопку ниже, чтобы начать зарабатывать!</i>",
        reply_markup=main_menu_keyboard(),
        parse_mode="HTML"
    )

# ---------- Главное меню (колбэки) ----------
@dp.callback_query(F.data == "main_menu")
async def go_main_menu(callback: types.CallbackQuery):
    await callback.message.edit_text(
        f"🌟 <b>ГЛАВНОЕ МЕНЮ</b> 🌟\n\nВыберите раздел:",
        reply_markup=main_menu_keyboard(),
        parse_mode="HTML"
    )

# ========== РАЗДЕЛ: КАЗИНО ==========
@dp.callback_query(F.data == "menu_casino")
async def show_casino_list(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "🎰 <b>НАШИ КАЗИНО-ПАРТНЁРЫ</b> 🎰\n\nВыберите площадку для перехода:",
        reply_markup=casino_list_keyboard(),
        parse_mode="HTML"
    )

@dp.callback_query(F.data.startswith("casino_"))
async def casino_detail(callback: types.CallbackQuery):
    casino_key = callback.data.removeprefix("casino_")
    casino = CASINO_SITES.get(casino_key)
    if not casino:
        await callback.answer("Ошибка")
        return
    user_id = callback.from_user.id
    u = get_user(user_id)
    if u:
        u["clicks"] += 1
        settings["total_clicks"] = settings.get("total_clicks", 0) + 1
        add_xp(user_id, 5)
        check_achievements(user_id)
        update_quest_progress(user_id, "click_casino", casino_key)
    await callback.message.edit_text(
        f"{casino['color']}━━━━━━━━━━━━━━━━━━{casino['color']}\n"
        f"{casino['emoji']} <b>{casino['name']}</b> {casino['emoji']}\n"
        f"{casino['color']}━━━━━━━━━━━━━━━━━━{casino['color']}\n\n"
        f"🎁 Бонус: {casino['bonus']}\n"
        f"🔗 <a href='{casino['url']}'>Перейти на сайт</a>\n"
        f"📊 Ваших переходов: {u.get('clicks', 0)}\n\n"
        f"⭐ <b>Оцените казино:</b>",
        reply_markup=InlineKeyboardBuilder(
            [
                [InlineKeyboardButton(text="⭐ ОЦЕНИТЬ", callback_data=f"rate_{casino_key}")],
                [InlineKeyboardButton(text="◀️ К списку казино", callback_data="menu_casino"),
                 InlineKeyboardButton(text="🏠 Главная", callback_data="main_menu")]
            ]
        ).as_markup(),
        parse_mode="HTML", disable_web_page_preview=True
    )
    await callback.answer()

# (Реализацию оценки оставлю как заглушку – можно сохранять в отдельную структуру)

# ========== БОНУСЫ И ЗАДАНИЯ ==========
@dp.callback_query(F.data == "menu_bonuses")
async def bonuses_section(callback: types.CallbackQuery):
    kb = InlineKeyboardBuilder()
    kb.button(text="🎁 Ежедневный бонус", callback_data="get_daily")
    kb.button(text="📋 Ежедневные задания", callback_data="daily_tasks")
    kb.button(text="💻 Промокод", callback_data="promo_start")
    kb.button(text="◀️ Главное меню", callback_data="main_menu")
    kb.adjust(2)
    await callback.message.edit_text("🎁 <b>БОНУСЫ И ЗАДАНИЯ</b>", reply_markup=kb.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data == "get_daily")
async def daily_bonus_collect(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    u = get_user(user_id)
    if not u:
        return
    today = str(datetime.date.today())
    if u.get("daily_bonus_date") == today:
        await callback.answer("❌ Вы уже получали бонус сегодня!", show_alert=True)
        return
    base_bonus = random.randint(50, 200)
    # Учет бустеров
    if u.get("shop_boost") and u["shop_boost"].get("type") == "double_daily" and u["shop_boost"].get("end_date") >= today:
        base_bonus *= 3
    u["balance"] += base_bonus
    u["daily_bonus_date"] = today
    add_xp(user_id, 10)
    update_quest_progress(user_id, "daily_bonus")  # если есть квест
    persist()
    await callback.message.edit_text(
        f"🎁 <b>ЕЖЕДНЕВНЫЙ БОНУС</b> 🎁\n\nВы получили <b>{base_bonus} монет</b>!\n💰 Баланс: {u['balance']}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="◀️ Назад", callback_data="menu_bonuses")]
        ]),
        parse_mode="HTML"
    )

@dp.callback_query(F.data == "daily_tasks")
async def daily_tasks(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    quests = generate_daily_quests(user_id)
    dq = daily_quests.get(str(user_id), {})
    completed = dq.get("completed", False)
    text = "📋 <b>ЕЖЕДНЕВНЫЕ ЗАДАНИЯ</b>\n\n"
    for q in quests:
        progress = q.get("progress", 0)
        target = q["target"]
        text += f"🔹 {q['desc']}: {progress}/{target}\n"
    if completed:
        text += "\n✅ Все задания выполнены! Награда получена."
    text += f"\n💰 Награда: 150 монет + опыт"
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Назад", callback_data="menu_bonuses")]
    ]), parse_mode="HTML")

@dp.callback_query(F.data == "promo_start")
async def promo_enter(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.answer("Введите промокод:")
    await state.set_state(PromoState.entering_code)

@dp.message(PromoState.entering_code)
async def promo_check(message: types.Message, state: FSMContext):
    # Для примера — простой промокод "BONUS100"
    if message.text.upper() == "BONUS100":
        uid = message.from_user.id
        u = get_user(uid)
        if u:
            u["balance"] += 100
            persist()
            await message.answer("✅ Промокод активирован! +100 монет.")
    else:
        await message.answer("❌ Неверный промокод.")
    await state.clear()

# ========== МИНИ-ИГРЫ ==========
@dp.callback_query(F.data == "menu_games")
async def games_menu(callback: types.CallbackQuery):
    kb = InlineKeyboardBuilder()
    kb.button(text="🎡 Рулетка", callback_data="game_roulette")
    kb.button(text="🎟️ Лотерея (Джекпот)", callback_data="game_lottery")
    kb.button(text="◀️ Главное меню", callback_data="main_menu")
    await callback.message.edit_text("🎲 <b>МИНИ-ИГРЫ</b>", reply_markup=kb.as_markup(), parse_mode="HTML")

# Рулетка (уже была, доработанная)
@dp.callback_query(F.data == "game_roulette")
async def roulette_hub(callback: types.CallbackQuery):
    await callback.message.edit_text(
        "🎡 <b>РУЛЕТКА</b>\n\nВыберите ставку:",
        reply_markup=InlineKeyboardBuilder([
            [InlineKeyboardButton(text="10 монет", callback_data="roulette_10"),
             InlineKeyboardButton(text="50 монет", callback_data="roulette_50"),
             InlineKeyboardButton(text="100 монет", callback_data="roulette_100")],
            [InlineKeyboardButton(text="◀️ Назад", callback_data="menu_games")]
        ]).as_markup(), parse_mode="HTML"
    )

@dp.callback_query(F.data.startswith("roulette_"))
async def roulette_bet(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    u = get_user(user_id)
    if not u:
        return
    try:
        bet = int(callback.data.removeprefix("roulette_"))
    except:
        return
    if u["balance"] < bet:
        await callback.answer("Недостаточно монет", show_alert=True)
        return
    u["balance"] -= bet
    # Шанс выигрыша базовый 45%, с бустом +10%
    win_chance = 0.45
    boost = u.get("shop_boost")
    if boost and boost.get("type") == "roulette_boost" and boost.get("end_date") >= str(datetime.date.today()):
        win_chance += 0.10
    win = random.random() < win_chance
    if win:
        win_amount = bet * 2
        u["balance"] += win_amount
        u["roulette_wins"] = u.get("roulette_wins", 0) + 1
        msg = f"🎉 Победа! +{win_amount} монет."
    else:
        msg = f"😢 Проигрыш. -{bet} монет."
    add_xp(user_id, 3)
    check_achievements(user_id)
    update_quest_progress(user_id, "roulette")
    persist()
    await callback.message.edit_text(
        f"🎡 Результат: {msg}\n💰 Баланс: {u['balance']}",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🎲 Играть снова", callback_data="game_roulette")],
            [InlineKeyboardButton(text="◀️ Мини-игры", callback_data="menu_games")]
        ])
    )
    await callback.answer()

# Лотерея
@dp.callback_query(F.data == "game_lottery")
async def lottery_info(callback: types.CallbackQuery):
    jackpot = settings.get("jackpot", 1000)
    await callback.message.edit_text(
        f"🎟️ <b>ЛОТЕРЕЯ (ДЖЕКПОТ)</b>\n\n"
        f"💰 Текущий джекпот: <b>{jackpot} монет</b>\n"
        f"🎫 Стоимость билета: 20 монет\n"
        f"⏳ Розыгрыш каждый день в 21:00 МСК\n\n"
        f"Купите билеты и увеличьте шансы!",
        reply_markup=InlineKeyboardBuilder([
            [InlineKeyboardButton(text="🎫 Купить билет", callback_data="lottery_buy")],
            [InlineKeyboardButton(text="◀️ Мини-игры", callback_data="menu_games")]
        ]).as_markup(),
        parse_mode="HTML"
    )

@dp.callback_query(F.data == "lottery_buy")
async def lottery_buy_tickets(callback: types.CallbackQuery, state: FSMContext):
    await callback.message.answer("Введите количество билетов (1-10):")
    await state.set_state(LotteryState.choosing_tickets)

@dp.message(LotteryState.choosing_tickets)
async def lottery_buy_process(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    u = get_user(user_id)
    try:
        amount = int(message.text)
        if amount < 1 or amount > 10:
            raise ValueError
    except:
        await message.answer("Введите число от 1 до 10.")
        return
    cost = amount * 20
    if u["balance"] < cost:
        await message.answer("❌ Недостаточно средств.")
        await state.clear()
        return
    u["balance"] -= cost
    settings["jackpot"] = settings.get("jackpot", 1000) + cost
    tickets = settings.setdefault("jackpot_tickets", {})
    tickets[str(user_id)] = tickets.get(str(user_id), 0) + amount
    persist()
    await message.answer(f"✅ Куплено {amount} билетов! Джекпот теперь {settings['jackpot']} монет.")
    await state.clear()

async def lottery_draw():
    """Вызывается ежедневно по расписанию."""
    tickets = settings.get("jackpot_tickets", {})
    if not tickets:
        return
    # Выбор победителя с весами
    participants = []
    weights = []
    for uid, count in tickets.items():
        participants.append(int(uid))
        weights.append(count)
    winner = random.choices(participants, weights=weights, k=1)[0]
    jackpot = settings["jackpot"]
    winner_u = get_user(winner)
    if winner_u:
        winner_u["balance"] += jackpot
        await bot.send_message(winner, f"🏆🎉 Вы выиграли джекпот! +{jackpot} монет!")
    # Сброс
    settings["jackpot"] = 1000
    settings["jackpot_tickets"] = {}
    persist()

# ========== РЕФЕРАЛЫ ==========
@dp.callback_query(F.data == "menu_referrals")
async def referrals_section(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    u = get_user(user_id)
    if not u:
        return
    ref_link = f"https://t.me/{(await bot.get_me()).username}?start={u.get('ref_code')}"
    text = (
        f"👥 <b>РЕФЕРАЛЬНАЯ СИСТЕМА</b>\n\n"
        f"🔗 Ваша ссылка:\n<code>{ref_link}</code>\n\n"
        f"📊 Рефералов 1-го уровня: {u['ref_count']}\n"
        f"💰 Награда за друга: 25 монет\n"
        f"💵 Реферал друга: ещё 10 монет\n\n"
        f"<i>Делитесь ссылкой и получайте монеты!</i>"
    )
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📋 Скопировать", callback_data="copy_ref")],
        [InlineKeyboardButton(text="◀️ Главное меню", callback_data="main_menu")]
    ]), parse_mode="HTML")

# ========== ЛИДЕРЫ ==========
@dp.callback_query(F.data == "menu_top")
async def leaderboard(callback: types.CallbackQuery):
    sorted_users = sorted(users.items(), key=lambda x: x[1]["clicks"], reverse=True)[:10]
    text = "🏆 <b>ТОП-10 ИГРОКОВ</b>\n\n"
    for i, (uid, data) in enumerate(sorted_users, 1):
        name = data["name"][:15]
        text += f"{i}. {name} — {data['clicks']} переходов, ур.{data['level']}\n"
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Главное меню", callback_data="main_menu")]
    ]), parse_mode="HTML")

# ========== ПРОФИЛЬ И МАГАЗИН ==========
@dp.callback_query(F.data == "menu_profile")
async def profile_menu(callback: types.CallbackQuery):
    user_id = callback.from_user.id
    u = get_user(user_id)
    if not u:
        return
    text = (
        f"💼 <b>ПРОФИЛЬ</b>\n"
        f"👤 Имя: {u['name']}\n"
        f"🆔 ID: <code>{user_id}</code>\n"
        f"⭐ Уровень: {u['level']} (опыт: {u['xp']}/{xp_for_next_level(u['level'])})\n"
        f"💰 Баланс: {u['balance']} монет\n"
        f"🔗 Переходы: {u['clicks']}\n"
        f"👥 Рефералы: {u['ref_count']}\n"
        f"🏅 Достижения: {', '.join(u['achievements']) if u['achievements'] else 'нет'}\n"
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="🛒 Магазин", callback_data="shop")
    kb.button(text="◀️ Главное меню", callback_data="main_menu")
    await callback.message.edit_text(text, reply_markup=kb.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data == "shop")
async def shop_list(callback: types.CallbackQuery):
    text = "🛒 <b>МАГАЗИН</b>\n\n"
    kb = InlineKeyboardBuilder()
    for item_id, item in SHOP_ITEMS.items():
        text += f"• {item['name']} — {item['price']} монет\n"
        kb.button(text=f"{item['name']} - {item['price']}💰", callback_data=f"buy_{item_id}")
    kb.button(text="◀️ Назад", callback_data="menu_profile")
    kb.adjust(1)
    await callback.message.edit_text(text, reply_markup=kb.as_markup(), parse_mode="HTML")

@dp.callback_query(F.data.startswith("buy_"))
async def buy_item(callback: types.CallbackQuery):
    item_id = callback.data.removeprefix("buy_")
    item = SHOP_ITEMS.get(item_id)
    if not item:
        return
    user_id = callback.from_user.id
    u = get_user(user_id)
    if u["balance"] < item["price"]:
        await callback.answer("Недостаточно монет", show_alert=True)
        return
    u["balance"] -= item["price"]
    today = str(datetime.date.today())
    end_date = str(datetime.date.today() + datetime.timedelta(days=1))
    if item_id == "double_daily":
        u["shop_boost"] = {"type": "double_daily", "end_date": end_date}
    elif item_id == "roulette_boost":
        u["shop_boost"] = {"type": "roulette_boost", "end_date": end_date}
    elif item_id == "xp_boost":
        u["shop_boost"] = {"type": "xp_boost", "end_date": end_date}
    elif item_id == "custom_ref":
        # Заглушка: можно дать возможность ввести кастомное слово
        u["custom_ref"] = True
    persist()
    await callback.answer(f"Куплено: {item['name']}", show_alert=True)

# ========== ПОДДЕРЖКА ==========
@dp.callback_query(F.data == "menu_support")
async def support_msg(callback: types.CallbackQuery):
    await callback.message.answer("✍️ Напишите ваше сообщение в поддержку:")
    await dp.fsm.set_state(FeedbackState.waiting_text)

@dp.message(FeedbackState.waiting_text)
async def feedback_receive(message: types.Message, state: FSMContext):
    feedback_list.append({
        "user_id": message.from_user.id,
        "name": message.from_user.first_name,
        "text": message.text,
        "date": str(datetime.datetime.now())
    })
    persist()
    await message.answer("✅ Сообщение отправлено. Мы свяжемся с вами при необходимости.")
    await state.clear()

# ========== О БОТЕ ==========
@dp.callback_query(F.data == "menu_about")
async def about_bot_info(callback: types.CallbackQuery):
    text = (
        "ℹ️ <b>О БОТЕ</b>\n"
        "Максимальная версия казино-агрегатора.\n"
        "🎰 6 проверенных казино\n"
        "🎁 Ежедневные бонусы и квесты\n"
        "🎲 Рулетка и лотерея\n"
        "🛒 Магазин усилителей\n"
        "👥 Многоуровневая реферальная система\n\n"
        "Версия 4.0 MAX"
    )
    await callback.message.edit_text(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="◀️ Главное меню", callback_data="main_menu")]
    ]), parse_mode="HTML")

# ========== АДМИН-ПАНЕЛЬ ==========
@dp.message(Command("admin"))
async def admin_panel(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        return
    total_users = len(users)
    total_clicks = settings["total_clicks"]
    await message.answer(
        f"🛡️ Админ-панель\n"
        f"Пользователей: {total_users}\n"
        f"Переходов: {total_clicks}\n"
        f"Джекпот: {settings['jackpot']}\n\n"
        f"Команды:\n"
        f"/broadcast - рассылка\n"
        f"/give [id] [сумма] - пополнить баланс\n"
        f"/stats - детальная статистика\n"
        f"/resetquests - сбросить ежедневные задания"
    )

@dp.message(Command("broadcast"))
async def broadcast_start(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        return
    await message.answer("Введите текст для рассылки:")
    await state.set_state(AdminBroadcast.waiting_message)

@dp.message(AdminBroadcast.waiting_message)
async def broadcast_send(message: types.Message, state: FSMContext):
    for uid in users:
        try:
            await bot.send_message(int(uid), message.text)
        except:
            pass
    await message.answer("✅ Рассылка завершена.")
    await state.clear()

@dp.message(Command("give"))
async def give_balance(message: types.Message, command: CommandObject):
    if message.from_user.id not in ADMIN_IDS:
        return
    try:
        args = command.args.split()
        target = int(args[0])
        amount = int(args[1])
        u = get_user(target)
        if u:
            u["balance"] += amount
            persist()
            await message.answer(f"✅ Баланс {target} пополнен на {amount}")
    except:
        await message.answer("Формат: /give id сумма")

# ========== ПЕРИОДИЧЕСКИЕ ЗАДАЧИ ==========
async def scheduler():
    while True:
        now = datetime.datetime.now()
        # Ежедневный сброс в 00:10
        if now.hour == 0 and now.minute == 10:
            daily_quests.clear()
            persist()
            # Розыгрыш лотереи в 21:00
        if now.hour == 21 and now.minute == 0:
            await lottery_draw()
        await asyncio.sleep(60)

# ========== ЗАПУСК ==========
async def main():
    logging.basicConfig(level=logging.INFO)
    asyncio.create_task(scheduler())
    print("✅ Бот MAX версии запущен")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())