from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, flash
from flask_login import login_required, current_user
from ..extensions import db
from ..models import User, Post, Community, Listing

admin_bp = Blueprint("admin", __name__)


def admin_required(f):
    @wraps(f)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            flash("Administrator access is required.", "error")
            return redirect(url_for("main.feed"))
        return f(*args, **kwargs)
    return wrapper


@admin_bp.route("/")
@admin_required
def dashboard():
    stats = {
        "users": User.query.count(),
        "posts": Post.query.count(),
        "groups": Community.query.count(),
        "listings": Listing.query.count(),
    }
    users = User.query.order_by(User.created_at.desc()).limit(20).all()
    return render_template("admin/dashboard.html", stats=stats, users=users)


@admin_bp.route("/user/<int:user_id>/suspend", methods=["POST"])
@admin_required
def suspend_user(user_id):
    user = db.session.get(User, user_id)
    if user and user.id != current_user.id:
        user.is_suspended = not user.is_suspended
        db.session.commit()
    return redirect(url_for("admin.dashboard"))
