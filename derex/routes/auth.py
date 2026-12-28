from datetime import datetime, timedelta
import logging
import re
import secrets
from urllib.error import URLError

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db, limiter
from ..models import PhoneVerification, User
from ..sms_service import SMSConfigurationError, send_verification_code

auth_bp = Blueprint("auth", __name__)
logger = logging.getLogger(__name__)
PHONE_PATTERN = re.compile(r"\+[1-9]\d{7,14}\Z")
PENDING_USER_KEY = "pending_phone_verification_user_id"
DEVELOPMENT_CODE_KEY = "pending_phone_verification_dev_code"


def issue_verification_code(user):
    code = f"{secrets.randbelow(1_000_000):06d}"
    verification = PhoneVerification.query.filter_by(user_id=user.id).first()
    if verification is None:
        verification = PhoneVerification(
            user_id=user.id,
            code_hash=generate_password_hash(code),
        )
        db.session.add(verification)
    else:
        verification.code_hash = generate_password_hash(code)
        verification.attempts = 0
        verification.created_at = datetime.utcnow()

    verification.expires_at = datetime.utcnow() + timedelta(
        minutes=current_app.config["OTP_TTL_MINUTES"]
    )
    db.session.commit()

    sms_settings = (
        current_app.config.get("TWILIO_ACCOUNT_SID"),
        current_app.config.get("TWILIO_AUTH_TOKEN"),
        current_app.config.get("TWILIO_FROM_NUMBER"),
    )
    if current_app.config["OTP_DEV_MODE"] and not any(sms_settings):
        session[DEVELOPMENT_CODE_KEY] = code
        return "development"

    send_verification_code(user.phone, code)
    session.pop(DEVELOPMENT_CODE_KEY, None)
    return "sms"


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
        elif not user.is_verified:
            session[PENDING_USER_KEY] = user.id
            flash("Verify your phone number before signing in.", "error")
            return redirect(url_for("auth.verify_phone"))
        elif not user.is_active_account:
            flash("This account is inactive.", "error")
        elif user.is_suspended:
            flash("This account has been suspended.", "error")
        else:
            login_user(user, remember=bool(request.form.get("remember")))
            return redirect(request.args.get("next") or url_for("main.feed"))
    return render_template("auth/login.html")


@auth_bp.route("/register", methods=["GET", "POST"])
@limiter.limit("5 per minute")
def register():
    if request.method == "POST":
        full_name = (request.form.get("full_name") or "").strip()
        username = (request.form.get("username") or "").strip().lower()
        email = (request.form.get("email") or "").strip().lower()
        phone = re.sub(r"[\s()-]", "", request.form.get("phone") or "")
        password = request.form.get("password") or ""
        confirm = request.form.get("confirm_password") or ""

        if not all((full_name, username, email, phone, password)):
            flash("Complete all required fields.", "error")
        elif not PHONE_PATTERN.fullmatch(phone):
            flash(
                "Enter a valid phone number with its country code, such as +14155552671.",
                "error",
            )
        elif len(password) < 8:
            flash("Password must contain at least 8 characters.", "error")
        elif password != confirm:
            flash("Passwords do not match.", "error")
        elif User.query.filter(
            (User.username == username)
            | (User.email == email)
            | (User.phone == phone)
        ).first():
            flash("That username, email, or phone number is already registered.", "error")
        elif not request.form.get("terms"):
            flash("You must accept the Terms and Privacy Policy.", "error")
        else:
            dob = request.form.get("date_of_birth")
            user = User(
                full_name=full_name,
                username=username,
                email=email,
                phone=phone,
                gender=request.form.get("gender"),
                date_of_birth=datetime.strptime(dob, "%Y-%m-%d").date() if dob else None,
                is_verified=False,
                is_active_account=False,
                is_admin=(
                    current_app.config["BOOTSTRAP_ADMIN_EMAIL"] == email
                ),
            )
            user.set_password(password)
            db.session.add(user)
            db.session.commit()
            session[PENDING_USER_KEY] = user.id
            try:
                delivery_mode = issue_verification_code(user)
            except (SMSConfigurationError, OSError, URLError, TimeoutError):
                verification = PhoneVerification.query.filter_by(
                    user_id=user.id
                ).first()
                if verification:
                    db.session.delete(verification)
                db.session.delete(user)
                db.session.commit()
                session.pop(PENDING_USER_KEY, None)
                logger.exception("Unable to send phone verification code")
                flash(
                    "We couldn't send your verification text. Check the SMS "
                    "service configuration and try again.",
                    "error",
                )
            else:
                if delivery_mode == "development":
                    flash(
                        "Development OTP: " + session[DEVELOPMENT_CODE_KEY],
                        "success",
                    )
                else:
                    flash(
                        "A six-digit verification code has been sent by text.",
                        "success",
                    )
                return redirect(url_for("auth.verify_phone"))
    return render_template("auth/register.html")


@auth_bp.route("/verify-phone", methods=["GET", "POST"])
@limiter.limit("10 per minute")
def verify_phone():
    user_id = session.get(PENDING_USER_KEY)
    user = db.session.get(User, user_id) if user_id else None
    if user is None or user.is_verified:
        session.pop(PENDING_USER_KEY, None)
        return redirect(url_for("auth.register"))

    verification = PhoneVerification.query.filter_by(user_id=user.id).first()
    if request.method == "POST":
        code = (request.form.get("code") or "").strip()
        if verification is None:
            flash("Request a new code before verifying your phone.", "error")
        elif verification.expires_at <= datetime.utcnow():
            db.session.delete(verification)
            db.session.commit()
            flash("That code has expired. Request a new one.", "error")
        elif verification.attempts >= current_app.config["OTP_MAX_ATTEMPTS"]:
            db.session.delete(verification)
            db.session.commit()
            flash("Too many attempts. Request a new code.", "error")
        elif not check_password_hash(verification.code_hash, code):
            verification.attempts += 1
            if verification.attempts >= current_app.config["OTP_MAX_ATTEMPTS"]:
                db.session.delete(verification)
                db.session.commit()
                flash("Too many attempts. Request a new code.", "error")
            else:
                db.session.commit()
                flash("That code is not valid. Check the text and try again.", "error")
        else:
            user.is_verified = True
            user.is_active_account = True
            db.session.delete(verification)
            db.session.commit()
            session.pop(PENDING_USER_KEY, None)
            session.pop(DEVELOPMENT_CODE_KEY, None)
            login_user(user)
            flash("Your phone number is verified. Welcome to DEREX.", "success")
            return redirect(url_for("main.feed"))

    return render_template(
        "auth/verify_phone.html",
        phone=f"••••{user.phone[-4:]}",
    )


@auth_bp.route("/verify-phone/resend", methods=["POST"])
@limiter.limit("3 per hour")
def resend_phone_verification():
    user_id = session.get(PENDING_USER_KEY)
    user = db.session.get(User, user_id) if user_id else None
    if not user or user.is_verified:
        return redirect(url_for("auth.register"))
    try:
        delivery_mode = issue_verification_code(user)
    except (SMSConfigurationError, OSError, URLError, TimeoutError):
        logger.exception("Unable to resend phone verification code")
        flash(
            "We couldn't send a new code. Check the SMS service configuration "
            "and try again.",
            "error",
        )
    else:
        if delivery_mode == "development":
            flash("Development OTP: " + session[DEVELOPMENT_CODE_KEY], "success")
        else:
            flash("A new verification code has been sent by text.", "success")
    return redirect(url_for("auth.verify_phone"))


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
