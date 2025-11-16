from flask import Flask, flash, url_for
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin
from flask_mail import Mail, Message
from flask_session import Session
import os
import logging
from threading import Thread

# --- Initialize Extensions (Unbound) ---
db = SQLAlchemy()
login_manager = LoginManager()
mail = Mail()
# Note: Session is initialized inside the factory

def create_app(test_config=None):
    """Application Factory Function"""
    
    # ===== Flask setup =====
    # Use instance_relative_config=True to look for config in 'instance' folder
    app = Flask(__name__, instance_relative_config=True)

    # 1. Load Configuration
    app.config['SECRET_KEY'] = os.getenv('SECRET_KEY', 'dev-secret-change-me')
    # Store the database in the 'instance' folder
    app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL', f'sqlite:///{os.path.join(app.instance_path, "users.db")}')
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['UPLOAD_FOLDER'] = os.getenv('UPLOAD_FOLDER', 'uploads')
    app.config['REPORT_LOGO_PATH'] = os.getenv('REPORT_LOGO_PATH', 'static/logo1.png')
    
    # Session Configuration
    app.config['SESSION_TYPE'] = 'filesystem'
    app.config['SESSION_FILE_DIR'] = os.path.join(app.instance_path, 'fs_session')
    app.config['SESSION_PERMANENT'] = False
    app.config['SESSION_USE_SIGNER'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    app.config['SESSION_COOKIE_SECURE'] = False
    
    # Mail Configuration
    app.config['MAIL_SERVER'] = os.getenv('MAIL_SERVER', 'smtp.gmail.com')
    app.config['MAIL_PORT'] = int(os.getenv('MAIL_PORT', '587'))
    app.config['MAIL_USE_TLS'] = os.getenv('MAIL_USE_TLS', 'true').lower() == 'true' 
    app.config['MAIL_USE_SSL'] = os.getenv('MAIL_USE_SSL', 'false').lower() == 'true'  
    app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME')            
    app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD')          
    app.config['MAIL_DEFAULT_SENDER'] = os.getenv('MAIL_DEFAULT_SENDER', os.getenv('MAIL_USERNAME'))
    app.config['MAIL_SUPPRESS_SEND'] = False
    app.config['MAIL_TIMEOUT'] = 20
    
    # Ensure instance/session folders exist
    try:
        os.makedirs(app.instance_path, exist_ok=True)
        os.makedirs(app.config['SESSION_FILE_DIR'], exist_ok=True)
        os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    except OSError:
        pass
    
    # 2. Initialize Extensions (Bind to App)
    db.init_app(app) 
    login_manager.init_app(app)
    mail.init_app(app)
    Session(app)
    
    # Set the login view for Flask-Login
    # Note: Use 'auth_bp.login' (blueprint_name.function_name)
    login_manager.login_view = 'auth_bp.login' 

    # 3. Load user model and forms
    from .models import User
    
    @login_manager.user_loader
    def load_user(user_id):
        # Use db.session.get() for modern SQLAlchemy lookup
        return db.session.get(User, int(user_id))
    
    # 4. Register Blueprints
    from .auth_bp import auth_bp
    from .main_bp import main_bp
    from .analysis_bp import analysis_bp
    
    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(analysis_bp)
    
    # 5. Application Context Setup
    with app.app_context():
        # Import init_firebase_admin from utils
        from .utils import init_firebase_admin
        
        # Initialize Firebase Admin
        init_firebase_admin()
        
        # Create database tables
        db.create_all()

    # Log mail config on startup
    app.logger.setLevel(logging.DEBUG)
    SUPPORT_EMAILS = [e.strip() for e in os.getenv('SUPPORT_EMAIL', '').split(',') if e.strip()]
    app.logger.info(
        "MAIL cfg -> server=%s port=%s tls=%s ssl=%s username=%s default_sender=%s support=%s",
        app.config['MAIL_SERVER'],
        app.config['MAIL_PORT'],
        app.config['MAIL_USE_TLS'],
        app.config['MAIL_USE_SSL'],
        app.config['MAIL_USERNAME'],
        app.config['MAIL_DEFAULT_SENDER'],
        SUPPORT_EMAILS,
    )

    return app

# --- Global Mail Utility (Uses global mail object) ---
# This needs to be accessible by blueprints
SUPPORT_EMAILS = [e.strip() for e in os.getenv('SUPPORT_EMAIL', '').split(',') if e.strip()]

def send_email(subject, recipients, body, reply_to=None):
    """Fire-and-forget mail (threaded)."""
    app = mail.app
    # ... (kod logik emel)
    if not recipients:
        app.logger.warning("No recipients for %s", subject); return
    if not (app.config['MAIL_USERNAME'] and app.config['MAIL_PASSWORD'] and app.config['MAIL_DEFAULT_SENDER']):
        app.logger.warning("Mail not configured; skipping send."); return

    msg = Message(subject=subject, recipients=recipients, body=body)
    if reply_to:
        try:
            msg.reply_to = reply_to
        except Exception:
            pass

    from .utils import _send_async
    
    Thread(target=_send_async, args=(app, msg), daemon=True).start()

