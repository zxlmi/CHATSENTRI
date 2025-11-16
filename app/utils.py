import os
import re
import io
import json
import logging
import hashlib
import random
import time
from flask import current_app
from datetime import datetime
from pathlib import Path
from threading import Thread

# NLP (optional)
try:
    import spacy
    nlp = spacy.load("en_core_web_sm")
except Exception:
    nlp = None

# Firebase Admin
import firebase_admin
from firebase_admin import credentials, auth as fb_auth

# ReportLab
from reportlab.lib.pagesizes import letter, A4
from reportlab.pdfgen import canvas
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.colors import Color
from reportlab.lib.units import mm, inch
from reportlab.lib.utils import ImageReader
from reportlab.lib.enums import TA_LEFT
from reportlab.graphics.shapes import Drawing
from reportlab.graphics import renderPDF
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak, KeepTogether
)
from xml.sax.saxutils import escape as xml_escape

logging.basicConfig(level=logging.INFO)

# --- GLOBAL UTILITI ASAS (DIPINDAHKAN KE ATAS) ---

def clean_line(s: str) -> str:
    """Bersihkan baris dari whitespace dan aksara Unicode yang tidak kelihatan."""
    return (s or "").strip().replace("\u200e", "").replace("\ufeff", "")

def md5_of_file(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(8192), b""):
            h.update(chunk)
    return h.hexdigest()

def readable_size(num_bytes: int) -> str:
    units = ["B","KB","MB","GB","TB"]
    s = float(num_bytes)
    i = 0
    while s >= 1024 and i < len(units)-1:
        s /= 1024.0; i += 1
    return f"{s:.1f} {units[i]}"

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def _send_async(app_obj, msg):
    """Async task to send email within app context."""
    from . import mail # Import mail from __init__
    with app_obj.app_context():
        mail.send(msg)

# --- Selesai Pemindahan Utiliti Asas ---


