import asyncio
import html
import re
import sqlite3
from datetime import datetime, timedelta
from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

import os
TOKEN = os.getenv("BOT_TOKEN") or os.getenv("TOKEN")


bot = Bot(token=TOKEN)
dp = Dispatcher()

conn = sqlite3.connect("orderka.db")
cursor = conn.cursor()

cursor.execute("""
CREATE TABLE IF NOT EXISTS skupy (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    full_name TEXT,
    amount_text TEXT,
    max_amount INTEGER,
    payment TEXT,
    expires_at TIMESTAMP
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    seller_id INTEGER,
    seller_username TEXT,
    chat_id INTEGER,
    message_id INTEGER,
    amount INTEGER,
    rate REAL,
    payment TEXT,
    created_at TIMESTAMP
)
""")

cursor.execute("""
CREATE TABLE IF NOT EXISTS deals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT,
    role TEXT,
    amount_usd REAL,
    created_at TIMESTAMP
)
""")
conn.commit()


def get_user_streak(user_id: int) -> int:
    cursor.execute(
        "SELECT DISTINCT date(created_at) FROM deals WHERE user_id = ? ORDER BY date(created_at) DESC",
        (user_id,)
    )
    dates = [row[0] for row in cursor.fetchall()]
    if not dates:
        return 0

    today = datetime.now().date()
    yesterday = today - timedelta(days=1)
    first_date = datetime.strptime(dates[0], "%Y-%m-%d").date()

    if first_date < yesterday:
        return 0

    streak = 1
    current_date = first_date
    for d_str in dates[1:]:
        d = datetime.strptime(d_str, "%Y-%m-%d").date()
        if d == current_date - timedelta(days=1):
            streak += 1
            current_date = d
        else:
            break
    return streak


@dp.message(F.new_chat_members | F.left_chat_member)
async def delete_service_messages(message: types.Message):
    try:
        await message.delete()
    except Exception:
        pass


@dp.message(F.text.lower().startswith("хав "))
async def register_skup(message: types.Message):
    text = message.text[4:].strip()
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    if not numbers:
        return

    if "-" in text and len(numbers) >= 2:
        amount_text = f"{numbers[0]} – {numbers[1]} ₽"
        max_amount = numbers[1]
    else:
        amount_text = f"до {numbers[0]:,} ₽".replace(",", " ")
        max_amount = numbers[0]

    lower_text = text.lower()
    if "сбп" in lower_text:
        payment = "СБП"
    elif "карт" in lower_text or "нк" in lower_text:
        payment = "Номер карты"
    else:
        payment = "любой"

    expires_at = datetime.now() + timedelta(minutes=60)
    username = html.escape(message.from_user.username or message.from_user.first_name)

    cursor.execute("""
    INSERT OR REPLACE INTO skupy (user_id, username, full_name, amount_text, max_amount, payment, expires_at)
    VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (
        message.from_user.id,
        username,
        message.from_user.full_name,
        amount_text,
        max_amount,
        payment,
        expires_at.isoformat()
    ))
    conn.commit()

    reply_text = (
        f"💳 <b>Баланс:</b> {amount_text}\n"
        f"🔁 <b>Способ оплаты:</b> {payment}\n"
        f"🕒 <b>Активно ещё 59 мин</b>"
    )
    await message.reply(reply_text, parse_mode="HTML")


@dp.message(F.text.lower() == "скупы")
async def list_skupy(message: types.Message):
    now = datetime.now()
    cursor.execute("DELETE FROM skupy WHERE expires_at <= ?", (now.isoformat(),))
    conn.commit()

    cursor.execute("SELECT username, amount_text, payment, expires_at FROM skupy ORDER BY max_amount DESC")
    rows = cursor.fetchall()

    if not rows:
        await message.reply("📭 Сейчас нет активных скупов.")
        return

    lines = ["💳 <b>Балансы скупов</b>\n"]
    for username, amount_text, payment, exp_str in rows:
        exp_dt = datetime.fromisoformat(exp_str)
        mins_left = max(1, int((exp_dt - now).total_seconds() // 60))
        pay_str = f" • {payment}" if payment != "любой" else ""
        lines.append(f"<b>{username}</b> • {amount_text}{pay_str} • {mins_left} мин")

    await message.reply("\n".join(lines), parse_mode="HTML")


@dp.message(F.text.regexp(r"^\s*\d+([.,]\d+)?\s*/\s*\d+([.,]\d+)?\s*$"))
async def quick_calculator(message: types.Message):
    raw = message.text.replace(" ", "").replace(",", ".")
    a, b = map(float, raw.split("/"))
    if b == 0:
        return
    res = round(a / b, 2)
    res_fmt = f"{res:,.2f}".replace(",", " ").rstrip("0").rstrip(".")
    await message.reply(f"🧮 <b>{res_fmt} $</b>", parse_mode="HTML")

@dp.message(F.text.regexp(r"^\d+/\d+([.,]\d+)?\s+.+"))
async def create_order(message: types.Message):
    parts = message.text.split()
    main_part = parts[0].replace(",", ".").split("/")
    amount = int(main_part[0])
    rate = float(main_part[1])

    lower_text = message.text.lower()
    if "сбп" in lower_text:
        payment = "СБП"
    elif "нк" in lower_text or "карт" in lower_text:
        payment = "Номер карты"
    else:
        payment = "Любой"

    username = html.escape(message.from_user.username or message.from_user.first_name)
    cursor.execute("""
    INSERT INTO orders (seller_id, seller_username, chat_id, message_id, amount, rate, payment, created_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        message.from_user.id,
        username,
        message.chat.id,
        message.message_id,
        amount,
        rate,
        payment,
        datetime.now().isoformat()
    ))
    conn.commit()


