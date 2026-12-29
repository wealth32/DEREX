from datetime import datetime

from flask import current_app, url_for

from .extensions import db, socketio
from .models import (
    Message,
    MessageNotification,
    MessageReceipt,
    Notification,
    NotificationPreference,
)


def user_room(user_id):
    return f"user:{user_id}"


def message_payload(message):
    sender = message.sender
    recipient_receipts = [
        receipt for receipt in message.delivery_receipts
        if receipt.user_id != message.sender_id
    ]
    delivered = bool(recipient_receipts) and all(
        receipt.delivered_at is not None for receipt in recipient_receipts
    )
    return {
        "id": message.id,
        "content": message.content,
        "sender": sender.full_name,
        "sender_id": sender.id,
        "is_read": message.is_read,
        "delivery_status": (
            "read" if message.is_read else "delivered" if delivered else "sent"
        ),
        "avatar_url": (
            url_for("main.profile_photo", user_id=sender.id, v=sender.avatar)
            if sender.avatar else ""
        ),
        "attachment": ({
            "url": url_for("main.message_media", message_id=message.id),
            "name": message.attachment,
            "content_type": message.media_blob.content_type,
        } if message.media_blob else None),
        "created_at": message.created_at.isoformat(),
    }


def create_message_receipts(message, conversation):
    for member in conversation.members:
        if member.id != message.sender_id:
            db.session.add(MessageReceipt(message=message, user_id=member.id))


def create_message_notifications(message, conversation):
    existing_recipient_ids = {
        row.recipient_id
        for row in MessageNotification.query.filter_by(message_id=message.id).all()
    }
    notifications = []
    for member in conversation.members:
        if member.id == message.sender_id or member.id in existing_recipient_ids:
            continue
        preference = db.session.get(NotificationPreference, member.id)
        if preference and not preference.message_notifications:
            continue
        notification = Notification(
            recipient_id=member.id,
            actor_id=message.sender_id,
            kind="message",
            text=f"{message.sender.full_name} sent you a message",
            link=url_for("main.messages", conversation_id=conversation.id),
        )
        db.session.add(notification)
        db.session.flush()
        db.session.add(MessageNotification(
            message_id=message.id,
            recipient_id=member.id,
            notification_id=notification.id,
        ))
        notifications.append(notification)
    return notifications


def publish_message_notifications(message, notifications):
    app = current_app._get_current_object()
    sender = message.sender
    message_preview = message.content[:160] or (
        "Sent an attachment" if message.media_blob else "Sent you a message"
    )
    for notification in notifications:
        recipient_id = notification.recipient_id
        preference = db.session.get(NotificationPreference, recipient_id)
        show_preview = preference is None or preference.show_previews
        avatar_url = (
            url_for(
                "main.profile_photo",
                user_id=sender.id,
                v=sender.avatar,
                _external=True,
            )
            if sender.avatar else url_for(
                "static",
                filename="images/friend-hub-logo.jpg",
                _external=True,
            )
        )
        unread_count = Notification.query.filter_by(
            recipient_id=recipient_id, is_read=False
        ).count()
        payload = {
            "id": notification.id,
            "kind": "message",
            "sender": sender.full_name,
            "sender_id": sender.id,
            "avatar_url": avatar_url,
            "preview": message_preview if show_preview else "Sent you a message",
            "link": notification.link,
            "created_at": notification.created_at.isoformat(),
            "unread_count": unread_count,
        }
        socketio.emit("notification:new", payload, to=user_room(recipient_id))
        if (
            preference and preference.browser_push
            and app.config.get("VAPID_PUBLIC_KEY")
            and app.config.get("VAPID_PRIVATE_KEY")
            and app.config.get("VAPID_CLAIMS_EMAIL")
        ):
            push_payload = {
                "id": notification.id,
                "title": sender.full_name if show_preview else "Friend Hub",
                "body": message_preview if show_preview else "You have a new message",
                "icon": avatar_url if show_preview else url_for(
                    "static",
                    filename="images/friend-hub-logo.jpg",
                    _external=True,
                ),
                "url": notification.link,
            }
            from .push import send_push_notification

            socketio.start_background_task(
                send_push_notification, app, recipient_id, push_payload
            )


def publish_notification(notification):
    app = current_app._get_current_object()
    recipient_id = notification.recipient_id
    sender = notification.actor
    unread_count = Notification.query.filter_by(
        recipient_id=recipient_id, is_read=False
    ).count()
    payload = {
        "id": notification.id,
        "kind": notification.kind,
        "sender": sender.full_name if sender else "Friend Hub",
        "sender_id": sender.id if sender else None,
        "avatar_url": "",
        "preview": notification.text,
        "link": notification.link,
        "created_at": notification.created_at.isoformat(),
        "unread_count": unread_count,
    }
    socketio.emit("notification:new", payload, to=user_room(recipient_id))

    preference = db.session.get(NotificationPreference, recipient_id)
    if (
        preference
        and preference.browser_push
        and app.config.get("VAPID_PUBLIC_KEY")
        and app.config.get("VAPID_PRIVATE_KEY")
        and app.config.get("VAPID_CLAIMS_EMAIL")
    ):
        push_payload = {
            "id": notification.id,
            "title": sender.full_name if sender else "Friend Hub",
            "body": notification.text,
            "icon": url_for(
                "static",
                filename="images/friend-hub-logo.jpg",
                _external=True,
            ),
            "url": notification.link,
        }
        from .push import send_push_notification

        socketio.start_background_task(
            send_push_notification, app, recipient_id, push_payload
        )


def mark_receipts_read(message_ids, user_id):
    if not message_ids:
        return
    receipts = MessageReceipt.query.filter(
        MessageReceipt.message_id.in_(message_ids),
        MessageReceipt.user_id == user_id,
    ).all()
    now = datetime.utcnow()
    for receipt in receipts:
        receipt.delivered_at = receipt.delivered_at or now
        receipt.read_at = receipt.read_at or now


def mark_message_notifications_read(message_ids, user_id):
    if not message_ids:
        return
    notifications = Notification.query.join(
        MessageNotification,
        MessageNotification.notification_id == Notification.id,
    ).filter(
        MessageNotification.message_id.in_(message_ids),
        Notification.recipient_id == user_id,
        Notification.is_read.is_(False),
    ).all()
    for notification in notifications:
        notification.is_read = True
