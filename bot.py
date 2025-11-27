#!/usr/bin/env python3
import os
import asyncio
import sqlite3
import uuid
import logging
import time
from datetime import datetime, timezone, timedelta
from aiogram import Bot, Dispatcher, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, FSInputFile
)
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.utils import ImageReader
from reportlab.lib.colors import black, red, white, HexColor, Color 
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from dotenv import load_dotenv

# Настройка логирования
logging.basicConfig(level=logging.INFO)

# ------------------ Управление Состояниями (FSM) ------------------
class UserStates(StatesGroup):
    """Класс для хранения состояний пользователей"""
    MENU = State()
    AGREE_POLICY = State() # Ожидание согласия с политикой
    WAITING_FOR_PHOTO = State()
    WAITING_FOR_PAYMENT_CONFIRMATION = State()
    AWAITING_SUPPORT_MESSAGE = State() # Ожидание сообщения для поддержки

class AdminStates(StatesGroup):
    """Класс для хранения состояния администратора при ответе"""
    REPLYING_TO_USER = State() # Администратор отвечает пользователю

# ------------------ Настройки ------------------
load_dotenv()
TG_TOKEN = os.getenv("TG_TOKEN")
if not TG_TOKEN:
    raise SystemExit("TG_TOKEN not set in env")

# Преобразование строки ID в список чисел
ADMIN_IDS = list(map(int, os.getenv("ADMIN_IDS", "935939738").split(",")))
PRICE_KZT = int(os.getenv("PRICE_KZT", "1000"))
KZ_CARD = os.getenv("KZ_CARD", "4400430271147016")
SERVICE_NAME = "DeepSecure KZ"
TMP_DIR = os.getenv("TMP_DIR", "tmp_deepsecure")
DB_FILE = os.path.join(TMP_DIR, "deepsecure.db")
DEFAULT_LANG = "ru"
LANGUAGES = ["ru", "kz", "en"]

# Использование exist_ok=True для избежания FileExistsError
os.makedirs(TMP_DIR, exist_ok=True)
PHOTOS = os.path.join(TMP_DIR, "photos"); os.makedirs(PHOTOS, exist_ok=True)
PDFS = os.path.join(TMP_DIR, "pdfs"); os.makedirs(PDFS, exist_ok=True)

# Регистрация шрифтов (обязательно для кириллицы!)
try:
    # Убедитесь, что эти файлы .ttf существуют в директории скрипта!
    pdfmetrics.registerFont(TTFont('DejaVuSans', 'DejaVuSans.ttf'))
    pdfmetrics.registerFont(TTFont('DejaVuSansBold', 'DejaVuSans-Bold.ttf'))
    FONT_NAME = "DejaVuSans"
    FONT_NAME_BOLD = "DejaVuSansBold"
    logging.info("Using DejavuSans fonts for Cyrillic support.")
except Exception as e:
    logging.warning(f"DejaVuSans fonts not found ({e}). Using Helvetica. Cyrillic may not display correctly.")
    FONT_NAME = "Helvetica"
    FONT_NAME_BOLD = "Helvetica-Bold"

# ------------------ Защита от спама ------------------
user_requests = {}

def check_rate_limit(user_id: int) -> bool:
    """Проверка лимита запросов (не более 5 в минуту)"""
    now = time.time()
    if user_id not in user_requests:
        user_requests[user_id] = []
    
    # Удаляем старые запросы
    user_requests[user_id] = [t for t in user_requests[user_id] if now - t < 60]
    
    if len(user_requests[user_id]) >= 5:
        return False
    
    user_requests[user_id].append(now)
    return True

# ------------------ Тексты ------------------
TEXTS = {
    "welcome": {"ru": f"👋 Добро пожаловать в {SERVICE_NAME}!", "kz": f"👋 {SERVICE_NAME}-ге қош келдіңіз", "en": f"👋 Welcome to {SERVICE_NAME}"},
    "open_menu": {"ru": "🎯 Выберите действие:", "kz": "🎯 Әрекетті таңдаңыз:", "en": "🎯 Select action:"},
    "scan_start": {"ru": "Начинаем сканирование…", "kz": "Сканерлеуді бастаймыз…", "en": "Starting scan..."},
    "scan_done": {"ru": "Сканирование завершено.", "kz": "Сканерлеу аяқталды.", "en": "Scan completed."},
    "pay_prompt": {"ru": "Предварительный отчёт готов. Оплатите, чтобы получить полный PDF.", "kz": "Алдын ала есеп дайын. Толық PDF алу үшін төлеңіз.", "en": "Preliminary report is ready. Pay to get full PDF."},
    "upload_prompt": {"ru": "Нажмите кнопку, чтобы загрузить фото для проверки.", "kz": "Сканерлеу үшін фотосуретті жүктеу үшін батырманы басыңыз.", "en": "Click the button to upload a photo for checking."},
    "upload_active": {"ru": "📤 **ОТПРАВЬТЕ ФОТО** для проверки.\n\n_Примечание: Используйте сжатое фото (не файл), чтобы бот мог его обработать._", "kz": "📤 **Тексеру үшін ФОТО ЖІБЕРІҢІЗ.**\n\n_Ескерту: Бот өңдей алатындай сығылған фотосуретті пайдаланыңыз (файл емес)._", "en": "📤 **SEND A PHOTO** for verification.\n\n_Note: Use a compressed photo (not a file) so the bot can process it._"},
    "no_reports": {"ru": "У вас ещё нет отчётов.", "kz": "Сізде әлі есептер жоқ.", "en": "You have no reports yet."},
    "menu_back_info": {"ru": "Вы вернулись в меню. Выберите действие ниже:", "kz": "Сіз мәзірге оралдыңыз. Төменде әрекетті таңдаңыз:", "en": "Returned to menu. Select an action below:"},
    "queue_empty": {"ru": "Очередь заявок пуста ✅", "kz": "Өтініштер кезегі бос ✅", "en": "Request queue is empty ✅"},
    "request_processed": {"ru": "Заявка `{}` обработана.", "kz": "Өтініш `{}` өңделді.", "en": "Request `{}` processed."},
    "payment_details": {"ru": "Для получения полного отчёта, пожалуйста, переведите сумму `{price} ₸` на карту:\n\n💳 **Номер карты:** `{card}`\n\n**После перевода** нажмите кнопку **«{confirm_btn}»**.",
                        "kz": "Толық есеп алу үшін `{price} ₸` соманы картаға аударыңыз:\n\n💳 **Карта нөмірі:** `{card}`\n\n**Аударғаннан кейін** **«{confirm_btn}»** батырмасын басыңыз.",
                        "en": "To receive the full report, please transfer `{price} ₸` to the card:\n\n💳 **Card number:** `{card}`\n\n**After the transfer** click the **«{confirm_btn}»** button."},
    "payment_cancelled": {"ru": "Оплата отменена. Вы вернулись в меню проверки.", "kz": "Төлем тоқтатылды. Сіз тексеру мәзіріне оралдыңыз.", "en": "Payment cancelled. You are back to the check menu."},
    "cleanup_all_confirm": {"ru": "Подтвердите: Вы уверены, что хотите удалить **ВСЕ** заявки (включая активные)?",
                            "kz": "Растаңыз: **БАРЛЫҚ** өтініштерді (соның ішінде белсенділерін) жойғыңыз келетініне сенімдісіз бе?",
                            "en": "Confirm: Are you sure you want to delete **ALL** requests (including active ones)?"},
    "cleanup_all_done": {"ru": "Удалено {count} заявок и связанных файлов. База данных очищена.",
                            "kz": "{count} өтініштер мен байланысты файлдар жойылды. Дерекқор тазаланды.", "en": "Deleted {count} requests and associated files. Database cleaned."},
    "support_active": {"ru": "💬 **Напишите свой вопрос или сообщение для поддержки.**\n\nАдминистратор ответит вам при первой возможности.\n\n_Нажмите «Вернуться в меню», чтобы отменить отправку._",
                      "kz": "💬 **Қолдау қызметіне сұрағыңызды немесе хабарламаңызды жазыңыз.**\n\nӘкімші мүмкіндігінше тез жауап береді.\n\n_Жіберуді тоқтату үшін «Мәзірге оралу» батырмасын басыңыз._",
                      "en": "💬 **Write your question or message for support.**\n\nAn administrator will reply to you as soon as possible.\n\n_Click 'Back to menu' to cancel the submission._"},
    "support_sent": {"ru": "✅ Ваше сообщение отправлено администраторам. Ожидайте ответа.", "kz": "✅ Сіздің хабарламаңыз әкімшілерге жіберілді. Жауап күтіңіз.", "en": "✅ Your message has been sent to the administrators. Await a response."},
    "awaiting_info": {"ru": "⏳ **Ожидайте проверки оплаты.** Заявка `{rid}` в очереди.\n\nПроверка обычно занимает до **30 минут**, но может достигать **24 часов** в часы пик.",
                      "kz": "⏳ **Төлем тексеруін күтіңіз.** `{rid}` өтінімі кезекте.\n\nТексеру әдетте **30 минутқа** дейін созылады, бірақ ең көп уақытта **24 сағатқа** жетуі мүмкін.",
                      "en": "⏳ **Awaiting payment verification.** Request `{rid}` is in the queue.\n\nVerification usually takes up to **30 minutes**, but can take up to **24 hours** during peak times."},
    "photo_only_warning": {"ru": "⚠️ **СИСТЕМА ОЖИДАЕТ ТОЛЬКО ГРАФИЧЕСКИЕ ДАННЫЕ.**\n\nПожалуйста, отправьте фото для проверки или вернитесь в меню.",
                           "kz": "⚠️ **ЖҮЙЕ ТЕК ГРАФИКАЛЫҚ ДЕРЕКТЕРДІ КҮТУДЕ.**\n\nТексеру үшін фотосурет жіберіңіз немесе мәзірге оралыңыз.",
                           "en": "⚠️ **SYSTEM AWAITS GRAPHIC DATA ONLY.**\n\nPlease send a photo for verification or return to the menu."},
    "policy_disclaimer": {"ru": "🔒 **Политика конфиденциальности**\n\nПродолжая, Вы соглашаетесь с тем, что Ваше фото будет временно храниться на наших серверах для проведения проверки и будет удалено после завершения процесса. Мы не передаем Ваши данные третьим лицам.\n\nНажмите «Согласен», чтобы продолжить.",
                          "kz": "🔒 **Құпиялылық саясаты**\n\nЖалғастыра отырып, Сіз фотосуретiңiздiң тексеру үшін біздің серверлерде уақытша сақталатынына және процесс аяқталғаннан кейін жойылатынына келісесіз. Біз Сіздің деректеріңізді үшінші тұлғаларға бермейміз.\n\nЖалғастыру үшін «Келісемін» батырмасын басыңыз.",
                          "en": "🔒 **Privacy Policy**\n\nBy proceeding, you agree that your photo will be temporarily stored on our servers for verification and will be deleted after the process is complete. We do not share your data with third parties.\n\nClick 'I agree' to proceed."},
    "report_ready": {"ru": "✅ **Ваш отчет готов!**\n\nОтчет `{rid}` завершен и доступен для просмотра.",
                    "kz": "✅ **Сіздің есебіңіз дайын!**\n\n`{rid}` есебі аяқталды және қарауға дайын.",
                    "en": "✅ **Your report is ready!**\n\nReport `{rid}` has been completed and is available for viewing."},
    "rate_limit_exceeded": {"ru": "⚠️ **Слишком много запросов.**\n\nПожалуйста, подождите минуту перед следующей попыткой.",
                           "kz": "⚠️ **Сұраулар тым көп.**\n\nКелесі әрекетті жасау алдында бір минут күтіңіз.",
                           "en": "⚠️ **Too many requests.**\n\nPlease wait a minute before your next attempt."},
    "new_user_welcome": {
        "ru": f"""👋 **Добро пожаловать в {SERVICE_NAME}!**

Я ваш AI-помощник для проверки цифровой безопасности. 
Помогу узнать, не попали ли ваши фото в утечки данных.

⚡ **Быстрый старт:**
• Нажмите '🔎 Проверка утечки лица' для начала
• Согласитесь с политикой конфиденциальности  
• Отправьте фото для анализа
• Получите отчет через 2-3 минуты

🔒 **Ваши данные в безопасности**
Все фото удаляются после анализа""",
        "kz": f"""👋 **{SERVICE_NAME}-ге қош келдіңіз!**

Мен сіздің сандық қауіпсіздігіңізді тексеруге көмектесетін AI көмекшісімін.
Сіздің фотосуреттеріңіздің деректер ағындарына түскен-түспегенін білуге көмектесемін.

⚡ **Жылдам бастау:**
• Бастау үшін '🔎 Беттің ағатуы' батырмасын басыңыз
• Құпиялылық саясатымен келісіңіз
• Талдау үшін фотосурет жіберіңіз  
• 2-3 минут ішінде есеп алыңыз

🔒 **Сіздің деректеріңіз қауіпсіз**
Барлық фотосуреттер талдаудан кейін жойылады""",
        "en": f"""👋 **Welcome to {SERVICE_NAME}!**

I'm your AI assistant for digital security checks.
I help you find out if your photos have been leaked in data breaches.

⚡ **Quick Start:**
• Click '🔎 Face leak check' to begin
• Agree to the privacy policy
• Send a photo for analysis
• Get your report in 2-3 minutes

🔒 **Your Data is Safe**
All photos are deleted after analysis"""
    }
}

