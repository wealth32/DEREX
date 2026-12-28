import io

import pytest

from derex import create_app
from derex.extensions import db, socketio
from derex.models import (
    Community, Conversation, FriendRequest, Message, Notification, Page, Post,
    PostMedia, ProfilePhoto, Story, StoryMedia, User, UserPreference,
)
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


def test_friend_hub_logo_is_used_and_served_on_public_and_authenticated_pages(app, client):
    logo_path = "/static/images/friend-hub-logo.jpg"
    for path in ("/", "/login", "/register"):
        page = client.get(path).get_data(as_text=True)
        assert logo_path in page
        assert 'rel="icon"' in page

    create_logged_in_user(app, client, "logo_member")
    feed = client.get("/feed").get_data(as_text=True)
    assert logo_path in feed

    image = client.get(logo_path)
    assert image.status_code == 200
    assert image.mimetype == "image/jpeg"
    assert image.data.startswith(b"\xff\xd8")


def test_navigation_and_composer_use_text_labels_without_icon_glyphs(app, client):
    create_logged_in_user(app, client, "text_labels")
    feed = client.get("/feed").get_data(as_text=True)
    assert "Friend Hub" in feed
    for label in ("News Feed", "Messages", "Friends", "Photo / video", "Feeling", "Location"):
        assert label in feed
    for glyph in ("⌂", "◫", "☺", "♡", "↗"):
        assert glyph not in feed

    response = client.post("/conversation/self")
    conversation_id = int(response.headers["Location"].rsplit("/", 1)[1])
    messages = client.get(f"/messages/{conversation_id}").get_data(as_text=True)
    assert "New message" in messages
    assert "Saved messages" in messages
    assert "✎" not in messages


