#!/usr/bin/env python3
"""Скрипт для инициализации базы данных"""
import sqlite3

conn = sqlite3.connect('tutor_bot.db')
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

print("✅ База данных успешно инициализирована")
print("   • Файл: tutor_bot.db")
print("   • Добавлено мягкое удаление учеников (is_active)")