# Button labels localized
BUTTONS = {
    "menu": {"ru": "📋 Меню", "kz": "📋 Мәзір", "en": "📋 Menu"},
    "face_check": {"ru": "🔎 Проверка утечки лица", "kz": "🔎 Беттiң ағатуы", "en": "🔎 Face leak check"},
    "my_report": {"ru": "📄 Мой отчёт", "kz": "📄 Менің есебім", "en": "📄 My report"},
    "language": {"ru": "🌐 Язык", "kz": "🌐 Тіл", "en": "🌐 Language"},
    "support": {"ru": "💬 Поддержка", "kz": "💬 Қолдау", "en": "💬 Support"},
    "admin_panel": {"ru": "⚙️ Админ-панель", "kz": "⚙️ Админ-панелі", "en": "⚙️ Admin panel"},
    "upload_photo": {"ru": "📸 Загрузить фото", "kz": "📸 Фото жіберу", "en": "📸 Upload photo"},
    "pay": {"ru": "💳 Оплатить", "kz": "💳 Төлеу", "en": "💳 Pay"},
    "paid_confirm": {"ru": "✅ Я оплатил", "kz": "✅ Төледім", "en": "✅ I paid"},
    "cancel_payment": {"ru": "❌ Отменить оплату", "kz": "❌ Төлемді тоқтату", "en": "❌ Cancel payment"},
    "menu_back": {"ru": "⬅️ Вернуться в меню", "kz": "⬅️ Мәзірге оралу", "en": "⬅️ Back to menu"},
    # admin panel main
    "adm_requests": {"ru": "📬 Заявки (новые)", "kz": "📬 Жаңа өтініштер", "en": "📬 Requests"},
    "adm_confirm": {"ru": "✔ Подтвердить оплату", "kz": "✔ Төлемді растау", "en": "✔ Confirm"},
    "adm_reject": {"ru": "❌ Отклонить", "kz": "❌ Оқтан алу", "en": "❌ Reject"},
    "adm_view": {"ru": "📄 Просмотреть PDF", "kz": "📄 PDF қарау", "en": "📄 View PDF"},
    "adm_stats": {"ru": "📊 Статистика", "kz": "📊 Статистика", "en": "📊 Stats"},
    "adm_users": {"ru": "👥 Список пользователей", "kz": "👥 Қолданушылар", "en": "👥 Users"},
    "adm_cleanup": {"ru": "🚮 Чистка старых заявок", "kz": "🚮 Ескi өтініштерді тазалау", "en": "🚮 Cleanup"},
    "adm_cleanup_all": {"ru": "💣 Удалить ВСЕ заявки", "kz": "💣 Барлық өтініштерді жою", "en": "💣 Delete ALL requests"},
    "adm_refresh": {"ru": "🔄 Обновить панель", "kz": "🔄 Панельді жаңарту", "en": "🔄 Refresh"},
    "adm_next": {"ru": "➡️ Следующая заявка", "kz": "➡️ Келесі өтініш", "en": "➡️ Next request"},
    "adm_reply": {"ru": "↩️ Ответить", "kz": "↩️ Жауап беру", "en": "↩️ Reply"},
    "adm_reply_cancel": {"ru": "❌ Отмена", "kz": "❌ Тоқтату", "en": "❌ Cancel"},
    "agree_policy": {"ru": "✅ Согласен и продолжить", "kz": "✅ Келісемін және жалғастыру", "en": "✅ I agree and continue"},
    # Новые кнопки
    "check_status": {"ru": "📊 Статус заявки", "kz": "📊 Өтініш күйі", "en": "📊 Request status"},
    "reports_history": {"ru": "📚 История отчетов", "kz": "📚 Есептер тарихы", "en": "📚 Reports history"},
}

# ------------------ База данных ------------------
def get_conn():
    con = sqlite3.connect(DB_FILE, timeout=10)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    con = get_conn()
    cur = con.cursor()
    cur.execute(f"CREATE TABLE IF NOT EXISTS users (user_id INTEGER PRIMARY KEY, lang TEXT DEFAULT '{DEFAULT_LANG}', username TEXT, reply_to_id INTEGER DEFAULT 0)")
    try:
        cur.execute("ALTER TABLE users ADD COLUMN username TEXT")
    except sqlite3.OperationalError: pass
    try:
        cur.execute("ALTER TABLE users ADD COLUMN reply_to_id INTEGER DEFAULT 0")
    except sqlite3.OperationalError: pass
    cur.execute("""CREATE TABLE IF NOT EXISTS reports (
        id TEXT PRIMARY KEY,
        user_id INTEGER,
        created TEXT,
        status TEXT,
        photo_path TEXT,
        pdf_path TEXT,
        lang TEXT
    )""")
    con.commit(); cur.close(); con.close()

def user_set_lang(user_id:int, lang:str):
    with get_conn() as c:
        c.execute("UPDATE users SET lang=? WHERE user_id=?",(lang, user_id))

def user_get_lang(user_id:int):
    with get_conn() as c:
        r = c.execute("SELECT lang FROM users WHERE user_id=?",(user_id,)).fetchone()
        return r["lang"] if r else DEFAULT_LANG

def user_set_support_message_id(user_id: int, msg_id: int):
    with get_conn() as c:
        c.execute("UPDATE users SET reply_to_id=? WHERE user_id=?", (msg_id, user_id))

def user_get_support_message_id(user_id: int):
    with get_conn() as c:
        r = c.execute("SELECT reply_to_id FROM users WHERE user_id=?", (user_id,)).fetchone()
        return r["reply_to_id"] if r else 0

def create_report(user_id:int, photo_path:str, lang:str):
    rid = str(uuid.uuid4())[:12]
    with get_conn() as c:
        c.execute("INSERT INTO reports (id,user_id,created,status,photo_path,lang) VALUES (?,?,?,?,?,?)",
                  (rid,user_id,datetime.now(timezone.utc).isoformat(),"pending",photo_path,lang))
    return rid

def set_report_status(rid:str,status:str,pdf_path=None):
    with get_conn() as c:
        if pdf_path is not None:
            c.execute("UPDATE reports SET status=?, pdf_path=? WHERE id=? AND status NOT IN ('done', 'rejected')", (status, pdf_path, rid))
        else:
            c.execute("UPDATE reports SET status=? WHERE id=? AND status NOT IN ('done', 'rejected')", (status, rid))

def get_report(rid:str):
    with get_conn() as c:
        r = c.execute("SELECT * FROM reports WHERE id=?", (rid,)).fetchone()
        return dict(r) if r else None

def get_last_report(user_id:int):
    with get_conn() as c:
        r = c.execute("SELECT * FROM reports WHERE user_id=? ORDER BY created DESC LIMIT 1", (user_id,)).fetchone()
        return dict(r) if r else None

def get_user_reports(user_id: int, limit=10):
    """Все отчеты пользователя"""
    with get_conn() as c:
        r = c.execute("SELECT * FROM reports WHERE user_id=? ORDER BY created DESC LIMIT ?", (user_id, limit)).fetchall()
        return [dict(x) for x in r]

