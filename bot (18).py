#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MY PERSONAL ACADEMY — Telegram Personal Academy Bot
Pydroid 3 starter build. Python 3.10+
Features: selectable Alert subjects to control Gemini API usage; scheduled Alerts include AUTO LESSON (AI / library / built-in), private owner-only dashboard, SQLite, hybrid local/Telegram file storage,
document library (PDF/TXT/CSV/JSON/DOCX/XLSX + pasted learning data), optional AI API, practice quiz, schedule reminders,
progress, creator assistant, Rap Creative Center, forum-topic delivery.

SETUP:
- Paste your NEW Telegram bot token into BOT_TOKEN below.
- OWNER_ID is already set to the Telegram user ID found in your original file.
- Optional free AI: paste a Google Gemini Free Tier key into GEMINI_API_KEY.
- Fallback AI: set GROQ_API_KEY (used automatically when Gemini fails or hits quota).
- No .env file, nano, tzdata, or terminal configuration is required.
- Do not share this file because it contains credentials.
"""

import os
import re
import json
import time
import math
import sqlite3
import logging
import asyncio
import mimetypes
import html as _html
import base64
from pathlib import Path
from datetime import datetime, timedelta, timezone

import requests
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ReplyKeyboardMarkup, KeyboardButton
)
from telegram.constants import ChatType
from telegram import CallbackQuery, InputMediaPhoto
from telegram.error import BadRequest
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler, MessageHandler,
    ContextTypes, filters
)

try:
    import fitz  # PyMuPDF
except Exception:
    fitz = None



# ----------------------------- CONFIG ---------------------------------

APP_NAME = "SAGURA"
BASE_DIR = Path(__file__).resolve().parent
# Railway: attach a Volume at /app/academy_data (or set DATA_DIR explicitly).
# Local/Pydroid: defaults to ./academy_data.
_default_data_dir = os.getenv("RAILWAY_VOLUME_MOUNT_PATH", "").strip() or str(BASE_DIR / "academy_data")
DATA_DIR = Path(os.getenv("DATA_DIR", _default_data_dir)).expanduser()
LOCAL_FILES = DATA_DIR / "files"
AUDIO_FILES = DATA_DIR / "audio"
RAP_FILES = DATA_DIR / "rap_projects"
CREATOR_FILES = DATA_DIR / "creator_projects"
BACKUP_DIR = DATA_DIR / "backups"
DB_PATH = DATA_DIR / "academy.sqlite3"

for folder in (DATA_DIR, LOCAL_FILES, AUDIO_FILES, RAP_FILES, CREATOR_FILES, BACKUP_DIR):
    folder.mkdir(parents=True, exist_ok=True)

# True when this container has no database yet (new Railway deploy without a Volume).
FRESH_DB = not DB_PATH.exists()

# ===== EDIT ONLY THESE SETTINGS =====
BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "6981811419"))
# Free AI option: Google Gemini API Free Tier.
# Create a key at https://aistudio.google.com/app/apikey
# Paste it here. Do NOT enable billing if you want to stay on the free tier.
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
GEMINI_API_URL = "https://generativelanguage.googleapis.com/v1beta/models"
# Fallback AI: Groq (free tier). Used automatically when Gemini fails / hits quota.
# Create a key at https://console.groq.com/keys  ->  Railway Variable: GROQ_API_KEY
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "llama-3.3-70b-versatile").strip()
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

# Fallback model lists: if a model returns 404 / not found, the next one is tried automatically.
# The first entry comes from the Railway variable; the working model is remembered (_WORKING_MODEL).
_WORKING_MODEL = {}


def _model_candidates(key, primary, fallbacks):
    out, seen = [], set()
    for m in [_WORKING_MODEL.get(key), primary] + list(fallbacks):
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out


def _is_model_missing(status, body):
    b = (body or "").lower()
    return status == 404 or "model_not_found" in b or "not_found" in b or "no longer available" in b


GEMINI_FALLBACKS = ["gemini-3.5-flash-lite", "gemini-3.5-flash", "gemini-2.5-flash"]
GROQ_FALLBACKS = ["llama-3.3-70b-versatile", "openai/gpt-oss-120b", "openai/gpt-oss-20b", "llama-3.1-8b-instant"]
GROQ_VISION_FALLBACKS = ["meta-llama/llama-4-scout-17b-16e-instruct", "meta-llama/llama-4-maverick-17b-128e-instruct"]
# If the bot was offline/busy at the exact minute, still send the Alert within this window.
CATCHUP_MINUTES = int(os.getenv("CATCHUP_MINUTES", "45"))

# Forum Group + Topic IDs are now AUTO-DETECTED (add the bot as admin, then send any
# message in the group). Fill these only if you want to force manual values.
_fc = os.getenv("FORUM_CHAT_ID", "").strip()
FORUM_CHAT_ID = int(_fc) if _fc.lstrip("-").isdigit() else None
TOPIC_IDS = {
    "announcements": "",
    "languages": "",
    "computer": "",
    "code": "",
    "business": "",
    "content": "",
    "digital": "",
    "rap": "",
    "personal": "",
    "soft": "",
    "finance": "",
    "living": "",
    "projects": "",
}
# Optional: TOPIC_LANGUAGES=123, TOPIC_CODE=456 ... in Railway Variables also force a topic.
for _k in list(TOPIC_IDS):
    TOPIC_IDS[_k] = os.getenv("TOPIC_" + _k.upper(), "").strip() or TOPIC_IDS[_k]
# Cambodia timezone: UTC+7. No tzdata package required.
TIMEZONE_NAME = "Asia/Phnom_Penh"
LOCAL_TZ = timezone(timedelta(hours=7))
MAX_FILE_MB = 20
# ===================================
MAX_TEXT_CHARS = 100_000
POLL_SECONDS = 20

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO
)
log = logging.getLogger("personal_academy")


# ----------------------------- DATABASE --------------------------------

def db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, subject TEXT NOT NULL,
            local_path TEXT NOT NULL, telegram_file_id TEXT,
            mime_type TEXT, extracted_text TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL, subject TEXT NOT NULL,
            time_hhmm TEXT NOT NULL, days TEXT NOT NULL,
            topic_key TEXT DEFAULT 'announcements',
            active INTEGER DEFAULT 1,
            last_sent TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS progress (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_type TEXT NOT NULL, subject TEXT NOT NULL,
            details TEXT DEFAULT '', score REAL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS rap_projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL, style TEXT NOT NULL,
            lyrics TEXT DEFAULT '', local_path TEXT DEFAULT '',
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS creator_projects (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL, content_type TEXT NOT NULL,
            content TEXT NOT NULL, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS user_state (
            user_id INTEGER PRIMARY KEY, state TEXT DEFAULT '',
            data TEXT DEFAULT '{}'
        );
        CREATE TABLE IF NOT EXISTS quiz_results (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            subject TEXT NOT NULL, question TEXT NOT NULL,
            user_answer TEXT NOT NULL, correct_answer TEXT NOT NULL,
            is_correct INTEGER NOT NULL, created_at TEXT NOT NULL
        );
        """)
        defaults = {
            "dashboard_title": APP_NAME,
            "welcome_message": "សូមស្វាគមន៍មកកាន់ Personal Academy! រៀន • អនុវត្ត • បង្កើត • រីកចម្រើន",
            "display_language": "km",
            "daily_goal_minutes": "180",
            "journey_active": "0",
            "journey_start_date": "",
            "journey_last_alert_date": "",
            "journey_alert_time": os.getenv("JOURNEY_ALERT_TIME", "07:00"),
        }
        for k, v in defaults.items():
            c.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (k, v))


def setting(key, default=""):
    with db() as c:
        row = c.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default


_BACKUP_URGENT_PREFIXES = ("forum_chat_id", "topic:", "subj_topic:", "alert_imgs:", "sty_", "dashboard_", "welcome_", "routine_")
_BACKUP_STATE = {"allowed": True, "msg_id": None, "mtime": 0.0, "last": 0.0, "urgent": False}


def set_setting(key, value):
    if str(key).startswith(_BACKUP_URGENT_PREFIXES):
        _BACKUP_STATE["urgent"] = True
    with db() as c:
        c.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value))
        )


def now_iso():
    return datetime.now(LOCAL_TZ).isoformat(timespec="seconds")


def save_progress(event_type, subject, details="", score=None):
    with db() as c:
        c.execute(
            "INSERT INTO progress(event_type,subject,details,score,created_at) VALUES(?,?,?,?,?)",
            (event_type, subject, details[:1000], score, now_iso())
        )


# ----------------------------- SUBJECTS --------------------------------

DEPARTMENTS = {
    "languages": ("🌐 Foreign Languages", ["English", "Korean", "Chinese", "Japanese", "French", "German", "Indonesian", "Malay", "Vietnamese", "Taiwanese Mandarin"]),
    "computer": ("💻 Computer & QuickBooks", ["Computer Basics", "Microsoft Excel", "QuickBooks"]),
    "code": ("👨‍💻 Code & Development", ["Code", "Programming", "Full Stack Development", "IT Development"]),
    "business": ("💼 Sales & Business", ["Sales", "Marketing", "Business Fundamentals", "Senior Sales", "Operation"]),
    "finance": ("💹 Finance & Investment", ["Accountant", "Investment", "Stock"]),
    "content": ("🎬 Content & Design", ["Video Creation", "Script Writing", "Video Editing", "Personal Branding", "Design", "Page Admin & Boost Page"]),
    "digital": ("💰 Digital Skills & Income", ["Freelancing", "Digital Services", "Online Income"]),
    "rap": ("🎤 Rap & Songwriting", ["Boom Bap", "Freestyle", "Storytelling", "Melodic Rap", "Music Production"]),
    "personal": ("🌱 Personal Development", ["Discipline", "Productivity", "Communication"]),
    "soft": ("🤝 Soft Skills", ["Public Speaking", "Critical Thinking", "Emotional Intelligence", "Leadership", "Negotiation"]),
    "living": ("🌾 Chef & Animal Farming", ["Chef", "Animal Farming"]),
    "projects": ("🏆 Projects & Assessment", ["Portfolio", "Final Projects", "Self Assessment"]),
}

TOPIC_SUBJECT = {
    "languages": "languages", "computer": "computer", "code": "code", "business": "business",
    "content": "content", "digital": "digital", "rap": "rap",
    "personal": "personal", "soft": "soft", "finance": "finance", "living": "living", "projects": "projects",
}


def all_alert_subjects():
    """Return every selectable class subject in a stable order."""
    return [subject for _, (_, subjects) in DEPARTMENTS.items() for subject in subjects]


def selected_alert_subjects():
    """Subjects allowed to generate scheduled Alerts; defaults to all for compatibility."""
    raw = setting("alert_subjects", "")
    if not raw:
        return set(all_alert_subjects())
    try:
        saved = json.loads(raw)
        if isinstance(saved, list):
            valid = set(all_alert_subjects())
            return {name for name in saved if name in valid}
    except Exception:
        pass
    return set(all_alert_subjects())


def save_alert_subjects(subjects):
    valid = set(all_alert_subjects())
    clean = sorted({name for name in subjects if name in valid})
    set_setting("alert_subjects", json.dumps(clean, ensure_ascii=False))


def topic_for_subject(subject):
    """Map a class/subject name (e.g. 'English', 'Excel', 'Boom Bap') to its Forum topic key."""
    s = (subject or "").strip().lower()
    if not s:
        return "announcements"
    for key, (dept_name, subjects) in DEPARTMENTS.items():
        if s == key or s == dept_name.lower():
            return key
        for sub in subjects:
            sl = sub.lower()
            if s == sl or s in sl or sl in s:
                return key
    return "announcements"


def _norm_name(text):
    return re.sub(r"[^\w\s&]", "", text or "").strip().lower()


def match_topic_key(name):
    """Match a Forum topic NAME to a topic key. Returns None if no match."""
    n = _norm_name(name)
    if len(n) < 3:
        return None
    if "announce" in n or "ប្រកាស" in n:
        return "announcements"
    for key, (dept_name, subjects) in DEPARTMENTS.items():
        if n == key or n == _norm_name(dept_name):
            return key
        for sub in subjects:
            sl = sub.lower()
            if n == sl or sl in n:
                return key
    return None


SUBJECT_ALIASES = {
    "French": ["french", "france", "បារាំង"],
    "German": ["german", "germany", "deutsch", "អាល្លឺម៉ង់"],
    "Indonesian": ["indonesia", "bahasa indonesia", "ឥណ្ឌូណេស៊ី", "ឥណ្ឌូនេស៊ី"],
    "Malay": ["malay", "malaysia", "bahasa melayu", "ម៉ាលេស៊ី", "ម៉ាឡេស៊ី"],
    "Vietnamese": ["vietnam", "វៀតណាម"],
    "Taiwanese Mandarin": ["taiwan", "តៃវ៉ាន់"],
    "Accountant": ["accountant", "accounting", "គណនេយ្យ"],
    "Investment": ["វិនិយោគ"],
    "Stock": ["ភាគហ៊ុន", "stock market"],
    "Animal Farming": ["animal farming", "livestock", "ចិញ្ចឹមសត្វ"],
    "Chef": ["ចុងភៅ", "cooking"],
    "Design": ["ការរចនា", "graphic design"],
    "Page Admin & Boost Page": ["boost page", "page admin", "boost"],
}


def match_subject_name(name):
    """Forum topic NAME -> exact subject (e.g. 'French', 'Taiwan' -> Taiwanese Mandarin), or None."""
    raw = name or ""
    n = _norm_name(raw)
    for subj, aliases in SUBJECT_ALIASES.items():
        if any((a in n) or (a in raw.lower()) for a in aliases):
            return subj
    for subj in all_alert_subjects():
        if n == subj.lower():
            return subj
    return None


def get_forum_chat_id():
    """Forum group ID: auto-detected value first, then manual FORUM_CHAT_ID."""
    v = setting("forum_chat_id", "")
    if v.lstrip("-").isdigit():
        return int(v)
    return FORUM_CHAT_ID


def get_topic_id(key):
    """Topic thread ID: auto-detected value first, then manual TOPIC_IDS."""
    v = setting("topic:" + key, "") or str(TOPIC_IDS.get(key) or "")
    return v if v.isdigit() else ""


# ----------------------------- UI --------------------------------------

def btn(text, data):
    return InlineKeyboardButton(text, callback_data=data)


def main_keyboard():
    return InlineKeyboardMarkup([
        [btn("📚 Learning", "learning"), btn("🏫 ថ្នាក់រៀន", "teacher")],
        [btn("📝 Practice", "practice"), btn("📅 Schedule", "schedule")],
        [btn("📊 My Progress", "progress"), btn("🗂️ My Library", "library")],
        [btn("🌸 30-Day Language Journey", "languageplan")],
        [btn("🎉 My Learning Journey", "journey")],
        [btn("🎤 Rap Creative Center", "rap"), btn("🎬 Creator Assistant", "creator")],
        [btn("📢 Announcements", "announcements"), btn("⚙️ Settings", "settings")],
    ])


def back_keyboard(target="home"):
    return InlineKeyboardMarkup([[btn("⬅️ Back", target)]])


def subjects_keyboard(prefix="subj"):
    rows = []
    for key, (name, _) in DEPARTMENTS.items():
        rows.append([btn(name, f"{prefix}:{key}")])
    rows.append([btn("⬅️ Back", "home")])
    return InlineKeyboardMarkup(rows)


def rap_keyboard():
    return InlineKeyboardMarkup([
        [btn("✍️ Rap Writing", "rapwriting"), btn("🎧 Music Production", "production")],
        [btn("🎓 Rap Academy", "rapacademy"), btn("💿 My Rap Projects", "rapprojects")],
        [btn("⬅️ Back", "home")]
    ])


def rap_writing_keyboard():
    items = [
        ("💡 Idea Generator", "raptool:idea"),
        ("🔤 Rhyme & Bar Builder", "raptool:rhyme"),
        ("💥 Punchline Coach", "raptool:punchline"),
        ("🎼 Flow & Rhythm", "raptool:flow"),
        ("🎵 Verse & Hook", "raptool:hook"),
        ("🔎 Lyric Analyzer", "raptool:analyze"),
        ("⚡ Freestyle Challenge", "raptool:freestyle"),
        ("📁 My Songs", "rapprojects"),
    ]
    rows = [[btn(items[i][0], items[i][1])] for i in range(len(items))]
    rows.append([btn("⬅️ Back", "rap")])
    return InlineKeyboardMarkup(rows)


# ---------------------- 30-DAY LANGUAGE PATHS ---------------------------

LANGUAGE_30_DAY_TOPICS = {
    "Chinese": [
        "Greetings, introductions and polite expressions for customers",
        "Numbers, prices, currency and asking how much something costs",
        "Product names, colors, sizes and basic product descriptions",
        "Asking customers what they need and understanding requests",
        "Offering products and explaining basic features and benefits",
        "Bargaining and negotiating prices politely",
        "Discounts, quantities, wholesale and retail vocabulary",
        "Ordering products, confirming item names and quantities",
        "Payment methods, cash, bank transfer and receipts",
        "Delivery address, shipping fees and delivery time",
        "Handling unavailable products, delays and substitutions",
        "Returns, exchanges, complaints and polite solutions",
        "Telephone and chat conversations with suppliers",
        "Review and role-play: a complete customer sale",
        "Office greetings, job titles and introducing colleagues",
        "Administrative vocabulary: documents, forms and records",
        "Dates, deadlines, appointments and schedules",
        "Requesting, submitting and checking documents",
        "Email and message phrases for office communication",
        "Meetings: asking questions, giving updates and taking notes",
        "Invoices, quotations, purchase orders and basic records",
        "Explaining a problem and asking for clarification at work",
        "Polite formal language for managers and business partners",
        "Review and role-play: a simple office administration task",
        "Supplier negotiation: price, quality, quantity and deadline",
        "Customer service: clarify needs and confirm the solution",
        "Business phone call and follow-up message practice",
        "Administrative conversation and document checklist",
        "Integrated role-play: buyer, seller and office administrator",
        "Final assessment: sales conversation + administration conversation",
    ],
    "English": [
        "Intermediate diagnostic: fluency, grammar and vocabulary gaps",
        "Present perfect vs past simple in real-life contexts",
        "Present perfect continuous and duration expressions",
        "Past narrative: sequencing events and storytelling clearly",
        "Future forms: plans, arrangements, predictions and intentions",
        "Conditionals: zero, first and second conditional in context",
        "Third and mixed conditionals for past situations",
        "Modal verbs for advice, obligation, possibility and deduction",
        "Articles, determiners and quantifiers at intermediate level",
        "Relative clauses and adding precise information",
        "Passive voice in business and everyday communication",
        "Reported speech and reporting conversations accurately",
        "Phrasal verbs for work, study and daily life",
        "Collocations and natural word combinations",
        "Comparisons, emphasis and making nuanced points",
        "Linking words for coherent speaking and writing",
        "Professional email structure, tone and clarity",
        "Explaining processes and giving clear instructions",
        "Expressing opinions, agreeing and disagreeing diplomatically",
        "Problem-solving conversations and clarifying misunderstandings",
        "Business vocabulary: customers, sales, costs and results",
        "Negotiation language: proposals, conditions and compromises",
        "Presentation skills: opening, signposting and conclusions",
        "Listening strategies: main idea, details and inference",
        "Reading longer texts and identifying argument and evidence",
        "Writing structured paragraphs and short reports",
        "Speaking fluency: paraphrasing and avoiding long pauses",
        "Common intermediate errors and targeted correction",
        "Integrated workplace role-play and written follow-up",
        "Final assessment: speaking, listening, reading and writing",
    ],
    "Japanese": [
        "Japanese sounds, vowels and basic pronunciation",
        "Hiragana: あ-row and か-row",
        "Hiragana: さ-row and た-row",
        "Hiragana: な-row and は-row",
        "Hiragana: ま-row, や-row, ら-row and わ-row",
        "Hiragana: dakuten, handakuten and small ゃゅょ",
        "Hiragana reading practice and basic words",
        "Katakana: ア-row and カ-row",
        "Katakana: サ-row, タ-row and ナ-row",
        "Katakana: remaining rows and loanwords",
        "Self-introduction: はじめまして and わたしは…です",
        "Basic greetings and polite expressions",
        "Numbers, age and telephone numbers",
        "Countries, languages and occupations",
        "これ・それ・あれ and basic demonstratives",
        "は and です: simple affirmative sentences",
        "か: asking simple questions",
        "の: possession and describing relationships",
        "これ／それ／あれは何ですか: objects and vocabulary",
        "Time, days of the week and simple schedules",
        "Basic verbs and ます-form introduction",
        "を and simple action sentences",
        "に／へ for destination and time (beginner use)",
        "にあります／います: where things and people are",
        "い-adjectives and な-adjectives introduction",
        "Likes and dislikes: 好きです／好きじゃありません",
        "Simple requests: ください and basic shopping phrases",
        "At a shop: asking price and buying an item",
        "Review: self-introduction and everyday conversation",
        "Final beginner assessment: reading, vocabulary and speaking",
    ],
    "Korean": [
        "Hangul vowels: basic and combined vowels",
        "Hangul consonants: basic consonant sounds",
        "Building syllable blocks and reading simple words",
        "Batchim (final consonants) introduction",
        "Pronunciation rules: linking and sound changes (starter)",
        "Reading practice: common Korean words",
        "Greetings: 안녕하세요, 감사합니다, 죄송합니다",
        "Introducing yourself: 저는 …입니다",
        "Names, countries and nationalities",
        "Numbers: native Korean numbers introduction",
        "Sino-Korean numbers introduction",
        "이것／그것／저것 and object words",
        "은／는: topic marker introduction",
        "이／가: subject marker introduction",
        "이에요／예요: identifying people and things",
        "입니다／입니까: polite formal statements and questions",
        "있어요／없어요: possession and existence",
        "에 있어요: locations and places",
        "에 가요／에서 해요: going and doing actions",
        "Basic present tense: 아요／어요 introduction",
        "Daily routine verbs and time expressions",
        "Days, dates and simple appointments",
        "Ordering food and polite requests",
        "At a shop: asking prices and quantities",
        "Likes and preferences: 좋아해요",
        "Family and people vocabulary",
        "Simple past tense: 았어요／었어요 introduction",
        "Making a polite request: 주세요",
        "Review: self-introduction and daily conversation",
        "Final beginner assessment: Hangul, vocabulary and speaking",
    ],
}

LANGUAGE_LEVELS = {
    "Chinese": "practical spoken Chinese for general buying/selling, sales, supplier communication and office administration; explain Hanzi + Pinyin + Khmer meaning",
    "English": "start at CEFR B1/B2 Intermediate and progress toward upper-intermediate; do not teach alphabet or beginner basics",
    "Japanese": "absolute beginner; start from pronunciation and kana, include Japanese script + romaji + Khmer meaning",
    "Korean": "absolute beginner; start from Hangul and pronunciation, include Hangul + romanization + Khmer meaning",
}


# ----- Added languages: French, German, Indonesian, Malay, Vietnamese, Taiwanese Mandarin -----
# Shared 30-day beginner skeleton. Steps 5/10/15/20/25 are reviews and step 30 is the final test.
_COMMON_BEGINNER_DAYS = [
    "Greetings and polite expressions",
    "Review: pronunciation, basics and greetings",
    "Introducing yourself: name, country, job",
    "Numbers 0-20",
    "Numbers, money and asking prices",
    "Time, days of the week and months",
    "Review: introductions, numbers and time",
    "Family and people",
    "Common verbs and simple sentences (I am / I have / I want)",
    "Question words: who, what, where, when, why, how",
    "Food and drinks: ordering at a restaurant",
    "Review: family, verbs, questions and food",
    "Shopping and bargaining at the market",
    "Directions and places in the city",
    "Transport and travel",
    "Daily routine and habits",
    "Review: shopping, directions, travel and daily routine",
    "Colors, adjectives and describing things",
    "Weather, seasons and feelings",
    "Health, the body and asking for help",
    "Past, present and future time expressions",
    "Review: describing things, weather, health and time expressions",
    "At work and school: useful vocabulary",
    "Phone calls, messages and making plans",
    "Hobbies, likes and dislikes",
    "Mini conversation practice: travel and shopping role-play",
    "Final beginner assessment: vocabulary, grammar, speaking and listening",
]


def _beginner_path(first3):
    days = list(first3) + _COMMON_BEGINNER_DAYS
    assert len(days) == 30
    return days


LANGUAGE_30_DAY_TOPICS.update({
    "French": _beginner_path([
        "French alphabet, sounds and accents (é è ê à ç)",
        "Nasal vowels, liaison and silent letters",
        "Nouns, gender and articles: le / la / les, un / une",
    ]),
    "German": _beginner_path([
        "German alphabet, sounds and umlauts (ä ö ü ß)",
        "Pronunciation rules: ch, sch, ei / ie, v / w",
        "Nouns and articles: der / die / das, ein / eine",
    ]),
    "Indonesian": _beginner_path([
        "Indonesian alphabet and pronunciation",
        "Basic sentence structure (no verb conjugation, no tenses)",
        "Pronouns and polite address: saya, kamu, Anda, dia, kami, mereka",
    ]),
    "Malay": _beginner_path([
        "Malay (Bahasa Melayu) alphabet and pronunciation",
        "Basic sentence structure and pronouns: saya, awak, dia, kami, mereka",
        "Common affixes (me-, ber-, -kan) and key differences from Indonesian",
    ]),
    "Vietnamese": _beginner_path([
        "Vietnamese alphabet and vowels with diacritics",
        "The 6 tones: ngang, huyền, sắc, hỏi, ngã, nặng",
        "Pronouns and polite address: tôi, bạn, anh, chị, em",
    ]),
    "Taiwanese Mandarin": _beginner_path([
        "Zhuyin (Bopomofo): initials and finals",
        "Mandarin tones as spoken in Taiwan and Traditional characters introduction",
        "Basic sentence structure and pronouns: 我, 你, 他 / 她",
    ]),
})

LANGUAGE_LEVELS.update({
    "French": "absolute beginner; start from pronunciation; show French text + Khmer-friendly pronunciation + Khmer and English meaning",
    "German": "absolute beginner; start from pronunciation; show German text + Khmer-friendly pronunciation + Khmer and English meaning; introduce cases gradually",
    "Indonesian": "absolute beginner; Latin script; show Indonesian text + Khmer-friendly pronunciation + Khmer and English meaning",
    "Malay": "absolute beginner Bahasa Melayu (Malaysia standard); show Malay text + Khmer-friendly pronunciation + Khmer and English meaning; note differences from Indonesian when useful",
    "Vietnamese": "absolute beginner; show Vietnamese with tone marks + Khmer-friendly pronunciation + Khmer and English meaning; stress the 6 tones",
    "Taiwanese Mandarin": "absolute beginner Mandarin as used in Taiwan; show Traditional characters + Zhuyin (Bopomofo) + Pinyin + Khmer and English meaning; use Taiwan vocabulary",
})

LANGUAGE_SPECIAL = {
    "French": "Absolute beginner. Show French text, a Khmer-friendly pronunciation guide, Khmer meaning and English meaning. Introduce gender, accents and liaison step by step.",
    "German": "Absolute beginner. Show German text, a Khmer-friendly pronunciation guide, Khmer meaning and English meaning. Introduce articles and cases step by step.",
    "Indonesian": "Absolute beginner. Show Indonesian text, a Khmer-friendly pronunciation guide, Khmer meaning and English meaning. Keep sentences short and natural.",
    "Malay": "Absolute beginner Bahasa Melayu (Malaysia). Show Malay text, a Khmer-friendly pronunciation guide, Khmer meaning and English meaning. Mention Indonesian differences only briefly.",
    "Vietnamese": "Absolute beginner. Show Vietnamese with full tone marks, a Khmer-friendly pronunciation guide with the tone name, Khmer meaning and English meaning.",
    "Taiwanese Mandarin": "Absolute beginner. For every expression show Traditional characters, Zhuyin (Bopomofo), Pinyin with tones, Khmer meaning and English meaning, plus a natural Taiwan-style example.",
}

LANGUAGE_PLAN_INFO = {
    "Chinese": ("🇨🇳", "Chinese — Sales & Administration"),
    "English": ("🇬🇧", "English — Intermediate+"),
    "Japanese": ("🇯🇵", "Japanese — Beginner"),
    "Korean": ("🇰🇷", "Korean — Beginner"),
    "French": ("🇫🇷", "French — Beginner"),
    "German": ("🇩🇪", "German — Beginner"),
    "Indonesian": ("🇮🇩", "Indonesian — Beginner"),
    "Malay": ("🇲🇾", "Malay — Beginner"),
    "Vietnamese": ("🇻🇳", "Vietnamese — Beginner"),
    "Taiwanese Mandarin": ("🇹🇼", "Taiwanese Mandarin — Beginner"),
}


def journey_day_count():
    start = setting("journey_start_date", "")
    if not start:
        return 0
    try:
        started = datetime.fromisoformat(start).date()
        return max(1, (datetime.now(LOCAL_TZ).date() - started).days + 1)
    except Exception:
        return 0


def current_study_streak():
    with db() as c:
        rows = c.execute(
            "SELECT DISTINCT substr(created_at,1,10) day FROM progress "
            "WHERE event_type IN ('lesson','practice','auto_lesson') ORDER BY day DESC LIMIT 400"
        ).fetchall()
    studied = {r["day"] for r in rows}
    today = datetime.now(LOCAL_TZ).date()
    if today.isoformat() not in studied:
        today -= timedelta(days=1)
    streak = 0
    while today.isoformat() in studied:
        streak += 1
        today -= timedelta(days=1)
    return streak


def start_learning_journey():
    if setting("journey_start_date", ""):
        return False
    set_setting("journey_start_date", datetime.now(LOCAL_TZ).date().isoformat())
    set_setting("journey_active", "1")
    return True


# ----------------------------- AI HYBRID --------------------------------

def local_ai(prompt, context=""):
    """Offline rule-based helper. It does not pretend to be a full AI model."""
    p = (prompt or "").lower()
    if any(x in p for x in ["present perfect", "grammar", "tense", "english"]):
        return (
            "📘 SAGURA LOCAL TEACHER\n\n"
            "ខ្ញុំកំពុងប្រើ Local Mode (Offline) ដូច្នេះមិនមែនជា AI Model ពេញលេញទេ។\n\n"
            "របៀបរៀនប្រធានបទនេះ៖\n"
            "1. ស្វែងយល់និយមន័យ និងគោលការណ៍មូលដ្ឋាន\n"
            "2. មើលឧទាហរណ៍ 3 ប្រយោគ\n"
            "3. សាកសរសេរប្រយោគដោយខ្លួនឯង 3 ប្រយោគ\n"
            "4. ពិនិត្យកំហុស និងកត់ត្រាចំណុចដែលត្រូវកែលម្អ\n\n"
            "ផ្ញើប្រធានបទជាក់លាក់ ឬប្រយោគដែលអ្នកចង់ឱ្យជួយពិនិត្យ។"
        )
    if any(x in p for x in ["rap", "rhyme", "flow", "punchline", "bar", "lyrics"]):
        return (
            "🎤 SAGURA RAP COACH — LOCAL MODE\n\n"
            "លំហាត់ 4 Bars៖\n"
            "• Bar 1: បង្ហាញប្រធានបទ\n"
            "• Bar 2: បន្ថែមរូបភាព ឬរឿងរ៉ាវ\n"
            "• Bar 3: ប្រើ Internal Rhyme ឬ Wordplay\n"
            "• Bar 4: បញ្ចប់ដោយ Punchline\n\n"
            "ពិនិត្យខ្លួនឯង៖ Meaning • Rhyme • Flow • Punchline • Originality។\n"
            "ផ្ញើ Lyrics របស់អ្នក ដើម្បីរក្សាទុក និងហ្វឹកហាត់បន្ត។"
        )
    if any(x in p for x in ["business", "sales", "marketing", "client", "freelance"]):
        return (
            "💼 SAGURA BUSINESS COACH — LOCAL MODE\n\n"
            "ចាប់ផ្ដើមដោយ Framework 5 ជំហាន៖\n"
            "1. កំណត់អតិថិជនគោលដៅ\n"
            "2. ស្វែងរកបញ្ហាដែលពួកគេចង់ដោះស្រាយ\n"
            "3. រៀបចំសេវាកម្ម ឬផលិតផល\n"
            "4. បង្ហាញតម្លៃ និងលទ្ធផលដែលអាចផ្ដល់បាន\n"
            "5. ស្នើសុំ Feedback និងកែលម្អ\n\n"
            "Local Mode អាចផ្ដល់ Framework មូលដ្ឋាន ប៉ុន្តែមិនអាចស្រាវជ្រាវទីផ្សារផ្ទាល់បានទេ។"
        )
    if context:
        return (
            "📚 SAGURA DOCUMENT HELPER — LOCAL MODE\n\n"
            "ខ្ញុំអាចបង្ហាញអត្ថបទដែលរកឃើញក្នុងឯកសារ ប៉ុន្តែមិនអាចធ្វើការវិភាគដោយ AI ពេញលេញបានទេ។\n\n"
            "អត្ថបទពាក់ព័ន្ធ៖\n" + context[:3000]
        )
    return (
        "🤖 SAGURA កំពុងដំណើរការក្នុង Local Mode។\n\n"
        "មុខងារដែលអាចប្រើបានដោយមិនបង់ប្រាក់៖ Dashboard, Learning Library, "
        "Schedule, Quiz Scoring, Progress, Rap Projects និង Creator Projects។\n\n"
        "សម្រាប់ការឆ្លើយតប AI ពេញលេញ អ្នកអាចបញ្ចូល Google Gemini API Key "
        "Free Tier ក្នុង GEMINI_API_KEY។ បើមិនដាក់ Key ទេ Bot នៅតែដំណើរការ "
        "ដោយ Local Mode។"
    )


