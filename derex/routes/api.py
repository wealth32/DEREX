import hashlib
import ipaddress
import re
from urllib.parse import urlsplit

from flask import Blueprint, current_app, jsonify, request
from flask_login import login_required, current_user
from ..extensions import db, socketio
from ..message_service import user_room
from ..models import (
    Notification,
    NotificationPreference,
    Post,
    PushSubscription,
    User,
)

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
    return jsonify([{
        "id": n.id,
        "text": n.text,
        "is_read": n.is_read,
        "link": n.link,
        "kind": n.kind,
        "actor": n.actor.full_name if n.actor else "Friend Hub",
        "avatar_url": (
            f"/profile-photo/{n.actor.id}?v={n.actor.avatar}"
            if n.actor and n.actor.avatar else ""
        ),
    } for n in items])


@api_bp.route("/notifications/read", methods=["POST"])
@login_required
def read_notifications():
    Notification.query.filter_by(recipient_id=current_user.id, is_read=False).update({"is_read": True})
    db.session.commit()
    socketio.emit("notification:count", {"unread_count": 0}, to=user_room(current_user.id))
    return jsonify({"ok": True})


@api_bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def read_notification(notification_id):
    notification = Notification.query.filter_by(
        id=notification_id, recipient_id=current_user.id
    ).first_or_404()
    notification.is_read = True
    db.session.commit()
    unread_count = Notification.query.filter_by(
        recipient_id=current_user.id, is_read=False
    ).count()
    socketio.emit(
        "notification:count",
        {"unread_count": unread_count},
        to=user_room(current_user.id),
    )
    return jsonify({"ok": True, "unread_count": unread_count})


@api_bp.route("/push/public-key")
@login_required
def push_public_key():
    public_key = current_app.config.get("VAPID_PUBLIC_KEY", "")
    enabled = bool(
        public_key
        and current_app.config.get("VAPID_PRIVATE_KEY")
        and current_app.config.get("VAPID_CLAIMS_EMAIL")
    )
    return jsonify({"enabled": enabled, "public_key": public_key if enabled else ""})


def valid_push_endpoint(endpoint):
    if not isinstance(endpoint, str) or len(endpoint) > 2048:
        return False
    try:
        parsed = urlsplit(endpoint)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.scheme != "https"
        or not hostname
        or parsed.username
        or parsed.password
        or port not in (None, 443)
    ):
        return False
    try:
        ipaddress.ip_address(hostname)
        return False
    except ValueError:
        pass
    hostname = hostname.lower().rstrip(".")
    allowed_domains = (
        "fcm.googleapis.com",
        "push.services.mozilla.com",
        "push.apple.com",
        "notify.windows.com",
    )
    return any(
        hostname == domain or hostname.endswith(f".{domain}")
        for domain in allowed_domains
    )


@api_bp.route("/push-subscriptions", methods=["POST"])
@login_required
def save_push_subscription():
    if not (
        current_app.config.get("VAPID_PUBLIC_KEY")
        and current_app.config.get("VAPID_PRIVATE_KEY")
        and current_app.config.get("VAPID_CLAIMS_EMAIL")
    ):
        return jsonify({"ok": False, "error": "Browser push is not configured."}), 503
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"ok": False, "error": "Invalid subscription data."}), 400
    endpoint = data.get("endpoint")
    keys = data.get("keys")
    if (
        not valid_push_endpoint(endpoint)
        or not isinstance(keys, dict)
        or not isinstance(keys.get("p256dh"), str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{40,160}", keys["p256dh"])
        or not isinstance(keys.get("auth"), str)
        or not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", keys["auth"])
    ):
        return jsonify({"ok": False, "error": "Invalid subscription data."}), 400

    endpoint_hash = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
    subscription = PushSubscription.query.filter_by(
        endpoint_hash=endpoint_hash
    ).first()
    if subscription and subscription.user_id != current_user.id:
        return jsonify({"ok": False, "error": "Subscription is already registered."}), 409
    if subscription is None:
        subscription = PushSubscription(
            user_id=current_user.id,
            endpoint=endpoint,
            endpoint_hash=endpoint_hash,
            p256dh=keys["p256dh"],
            auth=keys["auth"],
        )
        db.session.add(subscription)
    else:
        subscription.endpoint = endpoint
        subscription.p256dh = keys["p256dh"]
        subscription.auth = keys["auth"]
    preference = db.session.get(NotificationPreference, current_user.id)
    if preference is None:
        preference = NotificationPreference(user_id=current_user.id)
        db.session.add(preference)
    preference.browser_push = True
    db.session.commit()
    return jsonify({"ok": True})


@api_bp.route("/push-subscriptions/disable", methods=["POST"])
@login_required
def disable_push_subscriptions():
    PushSubscription.query.filter_by(user_id=current_user.id).delete()
    preference = db.session.get(NotificationPreference, current_user.id)
    if preference is not None:
        preference.browser_push = False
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