def get_pending_reports_count():
    """Считает общее количество заявок, ожидающих обработки (partial/awaiting)."""
    with get_conn() as c:
        r = c.execute("SELECT COUNT(id) as c FROM reports WHERE status IN ('awaiting','partial')").fetchone()
        return r['c'] if r else 0

def get_reports_for_admin_queue(statuses=('awaiting', 'partial')):
    """Возвращает все заявки в активной очереди, отсортированные по дате создания."""
    statuses_q = ','.join('?' * len(statuses))
    with get_conn() as c:
        query = f"SELECT id, user_id, created, status, lang FROM reports WHERE status IN ({statuses_q}) ORDER BY created ASC"
        rows = c.execute(query, statuses).fetchall()
        return [dict(row) for row in rows]

def get_next_report_id_in_queue(current_rid=None):
    """
    Получает ID следующей заявки. Если current_rid не указан, возвращает самый старый.
    """
    queue = get_reports_for_admin_queue()
    if not queue:
        return None

    current_index = -1
    for i, report in enumerate(queue):
        if report['id'] == current_rid:
            current_index = i
            break

    if current_index != -1 and current_index < len(queue) - 1:
        return queue[current_index + 1]['id']

    return queue[0]['id']

def get_report_for_admin_display(rid):
    with get_conn() as c:
        r = c.execute("SELECT id, user_id, created, status, lang, photo_path, pdf_path FROM reports WHERE id=?", (rid,)).fetchone()
        return dict(r) if r else None

