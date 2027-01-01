import io
from datetime import datetime, timedelta, timezone

import pytest

from derex import create_app
from derex.extensions import db, socketio
from derex.models import (
    Community, ContentReport, Conversation, Event, EventInvite, FriendRequest,
    Message, MessageMedia, MessageNotification, MessageReceipt, Notification,
    NotificationPreference, Page, Post, PostMedia, ProfilePhoto, PushSubscription,
    Reaction, Story, StoryAudience, StoryMedia, StoryView, ThemePreference, User,
    UserBlock, UserPreference,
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


def test_auth_forms_retain_non_sensitive_values_after_validation_errors(client):
    registration = register_account(
        client,
        "form_recovery",
        phone="4155552671",
    )
    registration_page = registration.get_data(as_text=True)
    assert registration.status_code == 200
    assert 'value="Avery Stone"' in registration_page
    assert 'value="form_recovery"' in registration_page
    assert 'value="form_recovery@example.test"' in registration_page
    assert 'value="4155552671"' in registration_page
    assert 'value="SecurePass123"' not in registration_page
    assert 'data-password-match' in registration_page

    login = client.post("/login", data={
        "identity": "unknown@example.test",
        "password": "do-not-retain-this",
    })
    login_page = login.get_data(as_text=True)
    assert login.status_code == 200
    assert 'value="unknown@example.test"' in login_page
    assert 'value="do-not-retain-this"' not in login_page


def test_feed_dashboard_shows_engaged_posts_and_recent_notifications(app, client):
    user_id = create_logged_in_user(app, client, "dashboard_member")
    with app.app_context():
        member = db.session.get(User, user_id)
        friend = User(
            full_name="Morgan Lee",
            username="dashboard_friend",
            email="dashboard_friend@example.test",
            is_verified=True,
        )
        friend.set_password("SecurePass123")
        post = Post(author_id=member.id, content="A thoughtful community update")
        db.session.add_all([friend, post])
        db.session.flush()
        db.session.add(Reaction(user_id=friend.id, post_id=post.id))
        db.session.add(Notification(
            recipient_id=member.id,
            actor_id=friend.id,
            kind="friend",
            text="sent you a friend request",
            link="/friends",
        ))
        db.session.commit()

    response = client.get("/feed")
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Trending discussions" in page
    assert "A thoughtful community update" in page
    assert "1 reactions" in page
    assert "Recent activity" in page
    assert "sent you a friend request" in page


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
    edit_page = client.get("/profile/edit").get_data(as_text=True)
    assert "Choose photo" in edit_page
    assert 'class="content-column profile-edit-page"' in edit_page
    assert '<aside class="left-sidebar"><aside class="left-sidebar">' not in edit_page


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
    empty_story = client.post(
        "/stories/create",
        data={"content": "", "audience": "Friends"},
        follow_redirects=True,
    )
    assert "Add a caption or upload a photo or video." in empty_story.get_data(as_text=True)
    with app.app_context():
        assert Story.query.count() == 0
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
        author_id = story.author_id
        media = db.session.get(StoryMedia, story_id)
        assert media.content_type == "video/mp4"
        assert media.data == video_bytes
    page = client.get("/stories").get_data(as_text=True)
    assert f'id="story-group-{author_id}"' in page
    assert f'data-story-id="{story_id}"' in page
    assert f'<video src="/story-media/{story_id}" controls autoplay muted playsinline>' in page
    assert "disappear after 24 hours" in page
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


def test_chat_attachments_validate_media_and_require_conversation_membership(app):
    sender_client = app.test_client()
    sender_id = create_logged_in_user(app, sender_client, "attachment_sender")
    with app.app_context():
        sender = db.session.get(User, sender_id)
        recipient = User(
            full_name="Attachment Recipient",
            username="attachment_recipient",
            email="attachment-recipient@example.test",
            is_verified=True,
        )
        recipient.set_password("SecurePass123")
        conversation = Conversation(members=[sender, recipient])
        db.session.add_all([recipient, conversation])
        db.session.commit()
        conversation_id = conversation.id
        recipient_id = recipient.id

    recipient_client = app.test_client()
    recipient_login = recipient_client.post("/login", data={
        "identity": "attachment_recipient",
        "password": "SecurePass123",
    })
    assert recipient_login.status_code == 302

    invalid = sender_client.post(
        f"/conversation/{conversation_id}/message",
        data={
            "attachment": (io.BytesIO(b"not an image"), "photo.png"),
        },
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    )
    assert invalid.status_code == 400
    assert invalid.json["ok"] is False

    sent = sender_client.post(
        f"/conversation/{conversation_id}/message",
        data={
            "attachment": (io.BytesIO(b"\x89PNG\r\n\x1a\nimage"), "photo.png"),
        },
        content_type="multipart/form-data",
        headers={"Accept": "application/json"},
    )
    assert sent.status_code == 200
    assert sent.json["ok"] is True
    attachment = sent.json["message"]["attachment"]
    assert attachment["name"] == "photo.png"
    assert attachment["content_type"] == "image/png"

    media_response = sender_client.get(attachment["url"])
    assert media_response.status_code == 200
    assert media_response.mimetype == "image/png"
    assert media_response.data == b"\x89PNG\r\n\x1a\nimage"
    assert media_response.headers["Cache-Control"] == "private, no-store"
    assert recipient_client.get(attachment["url"]).data == media_response.data

    outsider_client = app.test_client()
    create_logged_in_user(app, outsider_client, "attachment_outsider")
    assert outsider_client.get(attachment["url"]).status_code == 404
    with app.app_context():
        message = Message.query.filter_by(conversation_id=conversation_id).one()
        assert message.sender_id == sender_id
        assert message.content == ""
        assert db.session.get(MessageMedia, message.id).data == b"\x89PNG\r\n\x1a\nimage"
        assert MessageReceipt.query.filter_by(
            message_id=message.id, user_id=recipient_id
        ).one()


def test_two_accounts_receive_realtime_message_and_read_receipts(app):
    sender_client = app.test_client()
    recipient_client = app.test_client()
    sender_id = create_logged_in_user(app, sender_client, "live_sender")
    recipient_id = create_logged_in_user(app, recipient_client, "live_recipient")
    with app.app_context():
        sender = db.session.get(User, sender_id)
        recipient = db.session.get(User, recipient_id)
        conversation = Conversation(members=[sender, recipient])
        db.session.add(conversation)
        db.session.commit()
        conversation_id = conversation.id

    sender_socket = socketio.test_client(app, flask_test_client=sender_client)
    recipient_socket = socketio.test_client(app, flask_test_client=recipient_client)
    sender_socket.emit("join", {"conversation_id": conversation_id})
    recipient_socket.emit("join", {"conversation_id": conversation_id})
    acknowledgement = sender_socket.emit(
        "message",
        {"conversation_id": conversation_id, "content": "Hi from the other account"},
        callback=True,
    )
    assert acknowledgement["ok"] is True
    assert acknowledgement["message"]["sender"] == "Live_Sender"

    recipient_events = recipient_socket.get_received()
    incoming = next(event for event in recipient_events if event["name"] == "message")
    alert = next(
        event for event in recipient_events if event["name"] == "notification:new"
    )
    message_id = incoming["args"]["id"]
    assert incoming["args"]["content"] == "Hi from the other account"
    alert_payload = alert["args"][0]
    assert alert_payload["sender"] == "Live_Sender"
    assert alert_payload["preview"] == "Hi from the other account"
    assert alert_payload["link"] == f"/messages/{conversation_id}"
    assert alert_payload["unread_count"] == 1

    delivered = recipient_socket.emit(
        "delivered",
        {"conversation_id": conversation_id, "message_ids": [message_id]},
        callback=True,
    )
    assert delivered == {"ok": True, "message_ids": [message_id]}
    sender_events = sender_socket.get_received()
    assert any(event["name"] == "delivered" for event in sender_events)

    read = recipient_socket.emit(
        "read",
        {"conversation_id": conversation_id, "message_ids": [message_id]},
        callback=True,
    )
    assert read == {"ok": True, "message_ids": [message_id]}
    sender_events = sender_socket.get_received()
    assert any(event["name"] == "read" for event in sender_events)
    with app.app_context():
        message = db.session.get(Message, message_id)
        receipt = db.session.get(MessageReceipt, (message_id, recipient_id))
        link = db.session.get(MessageNotification, (message_id, recipient_id))
        notification = db.session.get(Notification, link.notification_id)
        assert message.is_read
        assert receipt.delivered_at is not None
        assert receipt.read_at is not None
        assert notification.is_read
    sender_socket.disconnect()
    recipient_socket.disconnect()


def test_push_subscriptions_and_notification_preferences_are_account_scoped(app):
    owner_client = app.test_client()
    owner_id = create_logged_in_user(app, owner_client, "push_owner")
    response = owner_client.post("/settings", data={
        "action": "notifications",
        "sound_enabled": "on",
        "show_previews": "on",
    })
    assert response.status_code == 200
    with app.app_context():
        app.config["VAPID_PUBLIC_KEY"] = "public-test-key"
        app.config["VAPID_PRIVATE_KEY"] = "private-test-key"
        app.config["VAPID_CLAIMS_EMAIL"] = "mailto:test@example.test"
    subscription = {
        "endpoint": "https://fcm.googleapis.com/fcm/send/private-test-endpoint",
        "keys": {"p256dh": "A" * 65, "auth": "B" * 22},
    }
    saved = owner_client.post("/api/push-subscriptions", json=subscription)
    assert saved.status_code == 200
    assert owner_client.post(
        "/api/push-subscriptions",
        json={**subscription, "endpoint": "http://127.0.0.1/push"},
    ).status_code == 400

    other_client = app.test_client()
    other_id = create_logged_in_user(app, other_client, "push_other")
    assert other_client.post("/api/push-subscriptions/disable").status_code == 200
    with app.app_context():
        preference = db.session.get(NotificationPreference, owner_id)
        assert preference is not None
        assert not preference.message_notifications
        assert preference.sound_enabled
        assert preference.browser_push
        assert db.session.get(NotificationPreference, other_id) is None
        stored = PushSubscription.query.filter_by(user_id=owner_id).one()
        assert stored.endpoint == subscription["endpoint"]
        assert PushSubscription.query.filter_by(user_id=other_id).count() == 0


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


def test_post_visibility_and_blocking_are_enforced(app, client):
    owner_id = create_logged_in_user(app, client, "visibility_owner")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        friend = User(
            full_name="Visibility Friend", username="visibility_friend",
            email="visibility-friend@example.test", is_verified=True,
        )
        outsider = User(
            full_name="Visibility Outsider", username="visibility_outsider",
            email="visibility-outsider@example.test", is_verified=True,
        )
        friend.set_password("SecurePass123")
        outsider.set_password("SecurePass123")
        owner.friends.append(friend)
        friend.friends.append(owner)
        public_post = Post(
            author_id=owner_id, content="Public post", audience="Public",
            media="public.jpg", media_type="image",
        )
        friends_post = Post(
            author_id=owner_id, content="Friends post", audience="Friends",
            media="friends.jpg", media_type="image",
        )
        private_post = Post(
            author_id=owner_id, content="Private post", audience="Only me",
        )
        db.session.add_all([friend, outsider, public_post, friends_post, private_post])
        db.session.flush()
        db.session.add_all([
            PostMedia(post_id=public_post.id, content_type="image/jpeg", data=b"\xff\xd8\xffpublic"),
            PostMedia(post_id=friends_post.id, content_type="image/jpeg", data=b"\xff\xd8\xfffriends"),
        ])
        friend_id, outsider_id = friend.id, outsider.id
        public_id, friends_id = public_post.id, friends_post.id
        db.session.commit()

    client.get("/logout")
    friend_client = app.test_client()
    response = friend_client.post("/login", data={
        "identity": "visibility_friend", "password": "SecurePass123",
    })
    assert response.status_code == 302
    with friend_client.session_transaction() as session:
        assert session.get("_user_id") == str(friend_id)

    friend_feed = friend_client.get("/feed").get_data(as_text=True)
    assert friend_client.get(f"/post-media/{friends_id}").status_code == 200
    friend_client.get("/logout")
    outsider_client = app.test_client()
    response = outsider_client.post("/login", data={
        "identity": "visibility_outsider", "password": "SecurePass123",
    })
    assert response.status_code == 302
    with outsider_client.session_transaction() as session:
        assert session.get("_user_id") == str(outsider_id)
    outsider_feed = outsider_client.get("/feed").get_data(as_text=True)
    assert "Public post" in friend_feed and "Friends post" in friend_feed
    assert "Private post" not in friend_feed
    assert "Public post" in outsider_feed
    assert "Friends post" not in outsider_feed
    assert "Private post" not in outsider_feed
    assert outsider_client.get(f"/post-media/{friends_id}").status_code == 404

    outsider_client.post(f"/users/{owner_id}/block")
    blocked_feed = outsider_client.get("/feed").get_data(as_text=True)
    assert "Public post" not in blocked_feed
    assert outsider_client.get(f"/post-media/{public_id}").status_code == 404
    assert outsider_client.get(f"/profile/visibility_owner").status_code == 404
    with app.app_context():
        assert UserBlock.query.filter_by(
            blocker_id=outsider_id, blocked_id=owner_id
        ).count() == 1
        assert db.session.get(User, friend_id) is not None


def test_story_audience_and_story_views_are_enforced(app, client):
    owner_id = create_logged_in_user(app, client, "story_privacy_owner")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        friend = User(
            full_name="Story Friend", username="story_friend",
            email="story-friend@example.test", is_verified=True,
        )
        stranger = User(
            full_name="Story Stranger", username="story_stranger",
            email="story-stranger@example.test", is_verified=True,
        )
        friend.set_password("SecurePass123")
        stranger.set_password("SecurePass123")
        owner.friends.append(friend)
        friend.friends.append(owner)
        db.session.add_all([friend, stranger])
        db.session.commit()
        friend_id, stranger_id = friend.id, stranger.id
    response = client.post(
        "/stories/create",
        data={
            "content": "Friends only story",
            "audience": "Friends",
            "media": (io.BytesIO(b"\xff\xd8\xffstory"), "story.jpg"),
        },
        content_type="multipart/form-data",
    )
    assert response.status_code == 302
    with app.app_context():
        story = Story.query.one()
        story_id = story.id
        assert db.session.get(StoryAudience, story_id).audience == "Friends"

    client.get("/logout")
    friend_client = app.test_client()
    assert friend_client.post("/login", data={
        "identity": "story_friend", "password": "SecurePass123",
    }).status_code == 302
    with friend_client.session_transaction() as session:
        assert session.get("_user_id") == str(friend_id)
    friend_page = friend_client.get("/stories").get_data(as_text=True)
    assert f'data-story-id="{story_id}"' in friend_page
    assert f'data-story-open="story-viewer-{owner_id}"' in friend_page
    assert f'<dialog class="story-dialog" id="story-viewer-{owner_id}"' in friend_page
    assert friend_client.get(f"/story-media/{story_id}").status_code == 200
    assert friend_client.post(f"/stories/{story_id}/view").json == {"ok": True}
    assert friend_client.post(f"/stories/{story_id}/view").json == {"ok": True}

    friend_client.get("/logout")
    stranger_client = app.test_client()
    assert stranger_client.post("/login", data={
        "identity": "story_stranger", "password": "SecurePass123",
    }).status_code == 302
    with stranger_client.session_transaction() as session:
        assert session.get("_user_id") == str(stranger_id)
    stranger_page = stranger_client.get("/stories").get_data(as_text=True)
    assert f'data-story-id="{story_id}"' not in stranger_page
    assert stranger_client.get(f"/story-media/{story_id}").status_code == 404
    assert stranger_client.post(f"/stories/{story_id}/view").status_code == 404
    with app.app_context():
        assert StoryView.query.filter_by(
            story_id=story_id, viewer_id=friend_id
        ).count() == 1
        assert StoryView.query.filter_by(
            story_id=story_id, viewer_id=stranger_id
        ).count() == 0


def test_events_can_invite_a_group_and_export_a_reminder(app, client):
    owner_id = create_logged_in_user(app, client, "event_owner")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        friend = User(
            full_name="Event Friend", username="event_friend",
            email="event-friend@example.test", is_verified=True,
        )
        friend.set_password("SecurePass123")
        group = Community(name="Event group", owner=owner, privacy="Public")
        group.members.append(friend)
        db.session.add_all([friend, group])
        db.session.commit()
        friend_id, group_id = friend.id, group.id

    starts_at = (datetime.now(timezone.utc) + timedelta(days=2)).replace(
        microsecond=0
    ).isoformat().replace("+00:00", "Z")
    response = client.post("/events/create", data={
        "title": "Community picnic",
        "description": "Bring something to share.",
        "location": "Riverside Park",
        "starts_at_utc": starts_at,
        "group_id": str(group_id),
    })
    assert response.status_code == 302
    with app.app_context():
        event = Event.query.one()
        event_id = event.id
        assert EventInvite.query.filter_by(
            event_id=event_id, user_id=friend_id, status="invited"
        ).one()
        assert Notification.query.filter_by(
            recipient_id=friend_id, kind="event"
        ).count() == 1

    client.get("/logout")
    friend_client = app.test_client()
    assert friend_client.post("/login", data={
        "identity": "event_friend", "password": "SecurePass123",
    }).status_code == 302
    with friend_client.session_transaction() as session:
        assert session.get("_user_id") == str(friend_id)
    event_page = friend_client.get("/events").get_data(as_text=True)
    assert "Community picnic" in event_page
    assert "Add to calendar" in event_page
    assert friend_client.post(
        f"/events/{event_id}/rsvp", data={"status": "interested"}
    ).status_code == 302
    calendar = friend_client.get(f"/events/{event_id}/calendar")
    assert calendar.status_code == 200
    assert calendar.mimetype == "text/calendar"
    assert b"TRIGGER:-PT1H" in calendar.data
    assert b"SUMMARY:Community picnic" in calendar.data
    with app.app_context():
        assert db.session.get(EventInvite, (event_id, friend_id)).status == "interested"


def test_discover_ranks_connections_and_excludes_blocked_users(app, client):
    owner_id = create_logged_in_user(app, client, "discover_owner")
    with app.app_context():
        owner = db.session.get(User, owner_id)
        mutual = User(
            full_name="Mutual Friend", username="discover_mutual",
            email="discover-mutual@example.test", is_verified=True,
        )
        candidate = User(
            full_name="Suggested Member", username="discover_candidate",
            email="discover-candidate@example.test", is_verified=True,
        )
        blocked = User(
            full_name="Hidden Member", username="discover_hidden",
            email="discover-hidden@example.test", is_verified=True,
        )
        mutual.set_password("SecurePass123")
        candidate.set_password("SecurePass123")
        blocked.set_password("SecurePass123")
        owner.friends.append(mutual)
        mutual.friends.append(owner)
        candidate.friends.append(mutual)
        mutual.friends.append(candidate)
        shared_group = Community(name="Shared group", owner=owner, privacy="Public")
        shared_group.members.append(candidate)
        shared_group.members.append(owner)
        open_group = Community(name="Open group", owner=mutual, privacy="Public")
        page = Page(name="Suggested page", owner=candidate)
        db.session.add_all([mutual, candidate, blocked, shared_group, open_group, page])
        db.session.flush()
        db.session.add(UserBlock(blocker_id=owner_id, blocked_id=blocked.id))
        db.session.commit()

    page_data = client.get("/discover").get_data(as_text=True)
    assert "Suggested Member" in page_data
    assert "1 mutual friend" in page_data
    assert "1 shared group" in page_data
    assert "Open group" in page_data
    assert "Suggested page" in page_data
    assert "Hidden Member" not in page_data


def test_account_theme_is_saved_and_applied(client, app):
    create_logged_in_user(app, client, "theme_member")
    assert 'data-theme="light"' in client.get("/feed").get_data(as_text=True)
    response = client.post("/settings", data={"action": "theme", "theme": "dark"})
    assert response.status_code == 200
    with app.app_context():
        assert db.session.get(ThemePreference, 1).theme == "dark"
    assert 'data-theme="dark"' in client.get("/feed").get_data(as_text=True)
    invalid = client.post("/settings", data={"action": "theme", "theme": "ultraviolet"})
    assert "Choose a valid theme." in invalid.get_data(as_text=True)
    with app.app_context():
        assert db.session.get(ThemePreference, 1).theme == "dark"


def test_user_reports_are_reviewable_by_admin(client, app):
    create_logged_in_user(app, client, "reporter_member")
    with app.app_context():
        target = User(
            full_name="Reported Member", username="reported_member",
            email="reported-member@example.test", is_verified=True,
        )
        admin = User(
            full_name="Admin Member", username="admin_member",
            email="admin-member@example.test", is_verified=True, is_admin=True,
        )
        target.set_password("SecurePass123")
        admin.set_password("SecurePass123")
        db.session.add_all([target, admin])
        db.session.commit()
        target_id, admin_id = target.id, admin.id
    response = client.post("/report", data={
        "target_type": "user", "target_id": str(target_id), "reason": "Spam",
        "details": "Repeated unwanted messages",
    })
    assert response.status_code == 302
    with app.app_context():
        report = ContentReport.query.one()
        report_id = report.id
        assert report.status == "open"

    client.get("/logout")
    admin_client = app.test_client()
    assert admin_client.post("/login", data={
        "identity": "admin_member", "password": "SecurePass123",
    }).status_code == 302
    with admin_client.session_transaction() as session:
        assert session.get("_user_id") == str(admin_id)
    dashboard = admin_client.get("/admin/").get_data(as_text=True)
    assert "Open reports" in dashboard
    assert "Reported Member" in dashboard
    assert "Repeated unwanted messages" in dashboard
    response = admin_client.post(f"/admin/report/{report_id}/resolve")
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(ContentReport, report_id).status == "resolved"