LAST_AI_INFO = {"provider": "", "error": ""}


def _llm_gemini(system_prompt, user_text, max_tokens=1800, temperature=0.6, timeout=60):
    """Returns (text, error). text is None on failure."""
    if not GEMINI_API_KEY.strip():
        return None, "no GEMINI_API_KEY"
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_text}]}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
    }
    try:
        r = None
        for _m in _model_candidates("gemini", GEMINI_MODEL, GEMINI_FALLBACKS):
            r = requests.post(
                f"{GEMINI_API_URL}/{_m}:generateContent",
                params={"key": GEMINI_API_KEY.strip()}, json=payload, timeout=timeout,
            )
            if r.status_code < 400:
                _WORKING_MODEL["gemini"] = _m
                break
            if not _is_model_missing(r.status_code, r.text):
                break
            log.warning("Gemini model %s unavailable, trying next", _m)
        if r.status_code >= 400:
            try:
                err = r.json().get("error", {})
                reason = f"{err.get('status', r.status_code)}: {err.get('message', '')}"
            except Exception:
                reason = f"HTTP {r.status_code}"
            log.warning("Gemini error %s", reason[:300])
            return None, "Gemini " + reason[:200]
        cands = r.json().get("candidates") or []
        if not cands:
            return None, "Gemini returned no candidates"
        parts = cands[0].get("content", {}).get("parts", [])
        text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
        return (text or None), ("" if text else "Gemini empty text")
    except Exception as e:
        log.warning("Gemini failed: %s", str(e)[:250])
        return None, "Gemini " + str(e)[:200]


def _llm_groq(system_prompt, user_text, max_tokens=1800, temperature=0.6, timeout=60):
    """Groq (OpenAI-compatible). Returns (text, error)."""
    if not GROQ_API_KEY.strip():
        return None, "no GROQ_API_KEY"
    payload = {
        "model": GROQ_MODEL,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_text},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    try:
        r = None
        for _m in _model_candidates("groq", GROQ_MODEL, GROQ_FALLBACKS):
            payload["model"] = _m
            r = requests.post(
                GROQ_API_URL,
                headers={"Authorization": "Bearer " + GROQ_API_KEY.strip(), "Content-Type": "application/json"},
                json=payload, timeout=timeout,
            )
            if r.status_code < 400:
                _WORKING_MODEL["groq"] = _m
                break
            if not _is_model_missing(r.status_code, r.text):
                break
            log.warning("Groq model %s unavailable, trying next", _m)
        if r.status_code >= 400:
            log.warning("Groq error %s: %s", r.status_code, r.text[:300])
            return None, f"Groq HTTP {r.status_code}: {r.text[:150]}"
        choices = r.json().get("choices") or []
        text = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
        return (text or None), ("" if text else "Groq empty text")
    except Exception as e:
        log.warning("Groq failed: %s", str(e)[:250])
        return None, "Groq " + str(e)[:200]


def generate_text(system_prompt, user_text, max_tokens=1800, temperature=0.6, timeout=60):
    """Gemini first -> Groq fallback. Returns text or None. Details kept in LAST_AI_INFO."""
    errors = []
    for name, fn in (("Gemini", _llm_gemini), ("Groq", _llm_groq)):
        text, err = fn(system_prompt, user_text, max_tokens, temperature, timeout)
        if text:
            LAST_AI_INFO.update(provider=name, error="; ".join(errors))
            if errors:
                log.info("%s used as fallback (%s)", name, "; ".join(errors))
            return text
        if err and not err.startswith("no "):
            errors.append(err)
    LAST_AI_INFO.update(provider="", error="; ".join(errors))
    return None


def call_ai_api(prompt, system_prompt="You are a helpful personal academy tutor. Explain clearly in Khmer, retaining important English technical terms.", context=""):
    """Gemini Free Tier -> Groq fallback -> offline Local Mode."""
    if not (GEMINI_API_KEY.strip() or GROQ_API_KEY.strip()):
        return local_ai(prompt, context)
    user_text = (("REFERENCE MATERIAL:\n" + context[:12000] + "\n\n") if context else "") + (prompt or "")
    text = generate_text(system_prompt, user_text, max_tokens=1800, temperature=0.6, timeout=60)
    if text:
        return text
    return ("⚠️ Gemini និង Groq មិនអាចឆ្លើយតបនៅពេលនេះទេ (អាចដល់ Rate Limit)។ ប្ដូរទៅ Local Mode។\n\n"
            + local_ai(prompt, context))


async def ai_answer(prompt, system_prompt=None, context=""):
    return await asyncio.to_thread(
        call_ai_api, prompt,
        system_prompt or "You are a personal academy tutor. Explain in Khmer and retain useful English technical terms.",
        context
    )


def find_relevant_context(query, limit=3, subject=None):
    terms = [x for x in re.findall(r"[A-Za-z0-9\u1780-\u17FF]+", query.lower()) if len(x) > 2]
    if not terms:
        return ""
    with db() as c:
        if subject:
            rows = c.execute(
                "SELECT name,subject,extracted_text FROM documents WHERE extracted_text IS NOT NULL AND subject=? "
                "ORDER BY id DESC LIMIT 100", (subject,)).fetchall()
        else:
            rows = c.execute(
                "SELECT name,subject,extracted_text FROM documents WHERE extracted_text IS NOT NULL ORDER BY id DESC LIMIT 100"
            ).fetchall()
    scored = []
    for r in rows:
        txt = (r["extracted_text"] or "")
        low = txt.lower()
        score = sum(low.count(t) for t in terms)
        if score:
            scored.append((score, r["name"], r["subject"], txt))
    scored.sort(reverse=True, key=lambda x: x[0])
    return "\n\n".join(
        f"[ឯកសារ: {name} | មុខវិជ្ជា: {subject}]\n{text[:3500]}"
        for _, name, subject, text in scored[:limit]
    )


# ----------------------------- STATE -----------------------------------

def set_state(user_id, state, data=None):
    with db() as c:
        c.execute(
            "INSERT INTO user_state(user_id,state,data) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET state=excluded.state,data=excluded.data",
            (user_id, state, json.dumps(data or {}, ensure_ascii=False))
        )


def get_state(user_id):
    with db() as c:
        r = c.execute("SELECT state,data FROM user_state WHERE user_id=?", (user_id,)).fetchone()
    if not r:
        return "", {}
    try:
        return r["state"], json.loads(r["data"] or "{}")
    except Exception:
        return r["state"], {}


def clear_state(user_id):
    set_state(user_id, "", {})


def is_real_owner(update):
    user = update.effective_user
    return bool(user and str(OWNER_ID).strip() and str(user.id) == str(OWNER_ID).strip())


def is_owner(update):
    """PUBLIC MODE: every Telegram user can use the bot."""
    return bool(update.effective_user)


async def deny(update):
    msg = update.effective_message
    if msg:
        await msg.reply_text("⛔ Bot នេះសម្រាប់ម្ចាស់ Academy ប៉ុណ្ណោះ។")


# ----------------------------- FILES -----------------------------------

def extract_text(path: Path, mime_type=""):
    """Extract readable learning material from PDF and common data/document files."""
    suffix = path.suffix.lower()
    try:
        if suffix == ".pdf":
            if not fitz:
                return "[PDF reader មិនទាន់ដំឡើង។ សូមដំឡើង PyMuPDF: pip install pymupdf]"
            with fitz.open(path) as doc:
                pages = []
                for page_no, page in enumerate(doc, 1):
                    page_text = page.get_text("text").strip()
                    if page_text:
                        pages.append(f"[Page {page_no}]\n{page_text}")
                extracted = "\n\n".join(pages).strip()
            if not extracted:
                return "[PDF នេះមិនមានអត្ថបទអាច Extract បានទេ។ ប្រហែលជា Scanned PDF ដែលត្រូវការ OCR។]"
            return extracted[:MAX_TEXT_CHARS]

        if suffix in (".txt", ".md", ".csv", ".json", ".xml"):
            raw = path.read_text(encoding="utf-8-sig", errors="replace")
            if suffix == ".json":
                try:
                    raw = json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
                except Exception:
                    pass
            return raw[:MAX_TEXT_CHARS]

        if suffix == ".docx":
            try:
                from docx import Document
            except Exception:
                return "[ត្រូវដំឡើង python-docx ដើម្បីអាន DOCX: pip install python-docx]"
            document = Document(str(path))
            parts = [para.text.strip() for para in document.paragraphs if para.text.strip()]
            for table in document.tables:
                for row in table.rows:
                    parts.append(" | ".join(cell.text.strip() for cell in row.cells))
            return "\n".join(parts)[:MAX_TEXT_CHARS]

        if suffix in (".xlsx", ".xlsm"):
            try:
                from openpyxl import load_workbook
            except Exception:
                return "[ត្រូវដំឡើង openpyxl ដើម្បីអាន Excel: pip install openpyxl]"
            workbook = load_workbook(str(path), read_only=True, data_only=True)
            parts = []
            for sheet in workbook.worksheets:
                parts.append(f"[Sheet: {sheet.title}]")
                for row in sheet.iter_rows(values_only=True):
                    values = [str(v).strip() for v in row if v is not None and str(v).strip()]
                    if values:
                        parts.append(" | ".join(values))
                    if sum(len(x) for x in parts) >= MAX_TEXT_CHARS:
                        break
            workbook.close()
            return "\n".join(parts)[:MAX_TEXT_CHARS]

    except Exception as e:
        log.exception("Document extraction failed for %s", path.name)
        return f"[មិនអាចអានឯកសារបាន: {str(e)[:250]}]"
    return "[មិនគាំទ្រប្រភេទឯកសារនេះទេ។ គាំទ្រ PDF, TXT, MD, CSV, JSON, DOCX, XLSX។]"


async def save_telegram_document(message, subject):
    doc = message.document
    if not doc:
        return None
    if doc.file_size and doc.file_size > MAX_FILE_MB * 1024 * 1024:
        raise ValueError(f"ឯកសារធំពេក។ កំណត់អតិបរមា {MAX_FILE_MB} MB។")
    original = Path(doc.file_name or "uploaded_file")
    allowed = {".pdf", ".txt", ".md", ".csv", ".json", ".xml", ".docx", ".xlsx", ".xlsm"}
    if original.suffix.lower() not in allowed:
        raise ValueError("គាំទ្រតែ PDF, TXT, MD, CSV, JSON, XML, DOCX, XLSX និង XLSM ប៉ុណ្ណោះ។")
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", original.name)[:100]
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = LOCAL_FILES / f"{stamp}_{safe_name}"
    tg_file = await message.get_bot().get_file(doc.file_id)
    await tg_file.download_to_drive(custom_path=str(dest))
    text = extract_text(dest, doc.mime_type or "")
    if original.suffix.lower() == ".pdf" and text.startswith("[PDF នេះមិនមានអត្ថបទ"):
        ocr = await asyncio.to_thread(ocr_pdf, dest)  # scanned PDF -> read pages as images
        if ocr:
            text = "📷 OCR (Scanned PDF)\n" + ocr
    with db() as c:
        cur = c.execute(
            "INSERT INTO documents(name,subject,local_path,telegram_file_id,mime_type,extracted_text,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (original.name, subject, str(dest), doc.file_id, doc.mime_type, text, now_iso())
        )
        doc_id = cur.lastrowid
    return doc_id, original.name, len(text)


def save_text_document(text, subject):
    """Save text typed/pasted in chat as a library document (same as an uploaded TXT)."""
    text = (text or "").strip()[:MAX_TEXT_CHARS]
    first = re.sub(r"\s+", " ", text.split("\n", 1)[0]).strip()[:40] or "Lesson"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dest = LOCAL_FILES / f"{stamp}_note.txt"
    dest.write_text(text, encoding="utf-8")
    name = f"{first}.txt"
    with db() as c:
        cur = c.execute(
            "INSERT INTO documents(name,subject,local_path,telegram_file_id,mime_type,extracted_text,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (name, subject, str(dest), None, "text/plain", text, now_iso())
        )
    return cur.lastrowid, name, len(text)


# ----------------------------- IMAGE VISION ----------------------------
# Read & understand images (photos of books, whiteboards, screenshots, tables, scanned
# pages...), turn them into lessons, and save the extracted text into My Library so that
# future Alerts / AI Teacher can use it. Uses Gemini vision first, Groq vision as fallback.

GROQ_VISION_MODEL = os.getenv("GROQ_VISION_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct").strip()
MAX_IMAGE_MB = 15
VISION_SYSTEM = (
    "You are SAGURA, a careful teacher and OCR assistant for a Khmer-speaking learner. "
    "Read images accurately in Khmer, English, Chinese (Traditional/Simplified), Japanese, Korean, French, German, Indonesian, Malay and Vietnamese. "
    "Never invent text that is not visible; mark unreadable parts as [unclear]."
)


def _vision_gemini(system_prompt, user_text, images, max_tokens=3500, temperature=0.4, timeout=120):
    if not GEMINI_API_KEY.strip():
        return None, "no GEMINI_API_KEY"
    parts = [{"text": user_text}] + [
        {"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode()}} for data, mime in images
    ]
    payload = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": parts}],
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
    }
    try:
        r = None
        for _m in _model_candidates("gemini", GEMINI_MODEL, GEMINI_FALLBACKS):
            r = requests.post(
                f"{GEMINI_API_URL}/{_m}:generateContent",
                params={"key": GEMINI_API_KEY.strip()}, json=payload, timeout=timeout,
            )
            if r.status_code < 400:
                _WORKING_MODEL["gemini"] = _m
                break
            if not _is_model_missing(r.status_code, r.text):
                break
            log.warning("Gemini model %s unavailable, trying next", _m)
        if r.status_code >= 400:
            try:
                err = r.json().get("error", {})
                reason = f"{err.get('status', r.status_code)}: {err.get('message', '')}"
            except Exception:
                reason = f"HTTP {r.status_code}"
            return None, "Gemini vision " + reason[:200]
        cands = r.json().get("candidates") or []
        if not cands:
            return None, "Gemini vision returned no candidates (image may be blocked)"
        out = cands[0].get("content", {}).get("parts", [])
        text = "\n".join(p.get("text", "") for p in out if p.get("text")).strip()
        return (text or None), ("" if text else "Gemini vision empty text")
    except Exception as e:
        return None, "Gemini vision " + str(e)[:200]


def _vision_groq(system_prompt, user_text, images, max_tokens=3500, temperature=0.4, timeout=120):
    if not GROQ_API_KEY.strip():
        return None, "no GROQ_API_KEY"
    content = [{"type": "text", "text": user_text}] + [
        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}}
        for data, mime in images[:5]
    ]
    payload = {
        "model": GROQ_VISION_MODEL,
        "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": content}],
        "temperature": temperature, "max_tokens": max_tokens,
    }
    try:
        r = None
        for _m in _model_candidates("groq_vision", GROQ_VISION_MODEL, GROQ_VISION_FALLBACKS):
            payload["model"] = _m
            r = requests.post(
                GROQ_API_URL,
                headers={"Authorization": "Bearer " + GROQ_API_KEY.strip(), "Content-Type": "application/json"},
                json=payload, timeout=timeout,
            )
            if r.status_code < 400:
                _WORKING_MODEL["groq_vision"] = _m
                break
            if not _is_model_missing(r.status_code, r.text):
                break
            log.warning("Groq model %s unavailable, trying next", _m)
        if r.status_code >= 400:
            return None, f"Groq vision HTTP {r.status_code}: {r.text[:150]}"
        choices = r.json().get("choices") or []
        text = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
        return (text or None), ("" if text else "Groq vision empty text")
    except Exception as e:
        return None, "Groq vision " + str(e)[:200]


def generate_vision(system_prompt, user_text, images, max_tokens=3500, temperature=0.4, timeout=120):
    """Gemini vision -> Groq vision fallback. images = [(bytes, mime)]. Returns text or None."""
    errors = []
    for name, fn in (("Gemini", _vision_gemini), ("Groq", _vision_groq)):
        text, err = fn(system_prompt, user_text, images, max_tokens, temperature, timeout)
        if text:
            LAST_AI_INFO.update(provider=name + " Vision", error="; ".join(errors))
            return text
        if err and not err.startswith("no "):
            errors.append(err)
    LAST_AI_INFO.update(provider="", error="; ".join(errors))
    return None


def analyze_image_lesson(images, subject, caption=""):
    """One AI call: OCR/description + a full Khmer lesson. Returns dict or None."""
    prompt = (
        f"The learner uploaded {'an image' if len(images) == 1 else 'images'} for the class '{subject}'.\n"
        f"Learner's note: {caption or '(none)'}\n\n"
        "Do two things and answer in EXACTLY this format:\n"
        "===EXTRACTED===\n"
        "Transcribe ALL readable text exactly as written (keep original languages). Then briefly describe "
        "non-text content (tables, charts, diagrams, screenshots, objects). Mark unreadable parts [unclear].\n"
        "===LESSON===\n"
        "Write a complete lesson in Khmer based ONLY on what is in the image, with helpful emojis: "
        "🎯 objectives; 📖 explanation; 🔤 key vocabulary/terms (add pinyin/zhuyin/romaji/romanization for Chinese/Japanese/Korean; add English meaning for foreign-language words); "
        "💬 practical examples; 🧩 tips and common mistakes; ✍️ one practice task; 🧠 3 short quiz questions with answers; ⭐ summary. "
        "If the image has no educational content, say so briefly and describe what you see. "
        "If something is unclear, say so — do not invent. Plain text only, no ** or backticks. About 300-500 words."
    )
    text = generate_vision(VISION_SYSTEM, prompt, images, max_tokens=3800, timeout=150)
    if not text:
        return None
    text = text.replace("**", "").replace("`", "")
    extracted, lesson = "", text
    if "===LESSON===" in text:
        head, lesson = text.split("===LESSON===", 1)
        extracted = head.replace("===EXTRACTED===", "").strip()
    elif "===EXTRACTED===" in text:
        extracted = text.replace("===EXTRACTED===", "").strip()
        lesson = ""
    return {"extracted": extracted.strip(), "lesson": lesson.strip()}


def ocr_pdf(path, max_pages=8):
    """OCR for scanned PDFs: render pages to images and let the vision model transcribe them."""
    if not fitz or not (GEMINI_API_KEY.strip() or GROQ_API_KEY.strip()):
        return ""
    out = []
    try:
        with fitz.open(path) as doc:
            n = min(len(doc), max_pages)
            for start in range(0, n, 3):
                imgs = []
                for pno in range(start, min(start + 3, n)):
                    pix = doc[pno].get_pixmap(matrix=fitz.Matrix(1.6, 1.6))
                    imgs.append((pix.tobytes("png"), "image/png"))
                text = generate_vision(
                    VISION_SYSTEM,
                    "Transcribe all readable text from these pages exactly as written, in order. "
                    "Describe tables/figures briefly. Mark unreadable parts [unclear]. Output the content only.",
                    imgs, max_tokens=4000, timeout=150)
                if text:
                    out.append(f"(Pages {start + 1}-{min(start + 3, n)})\n{text}")
    except Exception:
        log.exception("PDF OCR failed")
    return "\n\n".join(out)[:MAX_TEXT_CHARS]


def save_image_document(raw, mime, subject, text, file_id=None):
    ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}.get(mime, ".img")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dest = LOCAL_FILES / f"{stamp}_image{ext}"
    dest.write_bytes(raw)
    first = re.sub(r"\s+", " ", (text or "").strip().split("\n", 1)[0])[:35] or "Image"
    name = f"🖼 {first}"
    with db() as c:
        cur = c.execute(
            "INSERT INTO documents(name,subject,local_path,telegram_file_id,mime_type,extracted_text,created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (name, subject, str(dest), file_id, mime, (text or "")[:MAX_TEXT_CHARS], now_iso()),
        )
    return cur.lastrowid, name, len(text or "")


async def _download_image(bot, file_id):
    tg_file = await bot.get_file(file_id)
    return bytes(await tg_file.download_as_bytearray())


async def handle_image_message(update, context, file_id, mime, size, is_photo):
    """Photos / image files: style image, lesson from image (Learning), or Q&A (AI Teacher)."""
    msg = update.effective_message
    uid = update.effective_user.id
    state, data = get_state(uid)
    mime = mime if mime in ("image/jpeg", "image/png", "image/webp", "image/heic", "image/heif") else "image/jpeg"

    if state == "style_photo":
        if not is_real_owner(update):
            return
        if not is_photo:
            return await msg.reply_text("សម្រាប់ Style សូមផ្ញើជា Photo ធម្មតា (មិនមែន File)។")
        scope = data.get("scope", "al")
        style_set(scope, "photo", file_id)
        clear_state(uid)
        return await msg.reply_text(
            "✅ បានរក្សាទុករូបភាព។",
            reply_markup=InlineKeyboardMarkup([
                [btn("👁 Preview", f"sty:{scope}:preview")],
                [btn("🎨 Back to Design", f"sty:{scope}:menu")],
            ]))

    if state == "style_subj_photo":
        if not is_real_owner(update):
            return
        if not is_photo:
            return await msg.reply_text("សូមផ្ញើជា Photo ធម្មតា (មិនមែន File)។")
        subjects = all_alert_subjects()
        try:
            i = int(data.get("i", -1))
            subject = subjects[i]
        except (ValueError, IndexError):
            clear_state(uid)
            return await msg.reply_text("មុខវិជ្ជាមិនត្រឹមត្រូវ។")
        photos = subj_photos_get(subject)
        photos.append(file_id)
        subj_photos_save(subject, photos)
        return await msg.reply_text(
            f"✅ {subject}: រូបទី {len(photos)} — ផ្ញើរូបបន្ទាប់ ឬចុច Done",
            reply_markup=InlineKeyboardMarkup([[btn("✅ Done", f"sty:al:ps:{i}")]]))

    if state not in ("upload", "teacher"):
        return await msg.reply_text(
            "🖼 ចង់ឱ្យ AI អានរូបនេះ?\n• បង្កើតមេរៀន៖ 📚 Learning → ជ្រើសមុខវិជ្ជា → ផ្ញើរូប\n"
            "• សួរអំពីរូប៖ 🏫 ថ្នាក់រៀន → ជ្រើសមុខវិជ្ជា → ផ្ញើរូបជាមួយ Caption (សំណួរ)",
            reply_markup=main_keyboard())
    if not (GEMINI_API_KEY.strip() or GROQ_API_KEY.strip()):
        return await msg.reply_text("⚠️ ត្រូវការ GEMINI_API_KEY (ឬ GROQ_API_KEY) ក្នុង Railway Variables ដើម្បីអានរូបភាព។")
    if size and size > MAX_IMAGE_MB * 1024 * 1024:
        return await msg.reply_text(f"❌ រូបធំពេក (អតិបរមា {MAX_IMAGE_MB} MB)។")

    caption = (msg.caption or "").strip()
    status = await msg.reply_text("🖼 កំពុងអាន និងវិភាគរូបភាព... (ប្រហែល 10–30 វិនាទី)")
    try:
        raw = await _download_image(context.bot, file_id)
    except Exception as e:
        return await msg.reply_text("❌ ទាញរូបមិនបាន៖ " + str(e)[:200])

    if state == "teacher":
        question = caption or "សូមពន្យល់រូបភាពនេះជាភាសាខ្មែរ ដោយលម្អិត និងងាយយល់។"
        t_subject = (data or {}).get("subject", "") or ""
        ctx = find_relevant_context(caption, 3, t_subject or None) if caption else ""
        prompt = (("REFERENCE MATERIAL:\n" + ctx[:6000] + "\n\n") if ctx else "") + \
                 "Look carefully at the image and answer the learner in Khmer (keep useful English/technical terms). " \
                 "Be accurate; say so if something is unclear.\n\nLearner question: " + question
        answer = await asyncio.to_thread(generate_vision, VISION_SYSTEM, prompt, [(raw, mime)], 2500)
        try:
            t_idx = all_alert_subjects().index(t_subject) if t_subject else None
        except ValueError:
            t_idx = None
        if not answer:
            return await msg.reply_text("❌ AI មិនអាចអានរូបបានទេ៖ " + (LAST_AI_INFO.get("error") or "unknown")[:300],
                                        reply_markup=classroom_kb(t_idx))
        parts = _split_message(answer.replace("**", ""))
        for i, part in enumerate(parts):
            await msg.reply_text(part, reply_markup=classroom_kb(t_idx) if i == len(parts) - 1 else None)
        return

    subject = data.get("subject", "General")
    result = await asyncio.to_thread(analyze_image_lesson, [(raw, mime)], subject, caption)
    if not result or not (result["lesson"] or result["extracted"]):
        return await msg.reply_text("❌ AI មិនអាចអានរូបបានទេ៖ " + (LAST_AI_INFO.get("error") or "unknown")[:300]
                                    + "\n\nសាកម្ដងទៀត ឬផ្ញើរូបច្បាស់ជាងនេះ។")
    doc_id, name, chars = save_image_document(raw, mime, subject, result["extracted"] or result["lesson"], file_id)
    save_progress("lesson", subject, f"Image lesson: {name}")
    for part in _split_message(result["lesson"] or result["extracted"]):
        await msg.reply_text(part)
    await msg.reply_text(
        f"✅ បានអានរូប ហើយរក្សាទុក Data ក្នុង Library ({subject})\nID: {doc_id} • {chars} តួអក្សរ\n"
        f"AI: {LAST_AI_INFO.get('provider') or 'Vision'}\n\n"
        "បន្តផ្ញើរូបផ្សេងបាន។ Alert មេរៀនបន្ទាប់នឹងប្រើ Data នេះដែរ។ ផ្ញើ /done ពេលចប់។",
        reply_markup=InlineKeyboardMarkup([[btn("🗂️ My Library", "library")]]))


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if not msg or not msg.photo or not is_owner(update):
        return
    photo = msg.photo[-1]
    await handle_image_message(update, context, photo.file_id, "image/jpeg", photo.file_size, True)


# ----------------------------- SCREENS ---------------------------------

# ----------------------------- STYLE STUDIO ----------------------------
# Custom look for the Dashboard (home) and the scheduled Alerts.
# Everything is stored in SQLite settings, so it survives restarts/redeploys.
#   scope "al" = Alert      scope "db" = Dashboard

STYLE_DEFAULTS = {
    "al": {
        "icon": "⏰", "header": "ACADEMY REMINDER",
        "footer": "ដល់ពេលសិក្សាហើយ! តោះចាប់ផ្ដើម។",
        "template": "classic", "divider": "line", "format": "bold",
        "lesson": "plain", "photo": "", "custom": "",
    },
    "db": {
        "icon": "🎓", "footer": "ជ្រើសរើសមុខងារដែលអ្នកចង់ប្រើ៖",
        "template": "classic", "divider": "none", "format": "bold",
        "photo": "", "custom": "",
    },
}

STYLE_TEMPLATES = {
    "classic": "Classic", "box": "Box", "quote": "Quote",
    "banner": "Banner", "minimal": "Minimal", "custom": "Custom (ខ្លួនឯង)",
}
STYLE_FORMATS = {
    "plain": "Plain", "bold": "Bold", "italic": "Italic",
    "bolditalic": "Bold Italic", "underline": "Underline", "code": "Code",
}
STYLE_DIVIDERS = {
    "none": "", "line": "━━━━━━━━━━━━━━", "thin": "──────────────",
    "stars": "✦ ✦ ✦ ✦ ✦ ✦ ✦", "dots": "• • • • • • • • •",
    "flower": "🌸 ─────── 🌸", "wave": "〰️〰️〰️〰️〰️〰️",
}
STYLE_LESSON = {"plain": "Plain", "quote": "Quote", "expand": "Expandable Quote"}

# field -> {value: label}
STYLE_OPTIONS = {
    "template": STYLE_TEMPLATES,
    "format": STYLE_FORMATS,
    "divider": {k: (v or "None (គ្មាន)") for k, v in STYLE_DIVIDERS.items()},
    "lesson": STYLE_LESSON,
}
STYLE_SAMPLE_LESSON = (
    "📖 មេរៀនសាកល្បង\n\nHello = សួស្តី\nThank you = អរគុណ\n\n"
    "នេះគឺជាគំរូមេរៀនដើម្បីមើលការរចនា Alert របស់អ្នក។"
)


def _esc(text):
    return _html.escape(str(text if text is not None else ""), quote=False)


def _plain(html_text):
    """Strip HTML tags (used when Telegram rejects a custom HTML template)."""
    return _html.unescape(re.sub(r"<[^>]+>", "", html_text or ""))


def style_get(scope, key):
    if scope == "db" and key == "header":
        return setting("dashboard_title", APP_NAME)
    if scope == "db" and key == "body":
        return setting("welcome_message", "")
    return setting(f"sty_{scope}_{key}", STYLE_DEFAULTS.get(scope, {}).get(key, ""))


def style_set(scope, key, value):
    if scope == "db" and key == "header":
        return set_setting("dashboard_title", value)
    if scope == "db" and key == "body":
        return set_setting("welcome_message", value)
    set_setting(f"sty_{scope}_{key}", value)


def style_reset(scope):
    with db() as c:
        c.execute("DELETE FROM settings WHERE key LIKE ?", (f"sty_{scope}_%",))


def _fmt(text, fmt):
    t = _esc(text)
    if not t:
        return ""
    return {
        "bold": f"<b>{t}</b>", "italic": f"<i>{t}</i>",
        "bolditalic": f"<b><i>{t}</i></b>", "underline": f"<u>{t}</u>",
        "code": f"<code>{t}</code>",
    }.get(fmt, t)


def _fill(template, mapping):
    for k, v in mapping.items():
        template = template.replace("{" + k + "}", v)
    return template


def _frame(template, title, body, divider):
    """Lay out title + body using the chosen template (all HTML-safe strings)."""
    if template == "quote":
        inner = "\n".join(x for x in (title, body) if x)
        return f"<blockquote>{inner}</blockquote>"
    if template == "box":
        parts = ["╭──────────────╮", title, "╰──────────────╯", body]
    elif template == "banner":
        d = divider or "✨✨✨✨✨✨✨✨"
        parts = [d, title, d, body]
    elif template == "minimal":
        parts = [title, body]
    else:  # classic
        parts = [title, divider or "", body]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(parts)).strip()


def _title_html(scope):
    icon = style_get(scope, "icon").strip()
    head = _fmt(style_get(scope, "header"), style_get(scope, "format"))
    return f"{_esc(icon)} {head}".strip()


def render_alert_header(title, subject, time_hhmm=None):
    now = datetime.now(LOCAL_TZ)
    custom = style_get("al", "custom").strip()
    divider = STYLE_DIVIDERS.get(style_get("al", "divider"), "")
    if style_get("al", "template") == "custom" and custom:
        return _fill(custom, {
            "icon": _esc(style_get("al", "icon")), "header": _esc(style_get("al", "header")),
            "title": _esc(title), "subject": _esc(subject),
            "time": _esc(time_hhmm or now.strftime("%H:%M")),
            "date": now.strftime("%d/%m/%Y"), "divider": divider,
        })
    body = f"📚 {_esc(title)}\n🗂 Subject: {_esc(subject)}"
    return _frame(style_get("al", "template"), _title_html("al"), body, divider)


def render_alert_footer():
    footer = _esc(style_get("al", "footer")).strip()
    if not footer:
        return ""
    divider = STYLE_DIVIDERS.get(style_get("al", "divider"), "")
    if divider and style_get("al", "template") in ("classic", "banner"):
        return f"{divider}\n{footer}"
    return footer


def render_home():
    now = datetime.now(LOCAL_TZ)
    divider = STYLE_DIVIDERS.get(style_get("db", "divider"), "")
    footer = _esc(style_get("db", "footer"))
    custom = style_get("db", "custom").strip()
    if style_get("db", "template") == "custom" and custom:
        return _fill(custom, {
            "icon": _esc(style_get("db", "icon")), "header": _esc(style_get("db", "header")),
            "body": _esc(style_get("db", "body")), "footer": footer,
            "time": now.strftime("%H:%M"), "date": now.strftime("%d/%m/%Y"), "divider": divider,
        })
    text = _frame(style_get("db", "template"), _title_html("db"), _esc(style_get("db", "body")), divider)
    return (text + ("\n\n" + footer if footer else "")).strip()


# ---- sending helpers ----