def get_all_users(limit=200):
    with get_conn() as c:
        r = c.execute("SELECT user_id, lang, username FROM users ORDER BY user_id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(x) for x in r]

def get_stats():
    with get_conn() as c:
        users_count = c.execute("SELECT COUNT(user_id) FROM users").fetchone()[0]
        reports_total = c.execute("SELECT COUNT(id) FROM reports").fetchone()[0]
        reports_done = c.execute("SELECT COUNT(id) FROM reports WHERE status='done'").fetchone()[0]
        reports_awaiting = c.execute("SELECT COUNT(id) FROM reports WHERE status='awaiting'").fetchone()[0]
        return users_count, reports_total, reports_done, reports_awaiting

def cleanup_all_reports():
    with get_conn() as c:
        rows = c.execute("SELECT id, photo_path, pdf_path FROM reports").fetchall()
        count = len(rows)
        for r in rows:
            try:
                if r['pdf_path'] and os.path.exists(r['pdf_path']): os.remove(r['pdf_path'])
                if r['photo_path'] and os.path.exists(r['photo_path']): os.remove(r['photo_path'])
            except Exception: pass
        c.execute("DELETE FROM reports")
        return count

def cleanup_old_reports(days=30):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    cutoff_iso = cutoff.isoformat()
    with get_conn() as c:
        rows = c.execute("SELECT id, pdf_path, photo_path FROM reports WHERE created<? AND status IN ('rejected','done')", (cutoff_iso,)).fetchall()
        ids = [r['id'] for r in rows]
        for r in rows:
            try:
                if r['pdf_path'] and os.path.exists(r['pdf_path']): os.remove(r['pdf_path'])
                if r['photo_path'] and os.path.exists(r['photo_path']): os.remove(r['photo_path'])
            except Exception: pass
        if ids:
            c.execute("DELETE FROM reports WHERE id IN ({})".format(",".join("?"*len(ids))), ids)
        return len(ids)

def update_scan_progress(rid: str, progress: int):
    """Обновление прогресса сканирования в БД"""
    with get_conn() as c:
        c.execute("UPDATE reports SET scan_progress=? WHERE id=?", (progress, rid))

# ------------------ Уведомления и напоминания ------------------
async def notify_report_ready(user_id: int, rid: str, lang: str):
    """Уведомление когда отчет готов"""
    text = TEXTS["report_ready"][lang].format(rid=rid)
    try:
        await bot.send_message(user_id, text, parse_mode="Markdown")
    except Exception as e:
        logging.error(f"Failed to send report ready notification: {e}")

async def send_reminder(user_id: int, rid: str, lang: str):
    """Напоминание о неоплаченном отчете через 1 час"""
    await asyncio.sleep(3600)  # 1 час
    report = get_report(rid)
    if report and report['status'] == 'partial':
        text = f"⏰ Напоминание: отчет `{rid}` ожидает оплаты"
        try:
            await bot.send_message(user_id, text)
        except Exception as e:
            logging.error(f"Failed to send reminder: {e}")

# ------------------ Авто-очистка старых файлов ------------------
async def auto_cleanup_photos():
    """Автоматическая очистка фото старше 7 дней"""
    cutoff = datetime.now(timezone.utc) - timedelta(days=7)
    cutoff_iso = cutoff.isoformat()
    with get_conn() as c:
        rows = c.execute("SELECT id, photo_path FROM reports WHERE created<? AND status IN ('done','rejected')", (cutoff_iso,)).fetchall()
        for r in rows:
            try:
                if r['photo_path'] and os.path.exists(r['photo_path']):
                    os.remove(r['photo_path'])
            except Exception as e:
                logging.error(f"Failed to remove old photo: {e}")

async def scheduler():
    """Фоновая задача для автоматической очистки"""
    while True:
        await asyncio.sleep(24 * 3600)  # 24 часа
        await auto_cleanup_photos()

# ------------------ PDF ------------------
def generate_safe_logs(rid:str, username:str, is_full:bool=False):
    """Генерирует лог-файл и резюме для вставки в PDF."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    header = f"[{SERVICE_NAME}] АНАЛИТИЧЕСКИЙ ПРОТОКОЛ {rid}\nСубъект анализа: {username}\nДата Запроса: {now}\n\n"

    if is_full:
        summary_text = (
            "**STATUS: FULL ACCESS GRANTED**\n"
            "**Окончательный Уровень Угрозы (Risk Score): 9.1 / 10** (Критический)\n"
            "**Сводка:** Обнаружено **4** подтвержденных инцидента утечки. Присутствует **ПРЯМОЕ СОВПАДЕНИЕ БИОМЕТРИЧЕСКИХ ДАННЫХ**.\n"
            "**Вектор Компрометации:** Неавторизованные сетевые сегменты (Deep Web, DCI-19). Материалы доступны третьим лицам.\n"
            "**Рекомендация:** Начат Протокол Нейтрализации №7. **Немедленно ознакомьтесь с полными URL и инструкциями по удалению.**"
        )
        intro_body = [
            "[SYS] Init DeepTrace Core (v1.5.0-A): SUCCESS",
            "[CORE] Input Hash Verification: OK (Integrity Check Passed)",
            "[SCAN] Biometric Signature Extraction: ACTIVE",
            "[SCAN] Multilayer Cross-Reference Indexing: COMPLETE",
        ]
        full_body = [
            "[TRACE] Biometric Match Confidence: 98.7% (High)",
            "[TRACE] Image Fingerprint Hits: **4 CONFIRMED INSTANCES** (Including high-res originals)",
            "[NET] Deep Web Segment Scan (DCI-19): **DIRECT URLS DISCOVERED**",
            "[NET] Unauthorized Database Check: **POSITIVE** (Copies Found)",
            "[MOD] Threat Assessment Final Score: 9.1/10",
            f"[FINAL] Protocol Completed. Full Data Release Authorized ({now})",
        ]
        logs_body = intro_body + full_body
    else:
        summary_text = (
            "**STATUS: ACCESS PARTIALLY DENIED**\n"
            "**Предварительный Уровень Угрозы (Risk Score): 9.1 / 10**\n"
            "**Сводка:** Сканирование **КОНФИРМИРОВАЛО НАРУШЕНИЕ ЦЕЛОСТНОСТИ ДАННЫХ.** Обнаружено **СУЩЕСТВЕННОЕ СОВПАДЕНИЕ**.\n"
            "**Вектор Угрозы:** Утечка трассирована до **ЗАКРЫТЫХ КИБЕРСЕТЕЙ**. Точный источник и URL **ЗАСЕКРЕЧЕНЫ**.\n"
            "❗ **КРИТИЧЕСКИЙ ВЕКТОР УГРОЗЫ.** Для получения полного списка ресурсов, протокола удаления (Disinfection Protocol) и рекомендаций по безопасности **ТРЕБУЕТСЯ КЛЮЧ АВТОРИЗАЦИИ.**"
        )
        intro_body = [
            "[SYS] Init DeepTrace Core (v1.5.0-A): SUCCESS",
            "[CORE] Input Hash Verification: OK (Integrity Check Passed)",
            "[SCAN] Biometric Signature Extraction: ACTIVE",
            "[SCAN] Multilayer Cross-Reference Indexing: COMPLETE",
        ]
        teasing_body = [
            "[TRACE] Biometric Match Confidence: **CONFIRMED (98.7%+)**", 
            "[TRACE] Image Fingerprint Hits: **MULTIPLE INSTANCES FOUND...**", 
            "[NET] Deep Web Segment Scan (DCI-19): **VULNERABILITY IDENTIFIED**",
            "[NET] Unauthorized Database Check: **STATUS PENDING ACCESS**",
            "..................................................................",
            "[MOD] Threat Assessment Progress: **75%**",
            f"[FINAL] **ACCESS RESTRICTED. AWAITING AUTHORIZATION KEY** ({now})", 
        ]
        logs_body = intro_body + teasing_body

    return summary_text, header + "\n" + "\n".join(logs_body)

def generate_pdf(rid:str, username:str, photo_path:str, logs_tuple:tuple, is_full_report:bool=False):
    """
    Генерирует PDF-отчет на ОДНОЙ странице A4, используя TextObject
    для точного позиционирования. Логи будут обрезаны при переполнении.
    """
    summary_text, logs_text = logs_tuple
    pdf_path = os.path.join(PDFS, f"{rid}.pdf")
    c = canvas.Canvas(pdf_path, pagesize=A4)
    w,h = A4

    # --- ЦВЕТА И СТИЛИ ---
    BG_COLOR = HexColor('#151A21') 
    ACCENT_COLOR = HexColor('#00F0FF')
    CRITICAL_COLOR = HexColor('#FF3333') 
    WHITE = HexColor('#EAEAEA')
    MARGIN_X = 40
    MARGIN_Y_TOP = 40 

    # ------------------- ОДНА СТРАНИЦА: Титул, Фото, Резюме, Логи -------------------

    # Фон 
    c.setFillColor(BG_COLOR)
    c.rect(0,0,w,h,fill=1,stroke=0)

    # --- БЛОК 1: ЗАГОЛОВКИ И ИНФОРМАЦИЯ О СУБЪЕКТЕ ---

    HEADER_Y = h - MARGIN_Y_TOP
    current_y = HEADER_Y

    # Заголовок (Строка 1)
    c.setFillColor(ACCENT_COLOR)
    c.setFont(FONT_NAME_BOLD, 24) 
    c.drawString(MARGIN_X, current_y, f"{SERVICE_NAME} :: Digital Integrity Protocol")
    current_y -= 30

    # Подзаголовки (Строки 2, 3)
    c.setFillColor(WHITE)
    c.setFont(FONT_NAME, 10) 
    c.drawString(MARGIN_X, current_y, "ID Транзакции: " + rid)
    current_y -= 15
    c.drawString(MARGIN_X, current_y, "Субъект: " + username)
    current_y -= 30 

    # --- БЛОК 2: ИЗОБРАЖЕНИЕ ---

    IMG_SIZE = 140
    IMG_X = w - IMG_SIZE - MARGIN_X
    # Координата Y для нижнего края фото (отступ от футера + 50)
    IMG_Y_BOTTOM = h - MARGIN_Y_TOP - 15 - IMG_SIZE - 5 

    # Координата Y для начала текста резюме (НИЖЕ ФОТО)
    text_start_y_below_photo = IMG_Y_BOTTOM - 25 

    # Выбираем, что ниже: конец заголовков (current_y) или зона под фото
    # Это гарантирует, что текст не начнется выше, чем нижний край фото
    current_y = min(current_y, text_start_y_below_photo) 

    try:
        if photo_path and os.path.exists(photo_path):
            # Рисуем фото
            c.drawImage(
                ImageReader(photo_path), 
                IMG_X, IMG_Y_BOTTOM, 
                IMG_SIZE, IMG_SIZE, 
                preserveAspectRatio=True
            )
            c.setStrokeColor(CRITICAL_COLOR) 
            c.setLineWidth(2) 
            # Рамка
            c.rect(IMG_X - 5, IMG_Y_BOTTOM - 5, IMG_SIZE + 10, IMG_SIZE + 10, fill=0, stroke=1)
    except Exception as e:
        logging.error(f"Error drawing image in PDF: {e}")

    # --- БЛОК 3: РЕЗЮМЕ АНАЛИЗА ---

    # Теперь current_y гарантированно находится под изображением
    text_obj = c.beginText(MARGIN_X, current_y)
    text_obj.setFont(FONT_NAME, 11) 
    text_obj.setFillColor(WHITE)
    text_obj.setLeading(15) 

    for line in summary_text.split('\n'):
        font = FONT_NAME; size = 11; color = WHITE

        # Акцентные строки
        if line.startswith("**STATUS:"):
            color = CRITICAL_COLOR; font = FONT_NAME_BOLD; size = 13
            # Дополнительный отступ перед STATUS для аккуратности
            text_obj.setTextOrigin(MARGIN_X, text_obj.getY() - 5) 
        elif line.startswith("---"): # Убираем лишние разделители
            text_obj.setTextOrigin(MARGIN_X, text_obj.getY() - 10) 
            continue
        elif "Risk Score" in line:
            color = ACCENT_COLOR; size = 12 
        elif line.startswith("❗") or "КРИТИЧЕСКИЙ ВЕКТОР" in line:
            color = CRITICAL_COLOR; font = FONT_NAME_BOLD; size = 12 

        # Очистка и отрисовка
        display_line = line.replace('***','').replace('**','').replace('---', '')
        text_obj.setFont(font, size)
        text_obj.setFillColor(color)
        text_obj.textLine(display_line)

    c.drawText(text_obj)
    current_y = text_obj.getY() # Конец резюме

    # ------------------- БЛОК 4: ОГРАНИЧЕНИЕ / ЛОГИ -------------------

    if not is_full_report:

        # --- ОГРАНИЧЕНИЕ (ПРОБНАЯ ВЕРСИЯ) ---
        BOX_HEIGHT = 150 
        BOX_Y = current_y - 20 - BOX_HEIGHT # Начинаем ниже резюме

        if BOX_Y < 50: BOX_Y = 50 

        c.setFillColor(Color(0.09, 0.1, 0.13, alpha=0.95)) 
        c.rect(30, BOX_Y, w-60, BOX_HEIGHT, fill=1, stroke=0)
        c.setFillAlpha(1.0) 

        # Текст ограничения
        c.setFillColor(CRITICAL_COLOR)
        c.setFont(FONT_NAME_BOLD, 28) 
        c.drawCentredString(w/2, BOX_Y + BOX_HEIGHT/2 + 25, "ACCESS DENIED [403]")

        c.setFillColor(ACCENT_COLOR)
        c.setFont(FONT_NAME, 13) 
        c.drawCentredString(w/2, BOX_Y + BOX_HEIGHT/2, "Полный вектор компрометации, URL и Протокол Нейтрализации")
        c.drawCentredString(w/2, BOX_Y + BOX_HEIGHT/2 - 15, "заблокированы до получения КЛЮЧА АВТОРИЗАЦИИ.")

        # Водяной знак
        c.setFillColor(Color(0.667, 0.667, 0.667, alpha=0.12)) 
        c.setFont(FONT_NAME_BOLD, 72)
        c.drawCentredString(w/2, h/2 - 10, "RESTRICTED")

    else:

        # --- ДЕТАЛЬНЫЕ ЛОГИ (ПОЛНАЯ ВЕРСИЯ) ---
        c.setFillColor(ACCENT_COLOR)
        c.setFont(FONT_NAME_BOLD, 14)
        current_y -= 15
        c.drawString(MARGIN_X, current_y, "II. Сводный Протокол Анализа (Console Log)")
        current_y -= 20

        LOG_FONT_SIZE = 9
        LINE_SPACING = 11 

        log_text_obj = c.beginText(MARGIN_X, current_y)
        log_text_obj.setFont(FONT_NAME, LOG_FONT_SIZE)
        log_text_obj.setLeading(LINE_SPACING)

        MAX_LOG_Y = 50 

        for line in logs_text.splitlines():
            # Проверка на переполнение 
            if log_text_obj.getY() - LINE_SPACING < MAX_LOG_Y:
                c.drawText(log_text_obj)
                c.setFillColor(CRITICAL_COLOR)
                c.setFont(FONT_NAME_BOLD, 10)
                c.drawString(MARGIN_X, MAX_LOG_Y + 5, "...")
                c.drawString(MARGIN_X, MAX_LOG_Y - 5, "LOGS TRUNCATED TO FIT PAGE SIZE...")
                break

            color = WHITE
            if line.startswith("[SYS]") or line.startswith("[FINAL]"):
                color = ACCENT_COLOR 
            elif "SUCCESS" in line or "OK" in line:
                color = HexColor('#33FF33') 
            elif "CONFIRMED" in line or "INSTANCES FOUND" in line or "VULNERABILITY" in line:
                color = CRITICAL_COLOR 

            log_text_obj.setFillColor(color)
            display_line = line.replace('**', '')
            log_text_obj.textLine(display_line[:120])

        c.drawText(log_text_obj)

    # --- ФУТЕР ---
    c.setFillColor(HexColor('#AAAAAA'))
    c.setFont(FONT_NAME, 8)
    # Футер всегда рисуется внизу
    c.drawString(MARGIN_X, 20, f"[{SERVICE_NAME}] | This document is part of a restricted security assessment | Confidential.")

    c.save()
    return pdf_path

# ------------------ Бот и клавиатуры ------------------
bot = Bot(TG_TOKEN)
dp = Dispatcher()

# ------------------ Функция прогресс-бара ------------------
async def send_progress_bar(chat_id: int, message_id: int, progress: int, lang: str = "ru"):
    """Отправка/обновление прогресс бара с улучшенной графикой"""
    bars = 10  # Меньше баров для лучшего отображения в Telegram
    filled = int(bars * progress / 100)
    
    # Разные символы для прогресс-бара
    bar_chars = ["⬜", "⬛"]
    bar = bar_chars[1] * filled + bar_chars[0] * (bars - filled)
    
    # Эмодзи для разных стадий прогресса
    if progress < 30:
        emoji = "🔍"
    elif progress < 70:
        emoji = "⏳"
    elif progress < 100:
        emoji = "📊"
    else:
        emoji = "✅"
    
    # Тексты на разных языках
    scan_texts = {
        "ru": f"{emoji} Анализ безопасности",
        "kz": f"{emoji} Қауіпсіздік талдау", 
        "en": f"{emoji} Security Analysis"
    }
    
    # Дополнительные статусы
    status_texts = {
        "ru": [
            "Инициализация системы...",
            "Загрузка биометрических моделей...", 
            "Извлечение признаков лица...",
            "Сканирование баз данных...",
            "Кросс-референс анализ...",
            "Формирование отчета..."
        ],
        "kz": [
            "Жүйені іске қосу...",
            "Биометриялық модельдерді жүктеу...",
            "Бет белгілерін шығару...", 
            "Дерекқорларды сканерлеу...",
            "Кросс-анализ...",
            "Есепті құру..."
        ],
        "en": [
            "System initialization...",
            "Loading biometric models...",
            "Extracting facial features...",
            "Scanning databases...", 
            "Cross-reference analysis...",
            "Generating report..."
        ]
    }
    
    # Выбираем статус в зависимости от прогресса
    status_index = min(len(status_texts[lang]) - 1, progress // 20)
    status = status_texts[lang][status_index]
    
    text = (
        f"{scan_texts.get(lang, scan_texts['ru'])}\n"
        f"`{bar}` {progress}%\n"
        f"_{status}_"
    )
    
    try:
        await bot.edit_message_text(
            text, chat_id, message_id, 
            parse_mode="Markdown"
        )
    except Exception as e:
        logging.debug(f"Progress bar update skipped: {e}")

# ------------------ Улучшенная функция сканирования с прогресс-баром ------------------
async def send_scan_animation(bot: Bot, chat_id: int, reply_to_message_id: int, rid: str, lang: str):
    """Анимация сканирования с плавным прогресс-баром"""

    # 1. Создаем сообщение с прогресс-баром
    initial_text = "🔍 Начинаем анализ безопасности...\n`⬜⬜⬜⬜⬜⬜⬜⬜⬜⬜` 0%\n_Подготовка системы..._"
    progress_msg = await bot.send_message(chat_id, initial_text, reply_to_message_id=reply_to_message_id)
    message_to_edit_id = progress_msg.message_id

    # 2. Плавное увеличение прогресса с разной скоростью на разных этапах
    progress_sequence = [
        # (прогресс, задержка, описание)
        (10, 1.0, "Инициализация ядра анализа..."),
        (20, 1.2, "Загрузка биометрических моделей V4.1.2..."),
        (35, 1.5, "Извлечение уникальных признаков лица..."),
        (50, 2.0, "Сканирование локальных баз данных..."),
        (65, 2.2, "Доступ к защищенным сегментам сети..."),
        (75, 1.8, "Кросс-референс с известными утечками..."),
        (85, 1.5, "Анализ совпадений и векторов угроз..."),
        (95, 1.0, "Формирование итогового отчета..."),
        (100, 0.5, "Анализ завершен!")
    ]

    for target_progress, delay, description in progress_sequence:
        # Плавное увеличение от текущего до целевого прогресса
        current_progress = 0
        if progress_sequence.index((target_progress, delay, description)) > 0:
            prev_progress = progress_sequence[progress_sequence.index((target_progress, delay, description)) - 1][0]
            current_progress = prev_progress
        
        steps = target_progress - current_progress
        step_delay = delay / steps if steps > 0 else delay
        
        for step in range(steps):
            current_progress += 1
            await send_progress_bar(chat_id, message_to_edit_id, current_progress, lang)
            update_scan_progress(rid, current_progress)  # Сохраняем прогресс в БД
            await asyncio.sleep(step_delay)
        
        # Добавляем описание этапа
        try:
            await bot.edit_message_text(
                f"🔍 Анализ безопасности\n"
                f"`{'⬛' * (target_progress // 10)}{'⬜' * (10 - target_progress // 10)}` {target_progress}%\n"
                f"_{description}_",
                chat_id, 
                message_to_edit_id, 
                parse_mode="Markdown"
            )
        except Exception:
            pass

    # 3. Финальное сообщение перед генерацией PDF
    await send_progress_bar(chat_id, message_to_edit_id, 100, lang)
    update_scan_progress(rid, 100)
    await asyncio.sleep(1)

    # 4. Генерация отчета (остальной код без изменений)
    report = get_report(rid)
    username_display = f"ID:{chat_id}"
    try:
        user_info = await bot.get_chat(chat_id)
        if user_info.username:
            username_display = f"@{user_info.username}"
    except Exception:
        pass

    if not report or not report.get("photo_path"):
        await bot.send_message(chat_id, "❌ Не удалось найти данные для создания отчета. Попробуйте ещё раз.")
        try:
            await bot.delete_message(chat_id, message_to_edit_id)
        except Exception:
            pass
        return

    # Показать сообщение о генерации PDF
    try:
        await bot.edit_message_text(
            "📊 Генерация предварительного отчета...",
            chat_id, 
            message_to_edit_id
        )
    except Exception:
        pass

    logs_tuple = generate_safe_logs(rid, username_display, is_full=False) 
    pdf_path = generate_pdf(rid, username_display, report["photo_path"], logs_tuple, is_full_report=False)
    set_report_status(rid, "partial", pdf_path)

    # Запускаем напоминание об оплате
    asyncio.create_task(send_reminder(chat_id, rid, lang))

    # 5. Отправка PDF с кнопкой оплаты
    rows = [
        [InlineKeyboardButton(text=f"{BUTTONS['pay'][lang]} — {PRICE_KZT} ₸", callback_data=f"show_payment_details:{rid}")],
        [InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="menu_back")]
    ]
    kb = InlineKeyboardMarkup(inline_keyboard=rows)

    try:
        caption = (
            f"📄 **Предварительный анализ завершен**\n\n"
            f"Обнаружены следы возможной утечки данных.\n\n"
            f"Нажмите **«{BUTTONS['pay'][lang]}»** для получения полного отчета "
            f"с детализацией угроз и рекомендациями по защите."
        )

        await bot.send_document(chat_id, FSInputFile(pdf_path), caption=caption, reply_markup=kb, parse_mode="Markdown")

        try:
            await bot.delete_message(chat_id, message_to_edit_id)
        except Exception:
            pass

    except Exception as e:
        logging.error(f"Error sending preliminary PDF: {e}")
        await bot.send_message(
            chat_id, 
            f"❌ Ошибка отправки отчёта. Пожалуйста, нажмите кнопку 'Оплатить' для продолжения.", 
            reply_markup=kb
        )

# ------------------ Обработка новых пользователей ------------------
async def process_new_user(message: types.Message, state: FSMContext):
    """Обработка нового пользователя"""
    user_id = message.from_user.id
    username = message.from_user.username
    
    # Добавляем в базу
    with get_conn() as c:
        c.execute(
            "INSERT INTO users(user_id, lang, username) VALUES (?,?,?)",
            (user_id, DEFAULT_LANG, username)
        )
    
    lang = DEFAULT_LANG
    
    # Отправляем приветствие
    await message.answer(
        TEXTS["new_user_welcome"][lang],
        reply_markup=make_reply_menu(lang),
        parse_mode="Markdown"
    )
    
    # Второе сообщение - меню действий
    await message.answer(
        TEXTS["open_menu"][lang],
        reply_markup=inline_menu(admin=user_id in ADMIN_IDS, lang=lang),
        parse_mode="Markdown"
    )
    
    await state.set_state(UserStates.MENU)
    
    # Уведомляем админов о новом пользователе
    if user_id not in ADMIN_IDS:
        asyncio.create_task(notify_new_user_to_admins(bot, message.from_user))

async def notify_new_user_to_admins(bot: Bot, user: types.User):
    username_display = f"@{user.username}" if user.username else "Нет username"
    message_text = (
        "🔔 **НОВЫЙ ПОЛЬЗОВАТЕЛЬ**\n"
        "---"
        f"**👤 ID:** `{user.id}`\n"
        f"**📧 Username:** {username_display}\n"
        f"**🗓️ Время:** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}"
    )

    for admin_id in ADMIN_IDS:
        try:
            await bot.send_message(admin_id, message_text, parse_mode="Markdown")
        except Exception as e:
            logging.error(f"Failed to send new user notification to Admin {admin_id}: {e}")

# ------------------ Главный обработчик сообщений ------------------
@dp.message(F.chat.type == "private")
async def handle_any_message(message: types.Message, state: FSMContext):
    """Обработчик всех сообщений в личном чате"""
    user_id = message.from_user.id
    
    # Проверяем новый ли пользователь
    with get_conn() as c:
        user_exists = c.execute("SELECT 1 FROM users WHERE user_id=?", (user_id,)).fetchone()
    
    # Если пользователь новый
    if not user_exists:
        await process_new_user(message, state)
        return
    
    # Если пользователь существует, но состояние не установлено
    current_state = await state.get_state()
    if not current_state:
        await state.set_state(UserStates.MENU)
        
    # Если пользователь отправил фото без контекста
    if message.photo and current_state != UserStates.WAITING_FOR_PHOTO:
        lang = user_get_lang(user_id)
        await message.answer(
            "📸 Я вижу вы отправили фото! Но для начала нужно начать проверку через меню.",
            reply_markup=inline_menu(admin=user_id in ADMIN_IDS, lang=lang)
        )
        return

# ------------------ Команда /start (для совместимости) ------------------
@dp.message(Command("start"))
async def cmd_start(message: types.Message, state: FSMContext):
    user_id = message.from_user.id
    
    # Проверяем новый ли пользователь
    with get_conn() as c:
        user_exists = c.execute("SELECT 1 FROM users WHERE user_id=?", (user_id,)).fetchone()
    
    if not user_exists:
        await process_new_user(message, state)
    else:
        # Существующий пользователь - показываем меню
        await state.clear()
        await state.set_state(UserStates.MENU)
        lang = user_get_lang(user_id)
        
        await message.answer(TEXTS["welcome"][lang], reply_markup=make_reply_menu(lang))
        await message.answer(
            TEXTS["open_menu"][lang],
            reply_markup=inline_menu(admin=user_id in ADMIN_IDS, lang=lang)
        )

# ------------------ Остальные обработчики ------------------
@dp.message(lambda m: m.text in [BUTTONS["menu"][l] for l in LANGUAGES])
async def open_menu(message: types.Message, state: FSMContext):
    await state.set_state(UserStates.MENU)
    lang = user_get_lang(message.from_user.id)
    await message.answer(
        TEXTS["open_menu"][lang],
        reply_markup=inline_menu(admin=message.from_user.id in ADMIN_IDS, lang=lang)
    )

@dp.callback_query(lambda c: c.data == "menu_back")
async def menu_back_cb(c: types.CallbackQuery, state: FSMContext):
    await c.answer()
    lang = user_get_lang(c.from_user.id)

    await state.set_state(UserStates.MENU)

    try:
        await c.message.edit_text(
            TEXTS["menu_back_info"][lang], 
            reply_markup=inline_menu(admin=c.from_user.id in ADMIN_IDS, lang=lang), 
            parse_mode="Markdown"
        )
    except Exception as e:
        logging.warning(f"Failed to edit message on menu_back: {e}")
        await c.message.answer(
            TEXTS["menu_back_info"][lang], 
            reply_markup=inline_menu(admin=c.from_user.id in ADMIN_IDS, lang=lang), 
            parse_mode="Markdown"
        )

# ------------------ Выбор языка ------------------
@dp.callback_query(lambda c: c.data == "change_lang")
async def change_lang_cb(c: types.CallbackQuery):
    await c.answer()
    await c.message.edit_text("🌐 Выберите язык / Choose language:", reply_markup=lang_selection_kb())

@dp.callback_query(lambda c: c.data and c.data.startswith("set_lang_"))
async def set_lang_cb(c: types.CallbackQuery, state: FSMContext):
    lang_code = c.data.split("_")[2]
    user_set_lang(c.from_user.id, lang_code)
    await c.answer(f"✅ Язык изменен на {lang_code.upper()}", show_alert=True)
    await state.set_state(UserStates.MENU)
    await c.message.edit_text(TEXTS["open_menu"][lang_code], reply_markup=inline_menu(admin=c.from_user.id in ADMIN_IDS, lang=lang_code))

# ------------------ Проверка утечки лица (С ПОЛИТИКОЙ) ------------------
@dp.callback_query(lambda c: c.data == "start_check")
async def start_check_cb(c: types.CallbackQuery, state: FSMContext):
    if not check_rate_limit(c.from_user.id):
        await c.answer(TEXTS["rate_limit_exceeded"][user_get_lang(c.from_user.id)], show_alert=True)
        return
        
    await state.set_state(UserStates.MENU) 
    lang = user_get_lang(c.from_user.id)
    await c.answer()

    await state.set_state(UserStates.AGREE_POLICY)

    rows = [
        [InlineKeyboardButton(text=BUTTONS["agree_policy"][lang], callback_data="policy_agreed")],
        [InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="menu_back")]
    ]
    policy_kb = InlineKeyboardMarkup(inline_keyboard=rows)

    await c.message.edit_text(
        TEXTS["policy_disclaimer"][lang],
        reply_markup=policy_kb,
        parse_mode="Markdown"
    )

@dp.callback_query(lambda c: c.data == "policy_agreed", UserStates.AGREE_POLICY)
async def handle_policy_agreement(c: types.CallbackQuery, state: FSMContext):
    await state.set_state(UserStates.WAITING_FOR_PHOTO)
    lang = user_get_lang(c.from_user.id)

    await c.answer("✅ Согласие получено. Ожидайте фото.")

    back_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="menu_back")]])

    try:
        await c.message.edit_text(
            TEXTS["upload_active"][lang], 
            reply_markup=back_kb, 
            parse_mode="Markdown"
        )
    except Exception as e:
        logging.warning(f"Failed to edit message for photo prompt after policy: {e}")
        await c.message.answer(
            TEXTS["upload_active"][lang], 
            reply_markup=back_kb, 
            parse_mode="Markdown"
        )

# ------------------ Фото (Обработчик) ------------------
@dp.message(UserStates.WAITING_FOR_PHOTO, F.photo)
async def photo_handler(message: types.Message, state: FSMContext):
    if not check_rate_limit(message.from_user.id):
        await message.reply(TEXTS["rate_limit_exceeded"][user_get_lang(message.from_user.id)])
        return
        
    await state.set_state(UserStates.MENU)

    lang = user_get_lang(message.from_user.id)
    ph = message.photo[-1]
    fname = os.path.join(PHOTOS, f"{uuid.uuid4().hex}.jpg")

    try:
        file_info = await bot.get_file(ph.file_id)
        await bot.download_file(file_info.file_path, fname)
    except Exception as e:
        logging.error(f"Error downloading photo: {e}")
        await message.reply("Ошибка скачивания фото. Попробуйте ещё раз.")
        return

    rid = create_report(message.from_user.id, fname, lang)

    asyncio.create_task(send_scan_animation(bot, message.chat.id, message.message_id, rid, lang))

@dp.message(UserStates.WAITING_FOR_PHOTO)
async def process_text_while_waiting(message: types.Message):
    lang = user_get_lang(message.from_user.id)
    await message.reply(
        TEXTS["photo_only_warning"][lang], 
        parse_mode="Markdown"
    )

# ------------------ Логика ОПЛАТЫ ------------------
@dp.callback_query(lambda c: c.data and c.data.startswith("show_payment_details:"))
async def show_payment_details_cb(c: types.CallbackQuery, state: FSMContext):
    rid = c.data.split(":", 1)[1]
    lang = user_get_lang(c.from_user.id)

    report = get_report(rid)
    if not report or report["status"] not in ("partial", "pending"):
        await c.answer("Неверный статус заявки.", show_alert=True)
        return

    await state.set_state(UserStates.WAITING_FOR_PAYMENT_CONFIRMATION)

    text_content = TEXTS["payment_details"][lang].format(
        price=PRICE_KZT,
        card=KZ_CARD,
        confirm_btn=BUTTONS["paid_confirm"][lang]
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=BUTTONS["paid_confirm"][lang], callback_data=f"confirm_payment:{rid}")],
        [InlineKeyboardButton(text=BUTTONS["cancel_payment"][lang], callback_data=f"cancel_payment:{rid}")]
    ])

    await c.answer()

    try:
        await c.message.edit_caption(caption=text_content, reply_markup=kb, parse_mode="Markdown")
    except Exception:
        try:
            await c.message.edit_text(text_content, reply_markup=kb, parse_mode="Markdown")
        except:
            await c.message.answer(text_content, reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(lambda c: c.data and c.data.startswith("confirm_payment:"))
async def confirm_payment_cb(callback: types.CallbackQuery, state: FSMContext):
    rid = callback.data.split(":", 1)[1]
    report = get_report(rid)

    if not report or report["status"] != "partial":
        await callback.answer("Заявка не найдена или уже обрабатывается.", show_alert=True)
        return

    set_report_status(rid, "awaiting", pdf_path=report.get("pdf_path"))
    await state.set_state(UserStates.MENU)
    lang = user_get_lang(callback.from_user.id) 

    awaiting_info_text = TEXTS["awaiting_info"][lang].format(rid=rid)

    try:
        try:
            await callback.message.edit_caption(caption=awaiting_info_text, reply_markup=None, parse_mode="Markdown")
        except:
            await callback.message.edit_text(awaiting_info_text, reply_markup=None, parse_mode="Markdown")
    except Exception:
        await callback.message.answer(awaiting_info_text, parse_mode="Markdown")

    await callback.answer("Ваша заявка на подтверждение оплаты принята.", show_alert=False)

    username_display = f"@{callback.from_user.username}" if callback.from_user.username else f"ID:`{callback.from_user.id}`"

    for admin_id in ADMIN_IDS:
        try:
            rows = [
                [
                    InlineKeyboardButton("✔ Подтвердить", callback_data=f"admin_confirm:{rid}"),
                    InlineKeyboardButton("✖ Отклонить", callback_data=f"admin_reject:{rid}")
                ],
                [InlineKeyboardButton("📄 Просмотреть PDF", callback_data=f"admin_view_pdf:{rid}")]
            ]
            kb = InlineKeyboardMarkup(inline_keyboard=rows)
            await bot.send_message(admin_id, f"🚨 **НОВАЯ ЗАЯВКА НА ОПЛАТУ**\n\n**Пользователь:** {username_display}\n**ID Отчета:** `{rid}`", reply_markup=kb, parse_mode="Markdown")
        except Exception as e:
            logging.error(f"Failed to send admin notification to {admin_id}: {e}")

# ------------------ ЛОГИКА ОТМЕНЫ ОПЛАТЫ ------------------
@dp.callback_query(lambda c: c.data and c.data.startswith("cancel_payment:"))
async def cancel_payment_cb(c: types.CallbackQuery, state: FSMContext):
    rid = c.data.split(":", 1)[1]
    lang = user_get_lang(c.from_user.id)
    report = get_report(rid)

    await c.answer()

    if not report:
        await c.message.answer("Заявка не найдена.")
        await state.set_state(UserStates.MENU)
        return

    if report["status"] == "awaiting":
        await c.message.answer(
            f"❌ Отменить оплату невозможно, так как заявка `{rid}` уже находится на проверке у администратора.",
            reply_markup=inline_menu(admin=c.from_user.id in ADMIN_IDS, lang=lang)
        )
        await state.set_state(UserStates.MENU)
        return

    if report["status"] in ("partial", "pending"):
        if report.get('pdf_path') and os.path.exists(report['pdf_path']):
            try: os.remove(report['pdf_path'])
            except Exception as e: logging.error(f"Failed to remove PDF file: {e}")

        set_report_status(rid, "pending", pdf_path=None)

    await state.set_state(UserStates.MENU)

    try:
        await c.message.delete()
    except Exception as e:
        logging.error(f"Failed to delete message with PDF on cancel: {e}")
        try:
            await c.message.edit_caption(TEXTS["payment_cancelled"][lang], reply_markup=None)
        except Exception:
            try:
                await c.message.edit_text(TEXTS["payment_cancelled"][lang], reply_markup=None)
            except:
                await c.message.answer(TEXTS["payment_cancelled"][lang])

    await c.message.answer(TEXTS["menu_back_info"][lang], reply_markup=inline_menu(admin=c.from_user.id in ADMIN_IDS, lang=lang))

# ------------------ Мои Отчеты ------------------
@dp.callback_query(lambda c: c.data == "my_reports")
async def my_reports_cb(c: types.CallbackQuery, state: FSMContext):
    await c.answer()
    lang = user_get_lang(c.from_user.id)
    report = get_last_report(c.from_user.id)

    back_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="menu_back")]])

    if not report:
        await c.message.edit_text(TEXTS["no_reports"][lang], reply_markup=back_kb)
        return

    rid = report['id']
    status = report['status']

    if status == 'done' and report.get('pdf_path') and os.path.exists(report['pdf_path']):
        caption = f"✅ **Ваш полный отчет готов!**\n\nID: `{rid}`\nДата: {report['created'].split('T')[0]}"
        try:
            await c.message.delete()
        except Exception:
            pass 

        await bot.send_document(
            c.from_user.id,
            FSInputFile(report['pdf_path']),
            caption=caption,
            reply_markup=back_kb,
            parse_mode="Markdown"
        )

    elif status == 'awaiting':
        await c.message.edit_text(
            TEXTS["awaiting_info"][lang].format(rid=rid),
            reply_markup=back_kb,
            parse_mode="Markdown"
        )

    elif status == 'partial':
        pay_kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=f"{BUTTONS['pay'][lang]} — {PRICE_KZT} ₸", callback_data=f"show_payment_details:{rid}")],
            [InlineKeyboardButton(text=BUTTONS["cancel_payment"][lang], callback_data=f"cancel_payment:{rid}")]
        ])
        await c.message.edit_text(
            f"💳 **Отчет `{rid}` ожидает оплаты.**\n\nНажмите кнопку ниже, чтобы перейти к оплате и получить полный отчет.",
            reply_markup=pay_kb,
            parse_mode="Markdown"
        )

    else: # pending, rejected, etc.
        await c.message.edit_text(
            f"❌ **Отчет `{rid}` не завершен/отклонен.**\n\nСтатус: `{status}`. Вы можете начать новую проверку.",
            reply_markup=back_kb,
            parse_mode="Markdown"
        )

# ------------------ История отчетов ------------------
@dp.callback_query(lambda c: c.data == "reports_history")
async def reports_history_cb(c: types.CallbackQuery):
    """История всех отчетов пользователя"""
    await c.answer()
    lang = user_get_lang(c.from_user.id)
    reports = get_user_reports(c.from_user.id, limit=10)
    
    if not reports:
        await c.answer("У вас еще нет отчетов", show_alert=True)
        return
    
    text = "📚 **История отчетов:**\n\n"
    for i, report in enumerate(reports, 1):
        date = report['created'].split('T')[0]
        status_icons = {"done": "✅", "awaiting": "⏳", "partial": "💳", "rejected": "❌", "pending": "📄"}
        status_text = status_icons.get(report['status'], '📄')
        text += f"{i}. {status_text} `{report['id']}` - {date}\n"
    
    await c.message.edit_text(
        text, 
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="menu_back")]
        ]),
        parse_mode="Markdown"
    )

# ------------------ Проверка статуса ------------------
@dp.callback_query(lambda c: c.data == "check_status")
async def check_status_cb(c: types.CallbackQuery):
    """Проверка статуса последней заявки"""
    lang = user_get_lang(c.from_user.id)
    report = get_last_report(c.from_user.id)
    
    if not report:
        await c.answer("У вас нет активных заявок", show_alert=True)
        return
    
    status_texts = {
        "pending": "⏳ Ожидает обработки",
        "partial": "💳 Ожидает оплаты", 
        "awaiting": "🔍 Проверка оплаты администратором",
        "done": "✅ Готов",
        "rejected": "❌ Отклонено"
    }
    
    text = f"📋 **Статус заявки** `{report['id']}`\n\n{status_texts.get(report['status'], report['status'])}"
    await c.answer(text, show_alert=True)

# ------------------ Поддержка ------------------
@dp.callback_query(lambda c: c.data == "support")
async def support_cb(c: types.CallbackQuery, state: FSMContext):
    await c.answer()
    lang = user_get_lang(c.from_user.id)
    back_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="menu_back")]])

    await state.set_state(UserStates.AWAITING_SUPPORT_MESSAGE)
    await c.message.edit_text(TEXTS["support_active"][lang], reply_markup=back_kb, parse_mode="Markdown")

@dp.message(UserStates.AWAITING_SUPPORT_MESSAGE, F.text)
async def handle_support_message(message: types.Message, state: FSMContext):
    await state.set_state(UserStates.MENU)
    lang = user_get_lang(message.from_user.id)

    await message.answer(TEXTS["support_sent"][lang])

    username_display = f"@{message.from_user.username}" if message.from_user.username else f"ID:`{message.from_user.id}`"
    support_message = (
        f"💬 **НОВОЕ СООБЩЕНИЕ ПОДДЕРЖКИ**\n"
        f"**От:** {username_display}\n"
        f"**UserID:** `{message.from_user.id}`\n"
        f"**Сообщение:**\n{message.text}"
    )

    reply_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="↩️ Ответить", callback_data=f"admin_reply_to:{message.from_user.id}")],
        [InlineKeyboardButton(text=BUTTONS["adm_refresh"]["ru"], callback_data="admin_panel")]
    ])

    admin_message_id = 0
    for admin_id in ADMIN_IDS:
        try:
            sent_msg = await bot.send_message(admin_id, support_message, reply_markup=reply_kb, parse_mode="Markdown")
            if admin_id == message.from_user.id or len(ADMIN_IDS) == 1:
                 admin_message_id = sent_msg.message_id

        except Exception as e:
            logging.error(f"Failed to send support notification to Admin {admin_id}: {e}")

    if admin_message_id != 0:
        user_set_support_message_id(message.from_user.id, admin_message_id)

    await message.answer(TEXTS["menu_back_info"][lang], reply_markup=inline_menu(admin=message.from_user.id in ADMIN_IDS, lang=lang))

# ------------------ Админ-панель: Функции ------------------

def make_reply_menu(lang="ru"):
    """Создает Reply Keyboard с кнопкой 'Меню'."""
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=BUTTONS["menu"][lang])]], resize_keyboard=True)

def inline_menu(admin=False, lang="ru"):
    """Создает Inline Keyboard для главного меню."""
    rows = []
    rows.append([
        InlineKeyboardButton(text=BUTTONS["face_check"][lang], callback_data="start_check"),
        InlineKeyboardButton(text=BUTTONS["my_report"][lang], callback_data="my_reports"),
    ])
    rows.append([
        InlineKeyboardButton(text=BUTTONS["check_status"][lang], callback_data="check_status"),
        InlineKeyboardButton(text=BUTTONS["reports_history"][lang], callback_data="reports_history"),
    ])
    rows.append([
        InlineKeyboardButton(text=BUTTONS["language"][lang], callback_data="change_lang"),
        InlineKeyboardButton(text=BUTTONS["support"][lang], callback_data="support"),
    ])
    if admin:
        rows.append([InlineKeyboardButton(text=BUTTONS["admin_panel"][lang], callback_data="admin_panel")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def lang_selection_kb():
    rows = [[
        InlineKeyboardButton(text="🇷🇺 Русский", callback_data="set_lang_ru"),
        InlineKeyboardButton(text="🇰🇿 Қазақша", callback_data="set_lang_kz"),
        InlineKeyboardButton(text="🇬🇧 English", callback_data="set_lang_en")
    ]]
    return InlineKeyboardMarkup(inline_keyboard=rows)

def admin_main_kb(lang="ru"):
    """Создает Inline Keyboard для ГЛАВНОЙ админ-панели."""
    pending_count = get_pending_reports_count()
    adm_requests_text = f"{BUTTONS['adm_requests'][lang]} ({pending_count})" if pending_count > 0 else BUTTONS['adm_requests'][lang]

    rows = [
        # 1. Заявки
        [InlineKeyboardButton(text=adm_requests_text, callback_data="adm_requests")],
        # 2. Статистика и Пользователи
        [
            InlineKeyboardButton(text=BUTTONS["adm_stats"][lang], callback_data="adm_stats"),
            InlineKeyboardButton(text=BUTTONS["adm_users"][lang], callback_data="adm_users")
        ],
        # 3. Чистка
        [
            InlineKeyboardButton(text=BUTTONS["adm_cleanup"][lang], callback_data="adm_cleanup_prompt"),
            InlineKeyboardButton(text=BUTTONS["adm_cleanup_all"][lang], callback_data="adm_cleanup_all_confirm_prompt")
        ],
        # 4. Возврат в ГЛАВНОЕ МЕНЮ
        [InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="menu_back")]
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)

def admin_request_kb(rid: str, status: str, lang: str):
    rows = []
    if status == 'awaiting':
        rows.append([
            InlineKeyboardButton(text=BUTTONS["adm_confirm"][lang], callback_data=f"admin_confirm:{rid}"),
            InlineKeyboardButton(text=BUTTONS["adm_reject"][lang], callback_data=f"admin_reject:{rid}")
        ])

    view_text = BUTTONS["adm_view"][lang]
    if status == 'partial':
          view_text = "📄 Просмотреть черновик PDF"

    rows.append([InlineKeyboardButton(text=view_text, callback_data=f"admin_view_pdf:{rid}")])

    rows.append([
        InlineKeyboardButton(text=BUTTONS["adm_next"][lang], callback_data=f"admin_next:{rid}"),
        InlineKeyboardButton(text=BUTTONS["adm_refresh"][lang], callback_data="adm_requests")
    ])

    report = get_report(rid)
    if report:
        rows.append([InlineKeyboardButton(text=BUTTONS["adm_reply"][lang], callback_data=f"admin_reply_to:{report['user_id']}")])

    return InlineKeyboardMarkup(inline_keyboard=rows)

async def display_admin_request(c: types.CallbackQuery, rid: str, lang: str):
    report = get_report_for_admin_display(rid)
    if not report:
        await c.message.edit_text(f"❌ Заявка `{rid}` не найдена.", reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=BUTTONS["adm_refresh"][lang], callback_data="adm_requests")]]))
        return

    username_display = "Н/Д"
    try:
        user_info = await bot.get_chat(report['user_id'])
        username_display = f"@{user_info.username}" if user_info.username else f"ID:{report['user_id']}"
    except Exception:
        pass

    text = (
        f"✉️ **ЗАЯВКА НА ПРОВЕРКУ**\n"
        f"---"
        f"**ID Отчета:** `{report['id']}`\n"
        f"**Статус:** `{report['status']}`\n"
        f"**Пользователь:** {username_display} (`{report['user_id']}`)\n"
        f"**Создан:** {datetime.fromisoformat(report['created']).strftime('%Y-%m-%d %H:%M:%S')}"
    )

    try:
        await c.message.edit_text(text, reply_markup=admin_request_kb(rid, report['status'], lang), parse_mode="Markdown")
    except Exception:
        await c.message.answer(text, reply_markup=admin_request_kb(rid, report['status'], lang), parse_mode="Markdown")

@dp.callback_query(lambda c: c.data == "admin_panel")
async def admin_panel_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    await c.answer()
    lang = user_get_lang(c.from_user.id)

    text = (
        "⚙️ **АДМИН-ПАНЕЛЬ**\n"
        "---"
        "Выберите действие для управления заявками, пользователями и данными."
    )

    await c.message.edit_text(text, reply_markup=admin_main_kb(lang), parse_mode="Markdown")

@dp.callback_query(lambda c: c.data == "adm_requests")
async def adm_requests_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    await c.answer()
    lang = user_get_lang(c.from_user.id)

    next_rid = get_next_report_id_in_queue()

    if next_rid:
        await display_admin_request(c, next_rid, lang)
    else:
        text = (
            "✅ **Очередь заявок пуста!**\n"
            "---"
            "Вы можете вернуться в главное меню или проверить статистику."
        )
        try:
            await c.message.edit_text(text, reply_markup=admin_main_kb(lang), parse_mode="Markdown")
        except Exception:
            await c.message.answer(text, reply_markup=admin_main_kb(lang), parse_mode="Markdown")

@dp.callback_query(lambda c: c.data == "adm_users")
async def admin_users_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    await c.answer()
    lang = user_get_lang(c.from_user.id)

    users = get_all_users(limit=300) 

    users_text = "👥 **СПИСОК ПОЛЬЗОВАТЕЛЕЙ (ТОП 300)**\n\n"

    for i, user in enumerate(users, 1):
        username = f"@{user['username']}" if user.get('username') else "Нет username"
        users_text += f"{i}. ID: `{user['user_id']}` | {username} | Lang: {user['lang'].upper()}\n"

    if not users:
        users_text = "👥 **СПИСОК ПОЛЬЗОВАТЕЛЕЙ**\n\nБаза данных пользователей пуста."

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="admin_panel")]
    ])

    try:
        await c.message.edit_text(users_text, reply_markup=kb, parse_mode="Markdown")
    except Exception:
        await c.message.answer(users_text, reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(lambda c: c.data and c.data.startswith("admin_next:"))
async def admin_next_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    await c.answer()
    lang = user_get_lang(c.from_user.id)
    current_rid = c.data.split(":")[1]

    next_rid = get_next_report_id_in_queue(current_rid)

    if next_rid:
        await display_admin_request(c, next_rid, lang)
    else:
        text = (
            "✅ **Очередь заявок пуста!**\n"
            "---"
            "Вы можете вернуться в главное меню или проверить статистику."
        )
        await c.message.edit_text(text, reply_markup=admin_main_kb(lang), parse_mode="Markdown")

@dp.callback_query(lambda c: c.data and c.data.startswith("admin_view_pdf:"))
async def admin_view_pdf_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    rid = c.data.split(":")[1]
    report = get_report(rid)

    if not report or not report.get('pdf_path') or not os.path.exists(report['pdf_path']):
        await c.answer("❌ PDF файл не найден или не сгенерирован.", show_alert=True)
        return

    await c.answer("Отправляю PDF...", show_alert=False)

    caption = f"📄 **Отчет `{rid}`** (Статус: {report['status']})"

    try:
        await bot.send_document(
            c.from_user.id,
            FSInputFile(report['pdf_path']),
            caption=caption,
            parse_mode="Markdown"
        )
    except Exception as e:
        logging.error(f"Error sending PDF to admin: {e}")
        await c.message.answer("❌ Ошибка отправки PDF.")

    lang = user_get_lang(c.from_user.id)
    await display_admin_request(c, rid, lang)

@dp.callback_query(lambda c: c.data and c.data.startswith(("admin_confirm:", "admin_reject:")))
async def admin_process_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    action, rid = c.data.split(":", 1)
    is_confirm = action == "admin_confirm"

    report = get_report(rid)
    if not report or report["status"] != "awaiting":
        await c.answer("Статус заявки изменился или она не найдена.", show_alert=True)
        await adm_requests_cb(c)
        return

    set_report_status(rid, "done" if is_confirm else "rejected")

    lang = user_get_lang(report['user_id'])

    user_message = ""
    if is_confirm:
        user_message = f"✅ **Оплата подтверждена!** Ваш полный отчет `{rid}` готов.\n\n"

        try:
            user_info = await bot.get_chat(report['user_id'])
            username_display = f"@{user_info.username}" if user_info.username else f"ID:{report['user_id']}"
        except Exception:
            username_display = f"ID:{report['user_id']}"

        full_logs_tuple = generate_safe_logs(rid, username_display, is_full=True) 
        full_pdf_path = generate_pdf(rid, username_display, report["photo_path"], full_logs_tuple, is_full_report=True)

        set_report_status(rid, "done", pdf_path=full_pdf_path) 

        try:
            await bot.send_document(
                report['user_id'],
                FSInputFile(full_pdf_path), 
                caption=user_message + "Благодарим за использование DeepSecure KZ.",
                reply_markup=None, 
                parse_mode="Markdown"
            )
            # Отправляем уведомление о готовности
            await notify_report_ready(report['user_id'], rid, lang)
        except Exception as e:
            logging.error(f"Error sending final PDF to user {report['user_id']}: {e}")
            await bot.send_message(report['user_id'], "❌ Произошла ошибка при отправке финального отчета. Обратитесь в поддержку.")

    else: # reject
        if report.get('pdf_path') and os.path.exists(report['pdf_path']):
            try: os.remove(report['pdf_path']) 
            except Exception: pass
        set_report_status(rid, "rejected", pdf_path=None)
        user_message = "❌ **Ваша заявка на оплату отклонена.**\n\nПроверьте реквизиты или попробуйте еще раз."
        await bot.send_message(report['user_id'], user_message, reply_markup=inline_menu(admin=False, lang=lang), parse_mode="Markdown")

    await c.answer(TEXTS["request_processed"][lang].format(rid))
    await adm_requests_cb(c)

# ------------------ Админ: Ответ пользователю ------------------
@dp.callback_query(lambda c: c.data and c.data.startswith("admin_reply_to:"))
async def admin_reply_start_cb(c: types.CallbackQuery, state: FSMContext):
    if c.from_user.id not in ADMIN_IDS: return
    target_user_id = int(c.data.split(":")[1])

    await state.set_state(AdminStates.REPLYING_TO_USER)
    await state.update_data(target_user_id=target_user_id)

    try:
        user_info = await bot.get_chat(target_user_id)
        username = f"@{user_info.username}" if user_info.username else f"ID: `{target_user_id}`"
    except Exception:
        username = f"ID: `{target_user_id}`"

    reply_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=BUTTONS["adm_reply_cancel"]["ru"], callback_data="admin_reply_cancel")]])

    await c.answer()
    await c.message.edit_text(
        f"↩️ **РЕЖИМ ОТВЕТА**\n"
        f"---"
        f"Вы отвечаете пользователю: {username}.\n\n"
        f"Введите ваше сообщение. Для отмены нажмите кнопку.",
        reply_markup=reply_kb,
        parse_mode="Markdown"
    )

@dp.message(AdminStates.REPLYING_TO_USER, F.text)
async def admin_reply_send(message: types.Message, state: FSMContext):
    data = await state.get_data()
    target_user_id = data.get("target_user_id")

    if not target_user_id:
        await message.answer("❌ Ошибка: Не найден ID пользователя для ответа. Отмена.")
        await state.clear()
        return

    user_msg_id = user_get_support_message_id(target_user_id)
    reply_text = f"💬 **ОТВЕТ АДМИНИСТРАТОРА:**\n\n{message.text}"

    try:
        if user_msg_id != 0:
            await bot.send_message(target_user_id, reply_text, reply_to_message_id=user_msg_id, parse_mode="Markdown")
        else:
            await bot.send_message(target_user_id, reply_text, parse_mode="Markdown")

        await message.answer(f"✅ Сообщение успешно отправлено пользователю `{target_user_id}`.")
    except Exception as e:
        logging.error(f"Failed to send reply to user {target_user_id}: {e}")
        await message.answer("❌ Ошибка отправки сообщения пользователю. Он мог заблокировать бота.")

    await state.clear()
    await message.answer("Возврат в **АДМИН-МЕНЮ**.", reply_markup=admin_main_kb(user_get_lang(message.from_user.id)), parse_mode="Markdown")

@dp.callback_query(lambda c: c.data == "admin_reply_cancel", AdminStates.REPLYING_TO_USER)
async def admin_reply_cancel_cb(c: types.CallbackQuery, state: FSMContext):
    if c.from_user.id not in ADMIN_IDS: return
    await state.clear()
    await c.answer("Ответ отменен.")

    await c.message.edit_text("↩️ **ОТВЕТ ОТМЕНЕН.**\n\nВозврат в админ-панель.", reply_markup=admin_main_kb(user_get_lang(c.from_user.id)), parse_mode="Markdown")

# ------------------ Админ: Чистка ------------------
@dp.callback_query(lambda c: c.data == "adm_cleanup_prompt")
async def adm_cleanup_prompt_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    await c.answer()
    lang = user_get_lang(c.from_user.id)

    cleaned_count = cleanup_old_reports(days=30)

    text = (
        f"🧹 **ЧИСТКА ЗАВЕРШЕНА**\n"
        f"---"
        f"Удалено **{cleaned_count}** старых (старше 30 дней) завершенных/отклоненных заявок и связанных файлов."
    )

    await c.message.edit_text(
        text,
        reply_markup=admin_main_kb(lang),
        parse_mode="Markdown"
    )

@dp.callback_query(lambda c: c.data == "adm_cleanup_all_confirm_prompt")
async def adm_cleanup_all_confirm_prompt_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    await c.answer()
    lang = user_get_lang(c.from_user.id)

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💣 ПОДТВЕРДИТЬ УДАЛЕНИЕ ВСЕГО", callback_data="adm_cleanup_all_execute")],
        [InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="admin_panel")]
    ])

    await c.message.edit_text(TEXTS["cleanup_all_confirm"][lang], reply_markup=kb, parse_mode="Markdown")

@dp.callback_query(lambda c: c.data == "adm_cleanup_all_execute")
async def adm_cleanup_all_execute_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    await c.answer()
    lang = user_get_lang(c.from_user.id)

    deleted_count = cleanup_all_reports()

    await c.message.edit_text(
        TEXTS["cleanup_all_done"][lang].format(count=deleted_count),
        reply_markup=admin_main_kb(lang),
        parse_mode="Markdown"
    )

# ------------------ Админ: Статистика ------------------
@dp.callback_query(lambda c: c.data == "adm_stats")
async def adm_stats_cb(c: types.CallbackQuery):
    if c.from_user.id not in ADMIN_IDS: return
    await c.answer()
    lang = user_get_lang(c.from_user.id)

    users_count, reports_total, reports_done, reports_awaiting = get_stats()

    stats_text = (
        "📊 **СТАТИСТИКА БОТА**\n"
        "---"
        f"**👤 Пользователи:** `{users_count}`\n"
        f"**📄 Всего отчетов:** `{reports_total}`\n"
        f"**✅ Выполнено (DONE):** `{reports_done}`\n"
        f"**⏳ Ожидают проверки (AWAITING):** `{reports_awaiting}`"
    )

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=BUTTONS["adm_refresh"][lang], callback_data="adm_stats")],
        [InlineKeyboardButton(text=BUTTONS["menu_back"][lang], callback_data="admin_panel")]
    ])

    await c.message.edit_text(stats_text, reply_markup=kb, parse_mode="Markdown")

# ------------------ Запуск ------------------
async def main():
    init_db()
    # Запускаем фоновые задачи
    asyncio.create_task(scheduler())
    await dp.start_polling(bot)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info("Bot stopped by user.")