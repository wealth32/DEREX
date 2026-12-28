import pytest

from derex import create_app
from derex.extensions import db, socketio
from derex.models import Conversation, Message, User
from derex.sockets import on_message
from flask_login import login_user, logout_user


class TestConfig:
    TESTING = True
    SECRET_KEY = "test-secret"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    UPLOAD_FOLDER = "uploads"
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    BOOTSTRAP_ADMIN_EMAIL = ""


@pytest.fixture
def app():
    app = create_app(TestConfig)
    yield app
    with app.app_context():
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def create_logged_in_user(app, client, username):
    client.get("/logout")
    with app.app_context():
        user = User(
            full_name=username.title(),
            username=username,
            email=f"{username}@example.test",
            is_verified=True,
        )
        user.set_password("SecurePass123")
        db.session.add(user)
        db.session.commit()
        user_id = user.id
    response = client.post("/login", data={
        "identity": username,
        "password": "SecurePass123",
    })
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/feed")
    with client.session_transaction() as session:
        assert session.get("_user_id") == str(user_id)
    return user_id


def register_account(client, username="member", **overrides):
    data = {
        "full_name": "Avery Stone",
        "username": username,
        "email": f"{username}@example.test",
        "password": "SecurePass123",
        "confirm_password": "SecurePass123",
        "terms": "on",
    }
    data.update(overrides)
    return client.post("/register", data=data)


def test_no_seeded_demo_accounts(app, client):
    with app.app_context():
        assert User.query.count() == 0
    response = client.get("/")
    assert response.status_code == 200
    assert "Alex Morgan" not in response.get_data(as_text=True)


def test_navigation_and_composer_use_text_labels_without_icon_glyphs(app, client):
    create_logged_in_user(app, client, "text_labels")
    feed = client.get("/feed").get_data(as_text=True)
    for label in ("News Feed", "Messages", "Friends", "Photo / video", "Feeling", "Location"):
        assert label in feed
    for glyph in ("⌂", "◫", "☺", "♡", "↗"):
        assert glyph not in feed

    response = client.post("/conversation/self")
    conversation_id = int(response.headers["Location"].rsplit("/", 1)[1])
    messages = client.get(f"/messages/{conversation_id}").get_data(as_text=True)
    assert "Open saved messages" in messages
    assert "Conversation options" in messages
    assert "Saved messages" in messages
    assert "✎" not in messages


def test_registration_completes_without_phone_or_otp(client, app):
    response = register_account(client)
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/feed")
    assert client.get("/feed").status_code == 200
    assert client.get("/verify-phone").status_code == 404

    with app.app_context():
        user = User.query.filter_by(username="member").one()
        assert user.is_verified
        assert user.is_active_account
        assert user.phone is None


def test_phone_is_optional_but_validated_when_provided(client, app):
    response = register_account(
        client,
        "formatted_phone",
        phone="+1 (415) 555-2674",
    )
    assert response.status_code == 302
    with app.app_context():
        assert User.query.filter_by(username="formatted_phone").one().phone == "+14155552674"

    client.get("/logout")
    response = register_account(
        client,
        "invalid_phone",
        phone="4155552671",
        email="invalid-phone@example.test",
    )
    assert response.status_code == 200
    assert "valid phone number with its country code" in response.get_data(as_text=True).lower()
    with app.app_context():
        assert User.query.filter_by(username="invalid_phone").first() is None


def test_legacy_unverified_accounts_can_sign_in(client, app):
    with app.app_context():
        user = User(
            full_name="Legacy Member",
            username="legacy_member",
            email="legacy@example.test",
            is_verified=False,
            is_active_account=False,
        )
        user.set_password("SecurePass123")
        db.session.add(user)
        db.session.commit()

    response = client.post("/login", data={
        "identity": "legacy_member",
        "password": "SecurePass123",
    })
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/feed")
    with app.app_context():
        user = User.query.filter_by(username="legacy_member").one()
        assert user.is_verified
        assert user.is_active_account


def test_user_can_create_self_conversation_and_save_messages(client, app):
    create_logged_in_user(app, client, "notes_member")

    response = client.post("/conversation/self")
    assert response.status_code == 302
    conversation_id = int(response.headers["Location"].rsplit("/", 1)[1])
    page = client.get(response.headers["Location"])
    assert page.status_code == 200
    assert b"Saved messages" in page.data
    assert b"Only you can see these messages" in page.data

    response = client.post(
        f"/conversation/{conversation_id}/message",
        data={"content": "Remember this idea"},
    )
    assert response.status_code == 302
    page = client.get(response.headers["Location"])
    assert b"Remember this idea" in page.data
    response = client.post(
        f"/conversation/{conversation_id}/message",
        data={"content": "x" * 5001},
    )
    assert response.status_code == 302
    assert b"5,000 characters or fewer" in client.get(response.headers["Location"]).data

    with app.app_context():
        conversation = db.session.get(Conversation, conversation_id)
        assert conversation is not None
        assert [member.id for member in conversation.members] == [
            conversation.members[0].id
        ]
        message = Message.query.filter_by(conversation_id=conversation_id).one()
        assert message.sender_id == conversation.members[0].id
        assert message.content == "Remember this idea"