def _photo_arg(photo):
    """'local:sakura.png' -> bytes of BASE_DIR/sakura.png (or None if missing); otherwise a Telegram file_id."""
    if photo and photo.startswith("local:"):
        path = BASE_DIR / photo.split(":", 1)[1]
        try:
            return path.read_bytes()
        except Exception:
            log.warning("Local image not found: %s", path)
            return None
    return photo or None


def _thread_args(chat_id, topic=None):
    args = {"chat_id": chat_id}
    if topic:
        args["message_thread_id"] = int(topic)
    return args


async def _send_html(bot, chat_id, html_text, topic=None, **kw):
    """Send HTML. If Telegram rejects the markup, resend as plain text (never lose the alert)."""
    try:
        return await bot.send_message(text=html_text, parse_mode="HTML", **_thread_args(chat_id, topic), **kw)
    except BadRequest as e:
        log.warning("HTML rejected (%s) -> plain fallback", e)
        return await bot.send_message(text=_plain(html_text) or "…", **_thread_args(chat_id, topic), **kw)


def _compose_alert_messages(header, lesson, footer, mode):
    wrap = {
        "quote": lambda s: f"<blockquote>{_esc(s)}</blockquote>",
        "expand": lambda s: f"<blockquote expandable>{_esc(s)}</blockquote>",
    }.get(mode, _esc)
    blocks = [b for b in (header,) if b]
    if lesson:
        blocks += [wrap(p) for p in _split_message(lesson, 3000)]
    if footer:
        blocks.append(footer)
    messages, cur = [], ""
    for b in blocks:
        if cur and len(cur) + len(b) + 2 > 3800:
            messages.append(cur)
            cur = b
        else:
            cur = (cur + "\n\n" + b) if cur else b
    if cur:
        messages.append(cur)
    return messages


# ---- per-subject Alert photos: up to 10 per subject, used in turn (1 photo per lesson sent) ----
MAX_SUBJECT_PHOTOS = None  # unlimited photos per subject
PHOTO_PAGE = 20  # delete-buttons per page


def _photo_key(subject):
    return subj_slug(subject) or "general"


def subj_photos_get(subject):
    try:
        data = json.loads(setting("alert_imgs:" + _photo_key(subject), "") or "[]")
        return [x for x in data if isinstance(x, str) and x]
    except Exception:
        return []


def subj_photos_save(subject, photos):
    photos = list(photos)
    set_setting("alert_imgs:" + _photo_key(subject), json.dumps(photos))
    try:
        idx = int(setting("alert_img_idx:" + _photo_key(subject), "0") or 0)
    except ValueError:
        idx = 0
    set_setting("alert_img_idx:" + _photo_key(subject), (idx % len(photos)) if photos else 0)


def subj_photo_next_index(subject):
    photos = subj_photos_get(subject)
    if not photos:
        return None
    try:
        idx = int(setting("alert_img_idx:" + _photo_key(subject), "0") or 0)
    except ValueError:
        idx = 0
    return idx % len(photos)


def subj_photo_advance(subject):
    photos = subj_photos_get(subject)
    if photos:
        i = subj_photo_next_index(subject) or 0
        set_setting("alert_img_idx:" + _photo_key(subject), (i + 1) % len(photos))


async def deliver_alert(app, chat_id, header, lesson, footer, topic=None, subject=None, advance=True):
    """Send a styled Alert: optional photo + header, lesson, footer.
    If `subject` has its own photos, they are used in turn (one per Alert); otherwise the shared Alert photo."""
    bot = app.bot
    photo, rotated = None, False
    if subject:
        i = subj_photo_next_index(subject)
        if i is not None:
            photo, rotated = subj_photos_get(subject)[i], True
    if not photo:
        photo = _photo_arg(style_get("al", "photo"))
    if photo:
        try:
            if header and len(_plain(header)) <= 1000:
                await bot.send_photo(photo=photo, caption=header, parse_mode="HTML", **_thread_args(chat_id, topic))
                header = ""
            else:
                await bot.send_photo(photo=photo, **_thread_args(chat_id, topic))
            if rotated and advance:
                subj_photo_advance(subject)
        except Exception:
            log.exception("Alert photo failed (sending text only)")
    for msg in _compose_alert_messages(header, lesson, footer, style_get("al", "lesson")):
        await _send_html(bot, chat_id, msg, topic)


async def _send_home(bot, chat_id, text):
    kb = main_keyboard()
    photo = _photo_arg(style_get("db", "photo"))
    if photo and len(_plain(text)) <= 1000:
        try:
            return await bot.send_photo(chat_id=chat_id, photo=photo, caption=text, parse_mode="HTML", reply_markup=kb)
        except Exception:
            log.exception("Dashboard photo failed (sending text only)")
    return await _send_html(bot, chat_id, text, reply_markup=kb)


async def show_home(update, context, edit=False):
    text = render_home()
    q = update.callback_query
    chat_id = update.effective_chat.id
    if edit and q:
        on_photo = bool(q.message and getattr(q.message, "photo", None))
        if style_get("db", "photo") or on_photo:
            try:
                await q.message.delete()
            except Exception:
                pass
            return await _send_home(context.bot, chat_id, text)
        try:
            return await q.edit_message_text(text, reply_markup=main_keyboard(), parse_mode="HTML")
        except BadRequest as e:
            if "not modified" in str(e).lower():
                return
            return await q.edit_message_text(_plain(text) or "…", reply_markup=main_keyboard())
    await _send_home(context.bot, chat_id, text)


# Photo dashboards: a photo message cannot be "edited" into text, so we swap it.
_orig_edit_message_text = CallbackQuery.edit_message_text


async def _edit_text_any(self, text, *args, **kwargs):
    msg = self.message
    if msg is not None and getattr(msg, "photo", None):
        try:
            await msg.delete()
        except Exception:
            pass
        allowed = {k: v for k, v in kwargs.items()
                   if k in ("parse_mode", "reply_markup", "disable_web_page_preview", "entities")}
        return await self.get_bot().send_message(chat_id=msg.chat_id, text=text, **allowed)
    return await _orig_edit_message_text(self, text, *args, **kwargs)


CallbackQuery.edit_message_text = _edit_text_any


# ---- Style Studio menus ----

def style_home_kb():
    return InlineKeyboardMarkup([
        [btn("🌸 Apply Sakura Theme (ដាក់ភ្លាម)", "style_sakura")],
        [btn("🔔 Alert Design (មេរៀន Alert)", "sty:al:menu")],
        [btn("🏠 Dashboard Design", "sty:db:menu")],
        [btn("⬅️ Back to Settings", "settings")],
    ])


def style_menu_kb(scope):
    p = f"sty:{scope}:"
    rows = [
        [btn("🖼 Set Image", p + "photo"), btn("🗑 Remove Image", p + "nophoto")],
    ]
    if scope == "al":
        rows.append([btn("🖼 រូបតាមមុខវិជ្ជា (មិនកំណត់ចំនួន)", p + "pics")])
    rows += [
        [btn("✏️ Title", p + "t:header"), btn("🔣 Icon", p + "t:icon")],
    ]
    if scope == "db":
        rows.append([btn("💬 Welcome Text", p + "t:body")])
    rows.append([btn("📝 Footer" if scope == "al" else "📝 Prompt Line", p + "t:footer")])
    rows += [
        [btn("🎭 Template", p + "pick:template"), btn("🔤 Text Format", p + "pick:format")],
        [btn("➖ Divider", p + "pick:divider")],
    ]
    if scope == "al":
        rows.append([btn("📄 Lesson Text Style", p + "pick:lesson")])
    rows += [
        [btn("🧩 Custom Template", p + "t:custom")],
        [btn("👁 Preview", p + "preview"), btn("♻️ Reset → 🌸 Sakura", p + "reset")],
        [btn("⬅️ Back", "style")],
    ]
    return InlineKeyboardMarkup(rows)


def style_summary(scope):
    g = lambda k: style_get(scope, k) or "—"
    name = "🔔 ALERT DESIGN" if scope == "al" else "🏠 DASHBOARD DESIGN"
    lines = [
        name, "",
        f"🖼 Image: {'✅ មាន' if style_get(scope, 'photo') else '— គ្មាន'}",
        f"✏️ Title: {g('header')}",
        f"🔣 Icon: {g('icon')}",
    ]
    if scope == "db":
        lines.append(f"💬 Welcome: {g('body')[:60]}")
    lines += [
        f"📝 {'Footer' if scope == 'al' else 'Prompt'}: {g('footer')[:60]}",
        f"🎭 Template: {STYLE_TEMPLATES.get(style_get(scope, 'template'), 'Classic')}",
        f"🔤 Format: {STYLE_FORMATS.get(style_get(scope, 'format'), 'Bold')}",
        f"➖ Divider: {STYLE_DIVIDERS.get(style_get(scope, 'divider'), '') or 'None'}",
    ]
    if scope == "al":
        lines.append(f"📄 Lesson: {STYLE_LESSON.get(style_get(scope, 'lesson'), 'Plain')}")
    lines.append(f"🧩 Custom: {'✅ មាន' if style_get(scope, 'custom').strip() else '— គ្មាន'}")
    lines += ["", "ចុច 👁 Preview ដើម្បីមើលលទ្ធផលពិត។"]
    return "\n".join(lines)


def style_prompt(scope, field):
    cur = style_get(scope, field) or "—"
    if field == "custom":
        keys = ("{icon} {header} {title} {subject} {time} {date} {divider}" if scope == "al"
                else "{icon} {header} {body} {footer} {time} {date} {divider}")
        example = ("{icon} {header}\n━━━━━━━━━━\n📚 {title}\n🗂 {subject} • 🕒 {time}" if scope == "al"
                   else "{icon} {header}\n{divider}\n{body}\n\n{footer}")
        return (
            "🧩 CUSTOM TEMPLATE\n\n"
            "សរសេរទម្រង់ខ្លួនឯង។ អ្នកអាចប្រើ Bold / Italic / Quote / Spoiler របស់ Telegram ធម្មតា "
            "(ជ្រើសអត្ថបទ → Format)។\n\n"
            f"ពាក្យដែល Bot ជំនួសស្វ័យប្រវត្តិ៖\n{keys}\n\n"
            f"ឧទាហរណ៍៖\n{example}\n\n"
            + ("(Alert៖ ខ្លឹមសារមេរៀន និង Footer នឹងតាមក្រោយស្វ័យប្រវត្តិ។)\n\n" if scope == "al" else "")
            + "ផ្ញើ - ដើម្បីបិទ Custom។ ក្រោយរក្សាទុក សូមជ្រើស Template → Custom។"
        )
    texts = {
        "header": "✏️ ផ្ញើចំណងជើងថ្មី (ឧ. ម៉ោងរៀនហើយ!)",
        "icon": "🔣 ផ្ញើ Emoji (ឧ. 🌸 ឬ 🔥📚)",
        "footer": "📝 ផ្ញើអត្ថបទបន្ទាត់ចុងក្រោយ" if scope == "al" else "📝 ផ្ញើអត្ថបទនៅក្រោម Welcome",
        "body": "💬 ផ្ញើ Welcome Message ថ្មី",
    }
    return f"{texts.get(field, 'ផ្ញើតម្លៃថ្មី')}\n\nបច្ចុប្បន្ន៖ {cur}\n\nផ្ញើ - ដើម្បីលុបទទេ។"


SAKURA_ALERT_TEMPLATE = (
    "🌸 ･ﾟ✧ ─────── ✧ﾟ･ 🌸\n"
    "{icon} <b>{header}</b>\n"
    "🌸 ･ﾟ✧ ─────── ✧ﾟ･ 🌸\n\n"
    "📚 <b>{title}</b>\n"
    "🗂 {subject}  •  🕒 {time}\n"
    "📅 {date}"
)
SAKURA_HOME_TEMPLATE = (
    "🌸 ･ﾟ✧ <b>{header}</b> ✧ﾟ･ 🌸\n"
    "{divider}\n\n"
    "{body}\n\n"
    "🌷 {footer}"
)


# The Sakura look is the BUILT-IN DEFAULT: it is used whenever nothing else was saved, so it survives
# redeploys/database resets and "♻️ Reset" always returns to it.
SAKURA_DEFAULTS = {
    "al": {
        "icon": "🌸", "header": "SAKURA ACADEMY", "template": "custom", "divider": "flower",
        "format": "bold", "lesson": "quote", "photo": "local:sakura.png",
        "footer": "💗 រៀនបន្តិចម្ដងៗ ដូចផ្កា Sakura រីកជារៀងរាល់ថ្ងៃ 🌸",
        "custom": SAKURA_ALERT_TEMPLATE,
    },
    "db": {
        "icon": "🌸", "template": "custom", "divider": "flower", "format": "bold",
        "photo": "local:sakura.png", "footer": "ជ្រើសរើសមុខងារដែលអ្នកចង់ប្រើ៖",
        "custom": SAKURA_HOME_TEMPLATE,
    },
}
for _scope, _vals in SAKURA_DEFAULTS.items():
    STYLE_DEFAULTS[_scope].update(_vals)


def apply_sakura_theme():
    """Re-apply the Sakura look to both the Alert and the Dashboard (clears custom changes)."""
    style_reset("al")
    style_reset("db")
    for scope, vals in SAKURA_DEFAULTS.items():
        for k, v in vals.items():
            style_set(scope, k, v)


async def sakura_apply_and_send(app, chat_id):
    apply_sakura_theme()
    await _send_home(app.bot, chat_id, render_home())
    await deliver_alert(app, chat_id,
                        render_alert_header("English — Lesson 1", "English"),
                        STYLE_SAMPLE_LESSON, render_alert_footer())