# ===== Firebase Admin (NO-ADC, force Certificate) =====
def init_firebase_admin():
# ... (Kod init_firebase_admin kekal sama) ...
    """
    Force use Service Account JSON (Certificate) & block ADC.
    Search priority:
      1) Env GOOGLE_APPLICATION_CREDENTIALS (absolute path)
      2) secrets/firebase-key.json (relative to this file)
    """
    if firebase_admin._apps:
        logging.info("Firebase Admin already initialized")
        return firebase_admin.get_app()

    cred = None
    project_id = None
    cred_src = None

    # 1) Env GOOGLE_APPLICATION_CREDENTIALS
    cred_path = os.getenv("GOOGLE_APPLICATION_CREDENTIALS")
    if cred_path and Path(cred_path).exists():
        with open(cred_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            project_id = (data.get("project_id") or "").strip() or None
        cred = credentials.Certificate(cred_path)
        cred_src = f"certificate:{cred_path}"

    # 2) secrets/firebase-key.json (relative)
    if cred is None:
        # Use Path(__file__) to get path relative to *this utils.py file*
        local_key = Path(__file__).parent.parent / "secrets" / "firebase-key.json"
        if local_key.exists():
            with open(local_key, "r", encoding="utf-8") as f:
                data = json.load(f)
                project_id = (data.get("project_id") or "").strip() or project_id
            cred = credentials.Certificate(str(local_key))
            cred_src = f"certificate:{local_key}"

    # 3) Fail if not found (no ADC fallback)
    if cred is None:
        raise RuntimeError(
            "Firebase Admin credentials not found.\n"
            "- Put 'secrets/firebase-key.json' in your project root, or\n"
            "- Set env GOOGLE_APPLICATION_CREDENTIALS to a valid JSON path."
        )

    # 4) Ensure projectId exists (fallback to env if JSON empty)
    project_id = (
        project_id
        or (os.getenv("FIREBASE_PROJECT_ID") or "").strip()
        or (os.getenv("GOOGLE_CLOUD_PROJECT") or "").strip()
        or "chatsentri"
    )

    try:
        app = firebase_admin.initialize_app(cred, {"projectId": project_id})
        logging.info("Firebase Admin initialized. projectId=%s, source=%s", project_id, cred_src)
        return app
    except Exception as e:
        raise RuntimeError(f"Firebase Admin init FAILED: {e}")

# --- Global ReportLab Styles ---
_global_styles = getSampleStyleSheet()
Body = _global_styles['BodyText']

# --- Allowed File Ext ---
ALLOWED_EXTENSIONS = {'txt'}

# ======== PDF Pagination Helper =====
class NumberedCanvas(canvas.Canvas):
# ... (kod NumberedCanvas kekal sama) ...
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        page_count = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self._draw_page_x_of_y(page_count)
            super().showPage()
        super().save()

    def _draw_page_x_of_y(self, page_count):
        # skip cover
        if self._pageNumber == 1:
            return
        W, H = letter
        self.setFont("Helvetica-Bold", 9)
        self.setFillColor(colors.Color(0.40, 0.40, 0.40))
        # center "Page X of Y"
        self.drawCentredString(W/2, 30, f"Page {self._pageNumber} of {page_count}")


# ===== Logik Pengesanan Phishing (Baru dan Diperbaiki) =====

# Regex untuk URL dan Domain (Mesti berada sebelum scan_for_phishing)
URL_REGEX = re.compile(
    r"""
    (?:                                 
        (?:h(?:tt|xx)p(?:s)?://)         
        |\bwww[.]                        
        |\b(?:wa|t)[.]me/                
        |\b(?:bit[.]ly|tinyurl[.]com|is[.]gd|cutt[.]ly|goo[.]gl|t[.]co)/ 
        |\b\d{1.3}(?:[.]\d{1,3}){3}\b    
        |[a-z0-9.-]+(?:\[\.\]|[.])[a-z]{2,}
    )
    [^\s<>"]* """,
    re.IGNORECASE | re.VERBOSE
)

TRUSTED_DOMAIN_REGEX = re.compile(
    r"(maybank2u\.com\.my|cimbclicks\.com|bankislam\.biz|"
    r"publicbank\.com\.my|hongleongconnect\.my|uob\.com\.my|hsbc\.com\.my|"
    r"touchngo\.com\.my|tngdigital\.com\.my|grab\.com|shopee\.com|lazada\.com)",
    re.IGNORECASE
)

# Pola Fast Profit (Diperlukan untuk Text Scoring)
RM_AMOUNT = r'RM\s?\d{1,3}(?:,\d{3})*(?:\.\d+)?' 
TIME_SPAN = r'(?:\d+\s*(?:jam|hari|minggu|bln|bulan))'
FAST_PROFIT_PATTERNS = [
    re.compile(rf'\bmodal\b.*{RM_AMOUNT}.*\b(jadi|untung|profit|ganda|lipat)\b.*{RM_AMOUNT}', re.I),
    re.compile(rf'{RM_AMOUNT}.*\b(jadi|untung|profit|ganda|lipat)\b.*{RM_AMOUNT}', re.I),
    re.compile(rf'\b(dalam\s*masa|dlm\s*msa)\b.*{TIME_SPAN}.*\b(jadi|untung|profit|ganda|lipat)\b', re.I),
    re.compile(r'\b(pulangan|roi|return|profit)\b.*\b(cepat|tinggi|harian|segera)\b', re.I),
    re.compile(r'\b\d{2,}%\b.*\b(profit|pulangan|untung)\b', re.I), 
    re.compile(r'\b\d+(?:\.\d+)?x\b.*\b(profit|pulangan|untung)\b', re.I),
    re.compile(rf'\b(ganda|lipat|jadi)\b.*{RM_AMOUNT}.*{TIME_SPAN}', re.I),
]

# Tambah semua keyword ke dalam regex (jika digunakan)
PHISHING_KEYWORDS = {
    # --- MASIH PERLU DIISI DENGAN SENARAI PENUH DARI PERBINCANGAN SEBELUM INI ---
    "akaun digantung", "akaun disekat", "akaun kompromi", "sahkan akaun", "tukar kata laluan",
    "otp", "kod tac", "maybank2u", "cimb clicks", "duitnow", "shopeepay", "tnge wallet",
    "pos laju", "parcel ditahan", "bayaran kastam", "lhdn", "polis diraja malaysia", "waran tangkap",
    "skim cepat kaya", "pelaburan pulangan tinggi", "forex", "crypto", "bitcoin", "password reset",
    "kad pengenalan depan", "ic depan", "tamat tempoh", "yuran proses", "caj proses", "cabutan bertuah",
    "tuntut hadiah", "hadiah menunggu", "link pengesahan", "klik pautan", "tekan link",
    "aktiviti mencurigakan", "mencurigakan", "segera", "urgent", "jangan kongsi", "jangan tanya banyak",
    "gantung", "block", "dibatal", "lewat bayar", "cuak", "24 jam ja lagi", "block 24 jam", "akaun hang kena block",
    "bayar rm", "caj proses", "caj pemprosesan", "hadiah", "tuntut", "untung 200%", "50000 ringgit", "pelaburan emas", "masukkan rm500", "rm5,000",
    "password", "otp", "kata laluan", "ic depan", "maklumat login", "isi otp sat ja", "id dengan password hang"
}
KEYWORD_REGEX = re.compile(
    r'(' + '|'.join(map(re.escape, sorted(PHISHING_KEYWORDS, key=len, reverse=True))) + r')',
    flags=re.IGNORECASE
)


# --- FUNGSI BARU: SEMAK URL (Pemicu Risiko Tinggi) ---
def check_for_url_phishing(message_text: str) -> bool:
    """Mengesan URL dan menyemak terhadap Trusted Domain."""
    text = message_text or ""
    
    if URL_REGEX.search(text):
        if TRUSTED_DOMAIN_REGEX.search(text):
             return False 
        
        # Jika URL dikesan dan BUKAN domain rasmi: Terus dianggap True
        return True 
        
    return False

# --- FUNGSI BARU: SEMAK TEKS (Pemicu Risiko Sederhana) ---
def check_for_text_phishing_score(message_text: str) -> bool:
    """Mengira skor risiko berdasarkan kata kunci kewangan, tekanan, dan maklumat."""
    text_lower = message_text.lower()
    score = 0
    
    # Kriteria 1: Kata Kunci Tekanan / Ancaman (+2.0)
    if any(keyword in text_lower for keyword in ['gantung', 'block', 'dibatal', 'lewat bayar', 'urgent', 'segera', 'cuak', 'mencurigakan', '24 jam ja lagi', 'block 24 jam', 'akaun hang kena block']):
        score += 2.0
    
    # Kriteria 2: Permintaan/Janji Kewangan (Wang, Hadiah, Pelaburan) (+3.0)
    if any(keyword in text_lower for keyword in ['bayar rm', 'caj proses', 'caj pemprosesan', 'hadiah', 'tuntut', 'untung 200%', '50000 ringgit', 'pelaburan emas', 'masukkan rm500', 'rm5,000']):
        score += 3.0
    
    # Kriteria 3: Permintaan Data Sensitif (+3.5)
    if any(keyword in text_lower for keyword in ['password', 'otp', 'kata laluan', 'ic depan', 'maklumat login', 'isi otp sat ja', 'id dengan password hang']):
        score += 3.5

    # Kriteria 4: Fast Profit Patterns (+2.5)
    for pat in FAST_PROFIT_PATTERNS:
        if pat.search(text_lower):
            score += 2.5
            
    # Kriteria 5: Pengecualian / Respons Neutral (-1.0)
    if len(text_lower.split()) < 5 and any(response in text_lower for response in ['yeke', 'betul ke', 'ok la', 'hmm', 'tak nak', 'mcm pelik', 'rasa tak kena', 'tak berminat']):
         score -= 1.0
         
    RISK_THRESHOLD = 2.5 
    
    return score >= RISK_THRESHOLD

# --- FUNGSI UTAMA PENGESANAN DIGANTI/DISEMUA (BARU) ---
def scan_for_phishing(message: str) -> bool:
    """Mengesan phishing menggunakan logik URL (utama) dan logik skor teks."""
    
    # 1. Semak URL (Keyakinan Tinggi)
    if check_for_url_phishing(message):
        return True
    
    # 2. Semak Teks Berdasarkan Skor Kata Kunci
    if check_for_text_phishing_score(message):
        return True

    # 3. Fallback: Keyword Regex (Lapisan terakhir, jika scoring terlepas)
    if KEYWORD_REGEX.search((message or "").lower()):
        return True

    return False


# ===== File Parsers / Extractors =====
def format_record(sender: str, content: str, meta: str = "") -> dict:
    sender = clean_line(sender) or "Unknown"
    content = clean_line(content)
    tag = f"[{meta}] " if meta else ""
    display = f"{tag}{sender}: {content}" if content else f"{tag}{sender}"
    return {"sender": sender, "raw": content, "message": display}


def parse_whatsapp_line(line: str):
    try:
        line = clean_line(line)
        if not (line.startswith("[") and "]" in line):
            return None
        time_date, rest = line.split("] ", 1)
        time_str, date_str = time_date[1:].split(", ")
        sender, message = rest.split(": ", 1)
        meta = f"{time_str}, {date_str}"
        return format_record(sender, message, meta)
    except Exception:
        return None

def extract_whatsapp(path: str):
    messages = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        for raw in f:
            rec = parse_whatsapp_line(raw.strip())
            if rec:
                rec["is_phishing"] = scan_for_phishing(rec["raw"])
                messages.append(rec)
    return messages

def extract_telegram(path: str):
    messages = []
    current_sender = None
    buffer = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        lines = [clean_line(x) for x in f]

    def flush():
        nonlocal buffer, current_sender, messages
        if current_sender and buffer:
            content = "\n".join([x for x in buffer if x != ""]).strip()
            if content:
                rec = format_record(current_sender, content)
                rec["is_phishing"] = scan_for_phishing(rec["raw"])
                messages.append(rec)
            buffer = []

    for line in lines:
        if line.startswith("> ") and line.endswith(":"):
            flush()
            current_sender = clean_line(line[2:-1])
        else:
            buffer.append(line)
    flush()
    return messages

def extract_messenger(path: str):
    messages = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        lines = [clean_line(x) for x in f]

    def is_sender_line(s: str) -> bool:
        if not s: return False
        if s.lower().startswith("you sent"): return True
        if s.startswith("http"): return False
        return (":" not in s) and (len(s) <= 40)

    current_sender = None
    buffer = []

    def flush():
        nonlocal buffer, current_sender, messages
        if current_sender and buffer:
            content = "\n".join([x for x in buffer if x != ""]).strip()
            if content:
                rec = format_record("You" if current_sender.lower().startswith("you sent") else current_sender, content)
                rec["is_phishing"] = scan_for_phishing(rec["raw"])
                messages.append(rec)
            buffer = []

    for line in lines:
        if is_sender_line(line):
            flush()
            current_sender = line
        else:
            buffer.append(line)
    flush()
    return messages

def extract_instagram(path: str):
    messages = []
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        raw_lines = [clean_line(x) for x in f]

    def is_marker(s: str) -> bool:
        if not s: return False
        if s.lower() in {"you sent"}: return True
        if "replied to" in s.lower(): return True
        if s.startswith("http"): return False
        return bool(re.match(r"^[A-Za-z0-9_.]{2,}$", s)) and len(s) <= 30

    current_sender = None
    buffer = []

    def flush(system_fallback=False):
        nonlocal buffer, current_sender, messages
        if not buffer: return
        content = "\n".join([x for x in buffer if x != ""]).strip()
        if not content:
            buffer = []; return
        sender = "You" if (current_sender and current_sender.lower() == "you sent") else (current_sender or ("System" if system_fallback else "Unknown"))
        rec = format_record(sender, content)
        rec["is_phishing"] = scan_for_phishing(rec["raw"])
        messages.append(rec)
        buffer = []

    for line in raw_lines:
        if is_marker(line):
            flush(system_fallback=False)
            current_sender = line
        else:
            buffer.append(line)

    flush(system_fallback=True)
    return messages

def process_file(file_path: str, platform: str = "whatsapp"):
    platform = (platform or "whatsapp").lower()
    if platform == "whatsapp":
        messages = extract_whatsapp(file_path)
    elif platform == "telegram":
        messages = extract_telegram(file_path)
    elif platform == "messenger":
        messages = extract_messenger(file_path)
    elif platform == "instagram":
        messages = extract_instagram(file_path)
    else:
        messages = extract_whatsapp(file_path)
    return messages, len(messages)

def risk_recommendation(percentage: float) -> str:
    if percentage == 0:
        return "No phishing detected. Everything looks safe."
    if percentage <= 20:
        return "Low phishing risk. Proceed with caution."
    if percentage <= 40:
        return "Moderate risk. Review messages carefully."
    if percentage <= 60:
        return "High risk. Be vigilant and verify senders."
    if percentage <= 80:
        return "Very high risk. Strong caution advised."
    return "Extreme risk. Stop and escalate immediately."

# ... (Logik Celery/Insight Artikel) ...

def fetch_and_process_scam_data():
    """
    Fungsi ini dipanggil oleh Celery untuk melakukan scraping, NLP, dan 
    menyimpan hasil kajian ke dalam database.
    """
    # Import dilakukan di dalam fungsi untuk memastikan Flask app context
    from . import db
    from .models import InsightArticle
    from datetime import datetime
    
    current_app.logger.info("Running fetch_and_process_scam_data...")

    # Data MOCKUP (Simulasi data baru yang ditemui hari ini)
    MOCK_ARTICLES = [
        ("AmBank Imposter App", "Scammers push fake banking apps via SMS. Indicators: link pendek.", "ambank, sms", "HIGH"),
        ("Tuntutan Bantuan STR Palsu", "Pautan e-madani palsu tersebar di Facebook.", "facebook, bantuan", "MEDIUM"),
        ("Taktik Baru Parcel Kurier", "Peringatan bayaran kastam palsu melalui WhatsApp.", "whatsapp, parcel", "MEDIUM"),
        ("Peningkatan Skim Like & Follow", "Tugasan mudah berbayar semakin meluas di Telegram.", "telegram, jobs", "LOW"),
    ]
    
    # Hanya simpan satu set data setiap kali (simulasi harian)
    if random.random() < 0.2:
        current_app.logger.info("No new research articles found today.")
        return []

    new_articles = []
    
    # 2. Pemprosesan dan Penyimpanan
    try:
        for title, summary, tags, risk in MOCK_ARTICLES:
            # Randomly select a few to be 'new' today
            if random.random() > 0.4: continue
            
            article = InsightArticle(
                title=title,
                summary=summary,
                source_url="https://chatsentri.com/mock-source",
                platform_tags=tags,
                risk_level=risk,
                published_at=datetime.utcnow()
            )
            db.session.add(article)
            new_articles.append(article)
            
        db.session.commit()
        current_app.logger.info(f"Successfully processed and saved {len(new_articles)} new insight articles.")
        return new_articles
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"DB error during insight commit: {e}")
        raise