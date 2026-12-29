from datetime import datetime

from flask_login import current_user
from flask import g, request
from flask_socketio import emit, join_room
from .extensions import socketio, db
from .models import Conversation, Message, MessageReceipt, Notification, User
from .message_service import (
    create_message_notifications,
    create_message_receipts,
    mark_message_notifications_read,
    mark_receipts_read,
    message_payload,
    publish_message_notifications,
    user_room,
)
from .privacy import is_blocked_between


@socketio.on("connect")
def on_connect(auth=None):
    g.pop("_login_user", None)
    if (
        not current_user.is_authenticated
        or not current_user.is_active_account
        or current_user.is_suspended
    ):
        return False
    request.environ["derex_user_id"] = current_user.id
    join_room(user_room(current_user.id))


def socket_user():
    user_id = request.environ.get("derex_user_id")
    if user_id is None:
        g.pop("_login_user", None)
        return current_user if current_user.is_authenticated else None
    user = db.session.get(User, user_id)
    if user is None or not user.is_active_account or user.is_suspended:
        return None
    return user


def authorized_conversation(conversation_id):
    user = socket_user()
    if user is None:
        return None
    try:
        conversation_id = int(conversation_id)
    except (TypeError, ValueError):
        return None
    conversation = db.session.get(Conversation, conversation_id)
    if conversation is None or user not in conversation.members:
        return None
    if not conversation.is_group and any(
        member.id != user.id
        and is_blocked_between(user.id, member.id)
        for member in conversation.members
    ):
        return None
    return conversation


@socketio.on("join")
def on_join(data):
    if not isinstance(data, dict):
        return
    conversation = authorized_conversation(data.get("conversation_id"))
    if conversation:
        join_room(str(conversation.id))


@socketio.on("typing")
def on_typing(data):
    if not isinstance(data, dict):
        return
    user = socket_user()
    if user is None:
        return
    conversation = authorized_conversation(data.get("conversation_id"))
    if conversation:
        is_typing = data.get("is_typing", True)
        if not isinstance(is_typing, bool):
            return
        emit("typing", {
            "username": user.username,
            "display_name": user.full_name,
            "conversation_id": conversation.id,
            "is_typing": is_typing,
        },
             room=str(conversation.id), include_self=False)


@socketio.on("read")
def on_read(data):
    if not isinstance(data, dict):
        return {"ok": False}
    user = socket_user()
    if user is None:
        return {"ok": False}
    conversation = authorized_conversation(data.get("conversation_id"))
    message_ids = data.get("message_ids")
    if (
        not conversation
        or not isinstance(message_ids, list)
        or not message_ids
        or len(message_ids) > 100
        or any(not isinstance(message_id, int) or isinstance(message_id, bool)
               for message_id in message_ids)
    ):
        return {"ok": False}

    messages = Message.query.filter(
        Message.conversation_id == conversation.id,
        Message.id.in_(message_ids),
        Message.sender_id != user.id,
        Message.is_read.is_(False),
    ).all()
    if not messages:
        return {"ok": True, "message_ids": []}
    read_ids = [message.id for message in messages]
    for message in messages:
        message.is_read = True
    mark_receipts_read(read_ids, user.id)
    mark_message_notifications_read(read_ids, user.id)
    db.session.commit()
    unread_count = Notification.query.filter_by(
        recipient_id=user.id, is_read=False
    ).count()
    emit("read", {
        "conversation_id": conversation.id,
        "message_ids": read_ids,
        "reader_id": user.id,
    }, room=str(conversation.id), include_self=False)
    socketio.emit(
        "notification:count",
        {"unread_count": unread_count},
        to=user_room(user.id),
    )
    return {"ok": True, "message_ids": read_ids}


@socketio.on("delivered")
def on_delivered(data):
    if not isinstance(data, dict):
        return {"ok": False}
    user = socket_user()
    if user is None:
        return {"ok": False}
    conversation = authorized_conversation(data.get("conversation_id"))
    message_ids = data.get("message_ids")
    if (
        not conversation
        or not isinstance(message_ids, list)
        or not message_ids
        or len(message_ids) > 100
        or any(not isinstance(message_id, int) or isinstance(message_id, bool)
               for message_id in message_ids)
    ):
        return {"ok": False}

    receipts = MessageReceipt.query.join(Message).filter(
        Message.conversation_id == conversation.id,
        Message.id.in_(message_ids),
        Message.sender_id != user.id,
        MessageReceipt.user_id == user.id,
        MessageReceipt.delivered_at.is_(None),
    ).all()
    delivered_by_sender = {}
    for receipt in receipts:
        receipt.delivered_at = datetime.utcnow()
        delivered_by_sender.setdefault(receipt.message.sender_id, []).append(
            receipt.message_id
        )
    db.session.commit()
    for sender_id, delivered_ids in delivered_by_sender.items():
        socketio.emit("delivered", {
            "conversation_id": conversation.id,
            "message_ids": delivered_ids,
            "recipient_id": user.id,
        }, to=user_room(sender_id))
    return {"ok": True, "message_ids": [
        receipt.message_id for receipt in receipts
    ]}


@socketio.on("message")
def on_message(data):
    if not isinstance(data, dict):
        return {"ok": False}
    user = socket_user()
    if user is None:
        return {"ok": False}
    conversation = authorized_conversation(data.get("conversation_id"))
    content = data.get("content")
    if (
        not conversation
        or not isinstance(content, str)
        or not content.strip()
        or len(content.strip()) > 5000
    ):
        return {"ok": False}

    content = content.strip()
    message = Message(
        conversation_id=conversation.id,
        sender_id=user.id,
        content=content,
    )
    db.session.add(message)
    db.session.flush()
    create_message_receipts(message, conversation)
    notifications = create_message_notifications(message, conversation)
    db.session.commit()
    payload = message_payload(message)
    emit("message", payload, room=str(conversation.id))
    publish_message_notifications(message, notifications)
    return {"ok": True, "message": payload}
