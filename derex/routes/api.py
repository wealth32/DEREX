from flask import Blueprint, jsonify, request
from flask_login import login_required, current_user
from ..extensions import db
from ..models import Post, Notification, User

api_bp = Blueprint("api", __name__)


@api_bp.route("/posts")
@login_required
def posts():
    page = request.args.get("page", 1, type=int)
    items = Post.query.order_by(Post.created_at.desc()).paginate(
        page=page, per_page=10, error_out=False)
    return jsonify({"posts": [
        {"id": p.id, "content": p.content, "author": p.author.full_name,
         "created_at": p.created_at.isoformat()}
        for p in items.items
    ], "has_next": items.has_next})


@api_bp.route("/notifications")
@login_required
def notifications():
    items = Notification.query.filter_by(recipient_id=current_user.id).order_by(
        Notification.created_at.desc()).limit(20).all()
    return jsonify([{"id": n.id, "text": n.text, "is_read": n.is_read,
                     "link": n.link} for n in items])


@api_bp.route("/notifications/read", methods=["POST"])
@login_required
def read_notifications():
    Notification.query.filter_by(recipient_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    return jsonify({"ok": True})


@api_bp.route("/search/suggestions")
@login_required
def suggestions():
    q = request.args.get("q", "").strip()
    users = User.query.filter(
        User.full_name.ilike(f"%{q}%"),
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
    ).limit(5).all() if q else []
    return jsonify([{"label": u.full_name, "username": u.username} for u in users])
