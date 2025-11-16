from flask import (
    Blueprint, render_template, redirect, url_for, flash, request, current_app
)
from flask_login import login_required
from datetime import datetime

# --- PENTING: IMPORT DIBERSIHKAN ---
# GUNA import relatif dari folder induk (..) untuk mendapatkan db, send_email, dan SUPPORT_EMAILS
from app import db, send_email, SUPPORT_EMAILS 
from .models import Contact # <--- Guna nama model Contact

# Create the Blueprint
main_bp = Blueprint('main_bp', __name__)

@main_bp.route('/')
@main_bp.route('/home') # Add an explicit /home route
@login_required
def home():
    return render_template('home.html')

# Quick health check
@main_bp.get("/__mail_test")
def __mail_test():
    try:
        # Cuba hantar emel ke emel sokongan, atau emel pengirim lalai jika SUPPORT_EMAILS kosong
        send_email("ChatSentri SMTP test", SUPPORT_EMAILS or [current_app.config['MAIL_DEFAULT_SENDER']], "Test OK.")
        return "OK: test email queued."
    except Exception as e:
        current_app.logger.exception("SMTP test failed")
        return f"ERROR: {e}", 500

@main_bp.route('/contact', methods=['GET', 'POST'])
def contact():
    if request.method == 'POST':
        # 1. Kumpul data dari borang 'Send us a message'
        name = request.form.get('name')
        email_sender = request.form.get('email')
        company = request.form.get('company')
        phone = request.form.get('phone')
        message = request.form.get('message')

        # 2. Bina subjek dan badan emel (sama seperti asal)
        subject = f"ChatSentri: Permintaan JANJI TEMU dari {name}"
        body = (
            f"Anda menerima permintaan janji temu / mesej baru.\n\n"
            f"Dari: {name}\n"
            f"E-mel: {email_sender}\n"
            f"Syarikat/Agensi: {company if company else 'Tiada'}\n"
            f"Telefon: {phone if phone else 'Tiada'}\n\n"
            f"Mesej:\n---\n{message}\n---"
        )
        
        # --- BLOK TRY/EXCEPT DISATUKAN (EMEL & DB) ---
        try:
            # 3a. SIMPAN DATA KE SQLITE
            new_message = Contact( # <--- GUNA MODEL CONTACT
                name=name,
                email=email_sender,
                company=company,
                phone=phone,
                message=message,
                created_at=datetime.utcnow()
            )
            db.session.add(new_message)
            db.session.commit() # <--- Lakukan commit selepas data ditambah

            # 3b. HANTAR EMEL
            send_email(
                subject=subject,
                recipients=['mzulll92@gmail.com'], 
                body=body,
                reply_to=email_sender 
            )
            
            # Flash mesej berjaya HANYA jika kedua-dua operasi berjaya
            flash('Mesej/Permintaan janji temu anda telah dihantar! Kami akan membalas secepat mungkin.', 'success')
        
        except Exception as e:
            # Jika ada ralat (DB atau EMEL), log dan flash mesej ralat
            current_app.logger.error("Contact form error: %s", str(e))
            db.session.rollback() # <--- PENTING: Rollback jika commit gagal
            flash('Gagal memproses permintaan anda (Ralat sistem). Sila cuba lagi.', 'danger')
            
        
        # 4. PRG Pattern: Redirect
        return redirect(url_for('main_bp.contact'))

    # Jika kaedah adalah GET
    return render_template('contact.html')

@main_bp.route('/faq')
def faq():
    return render_template('faq.html')

@main_bp.route('/tutorial')
def tutorial():
    return render_template('tutorial.html')