async def sakura_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/sakura -> apply the Sakura theme and send Dashboard + Alert to you right now."""
    if not is_real_owner(update):
        return await deny(update)
    await update.effective_message.reply_text("🌸 កំពុងដាក់ Sakura Theme...")
    await sakura_apply_and_send(context.application, update.effective_chat.id)


STYLE_HOME_TEXT = (
    "🎨 STYLE STUDIO\n\n"
    "កំណត់រូបភាព ចំណងជើង រចនាប័ទ្មអក្សរ និង Template សម្រាប់៖\n"
    "🔔 Alert មេរៀន (ផ្ញើទៅ Group/Topic)\n"
    "🏠 Dashboard (ទំព័រដើមរបស់ Bot)"
)


async def subject_photo_callbacks(update, context, action, arg, value):
    """Style Studio -> Alert Design -> 🖼 per-subject photos (max 10 each, shown in turn)."""
    q = update.callback_query
    uid = update.effective_user.id
    subjects = all_alert_subjects()
    if action == "pics":
        clear_state(uid)
        rows, row = [], []
        for i, sub in enumerate(subjects):
            n = len(subj_photos_get(sub))
            row.append(btn(f"{'🖼' if n else '▫️'} {sub} ({n})", f"sty:al:ps:{i}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([btn("⬅️ Back", "sty:al:menu")])
        return await q.edit_message_text(
            "🖼 រូប Alert តាមមុខវិជ្ជា\n\nជ្រើសមុខវិជ្ជា ដើម្បីដាក់រូប (មិនកំណត់ចំនួន)។\n"
            "រាល់ពេលផ្ញើមេរៀនម្តង Bot ប្តូរប្រើរូបបន្ទាប់ម្តងមួយៗ (1 → 2 → ... → រូបចុងក្រោយ → 1)។\n"
            "មុខវិជ្ជាដែលគ្មានរូប ប្រើរូបទូទៅ (🖼 Set Image)។",
            reply_markup=InlineKeyboardMarkup(rows))
    try:
        i = int(arg)
        subject = subjects[i]
    except (ValueError, IndexError):
        return await q.edit_message_text("មុខវិជ្ជាមិនត្រឹមត្រូវ។", reply_markup=back_keyboard("style"))
    photos = subj_photos_get(subject)
    n = len(photos)

    def page_view(note=""):
        nxt = subj_photo_next_index(subject)
        text = (f"🖼 {subject}\n\nរូប: {n} (មិនកំណត់)\n"
                + (f"រូបបន្ទាប់ដែលនឹងចេញ: #{nxt + 1}\n" if nxt is not None else "មិនទាន់មានរូប (ប្រើរូបទូទៅ)។\n")
                + (("\n" + note) if note else ""))
        kb = InlineKeyboardMarkup([
            [btn("➕ Add Photo", f"sty:al:pa:{i}"), btn("👁 មើលរូបទាំងអស់", f"sty:al:pv:{i}")],
            [btn("🗑 លុបមួយ", f"sty:al:pd:{i}"), btn("🧹 លុបទាំងអស់", f"sty:al:pc:{i}")],
            [btn("👁 Preview Alert", f"sty:al:pp:{i}")],
            [btn("⬅️ Back", "sty:al:pics")],
        ])
        return text, kb

    if action == "ps":
        clear_state(uid)
        text, kb = page_view()
        return await q.edit_message_text(text, reply_markup=kb)

    if action == "pa":
        set_state(uid, "style_subj_photo", {"i": i})
        return await q.edit_message_text(
            f"🖼 {subject}: ផ្ញើរូបមកឥឡូវនេះ (ជា Photo ធម្មតា)។\nអាចផ្ញើបន្តបន្ទាប់បានមិនកំណត់ (ឥឡូវមាន {n} រូប)។\n"
            "ចុច Done ពេលរួច។",
            reply_markup=InlineKeyboardMarkup([[btn("✅ Done", f"sty:al:ps:{i}")]]))

    if action == "pv":
        if not photos:
            text, kb = page_view("មិនទាន់មានរូបទេ។")
            return await q.edit_message_text(text, reply_markup=kb)
        try:
            for start in range(0, n, 10):  # Telegram albums hold max 10 photos
                chunk = photos[start:start + 10]
                if len(chunk) == 1:
                    await context.bot.send_photo(chat_id=q.message.chat_id, photo=chunk[0], caption=f"#{start + 1}")
                else:
                    media = [InputMediaPhoto(fid, caption=f"#{start + k + 1}") for k, fid in enumerate(chunk)]
                    await context.bot.send_media_group(chat_id=q.message.chat_id, media=media)
        except Exception as e:
            log.exception("view subject photos failed")
            await context.bot.send_message(chat_id=q.message.chat_id, text="❌ បង្ហាញរូបមិនបាន: " + str(e)[:150])
        return await context.bot.send_message(
            chat_id=q.message.chat_id, text=f"👆 រូបទាំង {n} របស់ {subject}",
            reply_markup=InlineKeyboardMarkup([[btn("⬅️ Back", f"sty:al:ps:{i}")]]))

    if action == "pd":
        if not photos:
            text, kb = page_view("មិនទាន់មានរូបទេ។")
            return await q.edit_message_text(text, reply_markup=kb)
        try:
            pg = max(0, int(value or 0))
        except ValueError:
            pg = 0
        pages = max(1, (n + PHOTO_PAGE - 1) // PHOTO_PAGE)
        pg = min(pg, pages - 1)
        rows, row = [], []
        for k in range(pg * PHOTO_PAGE, min(n, (pg + 1) * PHOTO_PAGE)):
            row.append(btn(f"🗑 #{k + 1}", f"sty:al:px:{i}:{k}"))
            if len(row) == 5:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        nav = []
        if pg > 0:
            nav.append(btn("◀️", f"sty:al:pd:{i}:{pg - 1}"))
        if pg < pages - 1:
            nav.append(btn("▶️", f"sty:al:pd:{i}:{pg + 1}"))
        if nav:
            rows.append(nav)
        rows.append([btn("⬅️ Back", f"sty:al:ps:{i}")])
        return await q.edit_message_text(
            f"🗑 {subject}: ជ្រើសរូបដែលត្រូវលុប (ទំព័រ {pg + 1}/{pages})\nចុច 👁 មើលរូបទាំងអស់ ដើម្បីដឹងលំដាប់ #",
            reply_markup=InlineKeyboardMarkup(rows))

    if action == "px":
        try:
            k = int(value)
            photos.pop(k)
            subj_photos_save(subject, photos)
            n = len(photos)
            note = f"🗑 បានលុបរូប #{k + 1}"
        except (ValueError, IndexError):
            note = "រកមិនឃើញរូប។"
        text, kb = page_view(note)
        return await q.edit_message_text(text, reply_markup=kb)

    if action == "pc":
        return await q.edit_message_text(
            f"🧹 លុបរូបទាំង {n} របស់ {subject}?",
            reply_markup=InlineKeyboardMarkup([[btn("✅ លុបទាំងអស់", f"sty:al:pcy:{i}")], [btn("⬅️ ទេ", f"sty:al:ps:{i}")]]))

    if action == "pcy":
        subj_photos_save(subject, [])
        n = 0
        text, kb = page_view("🧹 បានលុបរូបទាំងអស់។")
        return await q.edit_message_text(text, reply_markup=kb)

    if action == "pp":
        chat_id = q.message.chat_id
        await deliver_alert(context.application, chat_id,
                            render_alert_header("មេរៀនសាកល្បង", subject),
                            STYLE_SAMPLE_LESSON, render_alert_footer(), subject=subject, advance=False)
        return await context.bot.send_message(
            chat_id=chat_id, text="👆 នេះជាគំរូ (មិនប្តូររូបបន្ទាប់ទេ)។",
            reply_markup=InlineKeyboardMarkup([[btn("⬅️ Back", f"sty:al:ps:{i}")]]))


async def style_callbacks(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    if not is_real_owner(update):
        return await q.edit_message_text("⛔ Style Studio សម្រាប់ម្ចាស់ Academy ប៉ុណ្ណោះ។", reply_markup=back_keyboard("settings"))
    if data == "style":
        clear_state(uid)
        return await q.edit_message_text(STYLE_HOME_TEXT, reply_markup=style_home_kb())

    if data == "style_sakura":
        try:
            await sakura_apply_and_send(context.application, q.message.chat_id)
        except Exception as e:
            log.exception("Sakura apply failed")
            return await context.bot.send_message(
                chat_id=q.message.chat_id, text="❌ ដាក់ Sakura មិនបាន: " + str(e)[:200],
                reply_markup=InlineKeyboardMarkup([[btn("🎨 Style Studio", "style")]]))
        return await context.bot.send_message(
            chat_id=q.message.chat_id, text="🌸 បានដាក់ Sakura Theme រួចរាល់! ចង់កែបន្ត?",
            reply_markup=InlineKeyboardMarkup([[btn("🎨 Style Studio", "style")]]))

    parts = data.split(":")  # sty:<scope>:<action>[:<arg>[:<value>]]
    if len(parts) < 3 or parts[1] not in ("al", "db"):
        return await q.edit_message_text("មុខងារមិនត្រឹមត្រូវ។", reply_markup=back_keyboard("style"))
    scope, action = parts[1], parts[2]
    arg = parts[3] if len(parts) > 3 else ""
    value = ":".join(parts[4:]) if len(parts) > 4 else ""
    back_menu = InlineKeyboardMarkup([[btn("⬅️ Back", f"sty:{scope}:menu")]])

    if action == "menu":
        clear_state(uid)
        return await q.edit_message_text(style_summary(scope), reply_markup=style_menu_kb(scope))

    if action == "photo":
        set_state(uid, "style_photo", {"scope": scope})
        return await q.edit_message_text(
            "🖼 សូមផ្ញើរូបភាពមកឥឡូវនេះ (ផ្ញើជា Photo ធម្មតា មិនមែនជា File)។\n\n"
            + ("រូបនេះនឹងចេញជាមួយ Alert ទាំងអស់។" if scope == "al" else "រូបនេះនឹងចេញនៅលើ Dashboard។"),
            reply_markup=back_menu)

    if action == "nophoto":
        style_set(scope, "photo", "")
        return await q.edit_message_text("🗑 បានលុបរូបភាព។\n\n" + style_summary(scope), reply_markup=style_menu_kb(scope))

    if scope == "al" and action in ("pics", "ps", "pa", "pv", "pd", "px", "pc", "pcy", "pp"):
        return await subject_photo_callbacks(update, context, action, arg, value)

    if action == "t" and arg in ("header", "icon", "footer", "body", "custom"):
        if arg == "body" and scope != "db":
            return
        set_state(uid, "style_text", {"scope": scope, "field": arg})
        return await q.edit_message_text(style_prompt(scope, arg), reply_markup=back_menu)

    if action == "pick" and arg in STYLE_OPTIONS:
        if arg == "lesson" and scope != "al":
            return
        cur = style_get(scope, arg)
        rows, row = [], []
        for k, label in STYLE_OPTIONS[arg].items():
            row.append(btn(("✅ " if k == cur else "") + label, f"sty:{scope}:set:{arg}:{k}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([btn("⬅️ Back", f"sty:{scope}:menu")])
        hint = {
            "template": ("🎭 ជ្រើស Template\n\nClassic = ចំណងជើង + បន្ទាត់\nBox = ស៊ុម ╭──╮\n"
                         "Quote = ប្លុក Quote\nBanner = បន្ទាត់ខាងលើ/ក្រោម\nMinimal = សាមញ្ញ\n"
                         "Custom = រចនាខ្លួនឯង"),
            "format": "🔤 រចនាប័ទ្មអក្សរចំណងជើង",
            "divider": "➖ ជ្រើសបន្ទាត់ខណ្ឌ (ប្រើជាមួយ Classic / Banner)",
            "lesson": "📄 រចនាប័ទ្មអក្សរមេរៀន (ខ្លឹមសារ)",
        }[arg]
        return await q.edit_message_text(hint, reply_markup=InlineKeyboardMarkup(rows))

    if action == "set" and arg in STYLE_OPTIONS and value in STYLE_OPTIONS[arg]:
        style_set(scope, arg, value)
        return await q.edit_message_text("✅ បានរក្សាទុក។\n\n" + style_summary(scope), reply_markup=style_menu_kb(scope))

    if action == "reset":
        style_reset(scope)
        return await q.edit_message_text("♻️ បានត្រឡប់ទៅលំនាំដើម។\n\n" + style_summary(scope), reply_markup=style_menu_kb(scope))

    if action == "preview":
        chat_id = q.message.chat_id
        if scope == "al":
            await deliver_alert(context.application, chat_id,
                                render_alert_header("មេរៀនសាកល្បង", "English"),
                                STYLE_SAMPLE_LESSON, render_alert_footer())
        else:
            await _send_home(context.bot, chat_id, render_home())
        return await context.bot.send_message(
            chat_id=chat_id, text="👆 នេះជាគំរូ។ ចង់កែបន្ត?",
            reply_markup=InlineKeyboardMarkup([[btn("🎨 Back to Design", f"sty:{scope}:menu")]]))

    return await q.edit_message_text("មុខងារមិនត្រឹមត្រូវ។", reply_markup=back_keyboard("style"))


async def style_text_input(update, state_data):
    """Called from handle_text when state == 'style_text'."""
    msg = update.effective_message
    scope, field = state_data.get("scope"), state_data.get("field")
    if scope not in ("al", "db") or field not in ("header", "icon", "footer", "body", "custom"):
        return await msg.reply_text("សូមចូល ⚙️ Settings → 🎨 Style Studio ម្តងទៀត។")
    raw = (msg.text or "").strip()
    if field == "custom":
        value = "" if raw == "-" else (msg.text_html or raw)[:3000]
    else:
        value = "" if raw == "-" else raw[: (30 if field == "icon" else 400)]
    style_set(scope, field, value)
    clear_state(update.effective_user.id)
    extra = ""
    if field == "custom" and value:
        extra = "\n\nបន្ទាប់៖ ជ្រើស 🎭 Template → Custom ដើម្បីប្រើវា។"
    return await msg.reply_text(
        "✅ បានរក្សាទុក។" + extra,
        reply_markup=InlineKeyboardMarkup([
            [btn("👁 Preview", f"sty:{scope}:preview")],
            [btn("🎨 Back to Design", f"sty:{scope}:menu")],
        ]))


# ----------------------------- ALERT PLANNER ---------------------------
# Settings -> ⏰ Alert Times : choose the Alert times (and days) for EVERY subject.
# Each time becomes a normal row in the `schedules` table, so the existing scheduler
# sends it automatically to that subject's Group Topic.

PLAN_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def _plan_title(subject):
    return f"{subject} — Lesson"


def plan_get(subject):
    try:
        data = json.loads(setting("plan:" + subject, "") or "{}")
        times = [t for t in data.get("times", []) if re.fullmatch(r"\d\d:\d\d", t)]
        days = data.get("days", "daily") or "daily"
        return {"times": times, "days": days}
    except Exception:
        return {"times": [], "days": "daily"}


def plan_save(subject, times=None, days=None):
    plan = plan_get(subject)
    if times is not None:
        plan["times"] = sorted(set(times))
    if days is not None:
        plan["days"] = days
    set_setting("plan:" + subject, json.dumps(plan, ensure_ascii=False))
    with db() as c:
        c.execute("DELETE FROM schedules WHERE subject=? AND title=?", (subject, _plan_title(subject)))
        for t in plan["times"]:
            c.execute(
                "INSERT INTO schedules(title,subject,time_hhmm,days,topic_key,active) VALUES(?,?,?,?,?,1)",
                (_plan_title(subject), subject, t, plan["days"], topic_for_subject(subject)),
            )
    if plan["times"]:  # setting times means: I want Alerts for this subject
        selected = selected_alert_subjects()
        if subject not in selected:
            selected.add(subject)
            save_alert_subjects(selected)
    return plan


def parse_times(text):
    out = []
    for tok in re.split(r"[,\s;]+", (text or "").strip()):
        if not tok:
            continue
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", tok) or re.fullmatch(r"(\d{1,2})(\d{2})", tok)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            return None
        out.append(f"{int(m.group(1)):02d}:{m.group(2)}")
    out = sorted(set(out))
    return out if 0 < len(out) <= 12 else None



# ------------------------------ ROUTINES (Alert Times) ------------------------------
# One-tap study routines: they just fill the normal Alert Times (times + days) for one
# subject or for all subjects, so the existing scheduler sends them automatically.
ROUTINES = {
    "morning": ("🌅 ព្រឹក (1 ដង/ថ្ងៃ)", ["06:30"], "daily"),
    "evening": ("🌙 ល្ងាច (1 ដង/ថ្ងៃ)", ["19:30"], "daily"),
    "twice": ("☀️🌙 ព្រឹក + ល្ងាច (2 ដង/ថ្ងៃ)", ["06:30", "19:30"], "daily"),
    "thrice": ("📚 ព្រឹក + ថ្ងៃត្រង់ + ល្ងាច (3 ដង)", ["06:30", "12:30", "19:30"], "daily"),
    "workday": ("💼 ថ្ងៃធ្វើការ ច-សុ (ព្រឹក+ល្ងាច)", ["06:30", "19:30"], "mon,tue,wed,thu,fri"),
    "weekend": ("🏖 ចុងសប្តាហ៍ ស-អា (2 ដង)", ["09:00", "16:00"], "sat,sun"),
}


def _shift_time(hhmm, minutes):
    h, m = map(int, hhmm.split(":"))
    t = min(h * 60 + m + minutes, 1439)
    return f"{t // 60:02d}:{t % 60:02d}"


def plan_apply_routine(subject_list, key, stagger=0):
    """Apply routine `key` to the given subjects. stagger = minutes between subjects."""
    _, times, days = ROUTINES[key]
    for k, subject in enumerate(subject_list):
        plan_save(subject, times=[_shift_time(t, k * stagger) for t in times], days=days)


STAGGER_STEPS = [0, 1, 2, 3, 5, 10, 15, 20, 30]


def routine_stagger_get(n_selected):
    """Minutes between consecutive subjects. Default: 2 min if >12 subjects, else 5 min."""
    try:
        v = int(setting("routine_stagger", ""))
    except ValueError:
        return 2 if n_selected > 12 else 5
    return v if v in STAGGER_STEPS else 5


def routine_sel_get(subjects):
    """Subjects ticked for 'apply routine' (default: all). Remembered between screens."""
    raw = setting("routine_sel", "")
    if not raw:
        return set(subjects)
    try:
        return {x for x in json.loads(raw) if x in subjects}
    except Exception:
        return set(subjects)


def routine_sel_save(sel):
    set_setting("routine_sel", json.dumps(sorted(sel), ensure_ascii=False))


def routine_select_view(key, subjects, warn=""):
    sel = routine_sel_get(subjects)
    lbl, times, days = ROUTINES[key]
    text = (f"{lbl}\n⏰ {', '.join(times)} • {_days_label(days)}\n\n"
            f"ជ្រើសមុខវិជ្ជាដែលចង់ដាក់ Routine នេះ ({len(sel)}/{len(subjects)})\n"
            "ចុចលើមុខវិជ្ជា ដើម្បី ✅ ជ្រើស / ⬜ ដក។ មុខវិជ្ជាដែលមិនបានជ្រើស នឹងរក្សាម៉ោងដើម។")
    stag = routine_stagger_get(len(sel))
    text += f"\n\n⏱ ចន្លោះម៉ោងរវាងមុខវិជ្ជា៖ {stag} នាទី (ចុច ➖ / ➕ ដើម្បីកែ)"
    if stag == 0:
        text += "\n(0 = គ្រប់មុខវិជ្ជាផ្ញើម៉ោងតែមួយ)"
    elif sel:
        h, m = map(int, times[-1].split(":"))  # latest time of the routine is the one that can overflow
        last = h * 60 + m + (len(sel) - 1) * stag
        text += f"\n📍 ឧ. មុខវិជ្ជាទី 1 → {times[0]} • មុខវិជ្ជាទី {len(sel)} → {_shift_time(times[0], (len(sel) - 1) * stag)}"
        if last > 1439:
            text += "\n⚠️ ម៉ោងចុងក្រោយហួស 23:59 (នឹងត្រូវកំណត់ត្រឹម 23:59)។ សូមបន្ថយចន្លោះ។"
    if warn:
        text += "\n\n" + warn
    rows, row = [], []
    for i, subj in enumerate(subjects):
        row.append(btn(("✅ " if subj in sel else "⬜ ") + subj, f"plan:rtt:{key}:{i}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows += [
        [btn("⏱ ➖", f"plan:rtd:{key}"), btn(f"{stag} នាទី", f"plan:rta:{key}"), btn("➕", f"plan:rtu:{key}")],
        [btn("✅ Select All", f"plan:rtsa:{key}"), btn("❌ Clear All", f"plan:rtsn:{key}")],
        [btn(f"▶️ ដាក់ Routine ({len(sel)} មុខវិជ្ជា)", f"plan:rty:{key}")],
        [btn("⬅️ Back", "plan:rt")],
    ]
    return text, InlineKeyboardMarkup(rows)


def routine_list_text(title):
    lines = [title, "", "ជ្រើសទម្លាប់រៀន ម៉ោងនឹងដាក់ក្នុង Alert Times ដោយស្វ័យប្រវត្តិ (ម៉ោងកម្ពុជា)៖", ""]
    for _, (label, times, days) in ROUTINES.items():
        lines.append(f"{label}\n   ⏰ {', '.join(times)} • {_days_label(days)}")
    lines += ["", "💡 រាល់ Alert មួយដង = មេរៀនបន្ទាប់តាមលំដាប់ (មិនលោតរំលង)។"]
    return "\n".join(lines)


def plan_topic_status(subject):
    forum = get_forum_chat_id()
    tid = find_subject_topic(subject) or get_topic_id(topic_for_subject(subject))
    if forum and tid:
        return f"✅ Topic #{tid}"
    if not forum:
        return "⚠️ មិនទាន់ភ្ជាប់ Group (Alert មកផ្ទាល់ខ្លួន)"
    return "⚠️ Group ភ្ជាប់ហើយ ប៉ុន្តែមិនទាន់ភ្ជាប់ Topic (Alert ទៅ General/Announcements)"


def _days_label(days):
    return "ជារៀងរាល់ថ្ងៃ" if days == "daily" else days.replace(",", " ")


def plan_main_text():
    subjects = all_alert_subjects()
    selected = selected_alert_subjects()
    lines = ["⏰ ALERT TIMES", "ជ្រើសមុខវិជ្ជា ដើម្បីកំណត់ម៉ោង Alert ទៅ Group Topic។", ""]
    for s in subjects:
        plan = plan_get(s)
        on = "🔔" if s in selected else "🔕"
        times = ", ".join(plan["times"]) if plan["times"] else "— មិនទាន់កំណត់"
        lines.append(f"{on} {s}: {times}" + (f" • {_days_label(plan['days'])}" if plan["times"] else ""))
    lines += ["", "🔔 = បើក • 🔕 = បិទ (បិទ/បើកក្នុង Alert Subjects ឬក្នុងមុខវិជ្ជានីមួយៗ)"]
    return "\n".join(lines)


def plan_main_kb():
    subjects = all_alert_subjects()
    rows, row = [], []
    for i, s in enumerate(subjects):
        row.append(btn(s, f"plan:s:{i}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows += [
        [btn("🗓 Routine (ទម្លាប់រៀនរួចជាស្រេច)", "plan:rt")],
        [btn("⚡ ម៉ោងតែមួយ គ្រប់មុខវិជ្ជា", "plan:all:same")],
        [btn("↕️ ដាក់ម៉ោងតម្រៀបគ្នា (រៀងរាល់ 10 នាទី)", "plan:all:stagger")],
        [btn("📍 ស្ថានភាព Group Topic", "plan:topics")],
        [btn("🧹 លុប Schedule ចាស់ៗ", "plan:clean")],
        [btn("⬅️ Back to Settings", "settings")],
    ]
    return InlineKeyboardMarkup(rows)


def plan_subject_text(subject):
    plan = plan_get(subject)
    on = subject in selected_alert_subjects()
    return (
        f"⏰ {subject}\n\n"
        f"ម៉ោង: {', '.join(plan['times']) if plan['times'] else '— មិនទាន់កំណត់'}\n"
        f"ថ្ងៃ: {_days_label(plan['days'])}\n"
        f"Alert: {'🔔 បើក' if on else '🔕 បិទ'}\n"
        f"Group: {plan_topic_status(subject)}\n\n"
        "ម៉ោងតាមម៉ោងកម្ពុជា (UTC+7)។"
    )


def plan_subject_kb(i):
    return InlineKeyboardMarkup([
        [btn("⏰ កំណត់ម៉ោង", f"plan:t:{i}"), btn("📅 ថ្ងៃ", f"plan:d:{i}")],
        [btn("🗓 Routine", f"plan:rts:{i}")],
        [btn("🔔 បើក/បិទ", f"plan:on:{i}"), btn("🧪 ផ្ញើឥឡូវ", f"plan:test:{i}")],
        [btn("🗑 លុបម៉ោងទាំងអស់", f"plan:clr:{i}")],
        [btn("⬅️ Back", "plan")],
    ])


def plan_days_kb(i, subject):
    days = plan_get(subject)["days"]
    active = set(PLAN_DAYS) if days == "daily" else set(days.split(","))
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    day_btns = [btn(("✅ " if c in active else "⬜ ") + n, f"plan:dt:{i}:{c}") for c, n in zip(PLAN_DAYS, names)]
    return InlineKeyboardMarkup([
        day_btns[:4], day_btns[4:],
        [btn("📆 រៀងរាល់ថ្ងៃ", f"plan:dall:{i}")],
        [btn("⬅️ Back", f"plan:s:{i}")],
    ])


async def plan_send_now(app, subject, fallback_chat):
    forum = get_forum_chat_id()
    lesson, _ = await build_lesson(subject)
    header = render_alert_header(_plan_title(subject), subject)
    footer = render_alert_footer()
    if forum:
        topic = _resolve_topic(subject)
        try:
            await deliver_alert(app, forum, header, lesson, footer, topic, subject=subject)
            return f"✅ បានផ្ញើទៅ Group Topic ({'#' + str(topic) if topic else 'General'}) ហើយ។"
        except Exception as e:
            err = str(e)[:200]
    else:
        err = "មិនទាន់ភ្ជាប់ Group"
    await deliver_alert(app, fallback_chat, header, lesson, footer, subject=subject)
    return f"⚠️ ផ្ញើទៅ Group មិនបាន ({err}) ដូច្នេះផ្ញើមកអ្នកវិញ។"


async def plan_callbacks(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    if not is_real_owner(update):
        return await q.edit_message_text("⛔ សម្រាប់ម្ចាស់ Academy ប៉ុណ្ណោះ។", reply_markup=back_keyboard("settings"))
    subjects = all_alert_subjects()
    parts = data.split(":")  # plan[:action[:arg[:arg2]]]
    action = parts[1] if len(parts) > 1 else "main"
    arg = parts[2] if len(parts) > 2 else ""
    arg2 = parts[3] if len(parts) > 3 else ""

    def subj_of(a):
        try:
            return int(a), subjects[int(a)]
        except (ValueError, IndexError):
            return None, None

    if action == "main":
        clear_state(uid)
        return await q.edit_message_text(plan_main_text(), reply_markup=plan_main_kb())

    if action == "all" and arg in ("same", "stagger"):
        set_state(uid, "plan_times", {"i": -1, "mode": arg})
        if arg == "same":
            msg = ("⚡ ផ្ញើម៉ោង Alert សម្រាប់គ្រប់មុខវិជ្ជា (អាចច្រើនម៉ោង)\n\nឧ. 07:00, 19:30\n"
                   "ម៉ោង 07:00 នឹងបង្កើត Alert ពេលតែមួយសម្រាប់ " + str(len(subjects)) + " មុខវិជ្ជា។")
        else:
            msg = (f"↕️ ផ្ញើម៉ោងចាប់ផ្តើមតែមួយ (ឧ. 18:00)\n\nមុខវិជ្ជាទី 1 ម៉ោង 18:00, ទី 2 ម៉ោង 18:10, ទី 3 ម៉ោង 18:20 …\n"
                   f"សរុប {len(subjects)} មុខវិជ្ជា។ វាកាត់បន្ថយការហៅ AI ក្នុងពេលតែមួយ។")
        return await q.edit_message_text(msg, reply_markup=back_keyboard("plan"))

    if action == "rt":
        rows = [[btn(lbl, f"plan:rta:{k}")] for k, (lbl, _, _) in ROUTINES.items()]
        rows.append([btn("⬅️ Back", "plan")])
        return await q.edit_message_text(routine_list_text("🗓 ROUTINE — ជ្រើសទម្លាប់ រួចជ្រើសមុខវិជ្ជា"),
                                         reply_markup=InlineKeyboardMarkup(rows))
    if action in ("rta", "rtt", "rtsa", "rtsn", "rty", "rtd", "rtu") and arg in ROUTINES:
        if action == "rtt":
            try:
                subj = subjects[int(arg2)]
                sel = routine_sel_get(subjects)
                sel.symmetric_difference_update({subj})
                routine_sel_save(sel)
            except (ValueError, IndexError):
                pass
        elif action == "rtsa":
            routine_sel_save(set(subjects))
        elif action == "rtsn":
            routine_sel_save(set())
        elif action in ("rtd", "rtu"):
            cur = routine_stagger_get(len(routine_sel_get(subjects)))
            i0 = min(range(len(STAGGER_STEPS)), key=lambda k: abs(STAGGER_STEPS[k] - cur))
            i1 = max(0, i0 - 1) if action == "rtd" else min(len(STAGGER_STEPS) - 1, i0 + 1)
            set_setting("routine_stagger", STAGGER_STEPS[i1])
        elif action == "rty":
            chosen = [x for x in subjects if x in routine_sel_get(subjects)]
            if not chosen:
                text, kb = routine_select_view(arg, subjects, "⚠️ សូមជ្រើសយ៉ាងហោចណាស់ 1 មុខវិជ្ជា។")
                return await q.edit_message_text(text, reply_markup=kb)
            plan_apply_routine(chosen, arg, stagger=routine_stagger_get(len(chosen)))
            return await q.edit_message_text(
                f"✅ បានដាក់ Routine ឱ្យ {len(chosen)} មុខវិជ្ជា។\n\n" + plan_main_text(), reply_markup=plan_main_kb())
        text, kb = routine_select_view(arg, subjects)
        return await q.edit_message_text(text, reply_markup=kb)

    if action == "topics":
        lines = [f"📍 GROUP TOPIC", f"Forum: {get_forum_chat_id() or 'មិនទាន់ភ្ជាប់'}", ""]
        for s in subjects:
            lines.append(f"{s}: {plan_topic_status(s)}")
        lines += ["", "ភ្ជាប់ Topic៖ ក្នុង Topic នៃ Group ផ្ញើ /topic set <ឈ្មោះមុខវិជ្ជា> (ឧ. /topic set english)។",
                  "ឬ ដាក់ឈ្មោះ Topic ឱ្យដូចឈ្មោះមុខវិជ្ជា Bot នឹងរកឃើញដោយស្វ័យប្រវត្តិ។ Bot ត្រូវជា Admin។"]
        return await q.edit_message_text("\n".join(lines), reply_markup=back_keyboard("plan"))

    if action == "clean":
        with db() as c:
            n = c.execute("SELECT COUNT(*) FROM schedules WHERE title != subject || ' — Lesson'").fetchone()[0]
        return await q.edit_message_text(
            f"🧹 មាន Schedule ផ្សេងពីម៉ោងដែលកំណត់ក្នុងទំព័រនេះ {n} ។\nលុបវាទាំងអស់ ដើម្បីកុំឱ្យ Alert ជាន់គ្នា?",
            reply_markup=InlineKeyboardMarkup([[btn("✅ លុបទាំងអស់", "plan:clean_yes")], [btn("⬅️ ទេ", "plan")]]))
    if action == "clean_yes":
        with db() as c:
            c.execute("DELETE FROM schedules WHERE title != subject || ' — Lesson'")
        return await q.edit_message_text("🧹 បានលុបរួចរាល់។\n\n" + plan_main_text(), reply_markup=plan_main_kb())

    i, subject = subj_of(arg)
    if subject is None:
        return await q.edit_message_text("មុខវិជ្ជាមិនត្រឹមត្រូវ។", reply_markup=back_keyboard("plan"))

    if action == "s":
        clear_state(uid)
        return await q.edit_message_text(plan_subject_text(subject), reply_markup=plan_subject_kb(i))
    if action == "t":
        set_state(uid, "plan_times", {"i": i, "mode": "same"})
        return await q.edit_message_text(
            f"⏰ {subject}\nផ្ញើម៉ោង Alert (អាចច្រើនម៉ោង ដាក់ដកឃ្លា ឬក្បៀស)\n\nឧ. 07:00, 12:30, 19:00\n(ម៉ោងកម្ពុជា ទម្រង់ 24 ម៉ោង)",
            reply_markup=back_keyboard(f"plan:s:{i}"))
    if action == "rts":
        rows = [[btn(lbl, f"plan:rtp:{i}:{k}")] for k, (lbl, _, _) in ROUTINES.items()]
        rows.append([btn("⬅️ Back", f"plan:s:{i}")])
        return await q.edit_message_text(routine_list_text(f"🗓 ROUTINE — {subject}"),
                                         reply_markup=InlineKeyboardMarkup(rows))
    if action == "rtp" and arg2 in ROUTINES:
        plan_apply_routine([subject], arg2)
        return await q.edit_message_text("✅ បានដាក់ Routine។\n\n" + plan_subject_text(subject),
                                         reply_markup=plan_subject_kb(i))
    if action == "d":
        return await q.edit_message_text(f"📅 {subject}: ជ្រើសថ្ងៃដែលចង់ Alert", reply_markup=plan_days_kb(i, subject))
    if action == "dt" and arg2 in PLAN_DAYS:
        cur = plan_get(subject)["days"]
        active = set(PLAN_DAYS) if cur == "daily" else set(cur.split(","))
        active.symmetric_difference_update({arg2})
        if not active:
            active = {arg2}  # at least one day
        days = "daily" if len(active) == 7 else ",".join(d for d in PLAN_DAYS if d in active)
        plan_save(subject, days=days)
        return await q.edit_message_text(f"📅 {subject}: ជ្រើសថ្ងៃដែលចង់ Alert", reply_markup=plan_days_kb(i, subject))
    if action == "dall":
        plan_save(subject, days="daily")
        return await q.edit_message_text(f"📅 {subject}: ជ្រើសថ្ងៃដែលចង់ Alert", reply_markup=plan_days_kb(i, subject))
    if action == "on":
        selected = selected_alert_subjects()
        selected.symmetric_difference_update({subject})
        save_alert_subjects(selected)
        return await q.edit_message_text(plan_subject_text(subject), reply_markup=plan_subject_kb(i))
    if action == "clr":
        plan_save(subject, times=[])
        return await q.edit_message_text("🗑 បានលុបម៉ោង។\n\n" + plan_subject_text(subject), reply_markup=plan_subject_kb(i))
    if action == "test":
        await q.edit_message_text(f"🧪 កំពុងរៀបចំមេរៀន {subject} ...")
        try:
            result = await plan_send_now(context.application, subject, q.message.chat_id)
        except Exception as e:
            log.exception("plan test failed")
            result = "❌ " + str(e)[:300]
        return await context.bot.send_message(
            chat_id=q.message.chat_id, text=result,
            reply_markup=InlineKeyboardMarkup([[btn("⬅️ Back", f"plan:s:{i}")]]))

    return await q.edit_message_text("មុខងារមិនត្រឹមត្រូវ។", reply_markup=back_keyboard("plan"))


async def plan_text_input(update, state_data):
    msg = update.effective_message
    uid = update.effective_user.id
    if not is_real_owner(update):
        return await deny(update)
    times = parse_times(msg.text or "")
    if not times:
        return await msg.reply_text("❌ ទម្រង់ម៉ោងមិនត្រឹមត្រូវ។ ឧ. 07:00, 19:30 (អតិបរមា 12 ម៉ោង)។")
    subjects = all_alert_subjects()
    i, mode = state_data.get("i", -1), state_data.get("mode", "same")
    clear_state(uid)
    if i >= 0:
        subject = subjects[i]
        plan_save(subject, times=times)
        return await msg.reply_text(
            "✅ បានរក្សាទុក។\n\n" + plan_subject_text(subject), reply_markup=plan_subject_kb(i))
    if mode == "stagger":
        h, m = map(int, times[0].split(":"))
        latest = 1439 - (len(subjects) - 1) * 10
        if h * 60 + m > latest:
            set_state(uid, "plan_times", state_data)
            return await msg.reply_text(
                f"❌ ម៉ោងនេះយឺតពេក (មុខវិជ្ជាចុងក្រោយនឹងហួសពាក់កណ្ដាលអធ្រាត្រ)។ "
                f"សូមចាប់ផ្តើមមិនយឺតជាង {latest // 60:02d}:{latest % 60:02d}។")
        for k, s in enumerate(subjects):
            t = h * 60 + m + k * 10
            plan_save(s, times=[f"{t // 60:02d}:{t % 60:02d}"])
    else:
        for s in subjects:
            plan_save(s, times=times)
    return await msg.reply_text("✅ បានកំណត់ម៉ោងសម្រាប់គ្រប់មុខវិជ្ជា។\n\n" + plan_main_text(), reply_markup=plan_main_kb())


async def myid_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if not user:
        return
    actual_id = user.id
    await update.effective_message.reply_text(
        f"🆔 Telegram User ID របស់អ្នក៖ {actual_id}\n"
        f"⚙️ OWNER_ID ក្នុងកូដ៖ {OWNER_ID}\n"
        f"🔎 ត្រូវគ្នា៖ {'YES ✅' if str(actual_id) == str(OWNER_ID).strip() else 'NO ❌'}"
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        return await deny(update)
    clear_state(update.effective_user.id)
    await show_home(update, context)


async def show_learning(update, context):
    q = update.callback_query
    await q.edit_message_text("📚 *Learning Department*\nជ្រើសរើសមុខវិជ្ជា ដើម្បីបង្រៀនដោយអត្ថបទ ឬ Upload ឯកសារ។",
                              reply_markup=subjects_keyboard("learn"), parse_mode="Markdown")


async def show_journey(update, context):
    q = update.callback_query
    start = setting("journey_start_date", "")
    if not start:
        text = (
            "🌸 SAGURA LEARNING JOURNEY\n\n"
            "ចាប់ផ្តើមដំណើររៀនរយៈពេលវែងរបស់អ្នក។ SAGURA នឹងរាប់ថ្ងៃចាប់ពីថ្ងៃចាប់ផ្តើម "
            "និងអបអរសាទរនៅ Day 1, 7, 14, 30, 100 និង 365។\n\n"
            "🔥 Study Streak រាប់តែថ្ងៃដែលអ្នកបានរៀនពិតប្រាកដ។\n"
            "ចុច Start ដើម្បីកត់ត្រាថ្ងៃចាប់ផ្តើម។"
        )
        kb = InlineKeyboardMarkup([[btn("🌸 Start My Learning Journey", "journey_start")], [btn("⬅️ Back", "home")]])
    else:
        day = journey_day_count()
        streak = current_study_streak()
        text = (
            "🌸 SAGURA LEARNING JOURNEY\n\n"
            f"📅 Journey Day: {day}\n"
            f"🔥 Current Study Streak: {streak} days\n"
            f"🗓 Started: {start}\n\n"
            "💗 រៀនតាមល្បឿនរបស់អ្នក។ បើខកខានមួយថ្ងៃ ដំណើររបស់អ្នកនៅតែបន្ត "
            "តែ Study Streak នឹងគណនាតាមថ្ងៃដែលបានរៀនជាក់ស្តែង។"
        )
        kb = InlineKeyboardMarkup([[btn("📚 Open 30-Day Language Plan", "languageplan")], [btn("⬅️ Back", "home")]])
    await q.edit_message_text(text, reply_markup=kb)


def _language_lesson_key(subject):
    return "language30_idx:" + (subj_slug(subject) or "general")


async def send_language_lesson(q, subject):
    try:
        completed = int(setting(_language_lesson_key(subject), "0") or 0)
    except Exception:
        completed = 0
    if completed >= 30:
        return await q.edit_message_text(
            f"🌸🎉 អបអរសាទរ! អ្នកបានបញ្ចប់វគ្គ 30 ថ្ងៃ {subject} ហើយ។\n"
            "សូមពិនិត្យមេរៀនចាស់ និងហ្វឹកហាត់ការសន្ទនាជាក់ស្តែង ដើម្បីពង្រឹងចំណេះដឹង។",
            reply_markup=InlineKeyboardMarkup([[btn("🌸 My Journey", "journey")], [btn("🏠 Home", "home")]])
        )
    await q.edit_message_text(f"🌸 SAGURA កំពុងរៀបចំមេរៀន {subject}...")
    lesson, idx = await build_lesson(subject, course=True)
    set_setting(_language_lesson_key(subject), idx + 1)
    save_progress("lesson", subject, f"30-day language lesson #{idx + 1}")
    await q.message.reply_text(lesson)
    await q.message.reply_text(
        f"✅ បានរក្សាទុកវឌ្ឍនភាព {subject}: Day {idx + 1}/30\n"
        "សូមធ្វើលំហាត់ក្នុងមេរៀន ហើយបន្តមេរៀនបន្ទាប់នៅពេលអ្នករួចរាល់។",
        reply_markup=InlineKeyboardMarkup([[btn("➡️ Next Lesson", f"langlesson:{subject}")], [btn("🌸 Journey", "journey"), btn("🏠 Home", "home")]])
    )


async def show_progress(update, context):
    with db() as c:
        total_lessons = c.execute("SELECT COUNT(*) n FROM progress WHERE event_type='lesson'").fetchone()["n"]
        total_practice = c.execute("SELECT COUNT(*) n FROM progress WHERE event_type='practice'").fetchone()["n"]
        docs = c.execute("SELECT COUNT(*) n FROM documents").fetchone()["n"]
        rap = c.execute("SELECT COUNT(*) n FROM rap_projects").fetchone()["n"]
        rows = c.execute("SELECT subject,COUNT(*) n FROM progress GROUP BY subject ORDER BY n DESC LIMIT 5").fetchall()
        streak_rows = c.execute(
            "SELECT DISTINCT substr(created_at,1,10) day FROM progress ORDER BY day DESC LIMIT 60"
        ).fetchall()
    days = {r["day"] for r in streak_rows}
    streak = 0
    day = datetime.now(LOCAL_TZ).date()
    while day.isoformat() in days:
        streak += 1
        day -= timedelta(days=1)
    detail = "\n".join(f"• {r['subject']}: {r['n']} activities" for r in rows) or "មិនទាន់មានទិន្នន័យ"
    text = (
        "📊 *MY PROGRESS*\n\n"
        f"📘 Lessons completed: {total_lessons}\n"
        f"📝 Practice sessions: {total_practice}\n"
        f"📚 Documents: {docs}\n"
        f"🎤 Rap Projects: {rap}\n"
        f"🔥 Current streak: {streak} days\n"
        f"🌸 Journey Day: {journey_day_count() if setting('journey_start_date', '') else 'Not started'}\n\n"
        f"*Activity by subject*\n{detail}"
    )
    await update.callback_query.edit_message_text(text, reply_markup=back_keyboard(), parse_mode="Markdown")


# ------------------------- LIBRARY: subject -> image / text / file -------------------------
LIB_KINDS = {"img": "🖼 រូបភាព", "txt": "📝 Text", "file": "📄 File"}
LIB_PAGE = 8


def _doc_kind(mime, path):
    """img = photos/images, txt = typed/pasted text notes, file = uploaded documents (PDF, DOCX...)."""
    if (mime or "").startswith("image/"):
        return "img"
    if str(path or "").endswith("_note.txt"):
        return "txt"
    return "file"


def _library_subject_list():
    """EVERY subject (even with no documents yet) + any extra subject names found in old documents."""
    with db() as c:
        have = {r["subject"] for r in c.execute("SELECT DISTINCT subject FROM documents").fetchall() if r["subject"]}
    ordered = list(all_alert_subjects())
    return ordered + sorted(have - set(ordered))


def _library_docs(subject):
    with db() as c:
        rows = c.execute(
            "SELECT id,name,mime_type,local_path,created_at FROM documents WHERE subject=? ORDER BY id DESC",
            (subject,)).fetchall()
    out = {"img": [], "txt": [], "file": []}
    for r in rows:
        out[_doc_kind(r["mime_type"], r["local_path"])].append(r)
    return out


def library_home_view():
    subjects = _library_subject_list()
    counts = {sub: _library_docs(sub) for sub in subjects}
    lines = ["🗂️ MY LIBRARY", "ជ្រើសមុខវិជ្ជា (🖼 រូបភាព • 📝 Text • 📄 File)៖", ""]
    for _, (dept_name, dept_subjects) in DEPARTMENTS.items():
        lines.append(dept_name)
        for sub in dept_subjects:
            d = counts.get(sub)
            if d is not None:
                lines.append(f"   • {sub}: 🖼{len(d['img'])} 📝{len(d['txt'])} 📄{len(d['file'])}")
    extras = [x for x in subjects if x not in set(all_alert_subjects())]
    if extras:
        lines.append("📁 Other")
        for sub in extras:
            d = counts[sub]
            lines.append(f"   • {sub}: 🖼{len(d['img'])} 📝{len(d['txt'])} 📄{len(d['file'])}")
    rows, row = [], []
    for i, sub in enumerate(subjects):
        d = counts[sub]
        total = sum(len(v) for v in d.values())
        row.append(btn(f"{'📚' if total else '▫️'} {sub} ({total})", f"lib:s:{i}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append([btn("⬅️ Back", "home")])
    return "\n".join(lines)[:4000], InlineKeyboardMarkup(rows)


async def show_library(update, context):
    text, kb = library_home_view()
    await update.callback_query.edit_message_text(text, reply_markup=kb)


async def library_callbacks(update, context, data):
    q = update.callback_query
    parts = data.split(":")  # lib:s:i | lib:k:i:kind[:page]
    action = parts[1] if len(parts) > 1 else ""
    subjects = _library_subject_list()
    try:
        i = int(parts[2])
        subject = subjects[i]
    except (ValueError, IndexError):
        return await show_library(update, context)

    if action == "s":
        d = _library_docs(subject)
        rows = [[btn(f"{LIB_KINDS[k]} ({len(d[k])})", f"lib:k:{i}:{k}")] for k in ("img", "txt", "file")]
        rows.append([btn("📤 Upload ចូលមុខវិជ្ជានេះ", f"upload:{subject}")])
        rows.append([btn("⬅️ Back", "library")])
        return await q.edit_message_text(
            f"📚 {subject}\n\nជ្រើសប្រភេទ៖\n🖼 រូបភាព • 📝 Text (អត្ថបទ) • 📄 File (PDF, DOCX, ...)",
            reply_markup=InlineKeyboardMarkup(rows))

    if action == "k" and len(parts) > 3 and parts[3] in LIB_KINDS:
        kind = parts[3]
        try:
            page = max(0, int(parts[4])) if len(parts) > 4 else 0
        except ValueError:
            page = 0
        items = _library_docs(subject)[kind]
        pages = max(1, (len(items) + LIB_PAGE - 1) // LIB_PAGE)
        page = min(page, pages - 1)
        chunk = items[page * LIB_PAGE:(page + 1) * LIB_PAGE]
        rows = []
        for r in chunk:
            label = re.sub(r"\s+", " ", r["name"])[:38]
            rows.append([btn(f"#{r['id']} {label}", f"doc:{r['id']}")])
        nav = []
        if page > 0:
            nav.append(btn("◀️", f"lib:k:{i}:{kind}:{page - 1}"))
        if page < pages - 1:
            nav.append(btn("▶️", f"lib:k:{i}:{kind}:{page + 1}"))
        if nav:
            rows.append(nav)
        rows.append([btn("⬅️ Back", f"lib:s:{i}")])
        head = f"📚 {subject} › {LIB_KINDS[kind]}  ({len(items)})"
        if pages > 1:
            head += f"  • ទំព័រ {page + 1}/{pages}"
        if not items:
            head += "\n\nមិនទាន់មានទេ។"
        return await q.edit_message_text(head, reply_markup=InlineKeyboardMarkup(rows))

    return await show_library(update, context)


async def show_schedule(update, context):
    with db() as c:
        rows = c.execute("SELECT id,title,subject,time_hhmm,days,active FROM schedules ORDER BY id DESC").fetchall()
    lines = ["📅 *SCHEDULE*"]
    for r in rows:
        status = "ON" if r["active"] else "PAUSED"
        lines.append(f"#{r['id']} {r['time_hhmm']} | {r['title']} | {r['days']} | {status}")
    if len(lines) == 1:
        lines.append("មិនទាន់មាន Reminder ទេ។")
    kb = InlineKeyboardMarkup([
        [btn("➕ Add Reminder", "schedule_add")],
        [btn("⏸️ Pause/Resume", "schedule_toggle"), btn("🗑 Delete", "schedule_delete")],
        [btn("⬅️ Back", "home")]
    ])
    await update.callback_query.edit_message_text("\n".join(lines), reply_markup=kb, parse_mode="Markdown")


async def show_alert_subjects(q):
    """Inline checkbox-style selector for scheduled lesson Alerts."""
    subjects = all_alert_subjects()
    selected = selected_alert_subjects()
    rows = []
    row = []
    for index, subject in enumerate(subjects):
        mark = "✅" if subject in selected else "⬜"
        row.append(btn(f"{mark} {subject}", f"alert_toggle:{index}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.extend([
        [btn("✅ Select All", "alert_all"), btn("❌ Clear All", "alert_none")],
        [btn("⬅️ Back to Settings", "settings")],
    ])
    text = (
        "🔔 ALERT SUBJECTS — QUOTA CONTROL\n\n"
        f"បានបើក {len(selected)} / {len(subjects)} មុខវិជ្ជា\n\n"
        "ចុចលើមុខវិជ្ជា ដើម្បីបើក/បិទ Alert។\n"
        "មុខវិជ្ជាដែលបិទ នឹងមិនបង្កើត Scheduled Alert និងមិនហៅ Gemini API សម្រាប់ Alert នោះទេ។\n"
        "ការកំណត់នេះរក្សាទុកក្នុង SQLite ដោយស្វ័យប្រវត្តិ។"
    )
    await q.edit_message_text(text, reply_markup=InlineKeyboardMarkup(rows))


async def show_settings(update, context):
    text = (
        "⚙️ <b>SETTINGS</b>\n\n"
        f"Dashboard: {_esc(setting('dashboard_title', APP_NAME))}\n"
        f"Language: {_esc(setting('display_language','km'))}\n"
        f"Daily goal: {_esc(setting('daily_goal_minutes','75'))} minutes\n\n"
        "ជ្រើសរើសការកំណត់៖"
    )
    kb = InlineKeyboardMarkup([
        [btn("⏰ Alert Times (ម៉ោង Alert គ្រប់មុខវិជ្ជា)", "plan")],
        [btn("🎨 Style Studio (Alert & Dashboard)", "style")],
        [btn("✏️ Dashboard Title", "set:title")],
        [btn("💬 Welcome Message", "set:welcome")],
        [btn("🌐 Display Language", "set:language")],
        [btn("🎯 Daily Goal", "set:goal")],
        [btn("🔔 Alert Subjects (AI Quota)", "alert_subjects")],
        [btn("⬅️ Back", "home")]
    ])
    await update.callback_query.edit_message_text(text, reply_markup=kb, parse_mode="HTML")


async def show_rap(update, context):
    await update.callback_query.edit_message_text(
        "🎤 *RAP CREATIVE CENTER*\n\n"
        "Styles: Boom Bap • Freestyle • Storytelling • Melodic Rap\n"
        "ឧបករណ៍: Android + Computer\n\nជ្រើសរើសផ្នែកដែលអ្នកចង់ហ្វឹកហាត់៖",
        reply_markup=rap_keyboard(), parse_mode="Markdown"
    )


async def show_creator(update, context):
    kb = InlineKeyboardMarkup([
        [btn("🎯 Content Ideas", "creator:ideas")],
        [btn("🎬 Short Video Script", "creator:script")],
        [btn("✍️ Caption & Hashtags", "creator:caption")],
        [btn("⬅️ Back", "home")]
    ])
    await update.callback_query.edit_message_text(
        "🎬 *CREATOR ASSISTANT*\n\nបម្លែងចំណេះដឹងដែលអ្នករៀនទៅជា Content។\nAI ត្រូវរក្សាភាពត្រឹមត្រូវ និងមិនប្រឌិតព័ត៌មាន។",
        reply_markup=kb, parse_mode="Markdown"
    )


# ----------------------------- CALLBACKS --------------------------------

# ------------------------------- ANNOUNCEMENTS -------------------------------
# Write an announcement in the bot -> preview -> send to the Group's "Announcements" topic (optionally pinned).

def _ann_history():
    try:
        return json.loads(setting("ann_history", "") or "[]")
    except Exception:
        return []


def _ann_target_text():
    forum = get_forum_chat_id()
    topic = get_topic_id("announcements")
    if not forum:
        return "⚠️ មិនទាន់ភ្ជាប់ Group (ផ្ញើសារណាមួយក្នុង Forum Group ដើម្បីភ្ជាប់)"
    if not topic:
        return "⚠️ មិនទាន់មាន Topic Announcements → នឹងផ្ញើក្នុង General (បង្កើត Topic ឈ្មោះ Announcements ឬប្រើ /topic set)"
    return f"✅ ផ្ញើទៅ Topic Announcements (#{topic})"


def _ann_menu():
    hist = _ann_history()
    last = ("\nប្រកាសចុងក្រោយ: " + hist[-1]["t"][:16].replace("T", " ") + " — " + hist[-1]["text"][:60]) if hist else ""
    text = ("📢 ANNOUNCEMENTS\n\nសរសេរសេចក្តីប្រកាស ហើយផ្ញើទៅ Group Topic ភ្លាមៗ។\n\n"
            + _ann_target_text() + last)
    kb = InlineKeyboardMarkup([
        [btn("✍️ សរសេរ Announcement ថ្មី", "ann:new")],
        [btn("📜 ប្រវត្តិ", "ann:hist")],
        [btn("⬅️ Back", "home")],
    ])
    return text, kb


async def announcement_callbacks(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    if data == "announcements" or data == "ann:menu":
        clear_state(uid)
        text, kb = _ann_menu()
        return await q.edit_message_text(text, reply_markup=kb)

    if data == "ann:new":
        set_state(uid, "announce_text", {})
        return await q.edit_message_text(
            "✍️ សូមវាយសេចក្តីប្រកាស ហើយផ្ញើមក (អតិបរមា ~3500 តួអក្សរ)។\nផ្ញើ /cancel ដើម្បីបោះបង់។",
            reply_markup=InlineKeyboardMarkup([[btn("⬅️ Back", "announcements")]]))

    if data == "ann:hist":
        hist = _ann_history()[-10:]
        if not hist:
            body = "មិនទាន់មានប្រកាសទេ។"
        else:
            body = "\n\n".join(f"🗓 {h['t'][:16].replace('T', ' ')}\n{h['text'][:150]}" for h in reversed(hist))
        return await q.edit_message_text("📜 ប្រវត្តិប្រកាស (10 ចុងក្រោយ)\n\n" + body,
                                         reply_markup=InlineKeyboardMarkup([[btn("⬅️ Back", "announcements")]]))

    if data in ("ann:send", "ann:sendpin"):
        state, sd = get_state(uid)
        text = (sd or {}).get("text", "") if state == "announce_draft" else ""
        if not text:
            return await q.edit_message_text("រកមិនឃើញសេចក្តីប្រកាសទេ។ សូមសរសេរថ្មី។",
                                             reply_markup=InlineKeyboardMarkup([[btn("✍️ សរសេរថ្មី", "ann:new")]]))
        forum = get_forum_chat_id()
        if not forum:
            return await q.edit_message_text("⚠️ មិនទាន់ភ្ជាប់ Group ទេ។ សូមផ្ញើសារណាមួយក្នុង Forum Group ជាមុន។",
                                             reply_markup=InlineKeyboardMarkup([[btn("⬅️ Back", "announcements")]]))
        topic = get_topic_id("announcements")
        try:
            sent = await context.bot.send_message(
                chat_id=forum, text="📢 ANNOUNCEMENT\n\n" + text,
                **({"message_thread_id": int(topic)} if topic else {}))
            if data == "ann:sendpin":
                try:
                    await context.bot.pin_chat_message(chat_id=forum, message_id=sent.message_id, disable_notification=False)
                except Exception:
                    log.exception("Pin announcement failed")
        except Exception as e:
            log.exception("Announcement send failed")
            return await q.edit_message_text(
                "❌ ផ្ញើមិនបាន: " + str(e)[:200] + "\n\nសូមពិនិត្យថា Bot ជា Admin ក្នុង Group។",
                reply_markup=InlineKeyboardMarkup([[btn("🔁 ព្យាយាមម្តងទៀត", data)], [btn("⬅️ Back", "announcements")]]))
        hist = _ann_history()
        hist.append({"t": now_iso(), "text": text[:500]})
        set_setting("ann_history", json.dumps(hist[-30:], ensure_ascii=False))
        save_progress("announcement", "Announcements", text[:100])
        clear_state(uid)
        return await q.edit_message_text("✅ បានផ្ញើសេចក្តីប្រកាសរួចរាល់" + (" និង Pin" if data == "ann:sendpin" else "") + "។",
                                         reply_markup=InlineKeyboardMarkup([[btn("📢 Announcements", "announcements")], [btn("🏠 Home", "home")]]))

    return await q.edit_message_text("មុខងារមិនត្រឹមត្រូវ។", reply_markup=back_keyboard("announcements"))


# ------------------------------ CLASSROOM (AI Teacher per subject) ------------------------------

def classroom_system_prompt(subject):
    if not subject:
        return None
    base = (f"You are the AI teacher of the class '{subject}' in a personal academy. Stay within this subject. "
            "Answer clearly in Khmer, keeping useful English/technical terms. Use the REFERENCE MATERIAL first when it is given. ")
    if subject in LANGUAGE_30_DAY_TOPICS:
        base += ("This is a language class: give every answer in BOTH Khmer and English (Khmer first, then English). "
                 "For each foreign word show how to read it, the Khmer meaning and the English meaning. ")
    return base


def classroom_kb(i=None):
    rows = []
    if i is not None:
        subjects = all_alert_subjects()
        subj = subjects[i]
        rows += [
            [btn("📖 មេរៀនបន្ទាប់ (មើលជាមុន)", f"tchl:{i}")],
            [btn("🗂 Library", f"lib:s:{i}"), btn("📤 Upload", f"upload:{subj}")],
        ]
    rows.append([btn("🏫 ថ្នាក់រៀនទាំងអស់", "teacher"), btn("🏠 Home", "home")])
    return InlineKeyboardMarkup(rows)


async def classroom_callbacks(update, context, data):
    q = update.callback_query
    uid = update.effective_user.id
    subjects = all_alert_subjects()

    if data == "teacher":
        clear_state(uid)
        lines = ["🏫 ថ្នាក់រៀន", f"ជ្រើសថ្នាក់ ({len(subjects)} មុខវិជ្ជា) ហើយសួរ AI Teacher បាន៖", ""]
        for _, (dept_name, dept_subjects) in DEPARTMENTS.items():
            lines.append(f"{dept_name}: " + ", ".join(dept_subjects))
        rows = [[btn("💬 សួរទូទៅ (គ្រប់មុខវិជ្ជា)", "tch:all")]]
        row = []
        for i, sub in enumerate(subjects):
            row.append(btn(sub, f"tch:{i}"))
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        rows.append([btn("⬅️ Back", "home")])
        return await q.edit_message_text("\n".join(lines)[:4000], reply_markup=InlineKeyboardMarkup(rows))

    if data == "tch:all":
        set_state(uid, "teacher", {"subject": ""})
        return await q.edit_message_text(
            "💬 ថ្នាក់រៀន: សួរទូទៅ\n\nផ្ញើសំណួរ ឬប្រធានបទ (ឬរូបភាពជាមួយ Caption ជាសំណួរ)។\n"
            "AI នឹងស្វែងរកក្នុង My Library ទាំងអស់មុនឆ្លើយ។\nផ្ញើ /cancel ដើម្បីចេញ។",
            reply_markup=classroom_kb())

    if data.startswith("tch:") or data.startswith("tchl:"):
        try:
            i = int(data.split(":")[1])
            subject = subjects[i]
        except (ValueError, IndexError):
            return await q.edit_message_text("មុខវិជ្ជាមិនត្រឹមត្រូវ។", reply_markup=classroom_kb())
        if data.startswith("tchl:"):
            await q.edit_message_text(f"📖 កំពុងរៀបចំមេរៀន {subject}...")
            try:
                text, _ = await build_lesson(subject)
            except Exception as e:
                log.exception("classroom lesson failed")
                return await q.edit_message_text("❌ បង្កើតមេរៀនមិនបាន: " + str(e)[:200], reply_markup=classroom_kb(i))
            for part in _split_message(text):
                await context.bot.send_message(chat_id=q.message.chat_id, text=part)
            return await context.bot.send_message(
                chat_id=q.message.chat_id,
                text="👆 នេះជាមេរៀនបន្ទាប់ (មើលជាមុន មិនប៉ះពាល់លំដាប់ Alert)។\nផ្ញើសំណួរបន្តបាន។",
                reply_markup=classroom_kb(i))
        set_state(uid, "teacher", {"subject": subject})
        return await q.edit_message_text(
            f"🏫 ថ្នាក់ {subject}\n\nផ្ញើសំណួរអំពី {subject} (ឬរូបភាពជាមួយ Caption ជាសំណួរ)។\n"
            "AI នឹងប្រើឯកសារក្នុង Library របស់មុខវិជ្ជានេះមុន។ សួរបន្តបានច្រើនសំណួរ។\nផ្ញើ /cancel ដើម្បីចេញ។",
            reply_markup=classroom_kb(i))


async def callbacks(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    if not is_owner(update):
        await q.answer("Owner only", show_alert=True)
        return
    await q.answer()
    data = q.data or ""

    if data == "home":
        return await show_home(update, context, edit=True)
    if data == "learning":
        return await show_learning(update, context)
    if data == "journey":
        return await show_journey(update, context)
    if data == "journey_start":
        created = start_learning_journey()
        if created:
            save_progress("journey_start", "All Languages", "Started SAGURA Learning Journey")
            return await q.edit_message_text(
                "🌸🎉 សូមអបអរសាទរ! ថ្ងៃនេះគឺជា Day 1 នៃដំណើររៀនរបស់អ្នក។\n\n"
                "SAGURA នឹងជួយអ្នករៀនជាបន្តបន្ទាប់ និងរំលឹកថ្ងៃសំខាន់ៗ។ ចាប់ផ្តើមដោយមេរៀនតូចមួយថ្ងៃនេះ! 💗",
                reply_markup=InlineKeyboardMarkup([[btn("📚 Open 30-Day Language Plan", "languageplan")], [btn("🏠 Home", "home")]])
            )
        return await q.edit_message_text("🌸 ដំណើររៀនរបស់អ្នកបានចាប់ផ្តើមរួចហើយ!", reply_markup=back_keyboard("journey"))
    if data == "languageplan":
        rows = [[btn(f"{flag} {label}", f"langlesson:{subj}")] for subj, (flag, label) in LANGUAGE_PLAN_INFO.items()]
        rows += [[btn("🌸 My Journey", "journey")], [btn("⬅️ Back", "home")]]
        lines = ["🌸 30-DAY LANGUAGE LEARNING PLAN", "\nមេរៀនមានលំដាប់ 30 ថ្ងៃ ពន្យល់ជាភាសាខ្មែរ និងអង់គ្លេស។"]
        for subject in LANGUAGE_PLAN_INFO:
            try:
                day = min(int(setting(_language_lesson_key(subject), "0") or 0) + 1, 30)
            except Exception:
                day = 1
            lines.append(f"\n{subject}: Next lesson Day {day}/30")
        return await q.edit_message_text("".join(lines), reply_markup=InlineKeyboardMarkup(rows))
    if data.startswith("langlesson:"):
        subject = data.split(":", 1)[1]
        if subject not in LANGUAGE_30_DAY_TOPICS:
            return
        return await send_language_lesson(q, subject)
    if data == "teacher" or data.startswith("tch:") or data.startswith("tchl:"):
        return await classroom_callbacks(update, context, data)
    if data == "practice":
        return await q.edit_message_text(
            "📝 *PRACTICE*\n\nសូមជ្រើសរើសមុខវិជ្ជា។ Bot នឹងបង្កើតសំណួរហ្វឹកហាត់ដោយ AI ប្រសិនបើបានកំណត់ API។",
            reply_markup=subjects_keyboard("practice"), parse_mode="Markdown"
        )
    if data == "schedule":
        return await show_schedule(update, context)
    if data == "progress":
        return await show_progress(update, context)
    if data == "library":
        return await show_library(update, context)
    if data.startswith("lib:"):
        return await library_callbacks(update, context, data)
    if data == "rap":
        return await show_rap(update, context)
    if data == "creator":
        return await show_creator(update, context)
    if data == "announcements" or data.startswith("ann:"):
        return await announcement_callbacks(update, context, data)
    if data == "settings":
        return await show_settings(update, context)

    if data.startswith("learn:"):
        dept = data.split(":", 1)[1]
        if dept not in DEPARTMENTS:
            return
        name, subjects = DEPARTMENTS[dept]
        kb = [[btn(s, f"upload:{s}")] for s in subjects]
        kb.append([btn("⬅️ Back", "learning")])
        return await q.edit_message_text(
            f"{name}\n\nជ្រើសមុខវិជ្ជា ដើម្បីបង្រៀន (វាយអត្ថបទ ឬ Upload ឯកសារ)៖",
            reply_markup=InlineKeyboardMarkup(kb)
        )

    if data.startswith("upload:"):
        subject = data.split(":", 1)[1]
        set_state(update.effective_user.id, "upload", {"subject": subject})
        return await q.edit_message_text(
            f"📤 សូមបង្រៀនមុខវិជ្ជា *{subject}*៖\n"
            "• វាយ ឬ Paste *អត្ថបទ* មកផ្ទាល់ (ផ្ញើបានច្រើនសារ) ឬ\n"
            "• ផ្ញើ PDF / TXT / MD / CSV / JSON / DOCX / XLSX\n"
            "• ឬផ្ញើ រូបភាព (សៀវភៅ, Whiteboard, Screenshot, ឯកសារ Scan) ឱ្យ AI អាន និងបង្កើតមេរៀន\n"
            "Data និងអត្ថបទក្នុង PDF នឹងត្រូវ Extract ហើយរក្សាទុកក្នុង My Library សម្រាប់ថ្នាក់រៀន (AI Teacher) និងមេរៀន។\n"
            "ផ្ញើ /done ពេលចប់ ឬ /cancel ដើម្បីបោះបង់។",
            reply_markup=back_keyboard("learning"), parse_mode="Markdown"
        )

    if data.startswith("practice:"):
        subject = data.split(":", 1)[1]
        prompt = (
            f"Create one beginner-level multiple-choice practice question for {subject}. "
            "Respond in Khmer. Format exactly: QUESTION: ...\nA) ...\nB) ...\nC) ...\nD) ...\nANSWER: A/B/C/D\nEXPLANATION: ..."
        )
        result = await ai_answer(prompt, "You are an educational quiz generator. Make accurate questions.")
        parsed = parse_quiz(result)
        if not parsed:
            return await q.edit_message_text(
                "AI មិនទាន់អាចបង្កើត Quiz តាម Format បាន។ សូមសាកម្ដងទៀត ឬកំណត់ AI API។\n\n" + result[:2500],
                reply_markup=back_keyboard()
            )
        set_state(update.effective_user.id, "quiz", {"subject": subject, **parsed})
        quiz_kb = InlineKeyboardMarkup([[btn(f"{x}) {parsed['options'][x]}", f"answer:{x}") ] for x in "ABCD"] + [[btn("⬅️ Cancel", "home")]])
        return await q.edit_message_text(f"📝 *{subject}*\n\n{parsed['question']}", reply_markup=quiz_kb, parse_mode="Markdown")

    if data == "rapwriting":
        return await q.edit_message_text("✍️ *RAP WRITING STUDIO*\nជ្រើសរើសជំនាញ៖", reply_markup=rap_writing_keyboard(), parse_mode="Markdown")
    if data == "production":
        kb = InlineKeyboardMarkup([
            [btn("📱 BandLab — Android & Web", "prod:bandlab")],
            [btn("💻 REAPER — Computer", "prod:reaper")],
            [btn("🎛 Ableton Live — Computer", "prod:ableton")],
            [btn("🎓 Production Lessons", "raptool:production")],
            [btn("⬅️ Back", "rap")]
        ])
        return await q.edit_message_text("🎧 *MUSIC PRODUCTION*\nរៀន Beat, BPM, Recording, Editing, Mixing និង Mastering។", reply_markup=kb, parse_mode="Markdown")
    if data == "rapacademy":
        return await q.edit_message_text(
            "🎓 *RAP ACADEMY — 12 MONTH ROADMAP*\n\n"
            "Months 1–3: Rhyme, Bars, Boom Bap, Basic Recording\n"
            "Months 4–6: Freestyle, Flow, Punchlines\n"
            "Months 7–9: Storytelling, Melodic Rap, Mixing\n"
            "Months 10–12: Artist Development, Original Songs\n\n"
            "សូមប្រើ Rap Writing និង Production ដើម្បីហ្វឹកហាត់ជាប្រចាំ។",
            reply_markup=back_keyboard("rap"), parse_mode="Markdown"
        )
    if data == "rapprojects":
        return await list_rap_projects(update, context)
    if data.startswith("raptool:"):
        tool = data.split(":", 1)[1]
        prompts = {
            "idea": "Help me generate 5 original rap song ideas with a clear theme, emotion and possible story. Khmer language.",
            "rhyme": "Teach me to build a 4-bar rap using a rhyme scheme. Give a short exercise; coach me, do not write the whole verse for me.",
            "punchline": "Teach punchline and wordplay techniques with original short examples and an exercise.",
            "flow": "Teach rap flow and rhythm. Explain syllable placement and give a simple practice drill.",
            "hook": "Teach how to write a memorable rap hook and verse. Give a framework and exercise.",
            "analyze": "Ask me to paste my lyrics, then analyze rhyme, flow, punchline, storytelling, originality and naturalness. Give constructive feedback.",
            "freestyle": "Give me a freestyle challenge: a topic, 5 required words, and a 60-second challenge.",
            "production": "Teach the basics of beat selection, BPM, recording, vocal editing, mixing and mastering in a beginner-friendly sequence."
        }
        set_state(update.effective_user.id, "raptool", {"tool": tool, "prompt": prompts.get(tool, prompts["idea"])})
        return await q.edit_message_text(
            "🎤 សូមផ្ញើ Lyrics ឬប្រធានបទ/ចម្លើយរបស់អ្នក។\n"
            "AI នឹងធ្វើជា Coach និងផ្ដល់ Feedback មិនមែនសរសេរជំនួសទាំងអស់ទេ។\n\nផ្ញើ /cancel ដើម្បីបោះបង់។",
            reply_markup=back_keyboard("rapwriting")
        )
    if data.startswith("prod:"):
        tool = data.split(":", 1)[1]
        urls = {"bandlab": "https://www.bandlab.com/", "reaper": "https://www.reaper.fm/", "ableton": "https://www.ableton.com/"}
        names = {"bandlab": "BandLab", "reaper": "REAPER", "ableton": "Ableton Live"}
        return await q.edit_message_text(
            f"{names[tool]}: {urls[tool]}\n\nBot អាចបើកតំណ និងបង្រៀនអ្នក ប៉ុន្តែមិនអាចបញ្ជាកម្មវិធី DAW ពីក្នុង Telegram បានទេ។",
            reply_markup=back_keyboard("rap")
        )

    if data.startswith("creator:"):
        kind = data.split(":", 1)[1]
        prompts = {
            "ideas": "Generate 10 educational and personal learning journey content ideas based on my learning goals. Do not invent facts.",
            "script": "Create a clear 30-60 second short video script in Khmer with hook, main points, example and ending. Do not invent facts.",
            "caption": "Create a concise Khmer social media caption and relevant hashtags based on the content I provide. Do not invent facts."
        }
        set_state(update.effective_user.id, "creator", {"kind": kind, "prompt": prompts[kind]})
        return await q.edit_message_text("🎬 សូមផ្ញើប្រធានបទ ឬចំណេះដឹងដែលអ្នកចង់បម្លែងទៅជា Content។", reply_markup=back_keyboard("creator"))

    if data.startswith("doc:"):
        doc_id = int(data.split(":")[1])
        with db() as c:
            r = c.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not r:
            return await q.edit_message_text("រកមិនឃើញឯកសារ។", reply_markup=back_keyboard("library"))
        text = (r["extracted_text"] or "")[:3500]
        kind = _doc_kind(r["mime_type"], r["local_path"])
        subs = _library_subject_list()
        back = f"lib:k:{subs.index(r['subject'])}:{kind}" if r["subject"] in subs else "library"
        rows = [[btn("🤖 Ask AI about this file", f"askdoc:{doc_id}")]]
        if kind == "img":
            rows.append([btn("🖼 មើលរូបភាព", f"docget:{doc_id}")])
        elif kind == "file":
            rows.append([btn("📥 ទាញយកឯកសារ", f"docget:{doc_id}")])
        rows.append([btn("⬅️ Back", back)])
        return await q.edit_message_text(
            f"{LIB_KINDS[kind]} • {r['name']}\nSubject: {r['subject']}\n\n{text or 'មិនមានអត្ថបទអាចបង្ហាញបាន។'}",
            reply_markup=InlineKeyboardMarkup(rows)
        )
    if data.startswith("docget:"):
        doc_id = int(data.split(":")[1])
        with db() as c:
            r = c.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not r:
            return await q.edit_message_text("រកមិនឃើញឯកសារ។", reply_markup=back_keyboard("library"))
        kind = _doc_kind(r["mime_type"], r["local_path"])
        chat_id = q.message.chat_id
        path = Path(r["local_path"] or "")
        try:
            if path.is_file():
                with open(path, "rb") as fh:
                    if kind == "img":
                        await context.bot.send_photo(chat_id=chat_id, photo=fh)
                    else:
                        await context.bot.send_document(chat_id=chat_id, document=fh, filename=path.name)
            elif r["telegram_file_id"]:
                try:
                    if kind == "img":
                        await context.bot.send_photo(chat_id=chat_id, photo=r["telegram_file_id"])
                    else:
                        await context.bot.send_document(chat_id=chat_id, document=r["telegram_file_id"])
                except Exception:
                    await context.bot.send_document(chat_id=chat_id, document=r["telegram_file_id"])
            else:
                await context.bot.send_message(chat_id=chat_id, text="⚠️ ឯកសារដើមលែងមានហើយ (មានតែអត្ថបទដែលបាន Extract)។")
        except Exception as e:
            log.exception("docget failed")
            await context.bot.send_message(chat_id=chat_id, text="❌ ផ្ញើមិនបាន: " + str(e)[:200])
        return
    if data.startswith("askdoc:"):
        doc_id = int(data.split(":")[1])
        with db() as c:
            r = c.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
        if not r:
            return await q.edit_message_text("រកមិនឃើញឯកសារ។", reply_markup=back_keyboard("library"))
        set_state(update.effective_user.id, "askdoc", {"doc_id": doc_id})
        return await q.edit_message_text(f"សូមសួរសំណួរអំពីឯកសារ *{r['name']}*។", reply_markup=back_keyboard("library"), parse_mode="Markdown")

    if data == "schedule_add":
        set_state(update.effective_user.id, "schedule_add_title")
        return await q.edit_message_text("សូមផ្ញើឈ្មោះ Reminder (ឧ. Study English)។", reply_markup=back_keyboard("schedule"))
    if data == "schedule_toggle":
        set_state(update.effective_user.id, "schedule_toggle")
        return await q.edit_message_text("ផ្ញើលេខ ID របស់ Reminder ដើម្បី Pause/Resume។", reply_markup=back_keyboard("schedule"))
    if data == "schedule_delete":
        set_state(update.effective_user.id, "schedule_delete")
        return await q.edit_message_text("ផ្ញើលេខ ID របស់ Reminder ដើម្បីលុប។", reply_markup=back_keyboard("schedule"))

    if data == "plan" or data.startswith("plan:"):
        return await plan_callbacks(update, context, data)

    if data in ("style", "style_sakura") or data.startswith("sty:"):
        return await style_callbacks(update, context, data)

    if data == "alert_subjects":
        return await show_alert_subjects(q)

    if data.startswith("alert_toggle:"):
        try:
            index = int(data.split(":", 1)[1])
            subjects = all_alert_subjects()
            subject = subjects[index]
        except (ValueError, IndexError):
            return await q.answer("មុខវិជ្ជាមិនត្រឹមត្រូវ", show_alert=True)
        selected = selected_alert_subjects()
        if subject in selected:
            selected.remove(subject)
        else:
            selected.add(subject)
        save_alert_subjects(selected)
        return await show_alert_subjects(q)

    if data == "alert_all":
        save_alert_subjects(all_alert_subjects())
        return await show_alert_subjects(q)

    if data == "alert_none":
        save_alert_subjects([])
        return await show_alert_subjects(q)

    if data.startswith("set:"):
        key = data.split(":", 1)[1]
        set_state(update.effective_user.id, "setting", {"key": key})
        prompts = {
            "title": "សូមផ្ញើ Dashboard Title ថ្មី៖",
            "welcome": "សូមផ្ញើ Welcome Message ថ្មី៖",
            "language": "ផ្ញើ km ឬ en៖",
            "goal": "ផ្ញើ Daily Goal ជាចំនួននាទី៖"
        }
        return await q.edit_message_text(prompts.get(key, "ផ្ញើតម្លៃថ្មី៖"), reply_markup=back_keyboard("settings"))

    if data.startswith("answer:"):
        state, d = get_state(update.effective_user.id)
        if state != "quiz":
            return await q.edit_message_text("Quiz ផុតកំណត់។", reply_markup=back_keyboard())
        choice = data.split(":")[1]
        correct = d.get("answer", "A").upper()
        ok = choice == correct
        explanation = d.get("explanation", "")
        with db() as c:
            c.execute(
                "INSERT INTO quiz_results(subject,question,user_answer,correct_answer,is_correct,created_at) VALUES(?,?,?,?,?,?)",
                (d.get("subject","General"), d.get("question",""), choice, correct, int(ok), now_iso())
            )
        save_progress("practice", d.get("subject", "General"), f"Answer {choice}; correct {correct}", 1 if ok else 0)
        clear_state(update.effective_user.id)
        result = "✅ ត្រឹមត្រូវ!" if ok else f"❌ មិនទាន់ត្រឹមត្រូវ។ ចម្លើយគឺ {correct}។"
        return await q.edit_message_text(f"{result}\n\n{explanation}", reply_markup=back_keyboard())

    # Fallback for unrecognized callback
    await q.edit_message_text("មុខងារនេះមិនទាន់មាន។", reply_markup=back_keyboard())


def parse_quiz(text):
    lines = [x.strip() for x in text.splitlines() if x.strip()]
    q = next((x.split(":",1)[1].strip() for x in lines if x.upper().startswith("QUESTION:")), None)
    ans = next((x.split(":",1)[1].strip().upper()[0] for x in lines if x.upper().startswith("ANSWER:") and len(x.split(":",1)[1].strip()) > 0), None)
    exp = next((x.split(":",1)[1].strip() for x in lines if x.upper().startswith("EXPLANATION:")), "")
    opts = {}
    for line in lines:
        m = re.match(r"([ABCD])[\).:]\s*(.+)", line, re.I)
        if m:
            opts[m.group(1).upper()] = m.group(2).strip()
    if q and ans and ans in "ABCD" and len(opts) == 4:
        return {"question": q, "answer": ans, "explanation": exp, "options": opts}
    return None


# ----------------------------- MESSAGE HANDLER -------------------------

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        return await deny(update)
    user_id = update.effective_user.id
    text = (update.effective_message.text or "").strip()
    if text == "/cancel":
        clear_state(user_id)
        return await update.effective_message.reply_text("បានបោះបង់។", reply_markup=main_keyboard())

    state, data = get_state(user_id)
    if not state:
        return await update.effective_message.reply_text("សូមជ្រើសរើសមុខងារពី Dashboard។", reply_markup=main_keyboard())

    if state == "announce_text":
        if len(text) < 3:
            return await update.effective_message.reply_text("អត្ថបទខ្លីពេក។ សូមសរសេរសេចក្តីប្រកាស។")
        if len(text) > 3500:
            return await update.effective_message.reply_text("វែងពេក (អតិបរមា 3500 តួអក្សរ)។ សូមកាត់បន្ថយ។")
        set_state(user_id, "announce_draft", {"text": text})
        return await update.effective_message.reply_text(
            "👁 គំរូ៖\n\n📢 ANNOUNCEMENT\n\n" + text + "\n\n" + _ann_target_text(),
            reply_markup=InlineKeyboardMarkup([
                [btn("📤 ផ្ញើ", "ann:send"), btn("📤📌 ផ្ញើ + Pin", "ann:sendpin")],
                [btn("✏️ សរសេរថ្មី", "ann:new"), btn("❌ បោះបង់", "announcements")],
            ]))

    if state == "upload":
        subject = data.get("subject", "General")
        if len(text) < 5:
            return await update.effective_message.reply_text("អត្ថបទខ្លីពេក។ សូមផ្ញើមេរៀនឱ្យបានច្រើនជាងនេះ។")
        doc_id, name, chars = save_text_document(text, subject)
        save_progress("lesson", subject, f"Taught text: {name}")
        return await update.effective_message.reply_text(
            f"✅ បានរក្សាទុកមេរៀន ({subject})\nID: {doc_id} • {chars} តួអក្សរ\n\n"
            "បន្តផ្ញើអត្ថបទ ឬឯកសារបន្ថែមបាន។ ផ្ញើ /done ពេលចប់។"
        )

    if state == "teacher":
        subject = (data or {}).get("subject", "") or ""
        await update.effective_message.reply_text(f"🏫 {subject or 'ថ្នាក់រៀន'}: កំពុងរៀបចំចម្លើយ...")
        ctx = await asyncio.to_thread(find_relevant_context, text, 3, subject or None)
        answer = await ai_answer(text, system_prompt=classroom_system_prompt(subject), context=ctx)
        save_progress("lesson", subject or "General", text[:200])
        try:
            idx = all_alert_subjects().index(subject) if subject else None
        except ValueError:
            idx = None
        return await update.effective_message.reply_text(
            answer[:4000] + "\n\n— សួរបន្តបាន ឬចុចប៊ូតុងខាងក្រោម។", reply_markup=classroom_kb(idx))

    if state == "askdoc":
        doc_id = data.get("doc_id")
        with db() as c:
            r = c.execute("SELECT name,subject,extracted_text FROM documents WHERE id=?", (doc_id,)).fetchone()
        ctx = (r["extracted_text"] or "") if r else ""
        await update.effective_message.reply_text("កំពុងស្វែងរកចម្លើយក្នុងឯកសារ...")
        answer = await ai_answer(text, context=ctx)
        save_progress("lesson", r["subject"] if r else "General", f"Question about {r['name'] if r else 'document'}")
        clear_state(user_id)
        return await update.effective_message.reply_text(answer[:4000], reply_markup=main_keyboard())

    if state in ("raptool", "creator"):
        prompt = data.get("prompt", "")
        await update.effective_message.reply_text("កំពុងរៀបចំ...")
        system = (
            "You are a patient rap writing coach. Teach techniques, analyze the user's own lyrics, "
            "and preserve the user's voice. Explain in Khmer with English technical terms."
            if state == "raptool" else
            "You are a factual content creation assistant. Create useful Khmer content from the user's supplied topic. Never fabricate facts."
        )
        answer = await ai_answer(prompt + "\n\nUser input:\n" + text, system_prompt=system)
        if state == "raptool":
            save_progress("practice", "Rap & Songwriting", data.get("tool", "rap"))
        else:
            with db() as c:
                c.execute(
                    "INSERT INTO creator_projects(title,content_type,content,created_at) VALUES(?,?,?,?)",
                    (text[:80], data.get("kind","content"), answer, now_iso())
                )
        clear_state(user_id)
        return await update.effective_message.reply_text(answer[:4000], reply_markup=main_keyboard())

    if state == "plan_times":
        return await plan_text_input(update, data)

    if state == "style_text":
        return await style_text_input(update, data)

    if state == "setting":
        key = data.get("key")
        mapping = {"title":"dashboard_title", "welcome":"welcome_message", "language":"display_language", "goal":"daily_goal_minutes"}
        if key == "language" and text.lower() not in ("km", "en"):
            return await update.effective_message.reply_text("សូមប្រើ km ឬ en។")
        if key == "goal":
            if not text.isdigit() or not 5 <= int(text) <= 1440:
                return await update.effective_message.reply_text("សូមបញ្ចូលចំនួននាទីពី 5 ដល់ 1440។")
        if key in mapping:
            set_setting(mapping[key], text[:500])
        clear_state(user_id)
        return await update.effective_message.reply_text("✅ បានរក្សាទុកការកំណត់។", reply_markup=main_keyboard())

    if state == "schedule_add_title":
        set_state(user_id, "schedule_add_subject", {"title": text[:100]})
        return await update.effective_message.reply_text("សូមផ្ញើ Subject ឬមុខវិជ្ជា (ឧ. English)៖")
    if state == "schedule_add_subject":
        data["subject"] = text[:80]
        set_state(user_id, "schedule_add_time", data)
        return await update.effective_message.reply_text("សូមផ្ញើម៉ោង HH:MM តាមម៉ោងកម្ពុជា (ឧ. 19:00)៖")
    if state == "schedule_add_time":
        if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", text):
            return await update.effective_message.reply_text("ទម្រង់ម៉ោងមិនត្រឹមត្រូវទេ។ ឧ. 19:00")
        data["time"] = text
        set_state(user_id, "schedule_add_days", data)
        return await update.effective_message.reply_text("សូមផ្ញើថ្ងៃ៖ daily ឬ Mon,Tue,Wed,Thu,Fri,Sat,Sun")
    if state == "schedule_add_days":
        days = text.lower().replace(" ", "")
        valid = {"mon","tue","wed","thu","fri","sat","sun"}
        if days != "daily" and not set(days.split(",")).issubset(valid):
            return await update.effective_message.reply_text("ថ្ងៃមិនត្រឹមត្រូវ។ ប្រើ daily ឬ Mon,Tue,Wed...")
        with db() as c:
            c.execute(
                "INSERT INTO schedules(title,subject,time_hhmm,days,topic_key,active) VALUES(?,?,?,?,?,1)",
                (data["title"], data["subject"], data["time"], days, topic_for_subject(data["subject"]))
            )
        clear_state(user_id)
        return await update.effective_message.reply_text("✅ បានបង្កើត Reminder។", reply_markup=main_keyboard())
    if state in ("schedule_toggle", "schedule_delete"):
        if not text.isdigit():
            return await update.effective_message.reply_text("សូមផ្ញើ ID ជាលេខ។")
        sid = int(text)
        with db() as c:
            row = c.execute("SELECT active FROM schedules WHERE id=?", (sid,)).fetchone()
            if not row:
                return await update.effective_message.reply_text("រកមិនឃើញ Reminder ID នេះ។")
            if state == "schedule_toggle":
                c.execute("UPDATE schedules SET active=? WHERE id=?", (0 if row["active"] else 1, sid))
                msg = "បានប្ដូរស្ថានភាព Reminder។"
            else:
                c.execute("DELETE FROM schedules WHERE id=?", (sid,))
                msg = "បានលុប Reminder។"
        clear_state(user_id)
        return await update.effective_message.reply_text("✅ " + msg, reply_markup=main_keyboard())

    clear_state(user_id)
    await update.effective_message.reply_text("ស្ថានភាពមិនស្គាល់។ សូមចាប់ផ្ដើមម្ដងទៀត។", reply_markup=main_keyboard())


async def done_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        return await deny(update)
    state, _ = get_state(update.effective_user.id)
    clear_state(update.effective_user.id)
    msg = "✅ បានបញ្ចប់ការបង្រៀន។" if state == "upload" else "បានបោះបង់។"
    await update.effective_message.reply_text(msg, reply_markup=main_keyboard())


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_owner(update):
        return await deny(update)
    _doc = update.effective_message.document
    if _doc and (_doc.mime_type or "").startswith("image/"):
        return await handle_image_message(update, context, _doc.file_id, _doc.mime_type, _doc.file_size, False)
    state, data = get_state(update.effective_user.id)
    if state != "upload":
        return await update.effective_message.reply_text("សូមចូល Learning → ជ្រើសមុខវិជ្ជា → Upload Document ជាមុន។")
    try:
        result = await save_telegram_document(update.effective_message, data.get("subject", "General"))
        if not result:
            return
        doc_id, name, chars = result
        save_progress("lesson", data.get("subject", "General"), f"Uploaded {name}")
        await update.effective_message.reply_text(
            f"✅ បានរក្សាទុកឯកសារ!\n\nID: {doc_id}\nName: {name}\nExtracted characters: {chars}\n"
            "Storage: Local copy + Telegram File ID\n\nបន្តផ្ញើ Data ឬ PDF/ឯកសារបន្ថែមបាន។ ផ្ញើ /done ពេលចប់។"
        )
    except Exception as e:
        log.exception("Document upload failed")
        await update.effective_message.reply_text("មិនអាចរក្សាទុកឯកសារបាន៖ " + str(e)[:500])


# ----------------------------- SCHEDULER --------------------------------

DAYS_MAP = {"mon":0,"tue":1,"wed":2,"thu":3,"fri":4,"sat":5,"sun":6}


# ------------------------- AUTO LESSON (ALERT) ---------------------------
# Every class Alert now carries a lesson automatically.
# Source order: Gemini AI (if key set) -> your uploaded library documents -> built-in lessons.
# Each class remembers which lesson it reached, so the next Alert gives the NEXT lesson.

LESSON_BANK = {
    "French": [
        ("Bonjour — Greetings", "• Bonjour = សួស្ដី / Hello\n• Merci = អរគុណ / Thank you\n• Au revoir = លាហើយ / Goodbye\n• Je m'appelle ... = ខ្ញុំឈ្មោះ ... / My name is ...", "ណែនាំខ្លួនឯង 1 ប្រយោគ / Introduce yourself in 1 sentence."),
        ("Numbers 1-5", "• un = 1 • deux = 2 • trois = 3\n• quatre = 4 • cinq = 5\nខ្មែរ: រាប់ 1-5 / English: count 1-5", "រាប់ 1-5 ឱ្យលឺៗ / Count 1-5 aloud."),
    ],
    "German": [
        ("Hallo — Greetings", "• Hallo = សួស្ដី / Hello\n• Danke = អរគុណ / Thank you\n• Tschüss = លាហើយ / Bye\n• Ich heiße ... = ខ្ញុំឈ្មោះ ... / My name is ...", "ណែនាំខ្លួនឯង 1 ប្រយោគ / Introduce yourself in 1 sentence."),
        ("Numbers 1-5", "• eins = 1 • zwei = 2 • drei = 3\n• vier = 4 • fünf = 5", "រាប់ 1-5 ឱ្យលឺៗ / Count 1-5 aloud."),
    ],
    "Indonesian": [
        ("Halo — Greetings", "• Halo = សួស្ដី / Hello\n• Terima kasih = អរគុណ / Thank you\n• Sampai jumpa = ជួបគ្នាម្តងទៀត / See you\n• Nama saya ... = ខ្ញុំឈ្មោះ ... / My name is ...", "ណែនាំខ្លួនឯង 1 ប្រយោគ / Introduce yourself in 1 sentence."),
        ("Numbers 1-5", "• satu = 1 • dua = 2 • tiga = 3\n• empat = 4 • lima = 5", "រាប់ 1-5 ឱ្យលឺៗ / Count 1-5 aloud."),
    ],
    "Malay": [
        ("Helo — Greetings", "• Helo / Hai = សួស្ដី / Hello\n• Terima kasih = អរគុណ / Thank you\n• Jumpa lagi = ជួបគ្នាម្តងទៀត / See you again\n• Nama saya ... = ខ្ញុំឈ្មោះ ... / My name is ...", "ណែនាំខ្លួនឯង 1 ប្រយោគ / Introduce yourself in 1 sentence."),
        ("Numbers 1-5", "• satu = 1 • dua = 2 • tiga = 3\n• empat = 4 • lima = 5", "រាប់ 1-5 ឱ្យលឺៗ / Count 1-5 aloud."),
    ],
    "Vietnamese": [
        ("Xin chào — Greetings", "• Xin chào = សួស្ដី / Hello\n• Cảm ơn = អរគុណ / Thank you\n• Tạm biệt = លាហើយ / Goodbye\n• Tôi tên là ... = ខ្ញុំឈ្មោះ ... / My name is ...", "ណែនាំខ្លួនឯង 1 ប្រយោគ / Introduce yourself in 1 sentence."),
        ("Numbers 1-5", "• một = 1 • hai = 2 • ba = 3\n• bốn = 4 • năm = 5", "រាប់ 1-5 ឱ្យលឺៗ / Count 1-5 aloud."),
    ],
    "Taiwanese Mandarin": [
        ("你好 — Greetings", "• 你好 (nǐ hǎo, ㄋㄧˇ ㄏㄠˇ) = សួស្ដី / Hello\n• 謝謝 (xièxie, ㄒㄧㄝˋ ˙ㄒㄧㄝ) = អរគុណ / Thank you\n• 再見 (zàijiàn, ㄗㄞˋ ㄐㄧㄢˋ) = លាហើយ / Goodbye\n• 我叫 ... (wǒ jiào, ㄨㄛˇ ㄐㄧㄠˋ) = ខ្ញុំឈ្មោះ ... / My name is ...", "ណែនាំខ្លួនឯង 1 ប្រយោគ / Introduce yourself in 1 sentence."),
        ("Numbers 1-5", "• 一 yī ㄧ • 二 èr ㄦˋ • 三 sān ㄙㄢ\n• 四 sì ㄙˋ • 五 wǔ ㄨˇ", "រាប់ 1-5 ជាភាសាចិន / Count 1-5 in Mandarin."),
    ],
    "Code": [
        ("Variables", "• អថេរ = កន្លែងរក្សាទុកតម្លៃ\n• name = \"Dara\"\n• age = 20\n• print(name, age)\nឈ្មោះអថេរ៖ ប្រើអក្សរតូច និង _ ឧ. total_price", "បង្កើតអថេរ 3 (ឈ្មោះ អាយុ ទីក្រុង) ហើយ print វា។"),
        ("if / else", "• age = 18\n• if age >= 18:\n•     print(\"Adult\")\n• else:\n•     print(\"Minor\")\nកុំភ្លេច : និងចន្លោះ 4 ដកឃ្លា។", "សរសេរកូដពិនិត្យថាលេខមួយវិជ្ជមាន ឬអវិជ្ជមាន។"),
        ("for loop", "• for i in range(1, 6):\n•     print(i)\nលទ្ធផល៖ 1 2 3 4 5\nrange(1, 6) រាប់ពី 1 ដល់ 5។", "print តារាងគុណ 2 ពី 1 ដល់ 10។"),
        ("Functions", "• def add(a, b):\n•     return a + b\n• print(add(2, 3))  # 5\nFunction = ក្រុមកូដដែលហៅប្រើឡើងវិញបាន។", "សរសេរ function ដែលគណនាក្រឡាផ្ទៃចតុកោណ។"),
    ],
    "English": [
        ("Present Simple", "ប្រើសម្រាប់ទម្លាប់ និងការពិត។\n• I work every day.\n• She works every day. (he/she/it + s)\n• Do you work here? / He doesn't work here.", "សរសេរ 3 ប្រយោគអំពីទម្លាប់ប្រចាំថ្ងៃរបស់អ្នក។"),
        ("Present Continuous", "ប្រើសម្រាប់សកម្មភាពកំពុងធ្វើឥឡូវនេះ។\n• រូបមន្ត: am/is/are + V-ing\n• I am studying English now.\n• They are not sleeping.", "ពណ៌នា 3 សកម្មភាពដែលអ្នកកំពុងធ្វើ។"),
        ("Polite Requests", "ប្រើពេលសុំជំនួយដោយសុភាព។\n• Could you help me, please?\n• Can I ask a question?\n• Would you mind closing the door?", "សរសេរ 3 សំណើសុភាពសម្រាប់ការងារ ឬហាង។"),
    ],
    "Korean": [
        ("សួស្ដី និងអរគុណ", "• 안녕하세요 (annyeonghaseyo) = សួស្ដី\n• 감사합니다 (gamsahamnida) = អរគុណ\n• 죄송합니다 (joesonghamnida) = សុំទោស", "និយាយ 3 ឃ្លានេះ 5 ដង ឱ្យលឺៗ។"),
        ("Hangul — ស្រៈមូលដ្ឋាន", "• ㅏ = a • ㅓ = eo • ㅗ = o\n• ㅜ = u • ㅡ = eu • ㅣ = i\nបន្ថែមព្យញ្ជនៈ ㄱ(g) ㄴ(n) ㅁ(m) → 가 나 마", "សរសេរ 가 나 다 라 마 ម្ដង។"),
        ("ណែនាំខ្លួន", "• 저는 [ឈ្មោះ]입니다 = ខ្ញុំឈ្មោះ...\n• 저는 캄보디아 사람입니다 = ខ្ញុំជាជនជាតិខ្មែរ\n• 만나서 반갑습니다 = រីករាយដែលបានជួប", "ណែនាំខ្លួនឯងជាភាសាកូរ៉េ 3 ប្រយោគ។"),
    ],
    "Chinese": [
        ("សួស្ដី និងអរគុណ", "• 你好 (nǐ hǎo) = សួស្ដី\n• 谢谢 (xièxie) = អរគុណ\n• 再见 (zàijiàn) = លាហើយ", "និយាយ 3 ឃ្លានេះ 5 ដង។"),
        ("Tones 4", "• mā (1) • má (2) • mǎ (3) • mà (4)\nសម្លេងផ្សេងគ្នា = អត្ថន័យផ្សេងគ្នា។", "អានតាម 4 សម្លេងនេះ ដោយប្រើដៃគូសតាមសម្លេង។"),
        ("លេខ 1-10", "一 yī, 二 èr, 三 sān, 四 sì, 五 wǔ,\n六 liù, 七 qī, 八 bā, 九 jiǔ, 十 shí", "រាប់ 1-10 ជាភាសាចិន ដោយមិនមើលសៀវភៅ។"),
    ],
    "Japanese": [
        ("សួស្ដី និងអរគុណ", "• こんにちは (konnichiwa) = សួស្ដី\n• ありがとう (arigatō) = អរគុណ\n• すみません (sumimasen) = សុំទោស", "និយាយ 3 ឃ្លានេះ 5 ដង។"),
        ("Hiragana ស្រៈ", "あ a • い i • う u • え e • お o\nបន្ថែម k: か ka, き ki, く ku, け ke, こ ko", "សរសេរ あいうえお 3 ដង។"),
        ("ណែនាំខ្លួន", "• はじめまして = រីករាយដែលបានជួប\n• わたしは [ឈ្មោះ] です = ខ្ញុំឈ្មោះ...\n• よろしくおねがいします = សូមមេត្តាជួយ", "ណែនាំខ្លួនជាភាសាជប៉ុន 3 ប្រយោគ។"),
    ],
    "Computer Basics": [
        ("Hardware vs Software", "• Hardware = ផ្នែករឹង (CPU, RAM, Storage)\n• Software = កម្មវិធី (Windows, Chrome, Word)\n• RAM = អង្គចងចាំបណ្ដោះអាសន្ន, Storage = ទុកទិន្នន័យអចិន្ត្រៃយ៍", "រាយ Hardware 3 និង Software 3 នៅលើឧបករណ៍អ្នក។"),
        ("Files & Shortcuts", "• Ctrl+C = Copy • Ctrl+V = Paste\n• Ctrl+X = Cut • Ctrl+Z = Undo • Ctrl+S = Save\nដាក់ឈ្មោះឯកសារឱ្យច្បាស់ និងរៀបជា Folder។", "បង្កើត Folder ថ្មី ហើយរៀបឯកសារ 5 ចូល។"),
        ("សុវត្ថិភាពអនឡាញ", "• ប្រើ Password វែង និងមិនដូចគ្នាគ្រប់គណនី\n• បើក 2FA\n• កុំចុច Link ចម្លែក\n• Backup ឯកសារសំខាន់ជាប្រចាំ", "បើក 2FA លើគណនីសំខាន់ 1 ថ្ងៃនេះ។"),
    ],
    "Microsoft Excel": [
        ("SUM / AVERAGE / COUNT", "• =SUM(A1:A10) បូកសរុប\n• =AVERAGE(A1:A10) មធ្យមភាគ\n• =COUNT(A1:A10) រាប់ចំនួនលេខ", "បង្កើតតារាងចំណាយ 10 ជួរ ហើយគណនាសរុប។"),
        ("IF Function", "• =IF(B2>=50,\"Pass\",\"Fail\")\nបើលក្ខខណ្ឌពិត → តម្លៃទី 1, មិនពិត → តម្លៃទី 2។", "សរសេរ IF ដើម្បីបង្ហាញ \"Pass\" ឬ \"Fail\" តាមពិន្ទុ។"),
        ("VLOOKUP / XLOOKUP", "• =VLOOKUP(តម្លៃ, តារាង, ជួរឈរ, 0)\n• =XLOOKUP(តម្លៃ, ជួរស្វែងរក, ជួរលទ្ធផល)\nXLOOKUP ងាយជាង និងមើលទៅឆ្វេងបាន។", "ស្វែងរកតម្លៃទំនិញពីឈ្មោះទំនិញដោយ XLOOKUP។"),
    ],
    "QuickBooks": [
        ("Chart of Accounts", "គណនីទាំងអស់ត្រូវបែងចែកជា Asset, Liability, Equity, Income, Expense។\nគណនីល្អ = ងាយតាមដាន និងមិនស្ទួន។", "រាយគណនី Income និង Expense សម្រាប់អាជីវកម្មរបស់អ្នក។"),
        ("Invoice & Payment", "1. បង្កើត Customer\n2. បង្កើត Invoice (ទំនិញ/សេវា, តម្លៃ)\n3. ទទួលប្រាក់ → Receive Payment\n4. តាមដាន Invoice ដែលនៅជំពាក់", "ធ្វើ Invoice សាកល្បង 1 សន្លឹក។"),
        ("Bank Reconciliation", "ប្រៀបធៀបចំណូល/ចំណាយក្នុង QuickBooks ជាមួយ Bank Statement រហូតសមតុល្យស្មើគ្នា។ ធ្វើរៀងរាល់ខែ។", "រកមើលប្រតិបត្តិការ 1 ដែលមិនទាន់ត្រូវគ្នា។"),
    ],
    "Sales": [
        ("សួរសំណួរមុនលក់", "អ្នកលក់ល្អ សួរច្រើនជាងនិយាយ។\n• តើអ្នកកំពុងមានបញ្ហាអ្វី?\n• តើអ្នកធ្លាប់សាកអ្វីមកហើយ?\n• តើលទ្ធផលអ្វីដែលអ្នកចង់បាន?", "រៀបចំសំណួរ 5 សម្រាប់អតិថិជនរបស់អ្នក។"),
        ("ដោះស្រាយការប្រឆាំង", "ជំហាន LARC: Listen (ស្ដាប់) → Acknowledge (យល់ព្រមអារម្មណ៍) → Respond (ឆ្លើយ) → Confirm (បញ្ជាក់)។\nឧ. \"ថ្លៃពេក\" → ពន្យល់តម្លៃ និងលទ្ធផល។", "សរសេរចម្លើយចំពោះ \"ថ្លៃពេក\" 1 ចម្លើយ។"),
        ("Closing & Follow-up", "• សួរឱ្យច្បាស់: \"តើចាប់ផ្ដើមថ្ងៃនេះបានទេ?\"\n• បើមិនទាន់ទិញ → កំណត់ថ្ងៃ Follow-up\n• 80% នៃការលក់កើតពី Follow-up", "កំណត់ Follow-up ជាមួយអតិថិជន 3 នាក់។"),
    ],
    "Marketing": [
        ("4Ps", "Product (ផលិតផល) • Price (តម្លៃ) • Place (កន្លែងលក់) • Promotion (ផ្សព្វផ្សាយ)។\nត្រូវសមស្របគ្នាទាំង 4។", "វិភាគអាជីវកម្មមួយតាម 4Ps។"),
        ("Target Audience", "កុំលក់ឱ្យមនុស្សគ្រប់គ្នា។ កំណត់៖ អាយុ, ទីតាំង, បញ្ហា, ចំណង់ចំណូលចិត្ត។", "សរសេរ Customer Persona 1 នាក់។"),
        ("Marketing Funnel", "Awareness (ដឹង) → Consideration (ពិចារណា) → Decision (ទិញ)។\nContent ផ្សេងគ្នាសម្រាប់ដំណាក់កាលនីមួយៗ។", "គិត Content 1 សម្រាប់ដំណាក់កាលនីមួយៗ។"),
    ],
    "Business Fundamentals": [
        ("Profit", "Revenue (ចំណូល) − Cost (ចំណាយ) = Profit (ប្រាក់ចំណេញ)។\nដឹងតម្លៃដើម មុនកំណត់តម្លៃលក់។", "គណនា Profit ផលិតផល 1 របស់អ្នក។"),
        ("Cash Flow", "ប្រាក់ចូល − ប្រាក់ចេញ ក្នុងរយៈពេលជាក់លាក់។ អាជីវកម្មអាចមានចំណេញ ប៉ុន្តែដួលព្រោះគ្មាន Cash។", "កត់ត្រាប្រាក់ចូល-ចេញ 7 ថ្ងៃ។"),
        ("Value Proposition", "ប្រយោគតែមួយ: \"ខ្ញុំជួយ [អតិថិជន] ឱ្យ [ទទួលលទ្ធផល] ដោយ [វិធីសាស្ត្រ]។\"", "សរសេរ Value Proposition របស់អ្នក។"),
    ],
    "Video Creation": [
        ("Hook 3 វិនាទីដំបូង", "អ្នកមើលសម្រេចចិត្តក្នុង 3 វិនាទី។\n• សួរសំណួរ\n• បង្ហាញលទ្ធផលមុន\n• ប្រើពាក្យប្លែកៗ", "សរសេរ Hook 3 បែប សម្រាប់វីដេអូតែមួយ។"),
        ("ពន្លឺ និងសំឡេង", "• ប្រើពន្លឺធម្មជាតិពីមុខ\n• សំឡេងសំខាន់ជាងរូបភាព: ថតកន្លែងស្ងាត់ ឬប្រើ Mic\n• ទុកកាមេរ៉ាឱ្យនឹង", "ថតវីដេអូ 15 វិនាទី ដោយពន្លឺ និងសំឡេងល្អ។"),
        ("Shot Types", "Wide (ទិដ្ឋភាពទូទៅ) • Medium (ពាក់កណ្ដាលខ្លួន) • Close-up (ព័ត៌មានលម្អិត)។\nលាយបញ្ចូលគ្នាឱ្យវីដេអូមិនធុញ។", "ថតទិដ្ឋភាពតែមួយ ជា 3 Shot ។"),
    ],
    "Script Writing": [
        ("Hook – Body – CTA", "• Hook: ទាក់ទាញ\n• Body: ផ្ដល់តម្លៃ 3 ចំណុច\n• CTA: ប្រាប់អ្នកមើលអោយធ្វើអ្វីបន្ទាប់ (Follow/Comment/Buy)", "សរសេរ Script 60 វិនាទី តាមរចនាសម្ព័ន្ធនេះ។"),
        ("Story Structure", "Problem (បញ្ហា) → Struggle (ការតស៊ូ) → Solution (ដំណោះស្រាយ) → Result (លទ្ធផល)។", "សរសេររឿងតូចមួយអំពីបទពិសោធន៍របស់អ្នក តាមរចនាសម្ព័ន្ធនេះ។"),
        ("សរសេរសម្រាប់ត្រចៀក", "ប្រយោគខ្លី ពាក្យសាមញ្ញ។ អានឱ្យលឺៗ បើដកដង្ហើមមិនទាន់ → កាត់ប្រយោគ។", "អាន Script ខ្លួនឯងឱ្យលឺៗ ហើយកាត់ប្រយោគវែង។"),
    ],
    "Video Editing": [
        ("Pace & Cut", "កាត់ដកស្ងាត់ និងពាក្យលើស។ ប្ដូរ Shot រៀងរាល់ 2-5 វិនាទី ដើម្បីរក្សាការចាប់អារម្មណ៍។", "កាត់វីដេអូ 30 វិនាទី ឱ្យខ្លីជាង 20%។"),
        ("Captions", "Subtitle ជួយអ្នកមើលដោយមិនបើកសំឡេង។ ប្រើអក្សរធំ មើលច្បាស់ ពណ៌ប្រៀបធៀប និងមិនលើសពី 2 បន្ទាត់។", "ដាក់ Captions លើវីដេអូ 1។"),
        ("Audio & Export", "• តុល្យភាពសំឡេងនិយាយ vs តន្ត្រី (តន្ត្រីស្រាលជាង)\n• Export 1080p, 9:16 សម្រាប់ Reels/TikTok, 16:9 សម្រាប់ YouTube", "Export វីដេអូតាមទំហំត្រឹមត្រូវ។"),
    ],
    "Personal Branding": [
        ("ខ្ញុំជានរណា?", "ឆ្លើយ 3 សំណួរ: ខ្ញុំជួយនរណា? ជួយអ្វី? ហេតុអ្វីខុសគេ? នេះជាស្នូល Brand របស់អ្នក។", "សរសេរចម្លើយ 3 សំណួរក្នុង 1 ប្រយោគនីមួយៗ។"),
        ("Consistency", "ឈ្មោះ រូបតំណាង ពណ៌ និង Bio ដូចគ្នាគ្រប់ Platform។ ផុសតាមកាលវិភាគ ដែលអ្នកអាចធ្វើបានយូរ។", "កែ Bio ឱ្យមានលក្ខណៈដូចគ្នាលើ 2 Platform។"),
        ("Proof", "ជំនឿចិត្តកើតពីភស្តុតាង: ស្នាដៃ លទ្ធផល ពាក្យសរសើរអតិថិជន។ ផុសភស្តុតាងយ៉ាងហោចណាស់ 1 ក្នុងមួយសប្ដាហ៍។", "ស្នើសុំ Testimonial 1 ពីអតិថិជន ឬមិត្តភក្តិ។"),
    ],
    "Freelancing": [
        ("ជ្រើសរើស Niche", "សេវាកម្ម + អតិថិជនគោលដៅ ជាក់លាក់។ ឧ. \"កែវីដេអូខ្លីសម្រាប់ហាងអនឡាញ\" ល្អជាង \"ខ្ញុំធ្វើអ្វីក៏បាន\"។", "សរសេរ Niche របស់អ្នក 1 ប្រយោគ។"),
        ("Proposal", "ឱ្យខ្លី: យល់បញ្ហាអតិថិជន → ដំណោះស្រាយ → ពេលវេលា → តម្លៃ → ស្នាដៃឧទាហរណ៍។", "សរសេរ Proposal 5 ជួរ។"),
        ("តម្លៃ & កិច្ចសន្យា", "កំណត់ Scope, ចំនួនកែ (Revisions), ថ្ងៃប្រគល់ និងប្រាក់កក់ 30-50% មុនចាប់ផ្ដើម។", "កំណត់កញ្ចប់តម្លៃសេវាកម្មរបស់អ្នក។"),
    ],
    "Digital Services": [
        ("ប្រភេទសេវាកម្ម", "Design, Video Editing, Social Media Management, Virtual Assistant, Copywriting, Data Entry។ ជ្រើស 1 ដែលអ្នកមានជំនាញ។", "ជ្រើសសេវាកម្ម 1 ហើយរាយ 3 ជំនាញដែលត្រូវការ។"),
        ("Package 3 កម្រិត", "Basic • Standard • Premium។ កម្រិតកណ្ដាលគួរជាជម្រើសដែលអ្នកចង់លក់បំផុត។", "ធ្វើតារាង Package 3 កម្រិត។"),
        ("Client Onboarding", "បន្ទាប់ពីអតិថិជនយល់ព្រម: ផ្ញើសំណួរ (Brief), ប្រាប់ពេលវេលា, ផ្ដល់ Update ទៀងទាត់។", "រៀបចំសំណួរ Brief 5 ចំណុច។"),
    ],
    "Online Income": [
        ("ប្រភពចំណូលច្រើន", "Service (សេវា) • Product (ផលិតផល) • Affiliate • Content។ ចាប់ផ្ដើមពី Service ព្រោះលឿនជាងគេ។", "រាយប្រភពចំណូល 3 ដែលអាចសាកល្បងបាន។"),
        ("Validate មុនធំ", "សាកល្បងជាមួយ Offer តូច 1 និងអតិថិជន 3 នាក់ មុនចំណាយលុយច្រើន។", "ផ្ដល់ Offer ដល់មនុស្ស 3 នាក់ថ្ងៃនេះ។"),
        ("តាមដានចំណូល-ចំណាយ", "កត់ត្រារាល់ចំណូល និងចំណាយ។ ផ្ទៀងផ្ទាត់ប្រចាំសប្ដាហ៍ ហើយដាក់ប្រាក់ 10% ជាមូលនិធិអាជីវកម្ម។", "ធ្វើតារាងចំណូល-ចំណាយសប្ដាហ៍នេះ។"),
    ],
    "Boom Bap": [
        ("Tempo & Drums", "Boom Bap: 85-95 BPM។ Kick (boom) លើ 1 និង 3, Snare (bap) លើ 2 និង 4។ ទុកចង្វាក់ស្វិងបន្តិច (Swing)។", "ស្ដាប់ Beat Boom Bap 1 ហើយប៉ះដៃតាម Kick/Snare។"),
        ("Bars", "1 Bar = 4 Beats។ Verse ធម្មតា 16 Bars។ សរសេរប្រយោគតាមចង្វាក់ ហើយបញ្ចប់ដោយសូរចុងស្រដៀងគ្នា។", "សរសេរ 4 Bars លើ Beat។"),
        ("Rhyme Schemes", "• AABB: ជួរ 1-2 ប្រាស្រ័យ, 3-4 ប្រាស្រ័យ\n• ABAB: ឆ្លាស់គ្នា\n• Multisyllabic: ប្រាស្រ័យច្រើនព្យាង្គ", "សរសេរ 4 ជួរតាម ABAB។"),
    ],
    "Freestyle": [
        ("Word Association", "ចាប់ពាក្យ 1 ហើយភ្ជាប់ពាក្យដែលទាក់ទង។ ឧ. ភ្លៀង → ទឹក → បឹង → ក្ដី។ ហ្វឹកហាត់ 2 នាទី។", "ភ្ជាប់ពាក្យ 20 ដោយមិនឈប់។"),
        ("Keep the Flow", "ដកដង្ហើមលើចុងបន្ទាត់ ស្ថិតលើចង្វាក់។ បើភ្លេចពាក្យ → ប្រើ Filler ខ្លី ហើយបន្តដោយមិនឈប់។", "Freestyle 1 នាទី ដោយមិនឈប់។"),
        ("Object Drill", "ជ្រើសវត្ថុនៅជុំវិញ (ឧ. កែវ) ហើយ Freestyle 8 Bars អំពីវា។ ហ្វឹកហាត់រូបភាព និង Punchline។", "ថតសំឡេង 8 Bars អំពីវត្ថុ 1។"),
    ],
    "Storytelling": [
        ("ដើម-កណ្ដាល-ចប់", "ដើម: ស្ថានភាព • កណ្ដាល: បញ្ហា • ចប់: លទ្ធផល/មេរៀន។ រឿង 16 Bars ទុក 4-8-4។", "គូសផែនការរឿងជា 3 ផ្នែក។"),
        ("Show, Don't Tell", "ជំនួស \"ខ្ញុំសោកសៅ\" ដោយរូបភាព: \"កែវកាហ្វេត្រជាក់ មិនទាន់ពាល់\"។ ប្រើក្លិន ពណ៌ សំឡេង។", "ប្ដូរ 3 ប្រយោគ \"Tell\" ទៅជា \"Show\"។"),
        ("Twist & POV", "ប្ដូរទស្សនៈ (ពីអ្នកដទៃ) ឬបង្ហាញការប្រែប្រួលបញ្ចប់ ដើម្បីឱ្យមនុស្សចងចាំ។", "សរសេរ Bar ចុងក្រោយជា Twist។"),
    ],
    "Melodic Rap": [
        ("Melody ជាមុន", "ហ៊ុមបទ (Hum) លើ Beat មុនសរសេរពាក្យ។ រកចង្វាក់ឡើង-ចុះ ដែលចាំងាយ។", "ហ៊ុម Melody 8 Bars លើ Beat 1។"),
        ("Hook", "Hook ល្អ = ខ្លី, ធ្វើម្ដងទៀត, ប្រើស្រៈបើកចំហ (a, o) ងាយច្រៀងរួមគ្នា។", "សរសេរ Hook 2 ជួរ។"),
        ("Pitch & Breath", "ហ្វឹកហាត់ស្រៈវែង រក្សាដង្ហើមពីពោះ។ អង្គុយត្រង់ និងផឹកទឹកមុនថត។", "ច្រៀងស្រៈ \"aaa\" ឡើងចុះ 5 ដង។"),
    ],
    "Music Production": [
        ("DAW មូលដ្ឋាន", "DAW = កម្មវិធីផលិតតន្ត្រី (FL Studio, BandLab, Ableton)។ ដឹង: Tempo, Track, Loop, Piano Roll។", "បង្កើត Loop 4 Bars ក្នុង DAW។"),
        ("Mixing", "• ដាក់ Volume ឱ្យតុល្យភាព\n• EQ ដកសំឡេងជាន់គ្នា\n• ទុក Headroom ~ −6 dB មុន Master", "លាយសំឡេង Vocal និង Beat ឱ្យមិនជាន់គ្នា។"),
        ("Arrangement", "Intro → Verse → Hook → Verse → Hook → Bridge → Outro។ បន្ថែម/ដក Element ដើម្បីបង្កើត Energy។", "រៀបចំបទ 1 នាទី តាមរចនាសម្ព័ន្ធនេះ។"),
    ],
    "Discipline": [
        ("ច្បាប់ 2 នាទី", "ចាប់ផ្ដើមតូចៗ: ធ្វើតែ 2 នាទី។ ការចាប់ផ្ដើមជាផ្នែកដ៏ពិបាកជាងគេ។", "ជ្រើសទម្លាប់ 1 ហើយធ្វើតែ 2 នាទីថ្ងៃនេះ។"),
        ("រៀបចំបរិស្ថាន", "ដាក់ភាពរំខាន (ទូរសព្ទ) ឱ្យឆ្ងាយ ហើយដាក់ឧបករណ៍រៀនឱ្យនៅជិតដៃ។", "ដកការរំខាន 1 ចេញពីតុរបស់អ្នក។"),
        ("កុំខកពីរដង", "ខកម្ដងមិនអីទេ ប៉ុន្តែកុំខកពីរដងជាប់គ្នា។ ត្រលប់មកវិញភ្លាម។", "កត់ត្រាទម្លាប់ 7 ថ្ងៃក្នុងតារាង។"),
    ],
    "Productivity": [
        ("Pomodoro", "ធ្វើការ 25 នាទី → សម្រាក 5 នាទី។ ក្រោយ 4 ជុំ សម្រាក 15-30 នាទី។", "ធ្វើ Pomodoro 2 ជុំថ្ងៃនេះ។"),
        ("Eisenhower Matrix", "Urgent+Important → ធ្វើភ្លាម • Important → កំណត់ពេល • Urgent តែមិនសំខាន់ → ប្រគល់ • ឯកសេស → លុប។", "បែងចែកការងារថ្ងៃនេះ ទៅតាម 4 ប្រអប់។"),
        ("Top 3 Tasks", "រាល់ព្រឹក ជ្រើសការងារសំខាន់ 3 ហើយបញ្ចប់វាមុនគេ។", "សរសេរ Top 3 សម្រាប់ថ្ងៃស្អែក។"),
    ],
    "Communication": [
        ("Active Listening", "ក្រឡេកមើល មិនកាត់ពាក្យ ហើយសង្ខេបត្រឡប់: \"ដូច្នេះអ្នកចង់និយាយថា...\"។", "ស្ដាប់អ្នកផ្សេង 3 នាទីដោយមិនកាត់។"),
        ("សារច្បាស់", "ចំណុចសំខាន់មុន → ហេតុផល → ឧទាហរណ៍។ ឧ. \"ខ្ញុំស្នើដូរពេល ព្រោះ... ឧ. ...\"។", "សរសេរសារ 3 ជួរតាមរចនាសម្ព័ន្ធនេះ។"),
        ("សម្លេង & កាយវិការ", "សម្លេងស្ងប់ ល្បឿនមធ្យម និងកាយវិការបើកចំហ ធ្វើឱ្យមនុស្សជឿជាក់ជាងពាក្យ។", "ថតសំឡេងខ្លួនឯង 30 វិនាទី ហើយស្ដាប់វិញ។"),
    ],
    "Portfolio": [
        ("ជ្រើស 3-5 ស្នាដៃ", "គុណភាពជាងបរិមាណ។ ជ្រើសស្នាដៃដែលសមនឹងអតិថិជនដែលអ្នកចង់បាន។", "ជ្រើស 3 ស្នាដៃល្អបំផុតរបស់អ្នក។"),
        ("Case Study", "បញ្ហា → ដំណើរការ → លទ្ធផល។ ដាក់លេខ ប្រសិនបើអាច (ឧ. +30% Views)។", "សរសេរ Case Study 1 ក្នុង 5 ប្រយោគ។"),
        ("កន្លែងបង្ហាញ", "Telegram Channel, Google Drive, Canva Site ឬ Behance។ ដាក់ Link ក្នុង Bio និងធ្វើឱ្យទាន់សម័យ។", "ដាក់ Link Portfolio ក្នុង Bio។"),
    ],
    "Final Projects": [
        ("គោលដៅ & Scope", "សរសេរគោលដៅ 1 ប្រយោគ ហើយកំណត់អ្វីដែលនឹង/មិនធ្វើ។ គម្រោងតូចដែលបញ្ចប់ ល្អជាងធំដែលមិនចប់។", "សរសេរគោលដៅគម្រោងរបស់អ្នក 1 ប្រយោគ។"),
        ("Milestones", "បែងគម្រោងជា 4-5 ជំហាន និងដាក់ថ្ងៃកំណត់។ ពិនិត្យរាល់សប្ដាហ៍។", "កំណត់ 4 Milestones ជាមួយកាលបរិច្ឆេទ។"),
        ("Review & Present", "ពិនិត្យតាម Checklist ហើយបង្ហាញជាមួយរឿង: បញ្ហា → វិធី → លទ្ធផល។", "ធ្វើ Checklist 5 ចំណុចសម្រាប់ផ្ទៀងផ្ទាត់គម្រោង។"),
    ],
    "Self Assessment": [
        ("ដាក់ពិន្ទុជំនាញ", "ដាក់ពិន្ទុ 1-5 សម្រាប់ជំនាញនីមួយៗ ដោយមានភស្តុតាង (ស្នាដៃ ឬលទ្ធផល) ជាមូលដ្ឋាន។", "ដាក់ពិន្ទុជំនាញ 5 របស់អ្នក។"),
        ("រកចន្លោះ", "ចន្លោះ = ជំនាញសំខាន់ ដែលពិន្ទុទាប។ ជ្រើស 1-2 ដើម្បីកែលម្អមុន។", "ជ្រើសជំនាញ 1 ដែលត្រូវកែលម្អខែនេះ។"),
        ("SMART Goal", "Specific • Measurable • Achievable • Relevant • Time-bound។ ឧ. \"ផលិតវីដេអូ 12 ក្នុង 30 ថ្ងៃ\"។", "សរសេរ SMART Goal 1 សម្រាប់ខែនេះ។"),
    ],
}

GENERIC_LESSON = (
    "វិធីរៀន {s} ឱ្យមានប្រសិទ្ធភាព",
    "1. កំណត់គោលដៅតូចមួយសម្រាប់ថ្ងៃនេះ\n2. រៀនគោលគំនិត 1 ចំណុច ដោយអានឬមើលឧទាហរណ៍\n3. អនុវត្តភ្លាមៗ ដោយខ្លួនឯង\n4. កត់ត្រាអ្វីដែលបានរៀន 3 ជួរ",
    "ធ្វើលំហាត់តូចមួយអំពី {s} ហើយកត់ត្រាលទ្ធផល។",
)


def _bank_lessons(subject):
    slug = subj_slug(subject)
    if not slug:
        return []
    for name, items in LESSON_BANK.items():
        if subj_slug(name) == slug:
            return items
    for name, items in LESSON_BANK.items():
        n = subj_slug(name)
        if len(slug) >= 3 and (n in slug or slug in n):
            return items
    return []


def _chunk_text(txt, size=900):
    parts, cur = [], ""
    for p in re.split(r"\n\s*\n", txt):
        p = p.strip()
        if not p:
            continue
        while len(p) > size:
            if cur:
                parts.append(cur)
                cur = ""
            parts.append(p[:size])
            p = p[size:]
        if cur and len(cur) + len(p) + 2 > size:
            parts.append(cur)
            cur = p
        else:
            cur = (cur + "\n\n" + p) if cur else p
    if cur:
        parts.append(cur)
    return parts


def _library_chunks(subject, query="", limit=8):
    """Retrieve relevant chunks from every Data/PDF source attached to this subject."""
    slug = subj_slug(subject)
    if not slug:
        return []
    with db() as c:
        rows = c.execute(
            "SELECT name,subject,extracted_text FROM documents WHERE extracted_text IS NOT NULL ORDER BY id DESC"
        ).fetchall()
    query_terms = [t for t in re.findall(r"[A-Za-z0-9\u1780-\u17FF]+", (query or "").lower()) if len(t) > 1]
    ranked = []
    for r in rows:
        txt = (r["extracted_text"] or "").strip()
        if not txt or txt.startswith("["):
            continue
        rs = subj_slug(r["subject"])
        if not (rs == slug or (len(rs) >= 3 and len(slug) >= 3 and (rs in slug or slug in rs))):
            continue
        for chunk in _chunk_text(txt):
            low = chunk.lower()
            score = sum(low.count(term) for term in query_terms) if query_terms else 0
            ranked.append((score, r["name"], chunk))
    # If a question is supplied, put the most relevant chunks first; otherwise preserve
    # document order so sequential lessons can cover the entire uploaded library.
    if query_terms:
        ranked.sort(key=lambda item: item[0], reverse=True)
    return [(name, chunk) for _, name, chunk in ranked[:max(1, limit)]]



# ------------------------- LESSON STAGES (sequential teaching) -------------------------
# Every subject follows a 30-lesson arc that repeats at a higher level. Each lesson has the
# same 6-step structure, a target length (not too short / not too long) and remembers a
# one-line recap of the previous lesson so the AI continues in order.
_PENDING_RECAP = {}

# Fixed lesson order for subjects that have a curriculum (edit the topics freely).
# Steps 5, 10, 15, 20, 25, 30 are review lessons (see lesson_stage).
SUBJECT_CURRICULUM = {
    "Code": [
        "What is programming? Install Python and an editor, run your first file",
        "First program: print(), comments, reading error messages",
        "Variables and good naming",
        "Data types: int, float, str, bool",
        "REVIEW of lessons 1-4",
        "Operators: math and comparison",
        "Strings: f-strings and common string methods",
        "User input and type conversion",
        "Conditions: if / elif / else",
        "REVIEW of lessons 6-9 + mini project: simple calculator",
        "Lists: create, index, slice, append, remove",
        "Loops: for and range()",
        "Loops: while, break, continue",
        "Tuples and sets",
        "REVIEW of lessons 11-14",
        "Dictionaries: keys, values, looping",
        "Functions: def, parameters, return",
        "Scope and useful built-in functions",
        "Modules, import and pip",
        "REVIEW of lessons 16-19 + mini project: terminal to-do list",
        "Reading and writing files",
        "Error handling: try / except",
        "Debugging: reading tracebacks, print debugging",
        "Intro to OOP: classes and objects",
        "REVIEW of lessons 21-24",
        "APIs and JSON with requests",
        "Virtual environments, project structure, Git basics",
        "Mini project: a simple Telegram bot with python-telegram-bot",
        "Clean code and best practices",
        "REVIEW of lessons 26-29 + plan your final project",
    ],
}


# ----- Soft Skills: 24 lesson topics each + 6 review lessons (steps 5,10,15,20,25,30) -----
SOFT_SKILL_SUBJECTS = ("Public Speaking", "Critical Thinking", "Emotional Intelligence", "Leadership", "Negotiation")


def _soft_path(topics):
    assert len(topics) == 24
    path = []
    for block in range(6):
        chunk = topics[block * 4:(block + 1) * 4]
        path += chunk
        first, last = block * 5 + 1, block * 5 + 4
        if block < 5:
            path.append(f"REVIEW of lessons {first}-{last} with a short self-test")
        else:
            path.append("REVIEW of lessons 26-29 + final challenge: apply the skill in one real situation")
    return path[:30]


SUBJECT_CURRICULUM.update({
    "Public Speaking": _soft_path([
        "Why speaking skills matter and overcoming fear",
        "Breathing, posture and voice basics",
        "Know your audience and your purpose",
        "Structure of a talk: opening, body, closing",
        "Strong openings: hooks and short stories",
        "One clear main message",
        "Voice: pace, pauses, volume and tone",
        "Body language and eye contact",
        "Using stories and examples",
        "Slides and visual aids done right",
        "Handling nerves and mistakes",
        "Speaking on camera and for video content",
        "Impromptu speaking: answer in 60 seconds",
        "Q&A and tough questions",
        "Persuasion: logic, emotion and credibility",
        "Speaking in meetings and presentations",
        "Pitching an idea or yourself",
        "Storytelling for creators and rappers",
        "Recording yourself and self-review",
        "Building a weekly speaking practice",
        "Events and MC basics",
        "Speaking clearly to mixed Khmer and international audiences",
        "Handling difficult audiences",
        "Final speech: prepare, deliver and reflect",
    ]),
    "Critical Thinking": _soft_path([
        "What critical thinking is and why it matters",
        "Facts vs opinions vs assumptions",
        "Asking better questions (the 5 Whys)",
        "Common thinking biases",
        "Logic basics: arguments, premises, conclusions",
        "Logical fallacies in daily life",
        "Evaluating sources and spotting fake news",
        "Reading data, statistics and charts critically",
        "Cause vs correlation",
        "Analyzing a problem step by step",
        "Comparing options: pros, cons and trade-offs",
        "Making decisions with limited information",
        "Thinking in systems and second-order effects",
        "Creative vs critical thinking",
        "Questioning your own beliefs",
        "Debate and respectful disagreement",
        "Critical thinking in business and sales",
        "Checking AI answers critically",
        "Mental models: 80/20, first principles",
        "Avoiding scams and manipulation",
        "Writing clear reasoning",
        "Reflecting on past decisions",
        "Building a daily thinking habit",
        "Final challenge: analyze a real case",
    ]),
    "Emotional Intelligence": _soft_path([
        "What emotional intelligence (EQ) is",
        "Naming your emotions",
        "Triggers and body signals",
        "Managing stress and anger",
        "Self-awareness: strengths and blind spots",
        "Self-regulation: pause before reacting",
        "Empathy: understanding others",
        "Active listening",
        "Reading body language and tone",
        "Handling criticism and feedback",
        "Giving feedback with kindness",
        "Resolving conflict calmly",
        "Boundaries and saying no",
        "Motivation and resilience",
        "Dealing with failure and setbacks",
        "Managing emotions at work and with customers",
        "Building trust in relationships",
        "Social skills and building rapport",
        "Gratitude and a positive mindset",
        "Avoiding burnout and self-care",
        "Emotional intelligence in family life",
        "Handling difficult people",
        "Journaling and emotional check-ins",
        "Final challenge: use EQ in a real situation",
    ]),
    "Leadership": _soft_path([
        "What leadership really means: leader vs boss",
        "Leading yourself first",
        "Vision and setting direction",
        "Clear goals and expectations",
        "Communication for leaders",
        "Delegation and trust",
        "Motivating people",
        "Building and running a team",
        "Making decisions as a leader",
        "Giving feedback and coaching",
        "Handling conflict in a team",
        "Accountability and responsibility",
        "Time and priority leadership",
        "Leading meetings",
        "Leading through change and crisis",
        "Leading without authority",
        "Mentoring and developing others",
        "Ethics and integrity",
        "Leading creative projects and communities",
        "Learning from mistakes",
        "Culture and values",
        "Measuring results and improving",
        "Finding your personal leadership style",
        "Final challenge: lead a small project",
    ]),
    "Negotiation": _soft_path([
        "What negotiation is and why it matters",
        "Preparation: goals, limits and alternatives (BATNA)",
        "Interests vs positions",
        "Building rapport and trust",
        "Asking questions and listening",
        "Anchoring and making the first offer",
        "Concessions and trading value",
        "Win-win vs win-lose",
        "Handling price objections in sales",
        "Negotiating with clients and freelance rates",
        "Salary and job offer negotiation",
        "Body language and tone",
        "Dealing with pressure tactics",
        "Saying no politely",
        "Cultural awareness: Khmer and international",
        "Written negotiation: email and chat",
        "Contracts and agreements",
        "Group and team negotiation",
        "Closing the deal and follow-up",
        "Common negotiation mistakes",
        "Mediation and resolving disputes",
        "Role-play practice cases",
        "Reviewing your negotiations",
        "Final challenge: a full negotiation simulation",
    ]),
})


# ----- More classes: 24 lesson topics each (+ 6 review lessons via _soft_path) -----
CODE_LIKE_SUBJECTS = ("Code", "Programming", "Full Stack Development", "IT Development")
CODE_FORMAT_RULE = ("CODE FORMAT: show code on separate lines with 4-space indentation, NO backticks and NO markdown. "
                    "Keep each example short (max ~8 lines) and show the expected output. Explain every new term in Khmer; "
                    "keep English technical terms.\n")
SUBJECT_RULES = {
    "Programming": "Teach general programming for beginners using Python (JavaScript only when comparing). ",
    "Full Stack Development": "Teach modern full stack web development step by step (HTML/CSS/JavaScript, Node.js, SQL, React, deployment). ",
    "IT Development": "Teach IT and software delivery practices (SDLC, networking, Linux, cloud, DevOps) with practical examples. ",
    "Accountant": "Use practical bookkeeping examples in USD and KHR for a small Cambodian business. For tax/legal rules say they should be verified with the General Department of Taxation (GDT) or a licensed professional. ",
    "Investment": "EDUCATIONAL ONLY, not financial advice. Always explain risks, never promise profits, never recommend a specific product or tell the learner to buy/sell. ",
    "Stock": "EDUCATIONAL ONLY, not financial advice. Always explain risks, never promise profits, never tell the learner to buy or sell a specific stock. ",
    "Animal Farming": "Practical small-farm teaching for Cambodia. For diseases, medicines and vaccines tell the learner to consult a local veterinarian; do not give medicine dosages. Stress animal welfare and biosecurity. ",
    "Chef": "Teach cooking practically with metric measures, food safety and affordable local ingredients; include Khmer and international dishes where relevant. ",
    "Page Admin & Boost Page": "Teach Facebook/Meta Page management and boosting ethically. Never teach fake likes, spam or policy evasion. Menus change often, so tell the learner to double-check in Meta Business Suite / Ads Manager. ",
    "Design": "Teach practical graphic and UI design using free or common tools (Canva, Figma, Photoshop) and Khmer-friendly typography. ",
    "Operation": "Teach business operations with simple tools (Excel/Google Sheets), real small-business examples and clear SOP-style steps. ",
    "Senior Sales": "Teach advanced/senior-level selling (consultative, B2B, key accounts, team leadership) with realistic roleplay examples. ",
}

SUBJECT_CURRICULUM.update({
    "Accountant": _soft_path([
        "What accounting is: assets, liabilities, equity", "The accounting equation and double-entry basics",
        "Chart of accounts", "Journal entries step by step", "Ledger and trial balance",
        "Cash, bank and petty cash handling", "Sales, invoices and receivables", "Purchases, bills and payables",
        "Inventory and cost of goods sold", "Fixed assets and depreciation", "Payroll basics and NSSF in Cambodia",
        "Cambodian tax basics: GDT, VAT, profit tax, withholding", "The income statement", "The balance sheet",
        "The cash flow statement", "Bank reconciliation", "Month-end and year-end closing",
        "QuickBooks workflow for a small business", "Excel for accountants: formulas and pivot tables",
        "Budgeting and cost control", "Financial ratios and analysis", "Internal control and preventing fraud",
        "Audit preparation and record keeping", "Final challenge: close the books of a small business",
    ]),
    "Chef": _soft_path([
        "Kitchen safety, hygiene and food safety", "Tools and basic knife skills", "Mise en place and kitchen organization",
        "Cooking methods: boil, fry, steam, grill, roast", "Heat control and timing", "Stocks, soups and sauces basics",
        "Rice, noodles and staples", "Khmer cooking basics: kroeung, prahok, balancing flavors",
        "Preparing meat, poultry and fish", "Vegetables and salads", "Seasoning and balancing flavors",
        "Egg dishes and breakfast", "Popular Cambodian dishes: amok, lok lak, samlor", "Korean, Chinese, Japanese and Thai basics",
        "Western basics: pasta, steak, sandwiches", "Baking basics and desserts", "Plating and presentation",
        "Menu planning and recipe costing", "Buying, storing and reducing waste", "Cooking for many people",
        "Running a small food business", "Filming and photographing food for social media",
        "Working in a professional kitchen", "Final challenge: plan, cost and cook a full menu",
    ]),
    "Full Stack Development": _soft_path([
        "What full stack is: frontend, backend, database", "How the web works: HTTP, browser, server", "HTML structure and semantics",
        "CSS basics and layout", "Flexbox, Grid and responsive design", "JavaScript fundamentals", "The DOM and events",
        "Async JavaScript: fetch, promises, async/await", "Git and GitHub workflow", "Node.js basics and npm",
        "Building an API with Express", "REST API design and status codes", "SQL databases and queries",
        "Connecting the backend to a database", "Authentication: sessions, JWT, password hashing",
        "React fundamentals: components, props, state", "React hooks and fetching data", "Connecting React to your API",
        "Security basics: XSS, SQL injection, CORS, HTTPS", "Testing basics", "Deployment: Railway, Vercel, environment variables",
        "Docker basics", "Project structure and clean code", "Final challenge: build and deploy a full stack app",
    ]),
    "Investment": _soft_path([
        "What investing is and why start early", "Saving vs investing; the emergency fund first", "Risk, return and time horizon",
        "Compound interest", "Asset classes: cash, bonds, stocks, gold, property", "Inflation and the value of money",
        "Diversification and asset allocation", "Real estate investing basics in Cambodia", "Bonds and fixed deposits",
        "Mutual funds and ETFs", "Financial statements for investors", "Valuation basics", "Behavior mistakes: FOMO, panic, herd",
        "Building an investment plan and goals", "Dollar-cost averaging vs lump sum", "Costs, fees and taxes",
        "A business as an investment: starting a side business", "Crypto: the risks and how to avoid scams",
        "Spotting scams and Ponzi schemes", "Insurance and protecting your wealth", "Passive income: ideas and reality",
        "Tracking your portfolio", "Long-term wealth and retirement planning", "Final challenge: build your own investment plan",
    ]),
    "Animal Farming": _soft_path([
        "Choosing an animal to raise: chicken, pig, cattle, fish, duck", "Business plan and starting capital",
        "Land, housing and farm layout", "Buying healthy animals and choosing breeds", "Feed and nutrition basics",
        "Clean water and hygiene", "Chicken raising: layers and broilers", "Pig raising basics", "Cattle and goat raising",
        "Fish and pond aquaculture basics", "Ducks, quail and other poultry", "Breeding and reproduction",
        "Disease prevention and the vaccination plan with a vet", "Biosecurity and quarantine", "Record keeping and costs",
        "Cheaper feed from local ingredients", "Weather, seasons and heat stress", "Waste management, compost and biogas",
        "Selling: markets, middlemen and direct sales", "Pricing and profit calculation", "Marketing the farm on social media",
        "Government rules and support in Cambodia", "Scaling up safely", "Final challenge: a complete farm plan",
    ]),
    "Page Admin & Boost Page": _soft_path([
        "What a Facebook Page is and page roles", "Setting up a professional Page", "Page branding: name, cover, profile, bio",
        "Content planning and a posting schedule", "Meta Business Suite basics", "Captions that get engagement",
        "Photo and video content for pages", "Reels and short video strategy", "Page insights and analytics",
        "Community management: comments and inbox", "Auto replies and chat flows", "Boost vs Ads Manager",
        "Choosing a goal and audience", "Budget, duration and bidding", "Creative that converts: image, text, CTA",
        "Boost Page, Boost Post and Messages campaigns", "Ad policies and avoiding bans", "Pixel and tracking basics",
        "A/B testing ads", "Reading results: CPM, CTR, CPC, cost per message", "Retargeting and lookalike audiences",
        "Page security: 2FA and admin access", "Managing pages for clients and pricing your service",
        "Final challenge: plan and run a small boost campaign",
    ]),
    "Design": _soft_path([
        "What design is and design thinking", "Principles: contrast, alignment, repetition, proximity", "Color theory and palettes",
        "Typography and Khmer fonts", "Layout, grids and white space", "Visual hierarchy", "Canva basics",
        "Logo and brand identity basics", "Social media post design", "Poster and flyer design", "Photo editing basics",
        "Photoshop essentials", "Vector basics with Illustrator", "Figma for UI design", "UI/UX basics for apps and websites",
        "Thumbnails and covers for YouTube and TikTok", "Presentation and slide design", "Icons, images and mockups",
        "Print design: sizes, bleed, CMYK", "Motion and video design basics", "Building a design portfolio",
        "Working with clients and feedback", "Pricing and freelance design", "Final challenge: a complete brand kit",
    ]),
    "Programming": _soft_path([
        "What programming is and how computers think", "Choosing a language and setting up Python", "Variables, types and operators",
        "Input, output and strings", "Conditions and boolean logic", "Loops", "Functions", "Lists, dictionaries and data structures",
        "Problem solving: breaking problems down", "Algorithms: searching and sorting basics", "Recursion basics",
        "Files and error handling", "Object-oriented programming", "Modules, packages and libraries", "Debugging and testing",
        "Git and version control", "Databases and SQL basics", "APIs and JSON", "A first look at JavaScript",
        "Clean code and design patterns basics", "Big-O and efficient code", "Mini projects: automation scripts",
        "Reading other people's code and documentation", "Final challenge: build a complete small program",
    ]),
    "IT Development": _soft_path([
        "IT roles: developer, sysadmin, network, QA, DevOps", "The software development life cycle (SDLC)",
        "Requirements and user stories", "Agile and Scrum basics", "Computer and operating system fundamentals",
        "Networking basics: IP, DNS, ports", "Linux command line essentials", "Git in teams", "Databases and data modeling",
        "System design basics", "APIs and integration", "Cloud basics: servers, hosting, storage", "Containers and Docker",
        "CI/CD and automation", "Testing and QA", "Cybersecurity basics for developers", "Monitoring, logging and troubleshooting",
        "Documentation and technical writing", "IT support and helpdesk skills", "Project management and estimation",
        "Working with clients and teams", "Backup, recovery and reliability", "Career paths and certifications",
        "Final challenge: plan an IT project end to end",
    ]),
    "Operation": _soft_path([
        "What operations management is", "Processes and workflow mapping", "Writing SOPs", "Planning and scheduling",
        "Inventory and stock control", "Procurement and suppliers", "Quality control", "Logistics and delivery",
        "Cost control and efficiency", "KPIs and dashboards", "Lean: removing waste", "Team and shift management",
        "Customer service operations", "Risk and problem solving", "Tools: Excel, Google Sheets, task apps",
        "Automating daily tasks", "Health, safety and compliance", "Vendor and contract management", "Budgeting for operations",
        "Scaling operations as the business grows", "Reporting to management", "Crisis handling",
        "Continuous improvement (PDCA)", "Final challenge: design the operations of a small business",
    ]),
    "Senior Sales": _soft_path([
        "The senior sales mindset and role", "Understanding customers and the market deeply", "Building a pipeline and forecast",
        "Prospecting and lead qualification", "Consultative selling and discovery questions", "Value proposition and positioning",
        "Presenting solutions and demos", "Handling objections at senior level", "Negotiating and closing big deals",
        "Key account management", "Upselling and cross-selling", "Decision makers and stakeholders", "Proposals and quotations",
        "Contracts, payment terms and risk", "CRM and sales data", "Coaching junior sales and leading a team",
        "Targets and sales KPIs", "Customer retention and loyalty", "Social selling and personal brand",
        "B2B vs consumer selling", "Handling difficult customers and complaints", "Presenting to executives",
        "Territory and time planning", "Final challenge: close a major deal (roleplay)",
    ]),
    "Stock": _soft_path([
        "What the stock market is and how it works", "Stock exchanges and the Cambodia Securities Exchange basics",
        "Types of stocks: growth, value, dividend", "Opening a brokerage account", "Reading price, volume and order types",
        "Candlestick chart basics", "Support and resistance", "Trends and moving averages", "Indicators: RSI, MACD",
        "Fundamental analysis: P/E, EPS, ROE", "Reading financial reports", "Dividends and stock splits",
        "Risk management: position size and stop loss", "Trading psychology", "Watchlists and screening",
        "Long-term investing vs trading", "ETFs and index funds", "Market news and economic indicators",
        "Common mistakes and scams", "Keeping a trading journal", "Paper trading practice", "Taxes and fees",
        "Building a simple strategy", "Final challenge: analyze a company and write a plan (paper only)",
    ]),
})


def lesson_stage(number, review=None):
    cycle = (number - 1) // 30 + 1
    step = ((number - 1) % 30) + 1
    if (step % 5 == 0) if review is None else review:
        phase, km = "Review", "ពិនិត្យឡើងវិញ"
        goal = (f"REVIEW lesson: consolidate lessons {max(1, number - 4)}-{number - 1}. Re-explain the key points briefly, "
                "then give a mini-test of 5 questions with answers. Do NOT introduce a brand-new topic.")
    elif step <= 6:
        phase, km = "Foundation", "មូលដ្ឋាន"
        goal = "Foundation: teach basic ideas/terms very simply, one small concept at a time, with easy examples."
    elif step <= 15:
        phase, km = "Building", "សាងសង់ចំណេះដឹង"
        goal = "Building: build on earlier lessons, go a little deeper, connect concepts, explain the why."
    elif step <= 24:
        phase, km = "Application", "អនុវត្ត"
        goal = "Application: practical use, real-life cases, small tasks and problem solving."
    else:
        phase, km = "Mastery", "ស្ទាត់ជំនាញ"
        goal = "Mastery: combine everything learned, harder practice, common mistakes, prepare for real use."
    return {"cycle": cycle, "step": step, "phase": phase, "km": km, "goal": goal}


def _topic_for(subject, number):
    step = ((number - 1) % 30) + 1
    lst = SUBJECT_CURRICULUM.get(subject) or LANGUAGE_30_DAY_TOPICS.get(subject)
    return lst[step - 1] if lst and step <= len(lst) else ""


def lesson_stage_for(subject, number):
    """Stage info; for subjects with a fixed topic list, only 'Review'/'Final' topics are review lessons."""
    topic = _topic_for(subject, number)
    if topic:
        return lesson_stage(number, review=topic.lower().startswith(("review", "final")))
    return lesson_stage(number)


def lesson_stage_block(subject, number):
    st = lesson_stage_for(subject, number)
    bilingual = subject in LANGUAGE_30_DAY_TOPICS
    recap = setting("lesson_recap:" + (subj_slug(subject) or "general"), "")
    prev = (f"Previous lesson recap (continue from it, do not repeat it): {recap}\n" if recap and number > 1
            else "This is the first lesson: start from the very beginning.\n")
    curriculum = SUBJECT_CURRICULUM.get(subject)
    topic_line = ""
    if curriculum:
        topic_line = f"TODAY'S EXACT TOPIC (follow the curriculum, do not change it): {curriculum[st['step'] - 1]}\n"
        if st["cycle"] > 1:
            topic_line += "This is a repeat cycle: teach the same topic at a deeper level with new, harder examples.\n"
        topic_line += SUBJECT_RULES.get(subject, "")
        if subject in CODE_LIKE_SUBJECTS and subject != "Code":
            topic_line += CODE_FORMAT_RULE
        if subject in SOFT_SKILL_SUBJECTS:
            topic_line += ("SOFT SKILL RULES: teach practically. Use real examples from work, sales, content creation and daily "
                           "life in Cambodia. Include one short exercise or roleplay the learner can do TODAY, and one "
                           "habit to practice this week. Be encouraging and respectful.\n")
        if subject == "Code":
            topic_line += ("CODE RULES: teach Python for a complete beginner. Show code on separate lines with 4-space "
                           "indentation, NO backticks and NO markdown. Keep each code example short (max ~8 lines) and "
                           "show the expected output. Explain every new keyword in Khmer; keep English technical terms.\n")
    return (
        f"\n\nCOURSE POSITION: lesson #{number} (cycle {st['cycle']}, step {st['step']}/30), phase {st['phase']}.\n"
        f"{st['goal']}\n{topic_line}{prev}"
        "TEACH ONE focused topic only. Move step by step from simple to harder. Never jump ahead and never repeat an earlier lesson.\n"
        + ("LENGTH: not too short and not too long, about 350-500 words in total (Khmer + English together; keep each explanation short in both languages).\n"
           "BILINGUAL RULE: explain EVERYTHING in BOTH Khmer and English: Khmer first, then the English version on the next line starting with 🇬🇧. "
           "For every target-language word or sentence show: the text, how to read it, the Khmer meaning and the English meaning.\n"
           if bilingual else
           "LENGTH: not too short and not too long, about 300-450 words (fits 2-3 Telegram screens).\n")
        +
        "USE EXACTLY THESE 6 STAGES IN ORDER (this layout overrides any other layout above):\n"
        "1) 🔁 ទម្លាប់រំលឹក / Review - review of the previous lesson in 1-3 lines\n"
        "2) 🎯 គោលដៅថ្ងៃនេះ / Goal - today's goal in 1-2 lines\n"
        "3) 📖 មេរៀនសំខាន់ / Lesson - core explanation, step by step\n"
        "4) 💬 ឧទាហរណ៍ / Examples - 3-4 clear examples\n"
        "5) ✍️ លំហាត់ / Practice - 2-3 short exercises, then '✅ ចម្លើយ' with the answers\n"
        "6) ⭐ សង្ខេប / Summary - 2-3 line summary + 👉 one line previewing the next lesson\n"
        "FINAL LINE (exactly, nothing after it): RECAP: <one Khmer sentence saying what was taught today>\n"
    )


def _extract_recap(text):
    m = None
    for m in re.finditer(r"(?im)^[ \t]*RECAP:[ \t]*(.+)$", text):
        pass
    if not m:
        return text, ""
    recap = m.group(1).strip()[:300]
    cleaned = (text[:m.start()] + text[m.end():]).strip()
    return cleaned, recap


def gemini_lesson(subject, number, reference=""):
    """Generate a coherent, sufficiently detailed lesson using the library first."""
    if not (GEMINI_API_KEY.strip() or GROQ_API_KEY.strip()):
        return None
    day = ((number - 1) % 30) + 1
    topic = LANGUAGE_30_DAY_TOPICS.get(subject, [])
    topic_name = topic[day - 1] if topic else ""
    level = LANGUAGE_LEVELS.get(subject, "appropriate to the learner's current level")
    if topic:
        if subject == "Chinese":
            special = "For every Chinese expression show Hanzi, Pinyin with tones, Khmer meaning, and a natural example dialogue. Focus on spoken practical Chinese for sales, buying/selling and office administration."
        elif subject == "English":
            special = "Start at Intermediate CEFR B1/B2. Include natural examples, collocations, useful vocabulary, grammar in context, speaking and writing practice. Avoid beginner alphabet lessons."
        elif subject == "Japanese":
            special = "Absolute beginner. Show Japanese script, romaji, Khmer meaning, pronunciation note, and simple natural examples. Build kana knowledge progressively."
        elif subject != "Korean" and subject in LANGUAGE_SPECIAL:
            special = LANGUAGE_SPECIAL[subject]
        else:
            special = "Absolute beginner. Show Hangul, romanization, Khmer meaning, pronunciation note, and simple natural examples. Build Hangul knowledge progressively."
        prompt = (
            f"Create Day {day} of a structured 30-day {subject} course for a Khmer-speaking learner.\n"
            f"Learner level and goal: {level}.\nToday's exact topic: {topic_name}.\n"
            "Connect briefly to prior learning where appropriate. Do not repeat an earlier day's topic as the main lesson. "
            "Write a complete but digestible lesson, not an extremely short note. Explain EVERYTHING in BOTH Khmer and English (Khmer first, then English), with helpful emojis. "
            "Include: 🎯 objectives; 📖 detailed explanation; 8-12 useful vocabulary/expressions (as appropriate); "
            "💬 3-5 practical examples or a short dialogue; 🧩 common mistakes/tips; 🗣️ speaking practice; ✍️ one writing task; "
            "🧠 3 short review questions; ⭐ summary. Keep formatting readable in Telegram. " + special + "\n"
            "Do not claim the learner has mastered anything."
        )
    else:
        prompt = (
            f"Write lesson #{number} for the class '{subject}' for a Khmer-speaking self-learner. "
            "Use the supplied reference material as the primary source. Do not invent facts or claim the source says something it does not. "
            "If the reference is insufficient, clearly label additional general explanation as AI supplementary knowledge. "
            "Create a coherent lesson with objectives, detailed explanation, practical examples, key points, practice and a short quiz. "
            "Use Khmer, helpful emojis, and useful English/technical terms. "
            "Plain text only; no markdown symbols like backticks."
        )
    prompt += lesson_stage_block(subject, number)
    if reference:
        prompt = (
            "LIBRARY SOURCE MATERIAL (primary source):\n" + reference[:9000] + "\n\n"
            "First identify which relevant concepts this material supports. If it has gaps, fill only with clearly labelled AI supplementary explanation. "
            "Do not fabricate quotations, page numbers, or source claims.\n\n" + prompt
        )
    system = ("You are SAGURA, a structured and encouraging language teacher. Teach accurately, "
              "progressively and clearly in Khmer; for language subjects also give every explanation in English. Maintain course continuity.")
    text = generate_text(system, prompt, max_tokens=(3200 if subject in LANGUAGE_30_DAY_TOPICS else 2200), temperature=0.55, timeout=90)
    if not text:
        return None
    text, recap = _extract_recap(text.replace("**", "").replace("`", ""))
    if recap:
        _PENDING_RECAP[subject] = (number, recap)
    return text or None


def _lesson_key(subject):
    return "lesson_idx:" + (subj_slug(subject) or "general")


async def build_lesson(subject, course=False):
    """Returns (lesson_text, idx_used). Course lessons have their own 30-day counter."""
    key = _language_lesson_key(subject) if course and subject in LANGUAGE_30_DAY_TOPICS else _lesson_key(subject)
    try:
        idx = int(setting(key, "0") or 0)
    except ValueError:
        idx = 0
    n = idx + 1

    chunks = _library_chunks(subject, limit=8)
    if chunks:
        # Combine several pieces so the AI can build a coherent lesson from the user's
        # uploaded data and PDF, rather than relying on one arbitrary paragraph.
        selected = [chunks[(idx * 3 + offset) % len(chunks)] for offset in range(min(4, len(chunks)))]
        ref = "\n\n".join(f"[Source: {name}]\n{chunk}" for name, chunk in selected)
    else:
        ref = ""

    ai = await asyncio.to_thread(gemini_lesson, subject, n, ref)
    if ai:
        st = lesson_stage_for(subject, n)
        return (f"📖 មេរៀនទី {n} • {subject}\n🧭 ដំណាក់កាល៖ {st['km']} ({st['step']}/30)"
                f" (AI: {LAST_AI_INFO['provider'] or 'AI'})\n\n{ai}"), idx

    if chunks:
        selected = [chunks[(idx * 3 + offset) % len(chunks)] for offset in range(min(3, len(chunks)))]
        material = "\n\n".join(f"📄 {name}\n{chunk}" for name, chunk in selected)
        return f"📖 មេរៀនទី {n} • {subject}\n\n{material}", idx

    bank = _bank_lessons(subject)
    if bank:
        title, points, practice = bank[idx % len(bank)]
    else:
        title, points, practice = (GENERIC_LESSON[0].format(s=subject), GENERIC_LESSON[1],
                                   GENERIC_LESSON[2].format(s=subject))
    return f"📖 មេរៀនទី {n} • {subject}\n🔖 {title}\n\n{points}\n\n📝 លំហាត់៖ {practice}", idx


def _split_message(text, limit=3900):
    out, cur = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if cur:
                out.append(cur)
                cur = ""
            out.append(line[:limit])
            line = line[limit:]
        if len(cur) + len(line) + 1 > limit and cur:
            out.append(cur)
            cur = line
        else:
            cur = (cur + "\n" + line) if cur else line
    if cur:
        out.append(cur)
    return out


async def _deliver(app, chat_id, text, topic=None):
    for part in _split_message(text):
        kwargs = {"chat_id": chat_id, "text": part}
        if topic:
            kwargs["message_thread_id"] = int(topic)
        await app.bot.send_message(**kwargs)


async def lesson_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/lesson <class>  — send a lesson now (test, does not advance the lesson counter)."""
    if not is_real_owner(update):
        return await deny(update)
    msg = update.effective_message
    subject = " ".join(context.args or []).strip()
    if not subject:
        names = ", ".join(sub for _, (_, subs) in DEPARTMENTS.items() for sub in subs)
        return await msg.reply_text("ប្រើ៖ /lesson English\n\nមុខវិជ្ជា៖ " + names)
    text, _ = await build_lesson(subject)
    for part in _split_message(text):
        await msg.reply_text(part)


