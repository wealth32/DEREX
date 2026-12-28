from functools import wraps
from flask import Blueprint, abort, render_template, redirect, url_for, flash
from flask_login import login_required, current_user
from ..extensions import db
from ..models import User, Post, Community, Listing, ContentReport, Story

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
    reports = ContentReport.query.filter_by(status="open").order_by(
        ContentReport.created_at.asc()
    ).limit(50).all()
    report_rows = []
    for report in reports:
        target = None
        if report.target_type == "user":
            target = db.session.get(User, report.target_id)
        elif report.target_type == "post":
            target = db.session.get(Post, report.target_id)
        elif report.target_type == "story":
            target = db.session.get(Story, report.target_id)
        if report.target_type == "user":
            target_label = target.full_name if target else "Deleted account"
            target_url = url_for("main.profile", username=target.username) if target else ""
        else:
            target_label = (
                f"{report.target_type.title()} by {target.author.full_name}"
                if target else f"Deleted {report.target_type}"
            )
            if target and report.target_type == "post":
                target_url = url_for("main.feed", _anchor=f"post-{target.id}")
            elif target and report.target_type == "story":
                target_url = url_for(
                    "main.stories", _anchor=f"story-group-{target.author_id}"
                )
            else:
                target_url = ""
        report_rows.append({
            "report": report,
            "target_label": target_label,
            "target_url": target_url,
        })
    return render_template(
        "admin/dashboard.html", stats=stats, users=users, report_rows=report_rows
    )


@admin_bp.route("/user/<int:user_id>/suspend", methods=["POST"])
@admin_required
def suspend_user(user_id):
    user = db.session.get(User, user_id)
    if user and user.id != current_user.id:
        user.is_suspended = not user.is_suspended
        db.session.commit()
    return redirect(url_for("admin.dashboard"))


@admin_bp.route("/report/<int:report_id>/<action>", methods=["POST"])
@admin_required
def update_report(report_id, action):
    report = db.session.get(ContentReport, report_id)
    if report is None:
        abort(404)
    if action not in {"resolve", "dismiss"}:
        abort(400)
    report.status = "resolved" if action == "resolve" else "dismissed"
    db.session.commit()
    flash("Report review saved.", "success")
    return redirect(url_for("admin.dashboard"))
