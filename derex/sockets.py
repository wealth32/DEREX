from flask import url_for
from flask_login import current_user
from flask_socketio import emit, join_room
from .extensions import socketio, db
from .models import Conversation, Message, Notification


def authorized_conversation(conversation_id):
    if not current_user.is_authenticated:
        return None
    try:
        conversation_id = int(conversation_id)
    except (TypeError, ValueError):
        return None
    conversation = db.session.get(Conversation, conversation_id)
    if conversation is None or current_user not in conversation.members:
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
    conversation = authorized_conversation(data.get("conversation_id"))
    if conversation:
        is_typing = data.get("is_typing", True)
        if not isinstance(is_typing, bool):
            return
        emit("typing", {
            "username": current_user.username,
            "display_name": current_user.full_name,
            "conversation_id": conversation.id,
            "is_typing": is_typing,
        },
             room=str(conversation.id), include_self=False)


@socketio.on("read")
def on_read(data):
    if not isinstance(data, dict):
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
        Message.sender_id != current_user.id,
        Message.is_read.is_(False),
    ).all()
    if not messages:
        return {"ok": True, "message_ids": []}
    read_ids = [message.id for message in messages]
    for message in messages:
        message.is_read = True
    db.session.commit()
    emit("read", {
        "conversation_id": conversation.id,
        "message_ids": read_ids,
        "reader_id": current_user.id,
    }, room=str(conversation.id), include_self=False)
    return {"ok": True, "message_ids": read_ids}


@socketio.on("message")
def on_message(data):
    if not isinstance(data, dict):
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
        sender_id=current_user.id,
        content=content,
    )
    db.session.add(message)
    for member in conversation.members:
        if member.id != current_user.id:
            db.session.add(Notification(
                recipient_id=member.id,
                actor_id=current_user.id,
                kind="message",
                text=f"{current_user.full_name} sent you a message",
                link=url_for("main.messages", conversation_id=conversation.id),
            ))
    db.session.commit()
    payload = {
        "id": message.id,
        "content": content,
        "sender": current_user.full_name,
        "sender_id": current_user.id,
        "is_read": message.is_read,
        "avatar_url": (
            url_for("main.profile_photo", user_id=current_user.id, v=current_user.avatar)
            if current_user.avatar else ""
        ),
        "created_at": message.created_at.isoformat(),
    }
    emit("message", payload, room=str(conversation.id))
    return {"ok": True, "message": payload}
