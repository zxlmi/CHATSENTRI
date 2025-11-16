from flask import (
    Blueprint, render_template, redirect, url_for, flash, request, jsonify, session
)
from flask_login import login_user, logout_user, current_user, login_required
import re
from firebase_admin import auth as fb_auth

# Import components from the app package (__init__.py and models.py)
from . import db
from .models import User
from .forms import LoginForm, RegisterForm

# Create the Blueprint
auth_bp = Blueprint('auth_bp', __name__)

# ---------- Firebase session bridge ----------
@auth_bp.post('/sessionLogin')
def session_login():
    data = request.get_json(silent=True) or {}
    id_token = data.get('idToken')
    if not id_token:
        return jsonify(ok=False, error='Missing idToken'), 400
    try:
        decoded = fb_auth.verify_id_token(id_token)

        if not decoded.get('email_verified', False):
            return jsonify(ok=False, error='Email not verified'), 403

        email = (decoded.get('email') or '').lower()
        name  = decoded.get('name') or (email.split('@')[0] if email else 'user')

        user = User.query.filter_by(email=email).first()
        if not user:
            base = re.sub(r'[^a-zA-Z0-9_]', '_', name)[:20] or 'user'
            candidate, n = base, 1
            while User.query.filter_by(username=candidate).first():
                candidate = f"{base}{n}"; n += 1
            user = User(username=candidate, email=email, password_hash='firebase')
            db.session.add(user)
            db.session.commit()

        login_user(user)
        return jsonify(ok=True)
    except Exception as e:
        return jsonify(ok=False, error=str(e)), 401

@auth_bp.post('/sessionLogout')
def session_logout():
    session.pop('firebase_uid', None)
    session.pop('firebase_email', None)
    # Also log out from Flask-Login
    logout_user()
    return jsonify(ok=True)

# ---------- Username/Password (local) ----------
@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        # Redirect to the main blueprint's home page
        return redirect(url_for('main_bp.home')) 

    form = LoginForm()
    if form.validate_on_submit():
        uoe = form.username_or_email.data.strip()
        user = User.query.filter((User.email == uoe) | (User.username == uoe)).first()
        if user and user.check_password(form.password.data):
            login_user(user)
            flash('Login successful!', 'success')
            # Redirect to the main blueprint's home page
            return redirect(url_for('main_bp.home'))
        flash('Invalid credentials. Please try again.', 'danger')

    return render_template('login.html', form=form)

@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('main_bp.home'))

    form = RegisterForm()
    if form.validate_on_submit():
        if User.query.filter_by(username=form.username.data.strip()).first():
            flash('Username is already taken.', 'warning')
            return render_template('register.html', form=form)
        if User.query.filter_by(email=form.email.data.strip().lower()).first():
            flash('Email is already registered.', 'warning')
            return render_template('register.html', form=form)

        user = User(username=form.username.data.strip(),
                    email=form.email.data.strip().lower())
        user.set_password(form.password.data)
        db.session.add(user); db.session.commit()
        flash('Registration successful. You can now log in.', 'success')
        # Redirect to this blueprint's login page
        return redirect(url_for('auth_bp.login'))

    return render_template('register.html', form=form)

@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth_bp.login'))