def _resolve_topic(subject, topic_key=None):
    """Topic thread id for a subject ('' = General / no topic)."""
    topic = find_subject_topic(subject)
    if topic:
        return topic
    key = topic_key
    if not key or key == "announcements":
        key = topic_for_subject(subject)
    return get_topic_id(key) or get_topic_id("announcements")


async def send_schedule_reminder(app, row):
    """Alert + automatic lesson for every class. Returns True if delivered anywhere."""
    subject = row["subject"]
    try:
        lesson, idx = await build_lesson(subject)
    except Exception:
        log.exception("Lesson build failed")
        lesson, idx = "", None
    header = render_alert_header(row["title"], subject, row["time_hhmm"])
    footer = render_alert_footer()
    sent, problem = False, ""
    forum_id = get_forum_chat_id()
    if forum_id:
        topic = _resolve_topic(subject, row["topic_key"])
        try:
            await deliver_alert(app, forum_id, header, lesson, footer, topic, subject=subject)
            sent = True
        except Exception as e:
            problem = f"ផ្ញើទៅ Group/Topic ({forum_id}, topic={topic or 'General'}) មិនបាន: {str(e)[:200]}"
            log.exception("Forum reminder failed")
    else:
        problem = "មិនទាន់កំណត់ Forum Group។ ផ្ញើ /topic set <មុខវិជ្ជា> ក្នុង Topic របស់ Group។"
    if not sent and OWNER_ID:
        try:
            await _deliver(app, OWNER_ID, "⚠️ " + problem)
            await deliver_alert(app, OWNER_ID, header, lesson, footer, subject=subject)
            sent = True
        except Exception:
            log.exception("Private reminder failed")
    if sent:
        with db() as c:
            c.execute("UPDATE schedules SET last_sent=? WHERE id=?", (now_iso(), row["id"]))
        if idx is not None:
            set_setting(_lesson_key(subject), idx + 1)
            save_progress("auto_lesson", subject, f"Auto lesson #{idx + 1}")
            pend = _PENDING_RECAP.pop(subject, None)
            if pend and pend[0] == idx + 1:
                set_setting("lesson_recap:" + (subj_slug(subject) or "general"), pend[1])
    return sent