def test_self_conversation_creation_is_idempotent(client, app):
    create_logged_in_user(app, client, "repeat_member")
    first = client.post("/conversation/self")
    second = client.post("/conversation/self")
    assert first.headers["Location"] == second.headers["Location"]
    with app.app_context():
        assert Conversation.query.filter_by(is_group=False).count() == 1


def test_users_cannot_read_or_send_to_another_users_conversation(app, client):
    owner_id = create_logged_in_user(app, client, "private_member")
    response = client.post("/conversation/self")
    conversation_id = int(response.headers["Location"].rsplit("/", 1)[1])
    with app.app_context():
        conversation = db.session.get(Conversation, conversation_id)
        assert [member.username for member in conversation.members] == ["private_member"]

    other_id = create_logged_in_user(app, client, "second_member")
    assert other_id != owner_id
    with client.session_transaction() as session:
        assert session.get("_user_id") == str(other_id)
    assert b"Second_Member" in client.get("/profile").data
    response = client.get(f"/messages/{conversation_id}")
    assert response.status_code == 404, response.get_data(as_text=True)[:500]
    assert client.post(
        f"/conversation/{conversation_id}/message",
        data={"content": "Intruding"},
    ).status_code == 404
    with app.app_context():
        assert Message.query.filter_by(conversation_id=conversation_id).count() == 0


def test_socket_messages_require_conversation_membership(app, client, monkeypatch):
    create_logged_in_user(app, client, "socket_owner")
    response = client.post("/conversation/self")
    conversation_id = int(response.headers["Location"].rsplit("/", 1)[1])
    emitted = []
    monkeypatch.setattr("derex.sockets.emit", lambda *args, **kwargs: emitted.append(args))

    with app.app_context():
        owner = User.query.filter_by(username="socket_owner").one()
        stranger = User(
            full_name="Socket Stranger",
            username="socket_stranger",
            email="socket_stranger@example.test",
            is_verified=True,
        )
        stranger.set_password("SecurePass123")
        db.session.add(stranger)
        db.session.commit()

        with app.test_request_context():
            login_user(owner)
            assert on_message(None) == {"ok": False}
            assert on_message({
                "conversation_id": conversation_id,
                "content": None,
            }) == {"ok": False}
            result = on_message({
                "conversation_id": conversation_id,
                "content": "Saved over socket",
            })
            assert result["ok"] is True
            assert result["message"]["content"] == "Saved over socket"
            assert on_message({
                "conversation_id": conversation_id,
                "content": "x" * 5001,
            }) == {"ok": False}
            logout_user()
            login_user(stranger)
            assert on_message({
                "conversation_id": conversation_id,
                "content": "Should not persist",
            }) == {"ok": False}

        messages = Message.query.filter_by(conversation_id=conversation_id).all()
        assert len(messages) == 1
        assert messages[0].content == "Saved over socket"
        assert messages[0].sender_id == owner.id
        assert len(emitted) == 1


def test_socket_chat_delivers_messages_and_typing_to_members(app):
    client = app.test_client()
    user_id = create_logged_in_user(app, client, "realtime_owner")
    response = client.post("/conversation/self")
    conversation_id = int(response.headers["Location"].rsplit("/", 1)[1])

    first_socket = socketio.test_client(app, flask_test_client=client)
    second_socket = socketio.test_client(app, flask_test_client=client)
    first_socket.emit("join", {"conversation_id": conversation_id})
    second_socket.emit("join", {"conversation_id": conversation_id})

    first_socket.emit("typing", {"conversation_id": conversation_id})
    typing_events = second_socket.get_received()
    assert any(event["name"] == "typing" for event in typing_events)

    acknowledgement = first_socket.emit(
        "message",
        {"conversation_id": conversation_id, "content": "Hello in real time"},
        callback=True,
    )
    assert acknowledgement["ok"] is True
    assert acknowledgement["message"]["sender_id"] == user_id
    received = second_socket.get_received()
    message_events = [event for event in received if event["name"] == "message"]
    assert message_events[0]["args"]["content"] == "Hello in real time"
    with app.app_context():
        message = Message.query.filter_by(conversation_id=conversation_id).one()
        assert message.sender_id == user_id
        assert message.content == "Hello in real time"
    first_socket.disconnect()
    second_socket.disconnect()


def test_health_endpoint_is_public(app, client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json == {"status": "ok"}
