import re
from datetime import datetime, timedelta

import pytest
from werkzeug.security import check_password_hash

from derex import create_app
from derex.extensions import db, socketio
from derex.models import Conversation, Message, PhoneVerification, User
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
    TWILIO_ACCOUNT_SID = None
    TWILIO_AUTH_TOKEN = None
    TWILIO_FROM_NUMBER = None
    SMS_TIMEOUT = 15
    OTP_DEV_MODE = False
    BOOTSTRAP_ADMIN_EMAIL = ""
    OTP_TTL_MINUTES = 10
    OTP_MAX_ATTEMPTS = 5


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


def create_verified_user(
    client,
    monkeypatch,
    username="member",
    email="member@example.test",
    phone="+14155552671",
):
    sent = {}
    monkeypatch.setattr(
        "derex.routes.auth.send_verification_code",
        lambda destination, code: sent.update(destination=destination, code=code),
    )
    response = client.post("/register", data={
        "full_name": "Avery Stone",
        "username": username,
        "email": email,
        "phone": phone,
        "password": "SecurePass123",
        "confirm_password": "SecurePass123",
        "terms": "on",
    })
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/verify-phone")
    return sent


def test_no_seeded_demo_accounts(app, client):
    with app.app_context():
        assert User.query.count() == 0
    response = client.get("/")
    assert response.status_code == 200
    assert "Alex Morgan" not in response.get_data(as_text=True)


def test_registration_requires_phone_otp(client, app, monkeypatch):
    sent = create_verified_user(client, monkeypatch)
    with app.app_context():
        user = User.query.filter_by(username="member").one()
        verification = PhoneVerification.query.filter_by(user_id=user.id).one()
        assert sent["destination"] == user.phone
        assert re.fullmatch(r"\d{6}", sent["code"])
        assert sent["code"] not in verification.code_hash
        assert not user.is_verified
        assert not user.is_active_account

    response = client.post("/verify-phone", data={"code": sent["code"]})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/feed")
    with app.app_context():
        user = User.query.filter_by(username="member").one()
        assert user.is_verified
        assert user.is_active_account
        assert PhoneVerification.query.filter_by(user_id=user.id).first() is None


def test_wrong_code_is_rejected_and_limited(client, app, monkeypatch):
    sent = create_verified_user(client, monkeypatch)
    wrong_code = "000000" if sent["code"] != "000000" else "999999"
    response = client.post("/verify-phone", data={"code": wrong_code})
    assert response.status_code == 200
    assert "not valid" in response.get_data(as_text=True)
    with app.app_context():
        verification = PhoneVerification.query.one()
        assert verification.attempts == 1


def test_expired_code_must_be_resent(client, app, monkeypatch):
    sent = create_verified_user(client, monkeypatch)
    with app.app_context():
        verification = PhoneVerification.query.one()
        verification.expires_at = datetime.utcnow() - timedelta(minutes=1)
        db.session.commit()
    response = client.post("/verify-phone", data={"code": sent["code"]})
    assert "code has expired" in response.get_data(as_text=True).lower()
    with app.app_context():
        assert PhoneVerification.query.count() == 0


def test_signup_fails_clearly_when_sms_is_unconfigured(client, app):
    response = client.post("/register", data={
        "full_name": "Avery Stone",
        "username": "avery",
        "email": "avery@example.test",
        "phone": "+14155552672",
        "password": "SecurePass123",
        "confirm_password": "SecurePass123",
        "terms": "on",
    })
    assert response.status_code == 200
    assert "verification text. check the sms service" in response.get_data(as_text=True).lower()
    with app.app_context():
        assert User.query.count() == 0
        assert PhoneVerification.query.count() == 0


def test_unverified_user_cannot_sign_in(client, monkeypatch):
    create_verified_user(client, monkeypatch)
    client.get("/logout")
    response = client.post("/login", data={
        "identity": "member",
        "password": "SecurePass123",
    })
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/verify-phone")


def test_authenticated_pages_work_after_verification(client, monkeypatch):
    sent = create_verified_user(client, monkeypatch)
    client.post("/verify-phone", data={"code": sent["code"]})
    for path in (
        "/feed", "/profile", "/friends", "/messages", "/stories", "/groups",
        "/pages", "/marketplace", "/search", "/settings",
    ):
        response = client.get(path)
        assert response.status_code == 200, path


def test_phone_number_is_required_and_must_have_country_code(client):
    response = client.post("/register", data={
        "full_name": "Avery Stone",
        "username": "no_phone",
        "email": "no-phone@example.test",
        "phone": "4155552671",
        "password": "SecurePass123",
        "confirm_password": "SecurePass123",
        "terms": "on",
    })
    assert response.status_code == 200
    assert "valid phone number with its country code" in response.get_data(as_text=True).lower()


def test_signup_normalizes_phone_number(client, monkeypatch):
    sent = {}
    monkeypatch.setattr(
        "derex.routes.auth.send_verification_code",
        lambda destination, code: sent.update(destination=destination, code=code),
    )
    response = client.post("/register", data={
        "full_name": "Avery Stone",
        "username": "formatted_phone",
        "email": "formatted@example.test",
        "phone": "+1 (415) 555-2674",
        "password": "SecurePass123",
        "confirm_password": "SecurePass123",
        "terms": "on",
    })
    assert response.status_code == 302
    assert sent["destination"] == "+14155552674"


def test_resend_issues_a_new_phone_code(client, app, monkeypatch):
    sent_codes = []
    monkeypatch.setattr(
        "derex.routes.auth.send_verification_code",
        lambda destination, code: sent_codes.append((destination, code)),
    )
    client.post("/register", data={
        "full_name": "Avery Stone",
        "username": "resend_member",
        "email": "resend@example.test",
        "phone": "+14155552675",
        "password": "SecurePass123",
        "confirm_password": "SecurePass123",
        "terms": "on",
    })
    response = client.post("/verify-phone/resend", follow_redirects=True)
    assert response.status_code == 200
    assert len(sent_codes) == 2
    assert sent_codes[0][0] == sent_codes[1][0] == "+14155552675"
    assert sent_codes[0][1] != sent_codes[1][1]
    with app.app_context():
        verification = PhoneVerification.query.one()
        assert check_password_hash(verification.code_hash, sent_codes[1][1])


def test_development_otp_is_shown_without_sms_provider(client, app):
    app.config["OTP_DEV_MODE"] = True
    response = client.post("/register", data={
        "full_name": "Local Member",
        "username": "local_member",
        "email": "local@example.test",
        "phone": "+14155552673",
        "password": "SecurePass123",
        "confirm_password": "SecurePass123",
        "terms": "on",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert "development mode: use code" in response.get_data(as_text=True).lower()
    assert "/verify-phone" in response.request.path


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