async def send_journey_alert(app, now):
    """Send one daily private journey alert and milestone congratulations."""
    if setting("journey_active", "0") != "1" or not setting("journey_start_date", ""):
        return
    alert_time = setting("journey_alert_time", "07:00")
    if now.strftime("%H:%M") != alert_time:
        return
    today = now.date().isoformat()
    if setting("journey_last_alert_date", "") == today:
        return
    day = journey_day_count()
    streak = current_study_streak()
    milestones = {
        1: "🌸🎉 Day 1! ថ្ងៃនេះអ្នកបានចាប់ផ្តើមដំណើរថ្មីហើយ។ សូមអបអរសាទរ!",
        7: "🌷🏆 Day 7! មួយសប្តាហ៍នៃការខិតខំ។ អ្នកកំពុងបង្កើតទម្លាប់ល្អ!",
        14: "💗🎉 Day 14! ពីរសប្តាហ៍ហើយ។ បន្តរីកចម្រើនមួយជំហានម្តងៗ!",
        30: "🌸🏅 Day 30! អ្នកបានឈានដល់គោលដៅ 30 ថ្ងៃ។ សូមអបអរសាទរយ៉ាងខ្លាំង!",
        100: "💎 Day 100! ការតស៊ូរបស់អ្នកគួរឱ្យសរសើរ។ បន្តទៅមុខទៀត!",
        365: "👑 Day 365! មួយឆ្នាំនៃការរៀន និងការរីកចម្រើន។ អស្ចារ្យណាស់!",
    }
    message = milestones.get(day, f"🌸 អរុណសួស្តី! ថ្ងៃនេះជា Journey Day {day} របស់អ្នក។\n🔥 Current Study Streak: {streak} days\n\n📚 ជ្រើសរើសមេរៀនមួយ ហើយរៀនដោយផ្តោតអារម្មណ៍។ មិនចាំបាច់ល្អឥតខ្ចោះទេ—សំខាន់គឺបន្តរៀន! 💗")
    try:
        await app.bot.send_message(chat_id=OWNER_ID, text=message, reply_markup=InlineKeyboardMarkup([[btn("📚 Open Language Plan", "languageplan")], [btn("🌸 My Journey", "journey")]]))
        set_setting("journey_last_alert_date", today)
    except Exception:
        log.exception("Journey alert failed")


