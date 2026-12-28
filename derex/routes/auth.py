from datetime import datetime
import re

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import or_

from ..extensions import db, limiter
from ..models import User

auth_bp = Blueprint("auth", __name__)
PHONE_PATTERN = re.compile(r"\+[1-9]\d{7,14}\Z")


@auth_bp.route("/")
def landing():
    if current_user.is_authenticated:
        return redirect(url_for("main.feed"))
    return render_template("landing.html")


@auth_bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute")
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.feed"))
    if request.method == "POST":
        identity = (request.form.get("identity") or "").strip()
        password = request.form.get("password") or ""
        user = User.query.filter(
            (User.email == identity) | (User.username == identity)
        ).first()
        if not user or not user.check_password(password):
            flash("The email/username or password is incorrect.", "error")
        elif user.is_suspended:
            flash("This account has been suspended.", "error")
        elif not user.is_active_account and user.is_verified:
            flash("This account is inactive.", "error")
        else:
            if not user.is_verified:
                user.is_verified = True
                user.is_active_account = True
                db.session.commit()
            login_user(user, remember=bool(request.form.get("remember")))
            return redirect(request.args.get("next") or url_for("main.feed"))
    return render_template("auth/login.html")


@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("5 per minute")
def register():
    if current_user.is_authenticated:
        return redirect(url_for("main.feed"))
    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        username = (request.form.get("username") or "").strip().lower()
        email = (request.form.get("email") or "").strip().lower()
        phone = re.sub(r"[\s()-]", "", request.form.get("phone") or "")
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""

        if not all((full_name, username, email, password)):
            flash("Complete all required fields.", "error")
        elif phone and not PHONE_PATTERN.fullmatch(phone):
            flash(
                "Enter a valid phone number with its country code, such as +14155552671.",
                "error",
            )
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")
        elif password != confirm:
            flash("Passwords do not match.", "error")
        elif not request.form.get("terms"):
            flash("You must accept the Terms and Privacy Policy.", "error")
        else:
            duplicate_conditions = [
                User.username == username,
                User.email == email,
            ]
            if phone:
                duplicate_conditions.append(User.phone == phone)
            if User.query.filter(or_(*duplicate_conditions)).first():
                flash(
                    "That username, email, or phone number is already registered.",
                    "error",
                )
            else:
                dob = request.form.get("date_of_birth")
                user = User(
                    full_name=full_name,
                    username=username,
                    email=email,
                    phone=phone or None,
                    gender=request.form.get("gender"),
                    date_of_birth=(
                        datetime.strptime(dob, "%Y-%m-%d").date() if dob else None
                    ),
                    is_verified=True,
                    is_active_account=True,
                    is_admin=(
                        current_app.config["BOOTSTRAP_ADMIN_EMAIL"] == email
                    ),
                )
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                login_user(user)
                flash("Welcome to Friend Hub.", "success")
                return redirect(url_for("main.feed"))
    return render_template("auth/register.html")


@auth_bp.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("auth.landing"))


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        flash(
            "Password reset is not available until a recovery method is configured.",
            "error",
        )
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot_password.html")
