import asyncio
import sqlite3
import logging
import os
from datetime import datetime, timedelta, time, date
from typing import List, Tuple
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
import calendar
import pytz
from PIL import Image, ImageDraw, ImageFont
import io

# ===== НАСТРОЙКИ =====
BOT_TOKEN = os.getenv("BOT_TOKEN", "8281465619:AAGvzLTvsDDzyoTGMFUR0YdcS1pts2YerBw")
if not BOT_TOKEN:
    raise ValueError("❌ Переменная окружения BOT_TOKEN не установлена!")

TIMEZONE = pytz.timezone('Europe/Moscow')
MIN_LESSON_DURATION = 45
WORKING_HOURS = (9, 21)

# ===== ЛОГИРОВАНИЕ =====
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# ===== FSM СОСТОЯНИЯ =====
class AddEvent(StatesGroup):
    event_type = State()
    student_name = State()
    price = State()
    year_month = State()
    date = State()
    time = State()
    duration = State()
    description = State()

# ===== ИНИЦИАЛИЗАЦИЯ =====
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())
scheduler = AsyncIOScheduler(timezone=TIMEZONE)
user_chat_id = None

# ===== БАЗА ДАННЫХ =====
def init_db():
    conn = sqlite3.connect('tutor_bot.db', check_same_thread=False)
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            subject TEXT,
            price_per_lesson INTEGER NOT NULL,
            contact TEXT,
            is_active INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT CHECK(event_type IN ('personal', 'lesson')) NOT NULL,
            student_id INTEGER,
            start_time DATETIME NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 60,
            description TEXT NOT NULL,
            status TEXT CHECK(status IN ('scheduled', 'completed', 'cancelled')) DEFAULT 'scheduled',
            revenue INTEGER DEFAULT 0,
            is_paid INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS recurring_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT CHECK(event_type IN ('personal', 'lesson')) NOT NULL,
            student_id INTEGER,
            description TEXT NOT NULL,
            start_time TIME NOT NULL,
            duration_minutes INTEGER NOT NULL DEFAULT 60,
            recurrence_day INTEGER NOT NULL,
            price_per_lesson INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Добавляем поля, если они ещё не существуют
    try:
        cursor.execute('ALTER TABLE students ADD COLUMN is_active INTEGER DEFAULT 1')
    except:
        pass
    try:
        cursor.execute('ALTER TABLE students ADD COLUMN created_at DATETIME DEFAULT CURRENT_TIMESTAMP')
    except:
        pass
    try:
        cursor.execute('ALTER TABLE events ADD COLUMN is_paid INTEGER DEFAULT 0')
    except:
        pass
    try:
        cursor.execute('ALTER TABLE events ADD COLUMN created_at DATETIME DEFAULT CURRENT_TIMESTAMP')
    except:
        pass
    
    conn.commit()
    conn.close()
    logger.info("✅ База данных инициализирована")

