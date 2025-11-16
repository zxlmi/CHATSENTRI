from flask import (
    Blueprint, render_template, redirect, url_for, flash, request,
    send_file, session, current_app
)
from flask_login import login_required, current_user
import os
import io
import re
from werkzeug.utils import secure_filename
from datetime import datetime
from functools import wraps # <<< PERLU DIIMPORT
from .models import InsightArticle

from app import db

# Import local utilities from .utils.py
from .utils import (
    allowed_file, process_file, md5_of_file, readable_size, risk_recommendation,
    NumberedCanvas
)

# --- Imports for PDF Generation (specific to this route) ---
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, PageBreak
)
from xml.sax.saxutils import escape as xml_escape


# Create the Blueprint
analysis_bp = Blueprint('analysis_bp', __name__)

# =========================================================================
# DECORATOR BARU: Auto-Clear Sesi
# =========================================================================

def clear_analysis_session(f):
    """
    Decorator untuk mengosongkan sesi analisis jika pengguna menavigasi keluar
    (iaitu, jika ia bukan POST atau GET yang datang dari redirect POST services).
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # 1. Laluan Rujukan (dari mana pengguna datang)
        # Kami mengosongkan sesi KECUALI jika ia adalah redirect PRG yang sah.
        referrer = request.referrer
        
        # URL yang sah (GET /services selepas POST /services)
        valid_redirect = referrer and referrer.endswith(url_for('analysis_bp.services'))
        
        # 2. Syarat untuk mengosongkan sesi:
        # HANYA kosongkan jika: Kaedah adalah GET, DAN ia bukan redirect POST.
        should_clear = (
            request.method == 'GET' and 
            (not valid_redirect) and 
            ('history' in session) # Hanya bersihkan jika ada data
        )
        
        if should_clear:
            session.pop('history', None)
            session.pop('report_summary', None)
            session.pop('report_meta', None)
            session.modified = True
            
        return f(*args, **kwargs)
    return decorated_function


# =========================================================================
# ROUTES
# =========================================================================

@analysis_bp.route('/services', methods=['GET', 'POST'])
@login_required
@clear_analysis_session # <<< DECORATOR DI SINI!
def services():
    if request.method == 'POST':
        # ====== VALIDATION ======
        platform = (request.form.get('platform') or '').lower()
        if platform not in {'whatsapp', 'instagram', 'telegram', 'messenger'}:
            flash('Please choose a valid platform.', 'warning')
            return redirect(url_for('analysis_bp.services'))

        file = request.files.get('file')
        if not file or not file.filename:
            flash('No file selected.', 'danger')
            return redirect(url_for('analysis_bp.services'))

        if not allowed_file(file.filename):
            flash('Invalid file type. Please upload a .txt export.', 'warning')
            return redirect(url_for('analysis_bp.services'))

        # ====== PROCESS ======
        filename = secure_filename(file.filename)
        path = os.path.join(current_app.config['UPLOAD_FOLDER'], filename)
        file.save(path)

        messages, _total_conversations = process_file(path, platform=platform)

        # --- gather meta ---
        try:
            file_size = os.path.getsize(path)
        except Exception:
            file_size = 0

        try:
            file_md5 = md5_of_file(path)
        except Exception:
            file_md5 = "-"

        history, phishing_count, safe_count = [], 0, 0
        for msg in messages:
            status = "Phishing Detected" if msg['is_phishing'] else "No Phishing Detected"
            history.append({
                'date': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'status': status,
                'sender': msg['sender'],
                'message': msg['message'],
                'id': len(history) + 1
            })
            phishing_count += 1 if msg['is_phishing'] else 0
            safe_count     += 0 if msg['is_phishing'] else 1

        total = phishing_count + safe_count
        pct = round((phishing_count / total * 100), 2) if total else 0.0
        recommendation = risk_recommendation(pct)

        # ====== SAVE TO SESSION ======
        session['history'] = history
        session['report_meta'] = {
            "file_name": filename,
            "file_size": readable_size(file_size),
            "platform": (platform or "-").title(),
            "uploaded_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "md5": file_md5,
            "case_id": (file_md5[:8].upper() if file_md5 and len(file_md5) >= 8 else None),
            "generated_by": getattr(current_user, "username", "user"),
            "email": getattr(current_user, "email", "-"),
            "tool": "ChatSentri v1.0",
        }
        session['report_summary'] = {
            "total": total,
            "phishing": phishing_count,
            "safe": safe_count,
            "pct": pct,
            "recommendation": recommendation,
        }
        session.modified = True

        # === PRG: Redirect to this blueprint's services page ===
        return redirect(url_for('analysis_bp.services'))

    # ====== GET: render dari session (atau default) ======
    # KOD GET KINI KEMBALI MUDAH kerana decorator telah uruskan pengosongan
    history = session.get('history', []) or []
    summary = session.get('report_summary', {}) or {}
    
    phishing_percentage = summary.get('pct', 0.0) or 0.0
    phishing_count = summary.get('phishing', 0) or 0
    safe_count = summary.get('safe', 0) or 0
    total_conversations = summary.get('total', 0) or 0
    recommendation = summary.get('recommendation', "No data available") or "No data available"

    return render_template(
        'services.html',
        history=history,
        total_conversations=total_conversations,
        phishing_percentage=phishing_percentage,
        phishing_count=phishing_count,
        safe_count=safe_count,
        recommendation=recommendation
    )

@analysis_bp.route('/download_report_pdf')
@login_required
@clear_analysis_session # <<< Guna DECORATOR di sini juga!
def download_report_pdf():
    try:
        history = session.get('history') or []
        meta     = session.get('report_meta') or {}
        summary  = session.get('report_summary') or {}
        if not (history and meta and summary):
            flash("No analysis data to export. Please run an analysis first.", "warning")
            return redirect(url_for('analysis_bp.services'))

        # ... (Kekalkan semua logik PDF anda di bawah) ...
        total          = int(summary.get("total", len(history)))
        phishing_count = int(summary.get("phishing", 0))
        safe_count     = int(summary.get("safe", max(0, total - phishing_count)))
        pct            = float(summary.get("pct", 0.0))
        recommendation = summary.get("recommendation", "N/A")

        if pct == 0:        risk_label = "None (0%)"
        elif pct <= 20:     risk_label = f"Low ({pct:.1f}%)"
        elif pct <= 40:     risk_label = f"Moderate ({pct:.1f}%)"
        elif pct <= 60:     risk_label = f"High ({pct:.1f}%)"
        elif pct <= 80:     risk_label = f"Very High ({pct:.1f}%)"
        else:               risk_label = f"Extreme ({pct:.1f}%)"

        case_id = (meta.get("case_id")
                   or (meta.get("md5") or "").upper()[:8]
                   or datetime.now().strftime("TS%y%m%d%H%M"))
        out_name = f"ChatSentri_Case_{case_id}.pdf"

        styles = getSampleStyleSheet()
        H2   = styles['Heading2']; Body = styles['BodyText']

        MsgHeader = ParagraphStyle(
            name="MsgHeader", parent=Body,
            fontName="Helvetica-Bold", fontSize=10.8, leading=14, textColor=colors.black
        )
        TLMsg = ParagraphStyle(
            name="TLMsg", parent=Body,
            fontName="Helvetica", fontSize=10.5, leading=14, textColor=colors.Color(0.15,0.15,0.15)
        )
        TLStatus = ParagraphStyle(
            name="TLStatus", parent=Body,
            fontName="Helvetica-Bold", fontSize=10.5, leading=14
        )

        TABLE_PLAIN = TableStyle([
            ('BOX',(0,0),(-1,-1),0.6, colors.black),
            ('INNERGRID',(0,0),(-1,-1),0.3, colors.black),
            ('VALIGN',(0,0),(-1,-1),'MIDDLE'),
            ('ROWBACKGROUNDS',(0,0),(-1,-1), [colors.white, colors.Color(0.98,0.98,0.98)]),
            ('LEFTPADDING',(0,0),(-1,-1),6),
            ('RIGHTPADDING',(0,0),(-1,-1),6),
            ('TOPPADDING',(0,0),(-1,-1),4),
            ('BOTTOMPADDING',(0,0),(-1,-1),4),
        ])

        def divider():
            t = Table([[""]], colWidths=['*'])
            t.setStyle(TableStyle([
                ('LINEBELOW', (0,0),(-1,-1), 0.4, colors.Color(0.88,0.88,0.88)),
                ('TOPPADDING',(0,0),(-1,-1), 6),
                ('BOTTOMPADDING',(0,0),(-1,-1), 6),
                ('LEFTPADDING',(0,0),(-1,-1), 0),
                ('RIGHTPADDING',(0,0),(-1,-1), 0),
            ]))
            return t

        def sanitize_txt(s: str) -> str:
            if not s: return ""
            return re.sub(r'[\U00010000-\U0010ffff]', '', s)

        # --- Dapatkan Laluan Mutlak Logo (Pembetulan Utama) ---
        logo_filename_rel = current_app.config.get('REPORT_LOGO_PATH', 'static/logo1.png')
        
        # Jamin ReportLab mendapat laluan yang betul dari akar projek
        actual_logo_path = os.path.join(current_app.root_path, logo_filename_rel)
        
        # -------- Cover / Footer drawing --------
        def draw_cover(canv, doc_):
            W, H = letter
            canv.setFillColor(colors.white); canv.rect(0, 0, W, H, stroke=0, fill=1)
            box_w, box_h = W - 92, 170
            box_x = (W - box_w) / 2
            box_y = (H - box_h) / 2 - 20
            canv.setFillColor(colors.Color(0.97, 0.98, 0.99))
            canv.setStrokeColor(colors.Color(0.90, 0.92, 0.96))
            canv.setLineWidth(0.8)
            canv.roundRect(box_x, box_y, box_w, box_h, 8, stroke=1, fill=1)
            canv.setFont("Helvetica-Bold", 9.5)
            canv.setFillColor(colors.Color(0.35, 0.43, 0.55))
            canv.drawString(box_x + 18, box_y + box_h - 16, "CASE DETAILS")
            canv.setFillColor(colors.black)
            title = "CHATSENTRI FORENSIC EXAMINATION REPORT"
            sub   = "Evidential Analysis of Digital Conversations"
            title_y = box_y + box_h + 36
            canv.setFont("Helvetica-Bold", 22);  canv.drawCentredString(W/2, title_y, title)
            canv.setFont("Helvetica-Oblique", 11.5)
            canv.setFillColor(colors.Color(0.20, 0.28, 0.36))
            canv.drawCentredString(W/2, title_y - 18, sub)
            divider_y = title_y - 26
            canv.setStrokeColor(colors.Color(0.79, 0.82, 0.89)); canv.setLineWidth(0.8)
            canv.line(box_x, divider_y, box_x + box_w, divider_y)

            # Logo (Menggunakan actual_logo_path yang dibina di atas)
            logo_w, logo_h = 160, 50
            logo_x = W/2 - (logo_w/2); logo_y = title_y + 40
            
            if os.path.exists(actual_logo_path):
                try:
                    canv.drawImage(ImageReader(actual_logo_path), logo_x, logo_y, width=logo_w, height=logo_h, mask='auto')
                except Exception as ex:
                    current_app.logger.warning(f"ReportLab Error: Failed to draw logo from {actual_logo_path}: {ex}")
            else:
                 current_app.logger.warning(f"Logo file NOT FOUND at: {actual_logo_path}")

            canv.setFont("Helvetica-Bold", 18)
            canv.setFillColor(colors.Color(0.82, 0.12, 0.12))
            canv.drawCentredString(W/2, H - 40, "CONFIDENTIAL")
            left_label_x = box_x + 22; right_val_x = box_x + box_w/2 + 20
            row_y = box_y + box_h - 44
            
            def row(label, value):
                nonlocal row_y
                canv.setFont("Helvetica-Bold", 11); canv.setFillColor(colors.black)
                canv.drawString(left_label_x, row_y, label)
                canv.setFont("Helvetica", 11); canv.setFillColor(colors.Color(0.12, 0.15, 0.18))
                canv.drawString(right_val_x, row_y, value); row_y -= 28
            
            report_date = datetime.now().strftime("%d %b %Y")
            examiner    = meta.get("generated_by") or getattr(current_user, "username", "Examiner")
            row("Case ID", case_id); row("Report Date", report_date); row("Examiner", examiner)
            
            canv.setFont("Helvetica", 9.5); canv.setFillColor(colors.Color(0.35, 0.35, 0.35))
            canv.drawString(46, 36, "Generated by ChatSentri")
            canv.drawRightString(W - 46, 36, f"Case ID: {case_id}")
            canv.setFont("Helvetica", 7.5); canv.setFillColor(colors.Color(0.55, 0.55, 0.55))
            canv.drawCentredString(W/2, 20,
                "This report contains confidential digital forensic evidence. Unauthorized disclosure is prohibited."
            )

        def draw_footer(canv, doc_):
            W, H = letter
            canv.setStrokeColor(colors.Color(0.90, 0.92, 0.96)); canv.setLineWidth(0.6)
            canv.line(46, 42, W - 46, 42)
            canv.setFont("Helvetica", 9); canv.setFillColor(colors.Color(0.40, 0.40, 0.40))
            canv.drawString(46, 30, "Generated by ChatSentri")
            canv.drawRightString(W - 46, 30, f"Case ID: {case_id}")

        # -------- Story --------
        # ... (Semua kod pembinaan story adalah sama seperti asal)
        story = []
        story.append(Spacer(1, 1))
        story.append(PageBreak())   # cover = page 1

        story.append(Paragraph("EXECUTIVE SUMMARY", H2))
        summary_text = (
            f"This report analyzes a total of <b>{total}</b> messages. "
            f"Potential phishing indicators were detected in <b>{phishing_count}</b> messages "
            f"({pct:.1f}%). Overall risk level is <b>{risk_label}</b>. "
            f"Recommendation: {xml_escape(recommendation)}"
        )
        story.append(Paragraph(summary_text, Body))
        story.append(Spacer(1, 16))

        story.append(Paragraph("FILE INFORMATION", H2))
        t1 = Table([
            ["File Name", meta.get("file_name","-")],
            ["File Size", meta.get("file_size","-")],
            ["Platform",  meta.get("platform","-")],
            ["Uploaded At", meta.get("uploaded_at","-")],
            ["Hash (MD5)",  meta.get("md5","-")],
        ], colWidths=[140, 360])
        t1.setStyle(TABLE_PLAIN)
        story.append(t1)
        story.append(Spacer(1, 14))

        story.append(Paragraph("ANALYSIS SUMMARY", H2))
        t2 = Table([
            ["Total Messages", str(total)],
            ["Phishing",       str(phishing_count)],
            ["Safe",           str(safe_count)],
            ["Risk Level",     f"{risk_label}"],
            ["Recommendation", recommendation],
        ], colWidths=[140, 360])
        t2.setStyle(TABLE_PLAIN)
        story.append(t2)
        story.append(Spacer(1, 14))

        story.append(Paragraph("GENERATED BY", H2))
        t3 = Table([
            ["User",         meta.get("generated_by","-")],
            ["Email",        meta.get("email","-")],
            ["Tool",         meta.get("tool","ChatSentri v1.0")],
            ["Generated At", datetime.now().strftime("%Y-%m-%d %H:%M")],
        ], colWidths=[140, 360])
        t3.setStyle(TABLE_PLAIN)
        story.append(t3)

        story.append(PageBreak())
        story.append(Paragraph("FORENSIC TIMELINE OF CHAT ANALYSIS", H2))
        story.append(Spacer(1, 6))
        for rec in history:
            hdr = xml_escape(sanitize_txt(f"[{rec.get('date','')}] {rec.get('sender','Unknown')}"))
            msg_html = xml_escape(sanitize_txt(rec.get('message','') or "")).replace("\n","<br/>")
            story.append(Paragraph(hdr, MsgHeader))
            story.append(Paragraph(msg_html, TLMsg))
            is_phish = (rec.get("status") or "").strip().lower().startswith("phishing")
            status_html = ("<b>Status:</b> <font color='red'>Phishing Detected</font>"
                           if is_phish else "<b>Status:</b> <font color='green'>No Phishing Detected</font>")
            story.append(Paragraph(status_html, TLStatus))
            story.append(divider())
        # --- End Story ---

        # Build
        buf = io.BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=letter,
                                rightMargin=46, leftMargin=46, topMargin=46, bottomMargin=46)
        doc.build(story, onFirstPage=draw_cover, onLaterPages=draw_footer, canvasmaker=NumberedCanvas)
        buf.seek(0)
        return send_file(buf, as_attachment=True, download_name=out_name, mimetype="application/pdf")

    except Exception as e:
        current_app.logger.exception("download_report_pdf failed")
        flash(f"Failed to generate PDF: {e}", "danger")
        return redirect(url_for('analysis_bp.services'))
@analysis_bp.route('/insights')
@login_required
@clear_analysis_session 
def insights():
    # Ambil semua artikel, susun mengikut tarikh terbaru, hadkan kepada 10
    
    # --- PERUBAHAN #2: GANTIKAN current_app.db DENGAN db ---
    articles = db.session.execute( 
        db.select(InsightArticle) 
        .order_by(InsightArticle.published_at.desc())
        .limit(10)
    ).scalars().all()
    # --------------------------------------------------------
    
    # Dapatkan 2 artikel terbaru sebagai featured
    featured_articles = articles[:2]
    grid_articles = articles[2:]
    
    return render_template(
        'insights.html', 
        articles=grid_articles, 
        featured=featured_articles
    )