def build_orders_message(chat_id: int):
    cursor.execute(
        "SELECT id, message_id, amount, rate, payment FROM orders WHERE chat_id = ? ORDER BY id DESC LIMIT 15",
        (chat_id,)
    )
    rows = cursor.fetchall()
    if not rows:
        return "📭 Активных ордеров пока нет.", None

    clean_chat_id = str(chat_id).replace("-100", "")
    lines = [f"📑 <b>Активные ордера ({len(rows)}):</b>\n"]
    for oid, msg_id, amount, rate, payment in rows:
        amt_fmt = f"{amount:,}".replace(",", " ")
        rate_fmt = int(rate) if rate.is_integer() else rate
        link = f"https://t.me/c/{clean_chat_id}/{msg_id}"
        lines.append(f"<b>{amt_fmt} ₽</b> • курс {rate_fmt} • {payment} • <a href='{link}'>открыть</a>")

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔄 Обновить", callback_data="refresh_orders")]
    ])
    return "\n".join(lines), kb


@dp.message(F.text.lower() == "ордера")
async def show_orders(message: types.Message):
    text, kb = build_orders_message(message.chat.id)
    await message.reply(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)


@dp.callback_query(F.data == "refresh_orders")
async def refresh_orders_cb(callback: types.CallbackQuery):
    text, kb = build_orders_message(callback.message.chat.id)
    try:
        await callback.message.edit_text(text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
    except Exception:
        pass
    await callback.answer("Обновлено!")


@dp.message(F.reply_to_message & (F.text.strip() == "+"))
async def close_deal(message: types.Message):
    replied = message.reply_to_message
    cursor.execute(
        "SELECT id, seller_id, seller_username, amount, rate FROM orders WHERE chat_id = ? AND message_id = ?",
        (message.chat.id, replied.message_id)
    )
    order = cursor.fetchone()
    if not order:
        return

    oid, seller_id, seller_username, amount, rate = order
    usd_val = round(amount / rate, 2)
    now = datetime.now().isoformat()
    skup_username = html.escape(message.from_user.username or message.from_user.first_name)

    cursor.execute(
        "INSERT INTO deals (user_id, username, role, amount_usd, created_at) VALUES (?, ?, ?, ?, ?)",
        (seller_id, seller_username, "seller", usd_val, now)
    )
    cursor.execute(
        "INSERT INTO deals (user_id, username, role, amount_usd, created_at) VALUES (?, ?, ?, ?, ?)",
        (message.from_user.id, skup_username, "skup", usd_val, now)
    )
    cursor.execute("DELETE FROM orders WHERE id = ?", (oid,))
    conn.commit()

    streak = get_user_streak(message.from_user.id)
    streak_text = f"\n🔥 Серия скупа: <b>{streak} дн. подряд</b>" if streak > 0 else ""
    await message.reply(f"✅ Сделка на <b>{usd_val}$</b> закрыта и добавлена в статистику!{streak_text}", parse_mode="HTML")

@dp.message(Command("top"))

@dp.message(F.text.lower().in_({"топ", "топ скупов"}))
async def top_skupy(message: types.Message):
    d7 = (datetime.now() - timedelta(days=7)).isoformat()
    cursor.execute("""
    SELECT username, COUNT(*), COALESCE(SUM(amount_usd), 0)
    FROM deals
    WHERE role = 'skup' AND created_at >= ?
    GROUP BY user_id
    ORDER BY SUM(amount_usd) DESC
    LIMIT 3
    """, (d7,))
    rows = cursor.fetchall()

    if not rows:
        await message.reply("🏆 За последние 7 дней закрытых сделок у скупов пока нет.")
        return

    medals = ["🥇", "🥈", "🥉"]
    lines = ["🏆 <b>Топ-3 скупов недели (розыгрыш призов)</b>\n"]
    for idx, (username, cnt, total_usd) in enumerate(rows):
        medal = medals[idx] if idx < len(medals) else "•"
        lines.append(f"{medal} <b>{username}</b> — <b>{round(total_usd, 2)}$</b> ({cnt} орд.)")

    lines.append("\n🎁 Итоги недели подводим в воскресенье!")
    await message.reply("\n".join(lines), parse_mode="HTML")


@dp.message(Command("stat"))

@dp.message(Command("моястата", "стата"))
@dp.message(F.text.lower().in_({"стата", "моя стата", "/моястата"}))
async def my_stats(message: types.Message):
    uid = message.from_user.id
    d7 = (datetime.now() - timedelta(days=7)).isoformat()
    d30 = (datetime.now() - timedelta(days=30)).isoformat()

    cursor.execute("SELECT COUNT(*), COALESCE(SUM(amount_usd), 0) FROM deals WHERE user_id = ? AND created_at >= ?", (uid, d7))
    c7, s7 = cursor.fetchone()
    avg7 = round(s7 / c7, 2) if c7 else 0

    cursor.execute("SELECT COUNT(*), COALESCE(SUM(amount_usd), 0) FROM deals WHERE user_id = ? AND created_at >= ?", (uid, d30))
    c30, s30 = cursor.fetchone()
    avg30 = round(s30 / c30, 2) if c30 else 0

    cursor.execute("SELECT COUNT(*) FROM deals WHERE user_id = ? AND amount_usd >= 200", (uid,))
    big_orders = cursor.fetchone()[0]

    streak = get_user_streak(uid)
    rank = "Спринтер" if big_orders < 10 else "Крупняк"

    text = (
        f"📊 <b>Моя статистика</b>\n\n"
        f"🕒 За 7 дней: {c7} орд. • {round(s7, 2)}$ • ср. чек {avg7}$\n"
        f"🕒 За 30 дней: {c30} орд. • {round(s30, 2)}$ • ср. чек {avg30}$\n\n"
        f"🔥 Серия дней подряд: <b>{streak} дн.</b>\n"
        f"👑 Звание: <b>{rank}</b>\n"
        f"🎯 Крупных ордеров (от 200$): <b>{big_orders}/10</b>"
    )
    await message.reply(text, parse_mode="HTML")

@dp.message(Command("help"))
async def help_command(message: types.Message):
    help_text = (
        "👑 <b>ELITE | USDT Orders</b>\n"
        "━━━━━━━━━━━━━━━━━━\n\n"

        "💳 <b>СКУПЫ</b>\n"
        "• <code>хав 100-300 сбп</code> — регистрация баланса\n"
        "• <code>скупы</code> — активные балансы\n\n"

        "🧮 <b>КАЛЬКУЛЯТОР</b>\n"
        "• <code>100/95</code> — расчёт курса\n\n"

        "📑 <b>ОРДЕРА</b>\n"
        "• <code>100/95 сбп</code> — создать ордер\n"
        "• <code>ордера</code> — посмотреть активные ордера\n"
        "• <code>+</code> в ответ на ордер — закрыть сделку\n\n"

        "🏆 <b>СТАТИСТИКА</b>\n"
        "• /stat — моя статистика\n"
        "• /top — топ-3 скупов недели\n\n"

        "━━━━━━━━━━━━━━━━━━\n"
        "👇 <i>Быстрые действия в один клик:</i>"
    )

    kb = types.InlineKeyboardMarkup(inline_keyboard=[
        [
            types.InlineKeyboardButton(text="💳 Активные скупы", callback_data="group_skupy"),
            types.InlineKeyboardButton(text="📑 Активные ордера", callback_data="group_orders")
        ],
        [
            types.InlineKeyboardButton(text="🏆 Топ-3 скупов", callback_data="group_top"),
            types.InlineKeyboardButton(text="📊 Моя статистика", callback_data="group_stat")
        ]
    ])

    await message.answer(help_text, parse_mode="HTML", reply_markup=kb)

@dp.callback_query(F.data.startswith("group_"))
async def group_help_callbacks(callback: types.CallbackQuery):
    action = callback.data

    if action == "group_skupy":
        now = datetime.now().isoformat()
        cursor.execute("DELETE FROM skupy WHERE expires_at <= ?", (now,))
        conn.commit()
        cursor.execute("SELECT username, full_name, amount_text, payment, expires_at FROM skupy ORDER BY max_amount DESC")
        rows = cursor.fetchall()
        if not rows:
            await callback.answer("Сейчас нет активных скупов.", show_alert=True)
            return
        lines = ["💳 <b>Активные скупы:</b>\n"]
        for uname, fname, amt, pay, exp in rows:
            mins = max(1, int((datetime.fromisoformat(exp) - datetime.now()).total_seconds() // 60))
            tag = f"@{uname}" if uname else fname
            lines.append(f"• {tag} — <b>{amt}</b> ({pay}) ⏳ {mins} мин.")
        await callback.message.answer("\n".join(lines), parse_mode="HTML")

    elif action == "group_orders":
        cursor.execute("SELECT id, chat_id, message_id, amount, rate, payment FROM orders ORDER BY id DESC LIMIT 15")
        rows = cursor.fetchall()
        if not rows:
            await callback.answer("Сейчас нет активных ордеров.", show_alert=True)
            return
        lines = ["📑 <b>Активные ордера:</b>\n"]
        for oid, cid, mid, amt, rate, pay in rows:
            clean_cid = str(cid).replace("-100", "")
            link = f"https://t.me{clean_cid}/{mid}"
            lines.append(f"• <b>{amt} / {rate}</b> ({pay}) — <a href='{link}'>открыть</a>")
        await callback.message.answer("\n".join(lines), parse_mode="HTML", disable_web_page_preview=True)

    elif action == "group_top":
        d7 = (datetime.now() - timedelta(days=7)).isoformat()
        cursor.execute("""
            SELECT username, COUNT(*), COALESCE(SUM(amount_usd), 0)
            FROM deals
            WHERE role = 'skup' AND created_at >= ?
            GROUP BY user_id
            ORDER BY SUM(amount_usd) DESC
            LIMIT 3
        """, (d7,))
        rows = cursor.fetchall()
        if not rows:
            await callback.answer("За последние 7 дней сделок у скупов пока нет.", show_alert=True)
            return
        medals = ["🥇", "🥈", "🥉"]
        lines = ["🏆 <b>Топ-3 скупов недели (розыгрыш призов)</b>\n"]
        for idx, (username, cnt, total_usd) in enumerate(rows):
            medal = medals[idx] if idx < len(medals) else "•"
            lines.append(f"{medal} <b>{username}</b> — <b>{round(total_usd, 2)}$</b> ({cnt} орд.)")
        lines.append("\n🎁 Итоги недели подводим в воскресенье!")
        await callback.message.answer("\n".join(lines), parse_mode="HTML")

    elif action == "group_stat":
        uid = callback.from_user.id
        d7 = (datetime.now() - timedelta(days=7)).isoformat()
        d30 = (datetime.now() - timedelta(days=30)).isoformat()
        cursor.execute("SELECT COUNT(*), COALESCE(SUM(amount_usd), 0) FROM deals WHERE user_id = ? AND created_at >= ?", (uid, d7))
        c7, s7 = cursor.fetchone()
        avg7 = round(s7 / c7, 2) if c7 else 0
        cursor.execute("SELECT COUNT(*), COALESCE(SUM(amount_usd), 0) FROM deals WHERE user_id = ? AND created_at >= ?", (uid, d30))
        c30, s30 = cursor.fetchone()
        avg30 = round(s30 / c30, 2) if c30 else 0
        cursor.execute("SELECT COUNT(*) FROM deals WHERE user_id = ? AND amount_usd >= 200", (uid,))
        big_orders = cursor.fetchone()[0]
        streak = get_user_streak(uid)
        rank = "Спринтер" if big_orders < 10 else "Крупняк"
        uname = f"@{callback.from_user.username}" if callback.from_user.username else callback.from_user.full_name
        text = (
            f"📊 <b>Статистика {uname}</b>\n\n"
            f"🔹 За 7 дней: {c7} орд. • {round(s7, 2)}$ • ср. чек {avg7}$\n"
            f"🔹 За 30 дней: {c30} орд. • {round(s30, 2)}$ • ср. чек {avg30}$\n"
            f"🔥 Серия дней подряд: <b>{streak} дн.</b>\n"
            f"👑 Звание: <b>{rank}</b>\n"
            f"🎯 Крупных ордеров (от 200$): <b>{big_orders}/10</b>"
        )
        await callback.message.answer(text, parse_mode="HTML")

    await callback.answer()




async def main():
    print("Бот успешно запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