def test_profile_photo_upload_updates_the_profile_and_avatar_components(app, client):
    create_logged_in_user(app, client, "avatar_member")

    response = client.post(
        "/profile/edit",
        data={
            "full_name": "Avery Stone",
            "bio": "Hello there",
            "location": "London",
            "website": "",
            "avatar": (io.BytesIO(b"\x89PNG\r\n\x1a\ntest image bytes"), "profile.png"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302

    with app.app_context():
        user = User.query.filter_by(username="avatar_member").one()
        assert user.avatar
        photo = db.session.get(ProfilePhoto, user.id)
        assert photo.content_type == "image/png"
        assert photo.data == b"\x89PNG\r\n\x1a\ntest image bytes"
        user_id = user.id
    image = client.get(f"/profile-photo/{user_id}")
    assert image.status_code == 200
    assert image.data == b"\x89PNG\r\n\x1a\ntest image bytes"
    profile = client.get("/profile").get_data(as_text=True)
    feed = client.get("/feed").get_data(as_text=True)
    assert f"/profile-photo/{user_id}" in profile
    assert f"/profile-photo/{user_id}" in feed
    assert "Choose photo" in client.get("/profile/edit").get_data(as_text=True)


def test_invalid_profile_photo_is_rejected(client, app):
    create_logged_in_user(app, client, "invalid_avatar")
    response = client.post(
        "/profile/edit",
        data={
            "full_name": "Invalid Avatar",
            "avatar": (io.BytesIO(b"not an image"), "avatar.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert "selected file is not a valid image" in response.get_data(as_text=True).lower()
    with app.app_context():
        user = User.query.filter_by(username="invalid_avatar").one()
        assert not user.avatar
        assert ProfilePhoto.query.count() == 0


def test_missing_legacy_profile_photo_uses_an_initial_placeholder(client, app):
    create_logged_in_user(app, client, "legacy_avatar")
    with app.app_context():
        user = User.query.filter_by(username="legacy_avatar").one()
        user.avatar = "missing-from-render.png"
        user_id = user.id
        db.session.commit()
    response = client.get(f"/profile-photo/{user_id}")
    assert response.status_code == 200
    assert response.mimetype == "image/svg+xml"
    assert b">L</text>" in response.data


def test_mobile_navigation_is_available_on_authenticated_pages(app, client):
    create_logged_in_user(app, client, username="mobile_member")
    page = client.get("/feed").get_data(as_text=True)
    assert 'aria-label="Mobile navigation"' in page
    assert "<summary>More</summary>" in page
    for label in ("Feed", "Friends", "Messages", "Groups", "Profile"):
        assert f">{label}</a>" in page
    for destination in ("/stories", "/pages", "/marketplace", "/settings"):
        assert destination in page


def test_post_has_working_share_action(client, app):
    author_id = create_logged_in_user(app, client, "share_member")
    with app.app_context():
        db.session.add(Post(author_id=author_id, content="A shareable update"))
        db.session.commit()
        post_id = Post.query.one().id
    page = client.get("/feed").get_data(as_text=True)
    assert f'id="post-{post_id}"' in page
    assert f'data-share-url="http://localhost/#post-{post_id}"' in page
    assert 'class="share-post"' in page


def test_video_posts_are_saved_and_served_from_the_database(client, app):
    author_id = create_logged_in_user(app, client, "video_member")
    video_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
    response = client.post(
        "/post",
        data={"content": "", "media": (io.BytesIO(video_bytes), "clip.mp4")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    with app.app_context():
        post = Post.query.one()
        media = db.session.get(PostMedia, post.id)
        assert post.author_id == author_id
        assert post.media_type == "video"
        assert media.content_type == "video/mp4"
        post_id = post.id
    feed = client.get("/feed").get_data(as_text=True)
    assert f'<video class="post-media" src="/post-media/{post_id}"' in feed
    served = client.get(f"/post-media/{post_id}")
    assert served.status_code == 200
    assert served.mimetype == "video/mp4"
    assert served.data == video_bytes


def test_notification_inbox_badge_and_mark_all_read(app, client):
    user_id = create_logged_in_user(app, client, "notification_member")
    with app.app_context():
        db.session.add(Notification(
            recipient_id=user_id,
            kind="comment",
            text="A friend commented on your post",
            link="/feed",
        ))
        db.session.add(Notification(
            recipient_id=user_id,
            kind="friend",
            text="A friend sent you a friend request",
        ))
        db.session.commit()

    page = client.get("/notifications").get_data(as_text=True)
    assert "A friend commented on your post" in page
    assert 'aria-label="Notifications, 2 unread"' in page
    assert 'href="/friends"' in page
    assert "Mark all as read" in page
    client.post("/notifications/read")
    with app.app_context():
        assert Notification.query.filter_by(recipient_id=user_id, is_read=False).count() == 0
    assert 'aria-label="Notifications, 2 unread"' not in client.get("/feed").get_data(as_text=True)


def test_story_video_persists_and_has_a_playable_viewer(client, app):
    create_logged_in_user(app, client, "story_member")
    video_bytes = b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isomiso2"
    response = client.post(
        "/stories/create",
        data={
            "content": "A quick moment",
            "media": (io.BytesIO(video_bytes), "moment.mp4"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    with app.app_context():
        story = Story.query.one()
        assert story.media_type == "video"
        story_id = story.id
        media = db.session.get(StoryMedia, story_id)
        assert media.content_type == "video/mp4"
        assert media.data == video_bytes
    page = client.get("/stories").get_data(as_text=True)
    assert f'id="story-{story_id}"' in page
    assert f'data-story-open="story-view-{story_id}"' in page
    assert f'<video src="/story-media/{story_id}" controls autoplay muted playsinline>' in page
    assert "expires in 24 hours" in page
    served = client.get(f"/story-media/{story_id}")
    assert served.status_code == 200
    assert served.mimetype == "video/mp4"
    assert served.data == video_bytes


def test_friend_list_has_a_message_action_and_conversation_can_start(client, app):
    owner_id = create_logged_in_user(app, client, "friend_member")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        friend = User(
            full_name="New Friend",
            username="new_friend",
            email="new-friend@example.test",
            is_verified=True,
        )
        friend.set_password("SecurePass123")
        owner.friends.append(friend)
        friend.friends.append(owner)
        db.session.add(friend)
        db.session.commit()
        friend_id = friend.id

    friends_page = client.get("/friends").get_data(as_text=True)
    assert "Your friends 1" in friends_page
    assert f"/conversation/start/{friend_id}" in friends_page
    response = client.post(f"/conversation/start/{friend_id}")
    assert response.status_code == 302
    conversation_url = response.headers["Location"]
    assert conversation_url.startswith("/messages/")
    page = client.get(conversation_url).get_data(as_text=True)
    assert "New Friend" in page
    assert 'class="messages-shell has-conversation"' in page


def test_accepting_friend_request_adds_both_friend_directions(client, app):
    recipient_id = create_logged_in_user(app, client, "request_recipient")
    with app.app_context():
        sender = User(
            full_name="Request Sender",
            username="request_sender",
            email="request-sender@example.test",
            is_verified=True,
        )
        sender.set_password("SecurePass123")
        request_record = FriendRequest(
            sender=sender, recipient_id=recipient_id, status="pending"
        )
        db.session.add_all([sender, request_record])
        db.session.commit()
        request_id = request_record.id
        sender_id = sender.id

    response = client.post(f"/friend-request/{request_id}/accept")
    assert response.status_code == 302
    with app.app_context():
        sender = db.session.get(User, sender_id)
        recipient = db.session.get(User, recipient_id)
        assert recipient in sender.friends
        assert sender in recipient.friends


def test_group_membership_and_page_follow_persist(client, app):
    create_logged_in_user(app, client, "social_member")
    with app.app_context():
        owner = User(
            full_name="Group Owner",
            username="group_owner",
            email="group-owner@example.test",
            is_verified=True,
        )
        owner.set_password("SecurePass123")
        community = Community(name="Local group", owner=owner, privacy="Public")
        page = Page(name="Local page", owner=owner)
        db.session.add_all([owner, community, page])
        db.session.commit()
        community_id, page_id = community.id, page.id

    response = client.post(f"/groups/{community_id}/membership")
    assert response.status_code == 302
    response = client.post(f"/pages/{page_id}/follow")
    assert response.status_code == 302
    with app.app_context():
        community = db.session.get(Community, community_id)
        page = db.session.get(Page, page_id)
        assert community.members.count() == 1
        assert page.followers.count() == 1


def test_privacy_settings_are_saved_and_used_on_reload(client, app):
    create_logged_in_user(app, client, "privacy_member")
    response = client.post("/settings", data={
        "action": "privacy",
        "posts_audience": "Friends",
        "friend_requests": "Friends of friends",
    })
    assert response.status_code == 200
    with app.app_context():
        preferences = UserPreference.query.one()
        assert preferences.posts_audience == "Friends"
        assert preferences.friend_requests == "Friends of friends"
    page = client.get("/settings").get_data(as_text=True)
    assert '<option value="Friends" selected>' in page
    assert '<option value="Friends of friends" selected>' in page
    feed = client.get("/feed").get_data(as_text=True)
    assert '<option value="Friends" selected>' in feed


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
            assert result["message"]["avatar_url"] == ""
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

    first_socket.emit("typing", {
        "conversation_id": conversation_id,
        "is_typing": True,
    })
    typing_events = second_socket.get_received()
    typing_event = next(event for event in typing_events if event["name"] == "typing")
    assert typing_event["args"][0]["display_name"] == "Realtime_Owner"
    assert typing_event["args"][0]["is_typing"] is True
    first_socket.emit("typing", {
        "conversation_id": conversation_id,
        "is_typing": False,
    })
    stopped_typing = second_socket.get_received()
    assert any(
        event["name"] == "typing" and event["args"][0]["is_typing"] is False
        for event in stopped_typing
    )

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


def test_direct_message_creates_notification_for_other_members(app, client):
    sender_id = create_logged_in_user(app, client, "message_sender")
    with app.app_context():
        sender = db.session.get(User, sender_id)
        recipient = User(
            full_name="Message Recipient",
            username="message_recipient",
            email="message-recipient@example.test",
            is_verified=True,
        )
        recipient.set_password("SecurePass123")
        conversation = Conversation(members=[sender, recipient])
        db.session.add_all([recipient, conversation])
        db.session.commit()
        conversation_id = conversation.id
        recipient_id = recipient.id

    socket = socketio.test_client(app, flask_test_client=client)
    acknowledgement = socket.emit(
        "message",
        {"conversation_id": conversation_id, "content": "Hello there"},
        callback=True,
    )
    assert acknowledgement["ok"] is True
    fallback = client.post(
        f"/conversation/{conversation_id}/message",
        data={"content": "Sent after reconnect"},
    )
    assert fallback.status_code == 302
    with app.app_context():
        notifications = Notification.query.filter_by(
            recipient_id=recipient_id, kind="message"
        ).order_by(Notification.id.asc()).all()
        assert len(notifications) == 2
        notification = notifications[0]
        assert notification.text == "Message_Sender sent you a message"
        assert notification.link == f"/messages/{conversation_id}"
        assert Message.query.filter_by(conversation_id=conversation_id).count() == 2
    socket.disconnect()


def test_opening_chat_marks_unread_messages_read_and_shows_receipt(app, client):
    owner_id = create_logged_in_user(app, client, "receipt_owner")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        peer = User(
            full_name="Receipt Peer",
            username="receipt_peer",
            email="receipt-peer@example.test",
            is_verified=True,
        )
        peer.set_password("SecurePass123")
        conversation = Conversation(members=[owner, peer])
        db.session.add(conversation)
        db.session.commit()
        message = Message(
            conversation_id=conversation.id,
            sender_id=peer.id,
            content="Are you there?",
        )
        db.session.add(message)
        db.session.commit()
        conversation_id = conversation.id
        message_id = message.id

    chats = client.get("/messages").get_data(as_text=True)
    assert 'aria-label="1 unread messages"' in chats
    client.get(f"/messages/{conversation_id}")
    with app.app_context():
        assert db.session.get(Message, message_id).is_read

    client.get("/logout")
    login_response = client.post("/login", data={
        "identity": "receipt_peer",
        "password": "SecurePass123",
    })
    assert login_response.status_code == 302
    sent_messages = client.get(f"/messages/{conversation_id}").get_data(as_text=True)
    assert "Are you there?" in sent_messages
    assert "Read" in sent_messages


def test_socket_read_marks_only_other_members_messages_read(app, client):
    owner_id = create_logged_in_user(app, client, "read_owner")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        peer = User(
            full_name="Read Peer",
            username="read_peer",
            email="read-peer@example.test",
            is_verified=True,
        )
        peer.set_password("SecurePass123")
        conversation = Conversation(members=[owner, peer])
        db.session.add(conversation)
        db.session.commit()
        incoming = Message(
            conversation_id=conversation.id,
            sender_id=peer.id,
            content="Please read this",
        )
        outgoing = Message(
            conversation_id=conversation.id,
            sender_id=owner.id,
            content="This is mine",
        )
        db.session.add_all([incoming, outgoing])
        db.session.commit()
        conversation_id = conversation.id
        incoming_id = incoming.id
        outgoing_id = outgoing.id

    socket = socketio.test_client(app, flask_test_client=client)
    acknowledgement = socket.emit(
        "read",
        {"conversation_id": conversation_id, "message_ids": [incoming_id, outgoing_id]},
        callback=True,
    )
    assert acknowledgement == {"ok": True, "message_ids": [incoming_id]}
    with app.app_context():
        assert db.session.get(Message, incoming_id).is_read
        assert not db.session.get(Message, outgoing_id).is_read
    socket.disconnect()


def test_health_endpoint_is_public(app, client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json == {"status": "ok"}