_INFLIGHT = set()


async def _run_reminder(app, row):
    try:
        await send_schedule_reminder(app, row)
    except Exception:
        log.exception("Reminder task failed (id=%s)", row["id"])
    finally:
        _INFLIGHT.discard(row["id"])


async def scheduler_loop(app):
    """Checks every POLL_SECONDS. Each reminder runs as its own task (slow AI never blocks others).
    Catch-up: a reminder still fires if its time passed less than CATCHUP_MINUTES ago and it
    has not been sent today (covers restarts/redeploys on Railway)."""
    while True:
        try:
            now = datetime.now(LOCAL_TZ)
            await send_journey_alert(app, now)
            weekday = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][now.weekday()]
            today = now.date().isoformat()
            now_min = now.hour * 60 + now.minute
            with db() as c:
                rows = c.execute("SELECT * FROM schedules WHERE active=1").fetchall()
            allowed_subjects = selected_alert_subjects()
            for r in rows:
                try:
                    h, m = map(int, r["time_hhmm"].split(":"))
                except Exception:
                    continue
                late = now_min - (h * 60 + m)
                if late < 0 or late > CATCHUP_MINUTES:
                    continue
                if r["id"] in _INFLIGHT:
                    continue
                # Skip disabled subjects BEFORE build_lesson(), so no AI quota is used.
                if r["subject"] not in allowed_subjects:
                    continue
                days = (r["days"] or "daily").lower()
                if days != "daily" and weekday not in days.split(","):
                    continue
                if (r["last_sent"] or "").startswith(today):
                    continue
                _INFLIGHT.add(r["id"])
                asyncio.create_task(_run_reminder(app, r))
        except Exception:
            log.exception("Scheduler loop error")
        await asyncio.sleep(POLL_SECONDS)