def add_event(event_type: str, description: str, start_time: datetime, duration: int, student_id: int = None, revenue: int = 0):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO events (event_type, student_id, start_time, duration_minutes, description, status, revenue, is_paid)
        VALUES (?, ?, ?, ?, ?, 'scheduled', ?, 0)
    ''', (event_type, student_id, start_time.isoformat(), duration, description, revenue))
    conn.commit()
    conn.close()

def get_events_in_range(start_date: date, end_date: date) -> List[Tuple]:
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('''
        SELECT e.id, e.event_type, e.start_time, e.duration_minutes, e.description, 
               e.status, s.name, s.price_per_lesson, e.is_paid
        FROM events e
        LEFT JOIN students s ON e.student_id = s.id
        WHERE date(e.start_time) BETWEEN ? AND ? AND e.status != 'cancelled'
        ORDER BY e.start_time
    ''', (start_date.isoformat(), end_date.isoformat()))
    events = cursor.fetchall()
    conn.close()
    return events

def get_event_by_id(event_id: int):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('''
        SELECT e.id, e.event_type, e.start_time, e.duration_minutes, e.description, 
               e.status, s.name, s.price_per_lesson, e.is_paid, e.revenue
        FROM events e
        LEFT JOIN students s ON e.student_id = s.id
        WHERE e.id = ?
    ''', (event_id,))
    event = cursor.fetchone()
    conn.close()
    return event

def update_event_status(event_id: int, status: str, is_paid: int = None, revenue: int = None):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    if is_paid is not None:
        cursor.execute('UPDATE events SET status = ?, is_paid = ? WHERE id = ?', (status, is_paid, event_id))
    elif revenue is not None:
        cursor.execute('UPDATE events SET status = ?, revenue = ? WHERE id = ?', (status, revenue, event_id))
    else:
        cursor.execute('UPDATE events SET status = ? WHERE id = ?', (status, event_id))
    conn.commit()
    conn.close()

def cancel_event(event_id: int):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE events SET status = "cancelled" WHERE id = ?', (event_id,))
    conn.commit()
    conn.close()

def mark_event_paid(event_id: int):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE events SET is_paid = 1 WHERE id = ?', (event_id,))
    conn.commit()
    conn.close()

def edit_event_time(event_id: int, new_start_time: datetime):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE events SET start_time = ? WHERE id = ?', (new_start_time.isoformat(), event_id))
    conn.commit()
    conn.close()

def edit_event_duration(event_id: int, new_duration: int):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE events SET duration_minutes = ? WHERE id = ?', (new_duration, event_id))
    conn.commit()
    conn.close()

def delete_student(student_id: int):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE students SET is_active = 0 WHERE id = ?', (student_id,))
    conn.commit()
    conn.close()

def restore_student(student_id: int):
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('UPDATE students SET is_active = 1 WHERE id = ?', (student_id,))
    conn.commit()
    conn.close()

def get_active_students() -> list:
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT id, name, price_per_lesson FROM students WHERE is_active = 1 ORDER BY name')
    students = cursor.fetchall()
    conn.close()
    return students

def get_all_students(include_inactive: bool = False) -> list:
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    if include_inactive:
        cursor.execute('SELECT id, name, price_per_lesson, is_active FROM students ORDER BY is_active DESC, name')
    else:
        cursor.execute('SELECT id, name, price_per_lesson, is_active FROM students WHERE is_active = 1 ORDER BY name')
    students = cursor.fetchall()
    conn.close()
    return students

def get_students_with_stats() -> list:
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('''
        SELECT 
            s.id,
            s.name,
            s.is_active,
            COUNT(e.id) as lessons_count,
            SUM(e.revenue) as total_revenue
        FROM students s
        LEFT JOIN events e ON s.id = e.student_id AND e.event_type = 'lesson' AND e.status = 'completed'
        GROUP BY s.id
        ORDER BY total_revenue DESC
    ''')
    students = cursor.fetchall()
    conn.close()
    return students

def get_free_slots(target_date: date) -> List[Tuple[datetime, datetime]]:
    events = get_events_in_range(target_date, target_date)
    
    busy_intervals = []
    for _, _, start_str, duration, _, _, _, _, _ in events:
        start = datetime.fromisoformat(start_str)
        if start.tzinfo is None:
            start = TIMEZONE.localize(start)
        end = start + timedelta(minutes=duration)
        busy_intervals.append((start, end))
    
    work_start = TIMEZONE.localize(datetime.combine(target_date, time(hour=WORKING_HOURS[0], minute=0)))
    work_end = TIMEZONE.localize(datetime.combine(target_date, time(hour=WORKING_HOURS[1], minute=0)))
    
    free_slots = []
    current = work_start
    
    for event_start, event_end in sorted(busy_intervals):
        if event_end <= current:
            continue
        if event_start > current:
            gap_minutes = (event_start - current).total_seconds() / 60
            if gap_minutes >= MIN_LESSON_DURATION:
                free_slots.append((current, event_start))
        current = max(current, event_end)
    
    if work_end > current:
        gap_minutes = (work_end - current).total_seconds() / 60
        if gap_minutes >= MIN_LESSON_DURATION:
            free_slots.append((current, work_end))
    
    return free_slots

def get_revenue(period: str = 'month') -> int:
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    
    now = datetime.now(TIMEZONE)
    if period == 'day':
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif period == 'week':
        start = now - timedelta(days=now.weekday())
        start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    
    cursor.execute('''
        SELECT SUM(revenue) FROM events 
        WHERE status = 'completed' AND datetime(start_time) >= ?
    ''', (start.isoformat(),))
    
    result = cursor.fetchone()[0] or 0
    conn.close()
    return result

def get_students_stats() -> str:
    students = get_students_with_stats()
    
    today = datetime.now(TIMEZONE).date()
    start_of_week = today - timedelta(days=today.weekday())
    revenue_by_day = []
    for i in range(7):
        day = start_of_week + timedelta(days=i)
        conn = sqlite3.connect('tutor_bot.db')
        cursor = conn.cursor()
        cursor.execute('SELECT SUM(revenue) FROM events WHERE status = "completed" AND date(start_time) = ?', (day.isoformat(),))
        revenue = cursor.fetchone()[0] or 0
        conn.close()
        revenue_by_day.append((day, revenue))
    
    text = "👥 Статистика по ученикам:\n(включая удалённых)\n\n"
    if not students or students[0][3] is None:
        text += "📭 Пока нет данных об учениках"
    else:
        max_revenue = max([s[4] for s in students if s[4] and s[4] > 0] or [1])
        for student_id, name, is_active, count, revenue in students:
            if revenue is None:
                revenue = 0
            status_icon = "" if is_active else " ❌"
            bar_length = int((revenue / max_revenue) * 15) if max_revenue > 0 else 0
            bar = "█" * bar_length + "░" * (15 - bar_length)
            text += f"{name}{status_icon}\n"
            text += f"   {count or 0} зан. | {revenue:,} ₽ {bar}\n\n"
    
    text += "\n📈 Выручка за неделю:\n"
    weekday_names = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    max_daily = max([r for _, r in revenue_by_day]) if revenue_by_day else 1
    for (day, revenue), weekday in zip(revenue_by_day, weekday_names):
        bar_length = int((revenue / max_daily) * 20) if max_daily > 0 else 0
        bar = "▰" * bar_length + "▱" * (20 - bar_length)
        today_marker = " ← сегодня" if day == today else ""
        text += f"{weekday} {bar} {revenue:,} ₽{today_marker}\n"
    
    total_week = sum([r for _, r in revenue_by_day])
    text += f"\n💰 Итого за неделю: {total_week:,} ₽"
    
    return text

def generate_schedule_image(events: list, target_date: date) -> io.BytesIO:
    width, height = 800, 1400
    img = Image.new('RGB', (width, height), '#FFFFFF')
    draw = ImageDraw.Draw(img)
    
    try:
        title_font = ImageFont.truetype("DejaVuSans-Bold.ttf", 36)
        time_font = ImageFont.truetype("DejaVuSans.ttf", 28)
        desc_font = ImageFont.truetype("DejaVuSans.ttf", 24)
        small_font = ImageFont.truetype("DejaVuSans.ttf", 20)
    except:
        title_font = ImageFont.load_default()
        time_font = ImageFont.load_default()
        desc_font = ImageFont.load_default()
        small_font = ImageFont.load_default()
    
    weekday_name = ['Понедельник', 'Вторник', 'Среда', 'Четверг', 'Пятница', 'Суббота', 'Воскресенье'][target_date.weekday()]
    header = f"Расписание на {target_date.strftime('%d.%m.%Y')} ({weekday_name})"
    draw.text((40, 30), header, fill='#333333', font=title_font)
    
    hour_height = 90
    start_y = 100
    for hour in range(WORKING_HOURS[0], WORKING_HOURS[1] + 1):
        y = start_y + (hour - WORKING_HOURS[0]) * hour_height
        draw.line([(40, y), (width - 40, y)], fill='#EEEEEE', width=2)
        draw.text((40, y - 40), f"{hour:02d}:00", fill='#666666', font=time_font)
    
    draw.line([(40, start_y), (width - 40, start_y)], fill='#333333', width=3)
    final_y = start_y + (WORKING_HOURS[1] - WORKING_HOURS[0] + 1) * hour_height
    draw.line([(40, final_y), (width - 40, final_y)], fill='#333333', width=3)
    
    now = datetime.now(TIMEZONE)
    for event in events:
        event_id, event_type, start_str, duration, desc, status, student_name, price, is_paid = event
        start = datetime.fromisoformat(start_str).astimezone(TIMEZONE)
        end = start + timedelta(minutes=duration)
        
        if status == 'cancelled':
            color = '#9E9E9E'
            text_color = '#FFFFFF'
            badge = "❌"
        elif event_type == 'personal':
            color = '#2196F3'
            text_color = '#FFFFFF'
            badge = "🎓"
        elif start > now:
            color = '#FFD700'
            text_color = '#333333'
            badge = "⏳"
        elif is_paid:
            color = '#4CAF50'
            text_color = '#FFFFFF'
            badge = "✅"
        else:
            color = '#FF6B6B'
            text_color = '#FFFFFF'
            badge = "⚠️"
        
        y_start = start_y + (start.hour - WORKING_HOURS[0]) * hour_height + (start.minute / 60) * hour_height
        y_end = start_y + (end.hour - WORKING_HOURS[0]) * hour_height + (end.minute / 60) * hour_height
        event_height = max(60, y_end - y_start)
        
        draw.rounded_rectangle(
            [(60, y_start), (width - 60, y_start + event_height)],
            radius=12,
            fill=color
        )
        
        if event_type == 'personal':
            event_text = f"{badge} {desc}"
        else:
            price_text = f"{price} ₽" if price else ""
            event_text = f"{badge} {student_name} {price_text}"
        
        draw.text(
            (75, y_start + 12),
            f"{start.strftime('%H:%M')}–{end.strftime('%H:%M')} ({duration} мин)\n{event_text}",
            fill=text_color,
            font=desc_font
        )
    
    legend_y = final_y + 40
    draw.text((40, legend_y), "Легенда:", fill='#333333', font=desc_font)
    
    legend_items = [
        ("#FFD700", "⏳ Запланировано", "#333333"),
        ("#FF6B6B", "⚠️ Проведено, не оплачено", "#FFFFFF"),
        ("#4CAF50", "✅ Оплачено", "#FFFFFF"),
        ("#2196F3", "🎓 Личное обучение", "#FFFFFF"),
        ("#9E9E9E", "❌ Отменено", "#FFFFFF"),
    ]
    
    for i, (color, text, tcolor) in enumerate(legend_items):
        y = legend_y + 40 + i * 35
        draw.rectangle([(40, y), (65, y + 25)], fill=color)
        draw.text((75, y + 2), text, fill=tcolor, font=small_font)
    
    footer_y = legend_y + 40 + len(legend_items) * 35 + 20
    draw.text((40, footer_y), f"Сгенерировано: {now.strftime('%d.%m.%Y %H:%M')}", fill='#999999', font=small_font)
    
    buffer = io.BytesIO()
    img.save(buffer, format='PNG')
    buffer.seek(0)
    return buffer

# ===== КЛАВИАТУРЫ =====
def get_calendar_keyboard(year: int, month: int, selected_date: date = None) -> InlineKeyboardMarkup:
    month_name = calendar.month_name[month]
    header = [InlineKeyboardButton(text=f"{month_name} {year}", callback_data="ignore")]
    
    weekdays = [InlineKeyboardButton(text=day, callback_data="ignore") for day in ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]]
    
    cal = calendar.monthcalendar(year, month)
    days_buttons = []
    
    today = datetime.now(TIMEZONE).date()
    
    for week in cal:
        row = []
        for day in week:
            if day == 0:
                row.append(InlineKeyboardButton(text="  ", callback_data="ignore"))
            else:
                day_date = date(year, month, day)
                text = str(day)
                if day_date == today:
                    text = f"*{day}*"
                if selected_date and day_date == selected_date:
                    text = f"•{day}•"
                row.append(InlineKeyboardButton(text=text, callback_data=f"select_date_{year}_{month}_{day}"))
        days_buttons.append(row)
    
    prev_month = month - 1 if month > 1 else 12
    prev_year = year if month > 1 else year - 1
    next_month = month + 1 if month < 12 else 1
    next_year = year if month < 12 else year + 1
    
    nav = [
        InlineKeyboardButton(text="◄", callback_data=f"change_month_{prev_year}_{prev_month}"),
        InlineKeyboardButton(text="Сегодня", callback_data=f"goto_today"),
        InlineKeyboardButton(text="►", callback_data=f"change_month_{next_year}_{next_month}")
    ]
    
    back = [InlineKeyboardButton(text="🔙 Отмена", callback_data="back_to_menu")]
    
    return InlineKeyboardMarkup(inline_keyboard=[header, weekdays] + days_buttons + [nav, back])

def get_time_keyboard() -> InlineKeyboardMarkup:
    buttons = []
    row = []
    
    for hour in range(WORKING_HOURS[0], WORKING_HOURS[1]):
        for minute in [0, 30]:
            time_str = f"{hour:02d}:{minute:02d}"
            row.append(InlineKeyboardButton(text=time_str, callback_data=f"select_time_{hour}_{minute}"))
            if len(row) == 4:
                buttons.append(row)
                row = []
    
    if row:
        buttons.append(row)
    
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_calendar")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_duration_keyboard() -> InlineKeyboardMarkup:
    durations = [45, 60, 90, 120]
    buttons = [[InlineKeyboardButton(text=f"{d} мин", callback_data=f"select_duration_{d}") for d in durations]]
    buttons.append([InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_time")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📅 Расписание", callback_data="show_schedule_menu")],
        [InlineKeyboardButton(text="🆓 Свободное время", callback_data="free_time_today")],
        [InlineKeyboardButton(text="💰 Выручка", callback_data="revenue")],
        [InlineKeyboardButton(text="👥 Ученики", callback_data="list_students")],
        [InlineKeyboardButton(text="📊 Статистика", callback_data="stats")],
        [InlineKeyboardButton(text="➕ Добавить занятие", callback_data="add_event_menu")],
    ])

def get_schedule_period_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📆 Сегодня", callback_data="schedule_today")],
        [InlineKeyboardButton(text="📅 Неделя", callback_data="schedule_week")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_menu")],
    ])

def get_add_event_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎓 Моё обучение", callback_data="add_personal")],
        [InlineKeyboardButton(text="👨‍🎓 Ученик", callback_data="add_student")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_menu")],
    ])

def get_students_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="👥 Список учеников", callback_data="list_students")],
        [InlineKeyboardButton(text="➕ Добавить ученика", callback_data="add_student")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_menu")],
    ])

def get_student_card_keyboard(student_id: int, is_active: int) -> InlineKeyboardMarkup:
    buttons = []
    if is_active:
        buttons.append([InlineKeyboardButton(text="🗑 Удалить", callback_data=f"delete_student_{student_id}")])
    else:
        buttons.append([InlineKeyboardButton(text="♻️ Восстановить", callback_data=f"restore_student_{student_id}")])
    buttons.append([InlineKeyboardButton(text="🔙 К списку", callback_data="list_students")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_event_actions_keyboard(event_id: int, event_type: str, status: str, is_paid: int) -> InlineKeyboardMarkup:
    buttons = []
    
    if event_type == 'lesson' and status != 'cancelled':
        if status == 'scheduled':
            buttons.append([InlineKeyboardButton(text="✅ Занятие проведено", callback_data=f"complete_{event_id}")])
        elif not is_paid:
            buttons.append([InlineKeyboardButton(text="💰 Отметить оплату", callback_data=f"mark_paid_{event_id}")])
    
    if status != 'cancelled':
        buttons.append([
            InlineKeyboardButton(text="✏️ Изменить", callback_data=f"edit_event_{event_id}"),
            InlineKeyboardButton(text="❌ Отменить", callback_data=f"cancel_event_{event_id}")
        ])
    
    buttons.append([InlineKeyboardButton(text="🔙 Назад к расписанию", callback_data="schedule_today")])
    return InlineKeyboardMarkup(inline_keyboard=buttons)

def get_edit_event_keyboard(event_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🕗 Изменить время", callback_data=f"edit_time_{event_id}")],
        [InlineKeyboardButton(text="⏱ Изменить длительность", callback_data=f"edit_duration_{event_id}")],
        [InlineKeyboardButton(text="🔙 Отмена", callback_data=f"back_to_event_{event_id}")],
    ])

# ===== НАПОМИНАНИЯ =====
async def check_upcoming_lessons():
    global user_chat_id
    if not user_chat_id:
        return
    
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    
    now = datetime.now(TIMEZONE)
    two_hours_later = now + timedelta(hours=2)
    
    cursor.execute('''
        SELECT e.id, e.event_type, e.start_time, e.duration_minutes, e.description, s.name, s.price_per_lesson
        FROM events e
        LEFT JOIN students s ON e.student_id = s.id
        WHERE e.status = 'scheduled' 
          AND datetime(e.start_time) >= ? 
          AND datetime(e.start_time) <= ?
    ''', (now.isoformat(), two_hours_later.isoformat()))
    
    lessons = cursor.fetchall()
    conn.close()
    
    for lesson in lessons:
        lesson_id, event_type, start_str, duration, description, student_name, price = lesson
        start = datetime.fromisoformat(start_str).astimezone(TIMEZONE)
        
        if event_type == 'personal':
            msg = f"🔔 Напоминание!\nЧерез ~2 часа начинается:\n\n🎓 Личное обучение\n📚 {description}\n🕑 {start.strftime('%d.%m %H:%M')}–{(start + timedelta(minutes=duration)).strftime('%H:%M')}"
        else:
            msg = f"🔔 Напоминание!\nЧерез ~2 часа начинается занятие:\n\n👨‍🎓 {student_name or '—'}\n💰 {price or 0} ₽\n🕑 {start.strftime('%d.%m %H:%M')}–{(start + timedelta(minutes=duration)).strftime('%H:%M')}"
        
        try:
            await bot.send_message(chat_id=user_chat_id, text=msg)
            logger.info(f"✅ Отправлено напоминание о занятии {lesson_id}")
        except Exception as e:
            logger.error(f"❌ Ошибка отправки напоминания: {e}")

# ===== КОМАНДЫ БОТА =====
@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    global user_chat_id
    user_chat_id = message.chat.id
    
    await state.clear()
    await message.answer(
        "👋 Привет! Я ваш личный помощник-репетитор\n\n"
        "✅ Единое расписание (личное обучение + ученики)\n"
        "✅ Расписание в виде картинок с цветовой индикацией статусов\n"
        "✅ Автоматический расчёт выручки\n"
        "✅ Напоминания за 2 часа до занятия\n"
        "✅ Удаление учеников без потери истории выручки\n\n"
        "Выберите действие:",
        reply_markup=get_main_menu_keyboard()
    )

@dp.callback_query(F.data == "add_event_menu")
async def add_event_menu(callback: types.CallbackQuery):
    await callback.message.edit_text("Выберите тип занятия:", reply_markup=get_add_event_menu_keyboard())
    await callback.answer()

@dp.callback_query(F.data == "add_personal")
async def add_personal_start(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(event_type='personal')
    await callback.message.edit_text("✏️ Введите название вашего занятия:")
    await state.set_state(AddEvent.description)
    await callback.answer()

@dp.callback_query(F.data == "add_student")
async def add_student_start(callback: types.CallbackQuery, state: FSMContext):
    await state.update_data(event_type='lesson')
    await callback.message.edit_text("✏️ Введите имя ученика:")
    await state.set_state(AddEvent.student_name)
    await callback.answer()

@dp.message(AddEvent.student_name)
async def process_student_name(message: types.Message, state: FSMContext):
    await state.update_data(student_name=message.text)
    await message.answer("💰 Введите стоимость занятия в рублях:")
    await state.set_state(AddEvent.price)

@dp.message(AddEvent.price)
async def process_price(message: types.Message, state: FSMContext):
    try:
        price = int(message.text)
        await state.update_data(price=price)
        now = datetime.now(TIMEZONE)
        await state.update_data(year_month=(now.year, now.month))
        await show_calendar(message, state)
    except ValueError:
        await message.answer("❌ Введите только число (например: 1500). Попробуйте ещё раз:")

@dp.message(AddEvent.description)
async def process_description(message: types.Message, state: FSMContext):
    data = await state.get_data()
    event_type = data['event_type']
    
    if event_type == 'personal':
        await state.update_data(description=message.text)
        now = datetime.now(TIMEZONE)
        await state.update_data(year_month=(now.year, now.month))
        await show_calendar(message, state)

async def show_calendar(message_or_callback, state: FSMContext):
    data = await state.get_data()
    year, month = data.get('year_month', (datetime.now(TIMEZONE).year, datetime.now(TIMEZONE).month))
    
    kb = get_calendar_keyboard(year, month)
    
    if isinstance(message_or_callback, types.Message):
        await message_or_callback.answer("📅 Выберите дату:", reply_markup=kb)
    else:
        await message_or_callback.message.edit_text("📅 Выберите дату:", reply_markup=kb)

@dp.callback_query(F.data.startswith("change_month_"))
async def change_month(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    year = int(parts[2])
    month = int(parts[3])
    await state.update_data(year_month=(year, month))
    kb = get_calendar_keyboard(year, month)
    await callback.message.edit_text("📅 Выберите дату:", reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data == "goto_today")
async def goto_today(callback: types.CallbackQuery, state: FSMContext):
    now = datetime.now(TIMEZONE)
    await state.update_data(year_month=(now.year, now.month))
    kb = get_calendar_keyboard(now.year, now.month, selected_date=now.date())
    await callback.message.edit_text("📅 Выберите дату (сегодня выделено *звёздочкой*):", reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data.startswith("select_date_"))
async def select_date(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    year = int(parts[2])
    month = int(parts[3])
    day = int(parts[4])
    selected_date = date(year, month, day)
    await state.update_data(date=selected_date)
    await state.update_data(year_month=(year, month))
    
    kb = get_time_keyboard()
    await callback.message.edit_text(f"🕗 Выберите время начала ({selected_date.strftime('%d.%m.%Y')}):", reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data.startswith("select_time_"))
async def select_time(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    hour = int(parts[2])
    minute = int(parts[3])
    selected_time = time(hour, minute)
    await state.update_data(time=selected_time)
    
    kb = get_duration_keyboard()
    await callback.message.edit_text("⏱ Выберите длительность занятия:", reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data.startswith("select_duration_"))
async def select_duration(callback: types.CallbackQuery, state: FSMContext):
    parts = callback.data.split("_")
    duration = int(parts[2])
    await state.update_data(duration=duration)
    
    data = await state.get_data()
    event_type = data['event_type']
    selected_date = data['date']
    selected_time = data['time']
    start_time = TIMEZONE.localize(datetime.combine(selected_date, selected_time))
    
    if event_type == 'personal':
        description = data['description']
        add_event('personal', description, start_time, duration)
        await callback.message.edit_text(
            f"✅ Добавлено личное занятие:\n"
            f"📚 {description}\n"
            f"📅 {start_time.strftime('%d.%m.%Y, %H:%M')}–{(start_time + timedelta(minutes=duration)).strftime('%H:%M')}\n"
            f"⏱ {duration} мин"
        )
    else:
        student_name = data['student_name']
        price = data['price']
        
        conn = sqlite3.connect('tutor_bot.db')
        cursor = conn.cursor()
        cursor.execute('INSERT INTO students (name, subject, price_per_lesson, contact) VALUES (?, ?, ?, ?)', 
                      (student_name, '—', price, '—'))
        student_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        add_event('lesson', '—', start_time, duration, student_id, price)
        await callback.message.edit_text(
            f"✅ Добавлено занятие:\n"
            f"👨‍🎓 {student_name}\n"
            f"💰 {price} ₽\n"
            f"📅 {start_time.strftime('%d.%m.%Y, %H:%M')}–{(start_time + timedelta(minutes=duration)).strftime('%H:%M')}\n"
            f"⏱ {duration} мин"
        )
    
    await state.clear()
    await asyncio.sleep(2)
    await cmd_start(callback.message, state)
    await callback.answer()

@dp.callback_query(F.data == "show_schedule_menu")
async def show_schedule_menu(callback: types.CallbackQuery):
    await callback.message.edit_text("Выберите период:", reply_markup=get_schedule_period_keyboard())
    await callback.answer()

@dp.callback_query(F.data == "schedule_today")
async def show_schedule_today(callback: types.CallbackQuery):
    today = datetime.now(TIMEZONE).date()
    events = get_events_in_range(today, today)
    
    if not events:
        text = f"📅 Сегодня ({today.strftime('%d.%m.%Y')}) нет запланированных занятий"
        await callback.message.edit_text(text, reply_markup=get_schedule_period_keyboard())
        await callback.answer()
        return
    
    image_buffer = generate_schedule_image(events, today)
    
    await callback.message.delete()
    await callback.message.answer_photo(
        photo=BufferedInputFile(image_buffer.read(), filename=f"schedule_{today.strftime('%Y%m%d')}.png"),
        caption=f"📅 Расписание на сегодня ({today.strftime('%d.%m.%Y')})",
        reply_markup=get_schedule_period_keyboard()
    )
    await callback.answer()

@dp.callback_query(F.data == "schedule_week")
async def show_schedule_week(callback: types.CallbackQuery):
    today = datetime.now(TIMEZONE).date()
    start_of_week = today - timedelta(days=today.weekday())
    end_of_week = start_of_week + timedelta(days=6)
    
    events = get_events_in_range(start_of_week, end_of_week)
    
    if not events:
        text = f"📅 Неделя {start_of_week.strftime('%d.%m')} – {end_of_week.strftime('%d.%m')} пустая"
        await callback.message.edit_text(text, reply_markup=get_schedule_period_keyboard())
        await callback.answer()
        return
    
    text = f"📅 Расписание на неделю:\n{start_of_week.strftime('%d.%m')} – {end_of_week.strftime('%d.%m')}\n\n"
    
    current_date = start_of_week
    while current_date <= end_of_week:
        day_events = [e for e in events if datetime.fromisoformat(e[2]).date() == current_date]
        if day_events:
            weekday = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"][current_date.weekday()]
            text += f"🗓 {weekday}, {current_date.strftime('%d.%m')}:\n"
            for _, event_type, start_str, duration, desc, _, student_name, price, is_paid in day_events:
                start = datetime.fromisoformat(start_str).astimezone(TIMEZONE)
                end = start + timedelta(minutes=duration)
                status_emoji = "✅" if is_paid else ("⚠️" if datetime.fromisoformat(start_str) < datetime.now(TIMEZONE) else "⏳")
                if event_type == 'personal':
                    text += f"   🎓 {desc} ({start.strftime('%H:%M')}–{end.strftime('%H:%M')}) {status_emoji}\n"
                else:
                    text += f"   👨‍🎓 {student_name} ({price} ₽) ({start.strftime('%H:%M')}–{end.strftime('%H:%M')}) {status_emoji}\n"
            text += "\n"
        current_date += timedelta(days=1)
    
    await callback.message.edit_text(text[:4000], reply_markup=get_schedule_period_keyboard())
    await callback.answer()

@dp.callback_query(F.data == "free_time_today")
async def show_free_time(callback: types.CallbackQuery):
    today = datetime.now(TIMEZONE).date()
    free_slots = get_free_slots(today)
    
    if not free_slots:
        text = "❌ Сегодня свободного времени нет 😔"
    else:
        text = f"✅ Свободные окна на {today.strftime('%d.%m.%Y')}:\n\n"
        for i, (start, end) in enumerate(free_slots, 1):
            duration = int((end - start).total_seconds() / 60)
            text += f"{i}. {start.strftime('%H:%M')} — {end.strftime('%H:%M')} ({duration} мин)\n"
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_menu")],
    ])
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data == "revenue")
async def show_revenue(callback: types.CallbackQuery):
    day_rev = get_revenue('day')
    week_rev = get_revenue('week')
    month_rev = get_revenue('month')
    
    text = (
        f"💰 Выручка:\n"
        f"• Сегодня: {day_rev:,} ₽\n"
        f"• Неделя: {week_rev:,} ₽\n"
        f"• Месяц: {month_rev:,} ₽"
    )
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_menu")],
    ])
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data == "stats")
async def show_stats(callback: types.CallbackQuery):
    text = get_students_stats()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_menu")],
    ])
    await callback.message.edit_text(f"📊 {text}", reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data == "list_students")
async def list_students(callback: types.CallbackQuery):
    students = get_all_students(include_inactive=True)
    
    if not students:
        text = "📭 Нет учеников"
    else:
        text = "👥 Мои ученики:\n\n"
        for student_id, name, price, is_active in students:
            status = "✅" if is_active else "❌"
            text += f"{status} {name} — {price} ₽/занятие (ID: {student_id})\n"
    
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Добавить", callback_data="add_student")],
        [InlineKeyboardButton(text="🔙 Назад", callback_data="back_to_menu")],
    ])
    await callback.message.edit_text(text, reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data.startswith("delete_student_"))
async def delete_student_handler(callback: types.CallbackQuery):
    student_id = int(callback.data.split("_")[2])
    
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT name FROM students WHERE id = ?', (student_id,))
    name = cursor.fetchone()[0]
    conn.close()
    
    delete_student(student_id)
    
    await callback.message.edit_text(
        f"✅ Ученик «{name}» удалён из списка.\n"
        f"💡 Его занятия и выручка сохранены в статистике."
    )
    await asyncio.sleep(2)
    await list_students(callback)
    await callback.answer()

@dp.callback_query(F.data.startswith("restore_student_"))
async def restore_student_handler(callback: types.CallbackQuery):
    student_id = int(callback.data.split("_")[2])
    
    conn = sqlite3.connect('tutor_bot.db')
    cursor = conn.cursor()
    cursor.execute('SELECT name FROM students WHERE id = ?', (student_id,))
    name = cursor.fetchone()[0]
    conn.close()
    
    restore_student(student_id)
    
    await callback.message.edit_text(f"✅ Ученик «{name}» восстановлен!")
    await asyncio.sleep(2)
    await list_students(callback)
    await callback.answer()

@dp.callback_query(F.data.startswith("complete_"))
async def complete_lesson(callback: types.CallbackQuery):
    event_id = int(callback.data.split("_")[1])
    event = get_event_by_id(event_id)
    
    if not event:
        await callback.answer("Событие не найдено", show_alert=True)
        return
    
    _, event_type, _, _, _, _, student_name, price, _, _ = event
    
    if event_type == 'personal':
        await callback.answer("Личное обучение нельзя пометить как 'проведённое'", show_alert=True)
        return
    
    update_event_status(event_id, 'completed', revenue=price)
    
    await callback.message.edit_text(
        f"✅ Занятие с {student_name} отмечено как проведённое!\n"
        f"💰 +{price:,} ₽ добавлено к выручке"
    )
    await asyncio.sleep(2)
    await cmd_start(callback.message, state=FSMContext(storage=MemoryStorage(), key=None))
    await callback.answer()

@dp.callback_query(F.data.startswith("mark_paid_"))
async def mark_paid(callback: types.CallbackQuery):
    event_id = int(callback.data.split("_")[2])
    mark_event_paid(event_id)
    
    event = get_event_by_id(event_id)
    if event:
        _, _, _, _, _, _, student_name, price, _, _ = event
        await callback.message.edit_text(f"✅ Оплата от {student_name} на {price:,} ₽ получена!")
    
    await asyncio.sleep(2)
    await cmd_start(callback.message, state=FSMContext(storage=MemoryStorage(), key=None))
    await callback.answer()

@dp.callback_query(F.data.startswith("cancel_event_"))
async def cancel_event_handler(callback: types.CallbackQuery):
    event_id = int(callback.data.split("_")[2])
    cancel_event(event_id)
    
    await callback.message.edit_text("❌ Занятие отменено (сохранено в истории)")
    await asyncio.sleep(2)
    await cmd_start(callback.message, state=FSMContext(storage=MemoryStorage(), key=None))
    await callback.answer()

@dp.callback_query(F.data.startswith("edit_event_"))
async def edit_event_menu(callback: types.CallbackQuery, state: FSMContext):
    event_id = int(callback.data.split("_")[2])
    await state.update_data(event_id=event_id)
    
    event = get_event_by_id(event_id)
    if not event:
        await callback.answer("Событие не найдено", show_alert=True)
        return
    
    _, event_type, start_str, duration, desc, status, student_name, price, is_paid, _ = event
    start = datetime.fromisoformat(start_str).astimezone(TIMEZONE)
    
    if event_type == 'personal':
        title = f"🎓 {desc}"
    else:
        title = f"👨‍🎓 {student_name} ({price} ₽)"
    
    status_text = {
        'scheduled': '⏳ Запланировано',
        'completed': '✅ Проведено' if is_paid else '⚠️ Проведено, не оплачено',
        'cancelled': '❌ Отменено'
    }.get(status, status)
    
    await callback.message.edit_text(
        f"{title}\n"
        f"📅 {start.strftime('%d.%m.%Y %H:%M')}–{(start + timedelta(minutes=duration)).strftime('%H:%M')}\n"
        f"⏱ {duration} мин\n"
        f"Статус: {status_text}\n\n"
        f"Выберите действие:",
        reply_markup=get_edit_event_keyboard(event_id)
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("edit_time_"))
async def start_edit_time(callback: types.CallbackQuery, state: FSMContext):
    event_id = int(callback.data.split("_")[2])
    await state.update_data(event_id=event_id, action='time')
    
    event = get_event_by_id(event_id)
    if not event:
        await callback.answer("Событие не найдено", show_alert=True)
        return
    
    _, _, start_str, _, _, _, _, _, _, _ = event
    start = datetime.fromisoformat(start_str).astimezone(TIMEZONE)
    
    kb = get_time_keyboard()
    await callback.message.edit_text(
        f"🕗 Выберите новое время начала ({start.strftime('%d.%m.%Y')}):",
        reply_markup=kb
    )
    await callback.answer()

@dp.callback_query(F.data.startswith("edit_duration_"))
async def start_edit_duration(callback: types.CallbackQuery, state: FSMContext):
    event_id = int(callback.data.split("_")[2])
    await state.update_data(event_id=event_id, action='duration')
    
    kb = get_duration_keyboard()
    await callback.message.edit_text("⏱ Выберите новую длительность:", reply_markup=kb)
    await callback.answer()

@dp.callback_query(F.data.startswith("back_to_event_"))
async def back_to_event(callback: types.CallbackQuery, state: FSMContext):
    event_id = int(callback.data.split("_")[3])
    event = get_event_by_id(event_id)
    if not event:
        await callback.answer("Событие не найдено", show_alert=True)
        return
    
    _, event_type, start_str, duration, desc, status, student_name, price, is_paid, _ = event
    
    await callback.message.edit_text(
        f"Событие #{event_id}",
        reply_markup=get_event_actions_keyboard(event_id, event_type, status, is_paid)
    )
    await callback.answer()

@dp.callback_query(F.data == "back_to_menu")
async def back_to_menu(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text(
        "👋 Привет! Я ваш помощник-репетитор",
        reply_markup=get_main_menu_keyboard()
    )
    await callback.answer()

@dp.callback_query(F.data == "back_to_calendar")
async def back_to_calendar(callback: types.CallbackQuery, state: FSMContext):
    await show_calendar(callback, state)
    await callback.answer()

@dp.callback_query(F.data == "back_to_time")
async def back_to_time(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    selected_date = data.get('date', datetime.now(TIMEZONE).date())
    await callback.message.edit_text(
        f"🕗 Выберите время начала ({selected_date.strftime('%d.%m.%Y')}):",
        reply_markup=get_time_keyboard()
    )
    await callback.answer()

@dp.callback_query(F.data == "ignore")
async def ignore_callback(callback: types.CallbackQuery):
    await callback.answer()

# ===== ЗАПУСК =====
async def main():
    init_db()
    
    scheduler.add_job(check_upcoming_lessons, IntervalTrigger(minutes=5), id='reminders')
    scheduler.start()
    logger.info("✅ Планировщик напоминаний запущен (проверка каждые 5 минут)")
    
    logger.info("✅ Бот запущен и готов к работе!")
    
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())