# ----------------------- AUTO TOPIC DETECTION ---------------------------

def _bind_topic(key, thread_id):
    if set_if_changed("topic:" + key, thread_id):
        log.info("Auto-set topic %s -> %s", key, thread_id)


def set_if_changed(key, value):
    if setting(key, "") == str(value):
        return False
    set_setting(key, value)
    return True


async def learn_topics(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Silently learns the Forum group and each topic's thread ID from topic names."""
    msg = update.effective_message
    chat = update.effective_chat
    if not msg or not chat or chat.type != ChatType.SUPERGROUP or not getattr(chat, "is_forum", False):
        return

    forum_id = get_forum_chat_id()
    if not forum_id:
        # Only the real owner can register a Forum group automatically.
        if is_real_owner(update):
            set_setting("forum_chat_id", chat.id)
            forum_id = chat.id
            log.info("Auto-set FORUM_CHAT_ID = %s", chat.id)
        else:
            return
    if chat.id != forum_id:
        return

    thread_id = getattr(msg, "message_thread_id", None)
    if not thread_id:
        return

    name = None
    created = getattr(msg, "forum_topic_created", None)
    edited = getattr(msg, "forum_topic_edited", None)
    if created:
        name = created.name
    elif edited and getattr(edited, "name", None):
        name = edited.name
    else:
        reply = getattr(msg, "reply_to_message", None)
        rc = getattr(reply, "forum_topic_created", None) if reply else None
        if rc:
            name = rc.name

    if name:
        key = match_topic_key(name)
        if key:
            _bind_topic(key, thread_id)
        subj = match_subject_name(name)
        if subj:
            set_if_changed("subj_topic:" + subj_slug(subj), thread_id)


def subj_slug(text):
    return re.sub(r"[^\w]", "", (text or "").lower())


def find_subject_topic(subject):
    """Topic thread ID set with '/topic set <name>' for this class, or ''."""
    slug = subj_slug(subject)
    if not slug:
        return ""
    with db() as c:
        rows = c.execute("SELECT key,value FROM settings WHERE key LIKE 'subj_topic:%'").fetchall()
    stored = {r["key"].split(":", 1)[1]: r["value"] for r in rows}
    if slug in stored:
        return stored[slug]
    for name, tid in stored.items():
        if len(name) >= 3 and (name in slug or slug in name):
            return tid
    return ""


async def topic_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/topic set <name>  |  /topic remove <name>  |  /topic list   (run 'set' inside the topic)."""
    msg = update.effective_message
    chat = update.effective_chat
    args = context.args or []
    action = args[0].lower() if args else "list"

    if action == "list":
        with db() as c:
            rows = c.execute("SELECT key,value FROM settings WHERE key LIKE 'subj_topic:%' ORDER BY key").fetchall()
        lines = [f"Forum: {get_forum_chat_id() or 'មិនទាន់កំណត់'}"]
        lines += [f"• {r['key'].split(':', 1)[1]} → {r['value']}" for r in rows] or ["(មិនទាន់មាន Topic)"]
        lines.append("\nប្រើ៖ /topic set english  (ក្នុង Topic ដែលចង់អោយ Alert)")
        return await msg.reply_text("\n".join(lines))

    if action in ("set", "remove") and len(args) >= 2:
        slug = subj_slug(" ".join(args[1:]))
        if not slug:
            return await msg.reply_text("ឈ្មោះមិនត្រឹមត្រូវ។ ឧ. /topic set english")
        if action == "remove":
            with db() as c:
                c.execute("DELETE FROM settings WHERE key=?", ("subj_topic:" + slug,))
            return await msg.reply_text(f"🗑 បានលុប Topic របស់ {slug}")

        if chat.type != ChatType.SUPERGROUP or not getattr(chat, "is_forum", False):
            return await msg.reply_text("សូមប្រើពាក្យបញ្ជានេះក្នុង Topic នៃ Forum Group។")
        thread_id = getattr(msg, "message_thread_id", None)
        if not thread_id:
            return await msg.reply_text("សូមផ្ញើក្នុង Topic ណាមួយ មិនមែន General ទេ។")
        current = get_forum_chat_id()
        if current and current != chat.id and not is_real_owner(update):
            return await msg.reply_text("Bot នេះត្រូវបានភ្ជាប់ជាមួយ Group ផ្សេងរួចហើយ។")
        set_setting("forum_chat_id", chat.id)
        set_setting("subj_topic:" + slug, thread_id)
        return await msg.reply_text(f"✅ មុខវិជ្ជា {slug} នឹង Alert នៅ Topic នេះ។")

    await msg.reply_text("ប្រើ៖ /topic set english | /topic remove english | /topic list")


# ------------------------ DEFAULT CLASS SCHEDULE -------------------------

DAY_CODES = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
OLD_SLOT_TIMES = ["18:00", "19:00", "20:00", "21:00"]  # first version (weekly), replaced below
START_HHMM = "06:00"   # Cambodia time
END_HHMM = "22:00"
INTERVAL_MIN = 15


def _slot_times():
    h, m = map(int, START_HHMM.split(":"))
    eh, em = map(int, END_HHMM.split(":"))
    t, end, out = h * 60 + m, eh * 60 + em, []
    while t <= end:
        out.append(f"{t // 60:02d}:{t % 60:02d}")
        t += INTERVAL_MIN
    return out


def seed_default_schedules(force=False):
    """Daily 06:00-22:00, one class every 15 minutes, rotating through all subjects.
    Returns number of reminders added."""
    if not force and setting("defaults_seeded", "") == "v2":
        return 0
    subjects = [sub for _, (_, subs) in DEPARTMENTS.items() for sub in subs]
    added = 0
    with db() as c:
        if setting("defaults_seeded", "") == "1":
            # Remove the first-version weekly defaults (single weekday, evening slots).
            for subject in subjects:
                c.execute(
                    "DELETE FROM schedules WHERE title=? AND subject=? AND time_hhmm IN (%s) AND days IN (%s)"
                    % (",".join("?" * len(OLD_SLOT_TIMES)), ",".join("?" * len(DAY_CODES))),
                    (f"Study {subject}", subject, *OLD_SLOT_TIMES, *DAY_CODES),
                )
        for i, hhmm in enumerate(_slot_times()):
            subject = subjects[i % len(subjects)]
            exists = c.execute(
                "SELECT 1 FROM schedules WHERE subject=? AND time_hhmm=? AND days='daily'", (subject, hhmm)
            ).fetchone()
            if exists:
                continue
            c.execute(
                "INSERT INTO schedules(title,subject,time_hhmm,days,topic_key,active) VALUES(?,?,?,?,?,1)",
                (f"Study {subject}", subject, hhmm, "daily", topic_for_subject(subject)),
            )
            added += 1
    set_setting("defaults_seeded", "v2")
    return added


async def defaults_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_real_owner(update):
        return await deny(update)
    n = seed_default_schedules(force=True)
    await update.effective_message.reply_text(
        f"✅ បានបង្កើត Reminder ថ្មី {n} (មុខវិជ្ជាដែលមានរួចត្រូវបានរំលង)។ មើលក្នុង 📅 Schedule។"
    )


# ----------------------------- BACKUP -----------------------------------

async def backup_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_real_owner(update):
        return await deny(update)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest = BACKUP_DIR / f"academy_{stamp}.sqlite3"
    try:
        import shutil
        shutil.copy2(DB_PATH, dest)
        await update.effective_message.reply_document(document=str(dest), caption="Database backup")
    except Exception as e:
        await update.effective_message.reply_text("Backup failed: " + str(e))


async def testalert_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """/testalert English  -> send a real lesson to that class's Group Topic NOW and show the exact result."""
    if not is_real_owner(update):
        return await deny(update)
    msg = update.effective_message
    subject = " ".join(context.args or []).strip()
    if not subject:
        return await msg.reply_text("ប្រើ៖ /testalert English")
    forum_id = get_forum_chat_id()
    topic = _resolve_topic(subject) if forum_id else ""
    info = (f"Forum: {forum_id or 'មិនទាន់កំណត់'}\nTopic: {topic or 'General/មិនទាន់កំណត់'}\n"
            f"Subject enabled: {'✅' if subject in selected_alert_subjects() else '❌ (បិទក្នុង Alert Subjects)'}")
    await msg.reply_text("🔎 កំពុងសាកល្បង...\n" + info)
    if not forum_id:
        return await msg.reply_text("❌ មិនទាន់ភ្ជាប់ Group។ ផ្ញើ /topic set " + subject.lower() + " ក្នុង Topic នៃ Group។")
    text, _ = await build_lesson(subject)
    try:
        await deliver_alert(context.application, forum_id, render_alert_header("🧪 TEST ALERT", subject), text, render_alert_footer(), topic, subject=subject, advance=False)
        await msg.reply_text(f"✅ បានផ្ញើទៅ Group Topic ជោគជ័យ។\nAI: {LAST_AI_INFO['provider'] or 'Library/Built-in'}"
                             + (f"\nAI errors: {LAST_AI_INFO['error']}" if LAST_AI_INFO["error"] else ""))
    except Exception as e:
        await msg.reply_text("❌ ផ្ញើទៅ Group មិនបាន៖ " + str(e)[:300]
                             + "\n\nពិនិត្យ៖ Bot ជា Admin (Post Messages), Topic មិនត្រូវបានបិទ, ហើយ /topic set ត្រូវបានធ្វើក្នុង Topic ត្រឹមត្រូវ។")


async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_real_owner(update):
        return await deny(update)
    ai = []
    if GEMINI_API_KEY.strip():
        ai.append("Gemini")
    if GROQ_API_KEY.strip():
        ai.append("Groq (fallback)")
    ai_status = " → ".join(ai) if ai else "Local Mode (no AI key)"
    forum_id = get_forum_chat_id()
    with db() as c:
        n_sched = c.execute("SELECT COUNT(*) FROM schedules WHERE active=1").fetchone()[0]
        sent_today = c.execute("SELECT COUNT(*) FROM schedules WHERE last_sent LIKE ?",
                               (datetime.now(LOCAL_TZ).date().isoformat() + "%",)).fetchone()[0]
        topics = c.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'subj_topic:%'").fetchone()[0]
    scheduler = app_scheduler_state(context.application)
    await update.effective_message.reply_text(
        f"✅ {APP_NAME} running\nAI: {ai_status}\n"
        f"Forum: {forum_id or 'Not configured'} | Topics bound: {topics}\n"
        f"Schedules active: {n_sched} | Sent today: {sent_today}\n"
        f"Scheduler: {scheduler} | Catch-up: {CATCHUP_MINUTES} min\n"
        f"Time now: {datetime.now(LOCAL_TZ).strftime('%Y-%m-%d %H:%M')} ({TIMEZONE_NAME})\n"
        f"Database: {DB_PATH}"
    )


def app_scheduler_state(app):
    task = app.bot_data.get("scheduler_task")
    if task is None:
        return "NOT STARTED"
    return "stopped ❌" if task.done() else "running ✅"


async def error_handler(update, context):
    log.exception("Unhandled exception", exc_info=context.error)
    try:
        if update and update.effective_message:
            await update.effective_message.reply_text("មានបញ្ហាបច្ចេកទេស។ សូមសាកម្ដងទៀត។")
    except Exception:
        pass


# ------------------- AUTO BACKUP / RESTORE (no more re-setting the group) -------------------
# Railway wipes local files on every redeploy unless a Volume is attached. To make the Group, Topics,
# Alert Times, photos, styles and progress survive, the bot keeps ONE pinned backup file in your private
# chat and restores it automatically when it starts with an empty database.
AUTO_BACKUP_ENABLED = os.getenv("AUTO_BACKUP", "1").strip() != "0"
AUTO_BACKUP_MINUTES = float(os.getenv("AUTO_BACKUP_MINUTES", "3"))
AUTO_BACKUP_NAME = "academy_autobackup.sqlite3.gz"


def _make_backup_file():
    import gzip, shutil
    tmp = DATA_DIR / "_autobackup.sqlite3"
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(tmp)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    gz = DATA_DIR / AUTO_BACKUP_NAME
    with open(tmp, "rb") as f, gzip.open(gz, "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g)
    tmp.unlink(missing_ok=True)
    return gz


async def auto_backup_now(app):
    if not (AUTO_BACKUP_ENABLED and _BACKUP_STATE["allowed"]):
        return False
    from telegram import InputMediaDocument
    gz = await asyncio.to_thread(_make_backup_file)
    if gz.stat().st_size > 45 * 1024 * 1024:
        log.warning("Auto backup too large for Telegram (%s bytes)", gz.stat().st_size)
        return False
    caption = "💾 Auto backup • " + datetime.now(LOCAL_TZ).strftime("%d/%m/%Y %H:%M")
    bot = app.bot
    mid = _BACKUP_STATE["msg_id"]
    if mid:
        try:
            with open(gz, "rb") as fh:
                await bot.edit_message_media(
                    chat_id=OWNER_ID, message_id=mid,
                    media=InputMediaDocument(fh, filename=AUTO_BACKUP_NAME, caption=caption))
            return True
        except Exception as e:
            log.info("Edit of backup message failed (%s); sending a new one", e)
    with open(gz, "rb") as fh:
        m = await bot.send_document(chat_id=OWNER_ID, document=fh, filename=AUTO_BACKUP_NAME,
                                    caption=caption, disable_notification=True)
    _BACKUP_STATE["msg_id"] = m.message_id
    try:
        await bot.pin_chat_message(chat_id=OWNER_ID, message_id=m.message_id, disable_notification=True)
    except Exception:
        log.exception("Could not pin the backup message")
    return True


async def auto_restore_if_fresh(app):
    """Empty database + a pinned backup in the owner's chat -> restore it."""
    if not (FRESH_DB and AUTO_BACKUP_ENABLED):
        return
    import gzip, shutil
    try:
        chat = await app.bot.get_chat(OWNER_ID)
        pm = getattr(chat, "pinned_message", None)
        doc = getattr(pm, "document", None) if pm else None
        if not doc or not (doc.file_name or "").startswith("academy_autobackup"):
            log.info("No pinned backup found: starting fresh")
            return
    except Exception as e:
        log.warning("Backup lookup failed (%s). Auto backup paused for this run.", e)
        _BACKUP_STATE["allowed"] = False
        return
    try:
        tg_file = await app.bot.get_file(doc.file_id)
        raw = gzip.decompress(bytes(await tg_file.download_as_bytearray()))
        tmp = DATA_DIR / "_restore.sqlite3"
        tmp.write_bytes(raw)
        chk = sqlite3.connect(tmp)
        try:
            ok = chk.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            chk.execute("SELECT count(*) FROM settings").fetchone()
        finally:
            chk.close()
        if not ok:
            raise RuntimeError("backup failed integrity check")
        shutil.copyfile(tmp, DB_PATH)
        tmp.unlink(missing_ok=True)
        init_db()
        _BACKUP_STATE["msg_id"] = pm.message_id
        log.info("Database restored from pinned backup")
        await app.bot.send_message(
            chat_id=OWNER_ID,
            text="♻️ បានស្តារ Group, Topic, Alert Times, រូបភាព និង Settings ពី Backup ដោយស្វ័យប្រវត្តិ។")
    except Exception as e:
        log.exception("Restore failed")
        _BACKUP_STATE["allowed"] = False  # never overwrite the good backup with an empty database
        try:
            await app.bot.send_message(chat_id=OWNER_ID, text="⚠️ ស្តារ Backup មិនបាន: " + str(e)[:200])
        except Exception:
            pass


async def auto_backup_loop(app):
    await asyncio.sleep(20)
    while True:
        try:
            st = _BACKUP_STATE
            if AUTO_BACKUP_ENABLED and st["allowed"]:
                try:
                    mt = DB_PATH.stat().st_mtime
                except OSError:
                    mt = 0.0
                now = time.time()
                due_urgent = st["urgent"] and now - st["last"] >= 20
                due_regular = mt > st["mtime"] and now - st["last"] >= AUTO_BACKUP_MINUTES * 60
                if due_urgent or due_regular:
                    st["urgent"] = False
                    st["last"] = now
                    if await auto_backup_now(app):
                        st["mtime"] = mt
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Auto backup loop error")
        await asyncio.sleep(15)


# ----------------------------- STARTUP ----------------------------------

async def post_init(app: Application):
    # post_init runs inside the application's event loop, before app.start().
    await auto_restore_if_fresh(app)  # empty DB after a redeploy -> restore Group/Topics/Alert Times
    app.bot_data["backup_task"] = asyncio.create_task(auto_backup_loop(app), name="sagura-backup")
    app.bot_data["scheduler_task"] = asyncio.create_task(
        scheduler_loop(app), name="sagura-scheduler"
    )
    log.info("AI: gemini=%s groq=%s | forum=%s", bool(GEMINI_API_KEY), bool(GROQ_API_KEY), get_forum_chat_id())
    log.info("Scheduler started")


async def post_stop(app: Application):
    """Runs on shutdown (e.g. Railway redeploy): save the latest settings one last time."""
    try:
        await asyncio.wait_for(auto_backup_now(app), timeout=12)
    except Exception:
        log.info("Final backup skipped")


async def post_shutdown(app: Application):
    bt = app.bot_data.get("backup_task")
    if bt and not bt.done():
        bt.cancel()
    task = app.bot_data.get("scheduler_task")
    if task and not task.done():
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def main():
    if not BOT_TOKEN or BOT_TOKEN == "PASTE_YOUR_NEW_BOT_TOKEN_HERE":
        raise SystemExit("Missing BOT_TOKEN. Add BOT_TOKEN in Railway Variables.")
    if not OWNER_ID:
        raise SystemExit("OWNER_ID មិនត្រឹមត្រូវទេ។ សូមពិនិត្យលេខ Telegram User ID នៅផ្នែក CONFIGURATION។")

    init_db()
    # Do not create dozens of reminder jobs automatically on a fresh Railway deploy.
    # Existing saved schedules remain active; legacy defaults can be opted into explicitly.
    if os.getenv("AUTO_SEED_SCHEDULES", "0").strip() == "1":
        seed_default_schedules()
    app = Application.builder().token(BOT_TOKEN).post_init(post_init).post_stop(post_stop).post_shutdown(post_shutdown).build()
    app.add_handler(CommandHandler("myid", myid_command))
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("backup", backup_command))
    app.add_handler(CommandHandler("topic", topic_command))
    app.add_handler(CommandHandler("defaults", defaults_command))
    app.add_handler(CommandHandler("lesson", lesson_command))
    app.add_handler(CommandHandler("testalert", testalert_command))
    app.add_handler(CommandHandler("sakura", sakura_command))
    app.add_handler(CommandHandler(["done", "cancel"], done_command, filters.ChatType.PRIVATE))
    app.add_handler(MessageHandler(filters.ChatType.SUPERGROUP, learn_topics), group=-1)
    app.add_handler(CallbackQueryHandler(callbacks))
    app.add_handler(MessageHandler(filters.Document.ALL & filters.ChatType.PRIVATE, handle_document))
    app.add_handler(MessageHandler(filters.PHOTO & filters.ChatType.PRIVATE, handle_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND & filters.ChatType.PRIVATE, handle_text))
    app.add_error_handler(error_handler)

    log.info("Starting %s", APP_NAME)
    app.run_polling(drop_pending_updates=True, allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
