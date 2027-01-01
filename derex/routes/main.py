from io import BytesIO
from datetime import datetime, timedelta, timezone
import os
from uuid import uuid4
from xml.sax.saxutils import escape
from urllib.parse import urlsplit
from sqlalchemy import or_
from werkzeug.utils import secure_filename
from flask import (Blueprint, Response, abort, render_template, request, redirect, url_for,
                   flash, jsonify, send_file, send_from_directory)
from flask_login import login_required, current_user
from ..extensions import db, socketio
from ..models import (Post, Comment, Reaction, User, FriendRequest, Notification,
                      Conversation, Message, MessageMedia, Story, Community, Page, Listing,
                      UserPreference, ProfilePhoto, PostMedia, StoryMedia, UserBlock,
                      ContentReport, ThemePreference, StoryAudience, StoryView, Event,
                      EventInvite, NotificationPreference, PushSubscription,
                      community_members, page_followers)
from ..message_service import (
    create_message_notifications,
    create_message_receipts,
    mark_message_notifications_read,
    mark_receipts_read,
    message_payload,
    publish_notification,
    publish_message_notifications,
)
from ..privacy import (
    blocked_user_ids, can_view_post, can_view_story, is_blocked_between,
    visible_posts_query,
)

main_bp = Blueprint("main", __name__)
ALLOWED = {"png", "jpg", "jpeg", "gif", "mp4", "mov", "webm", "pdf"}
AVATAR_TYPES = {
    "png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    "jpg": ("image/jpeg", b"\xff\xd8\xff"),
    "jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    "gif": ("image/gif", (b"GIF87a", b"GIF89a")),
}
MAX_AVATAR_BYTES = 2 * 1024 * 1024
MAX_POST_MEDIA_BYTES = 20 * 1024 * 1024
POST_IMAGE_TYPES = {
    "png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    "jpg": ("image/jpeg", b"\xff\xd8\xff"),
    "jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    "gif": ("image/gif", (b"GIF87a", b"GIF89a")),
    "webp": ("image/webp", b"RIFF"),
}
POST_VIDEO_TYPES = {
    "mp4": ("video/mp4", "ftyp"),
    "m4v": ("video/mp4", "ftyp"),
    "mov": ("video/quicktime", "ftyp"),
    "webm": ("video/webm", "\x1aE\xdf\xa3"),
}
STORY_IMAGE_TYPES = {
    "png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    "jpg": ("image/jpeg", b"\xff\xd8\xff"),
    "jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    "gif": ("image/gif", (b"GIF87a", b"GIF89a")),
    "webp": ("image/webp", b"RIFF"),
}
STORY_VIDEO_TYPES = {
    "mp4": ("video/mp4", b"ftyp"),
    "m4v": ("video/mp4", b"ftyp"),
    "mov": ("video/quicktime", b"ftyp"),
    "webm": ("video/webm", b"\x1aE\xdf\xa3"),
}


def safe_return_url(default_endpoint):
    referrer = request.referrer
    if referrer and urlsplit(referrer).netloc == request.host:
        return referrer
    return url_for(default_endpoint)


def save_upload(file):
    if not file or not file.filename:
        return ""
    ext = file.filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED:
        return ""
    name = f"{uuid4().hex}_{secure_filename(file.filename)}"
    file.save(os.path.join(main_bp.app.config["UPLOAD_FOLDER"], name))
    return name


def read_message_attachment(upload):
    if not upload or not upload.filename:
        return None

    extension = upload.filename.rsplit(".", 1)[-1].lower()
    image_type = POST_IMAGE_TYPES.get(extension)
    video_type = POST_VIDEO_TYPES.get(extension)
    if not image_type and not video_type:
        raise ValueError("Choose a PNG, JPEG, GIF, WebP, MP4, M4V, MOV, or WebM file.")

    data = upload.stream.read(MAX_POST_MEDIA_BYTES + 1)
    if len(data) > MAX_POST_MEDIA_BYTES:
        raise ValueError("Chat attachments must be 20 MB or smaller.")

    if image_type:
        signature = image_type[1]
        if extension == "webp":
            valid = data.startswith(signature) and data[8:12] == b"WEBP"
        elif isinstance(signature, tuple):
            valid = any(data.startswith(prefix) for prefix in signature)
        else:
            valid = data.startswith(signature)
        if not valid:
            raise ValueError("That file does not look like a supported image.")
    elif extension == "webm":
        if not data.startswith(b"\x1aE\xdf\xa3"):
            raise ValueError("That file does not look like a supported video.")
    elif data[4:8] != b"ftyp":
        raise ValueError("That file does not look like a supported video.")

    filename = secure_filename(upload.filename) or f"attachment.{extension}"
    return data, (image_type or video_type)[0], filename


@main_bp.app_context_processor
def inject_unread_notification_count():
    unread_count = 0
    theme = "light"
    notification_preferences = None
    if current_user.is_authenticated:
        unread_count = Notification.query.filter_by(
            recipient_id=current_user.id, is_read=False
        ).count()
        preference = db.session.get(ThemePreference, current_user.id)
        if preference:
            theme = preference.theme
        notification_preferences = db.session.get(
            NotificationPreference, current_user.id
        )
    return {
        "unread": unread_count,
        "site_theme": theme,
        "notification_sound_enabled": (
            notification_preferences is None
            or notification_preferences.sound_enabled
        ),
    }


@main_bp.record
def record_app(setup_state):
    main_bp.app = setup_state.app


@main_bp.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(main_bp.app.config["UPLOAD_FOLDER"], filename)


@main_bp.route("/service-worker.js")
def service_worker():
    response = send_from_directory(
        main_bp.app.static_folder, "service-worker.js", mimetype="application/javascript"
    )
    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Cache-Control"] = "no-cache"
    return response


@main_bp.route("/profile-photo/<int:user_id>")
def profile_photo(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    photo = db.session.get(ProfilePhoto, user_id)
    if photo:
        return send_file(BytesIO(photo.data), mimetype=photo.content_type, max_age=3600)
    if user.avatar:
        filename = secure_filename(user.avatar)
        upload_path = os.path.join(main_bp.app.config["UPLOAD_FOLDER"], filename)
        if filename == user.avatar and os.path.isfile(upload_path):
            return send_from_directory(main_bp.app.config["UPLOAD_FOLDER"], filename)
    initial = escape(user.full_name[:1])
    placeholder = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        '<rect width="100" height="100" fill="#25282e"/>'
        '<text x="50" y="58" fill="#fff" font-family="Arial,sans-serif" '
        'font-size="48" text-anchor="middle">{}</text></svg>'
    ).format(initial)
    return send_file(BytesIO(placeholder.encode("utf-8")), mimetype="image/svg+xml", max_age=3600)


@main_bp.route("/post-media/<int:post_id>")
def post_media(post_id):
    post = db.session.get(Post, post_id)
    if post is None or not post.media or not can_view_post(post, current_user):
        abort(404)
    media = db.session.get(PostMedia, post_id)
    if media:
        return send_file(BytesIO(media.data), mimetype=media.content_type, conditional=True)
    filename = secure_filename(post.media)
    upload_path = os.path.join(main_bp.app.config["UPLOAD_FOLDER"], filename)
    if filename == post.media and os.path.isfile(upload_path):
        return send_from_directory(main_bp.app.config["UPLOAD_FOLDER"], filename)
    abort(404)


@main_bp.route("/story-media/<int:story_id>")
@login_required
def story_media(story_id):
    story = db.session.get(Story, story_id)
    if (
        story is None or not story.media
        or story.expires_at <= datetime.utcnow()
        or not can_view_story(story, current_user)
    ):
        abort(404)
    media = db.session.get(StoryMedia, story_id)
    if media:
        return send_file(BytesIO(media.data), mimetype=media.content_type, conditional=True)
    filename = secure_filename(story.media)
    upload_path = os.path.join(main_bp.app.config["UPLOAD_FOLDER"], filename)
    if filename == story.media and os.path.isfile(upload_path):
        return send_from_directory(main_bp.app.config["UPLOAD_FOLDER"], filename)
    abort(404)


@main_bp.route("/message-media/<int:message_id>")
@login_required
def message_media(message_id):
    message = db.session.get(Message, message_id)
    if (
        message is None or message.media_blob is None
        or current_user not in message.conversation.members
        or (not message.conversation.is_group and any(
            member.id != current_user.id
            and is_blocked_between(current_user.id, member.id)
            for member in message.conversation.members
        ))
    ):
        abort(404)
    response = send_file(
        BytesIO(message.media_blob.data),
        mimetype=message.media_blob.content_type,
        conditional=True,
    )
    response.headers["Cache-Control"] = "private, no-store"
    return response


@main_bp.route("/feed")
@login_required
def feed():
    posts = visible_posts_query(current_user).order_by(Post.created_at.desc()).all()
    post_activity = {
        post.id: (post.reactions.count(), post.comments.count())
        for post in posts
    }
    trending_posts = sorted(
        (post for post in posts if sum(post_activity[post.id]) > 0),
        key=lambda post: (sum(post_activity[post.id]), post.created_at),
        reverse=True,
    )[:3]
    recent_notifications = Notification.query.filter_by(
        recipient_id=current_user.id
    ).order_by(Notification.created_at.desc()).limit(3).all()
    hidden_user_ids = blocked_user_ids(current_user.id)
    users = User.query.filter(
        User.id != current_user.id,
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
        ~User.id.in_(hidden_user_ids),
    ).limit(6).all()
    active_stories = Story.query.filter(Story.expires_at > datetime.utcnow()).order_by(
        Story.created_at.desc()).all()
    story_users = []
    seen_story_authors = set()
    for story in active_stories:
        if (
            story.author_id not in seen_story_authors
            and can_view_story(story, current_user)
            and not is_blocked_between(current_user.id, story.author_id)
        ):
            story_users.append(story)
            seen_story_authors.add(story.author_id)
    preferences = UserPreference.query.filter_by(user_id=current_user.id).first()
    return render_template("feed.html", posts=posts, users=users, story_users=story_users,
                           default_audience=preferences.posts_audience if preferences else "Public",
                           post_activity=post_activity, trending_posts=trending_posts,
                           recent_notifications=recent_notifications)


@main_bp.route("/notifications")
@login_required
def notifications():
    items = Notification.query.filter_by(recipient_id=current_user.id).order_by(
        Notification.created_at.desc()).limit(50).all()
    return render_template("notifications.html", notifications=items)


@main_bp.route("/notifications/read", methods=["POST"])
@login_required
def mark_notifications_read():
    Notification.query.filter_by(
        recipient_id=current_user.id, is_read=False
    ).update({"is_read": True})
    db.session.commit()
    socketio.emit("notification:count", {"unread_count": 0}, to=f"user:{current_user.id}")
    return redirect(url_for("main.notifications"))


@main_bp.route("/post", methods=["POST"])
@login_required
def create_post():
    content = (request.form.get("content") or "").strip()
    audience = request.form.get("audience", "Public")
    if audience not in {"Public", "Friends", "Only me"}:
        flash("Choose a valid audience for the post.", "error")
        return redirect(url_for("main.feed"))
    upload = request.files.get("media")
    extension = upload.filename.rsplit(".", 1)[-1].lower() if upload and upload.filename else ""
    image_type = POST_IMAGE_TYPES.get(extension)
    video_type = POST_VIDEO_TYPES.get(extension)
    if upload and upload.filename and not image_type and not video_type:
        flash("Choose a PNG, JPEG, GIF, WebP, MP4, M4V, MOV, or WebM file.", "error")
        return redirect(url_for("main.feed"))
    media_data = upload.stream.read(MAX_POST_MEDIA_BYTES + 1) if extension else b""
    if len(media_data) > MAX_POST_MEDIA_BYTES:
        flash("Photos and videos must be 20 MB or smaller.", "error")
        return redirect(url_for("main.feed"))
    if image_type:
        signature = image_type[1]
        valid_signature = (
            media_data.startswith(signature)
            and (extension != "webp" or media_data[8:12] == b"WEBP")
            if isinstance(signature, bytes)
            else any(media_data.startswith(item) for item in signature)
        )
        if not valid_signature:
            flash("The selected file is not a valid image.", "error")
            return redirect(url_for("main.feed"))
    if video_type:
        video_signature = video_type[1].encode("latin-1") if extension == "webm" else video_type[1].encode()
        has_signature = media_data.startswith(video_signature) if extension == "webm" else media_data[4:8] == video_signature
        if not has_signature:
            flash("The selected file is not a supported video.", "error")
            return redirect(url_for("main.feed"))
    has_media = bool(media_data)
    if not content and not has_media:
        flash("Write something or add media.", "error")
        return redirect(url_for("main.feed"))
    media = f"{uuid4().hex}.{extension}" if has_media else ""
    post = Post(author_id=current_user.id, content=content, media=media,
                media_type="video" if video_type else ("image" if image_type else ""),
                feeling=request.form.get("feeling", ""),
                location=request.form.get("location", ""),
                audience=audience,
                background=request.form.get("background", ""))
    db.session.add(post)
    if has_media:
        content_type = (video_type or image_type)[0]
        db.session.flush()
        db.session.add(PostMedia(post_id=post.id, content_type=content_type, data=media_data))
    db.session.commit()
    return redirect(url_for("main.feed"))


@main_bp.route("/post/<int:post_id>/delete", methods=["POST"])
@login_required
def delete_post(post_id):
    post = db.session.get(Post, post_id)
    if post and (post.author_id == current_user.id or current_user.is_admin):
        db.session.delete(post)
        db.session.commit()
    return redirect(url_for("main.feed"))


@main_bp.route("/post/<int:post_id>/react", methods=["POST"])
@login_required
def react(post_id):
    post = db.session.get(Post, post_id)
    if not can_view_post(post, current_user):
        abort(404)
    kind = request.form.get("kind", "Like")
    existing = Reaction.query.filter_by(post_id=post_id, user_id=current_user.id).first()
    if existing:
        if existing.kind == kind:
            db.session.delete(existing)
        else:
            existing.kind = kind
    else:
        db.session.add(Reaction(post_id=post_id, user_id=current_user.id, kind=kind))
        if post.author_id != current_user.id:
            notification = Notification(
                recipient_id=post.author_id,
                actor_id=current_user.id,
                kind="reaction",
                text=f"{current_user.full_name} reacted to your post",
                link=url_for("main.feed", _anchor=f"post-{post.id}"),
            )
            db.session.add(notification)
    db.session.commit()
    if "notification" in locals():
        publish_notification(notification)
    if request.accept_mimetypes.best == "application/json":
        return jsonify({"ok": True})
    return redirect(request.referrer or url_for("main.feed"))


@main_bp.route("/post/<int:post_id>/comment", methods=["POST"])
@login_required
def comment(post_id):
    post = db.session.get(Post, post_id)
    if not can_view_post(post, current_user):
        abort(404)
    content = (request.form.get("content") or "").strip()
    if content:
        db.session.add(Comment(post_id=post_id, user_id=current_user.id, content=content))
        if post and post.author_id != current_user.id:
            notification = Notification(
                recipient_id=post.author_id,
                actor_id=current_user.id,
                kind="comment",
                text=f"{current_user.full_name} commented on your post",
                link=url_for("main.feed", _anchor=f"post-{post.id}"),
            )
            db.session.add(notification)
        db.session.commit()
        if "notification" in locals():
            publish_notification(notification)
    return redirect(url_for("main.feed"))


@main_bp.route("/profile")
@main_bp.route("/profile/<username>")
@login_required
def profile(username=None):
    user = current_user if username is None else User.query.filter_by(username=username).first_or_404()
    if user.id != current_user.id and is_blocked_between(user.id, current_user.id):
        abort(404)
    posts = visible_posts_query(current_user).filter(
        Post.author_id == user.id
    ).order_by(Post.created_at.desc()).all()
    is_friend = current_user.friends.filter_by(id=user.id).first() is not None
    blocked = UserBlock.query.filter_by(
        blocker_id=current_user.id, blocked_id=user.id
    ).first() is not None
    return render_template(
        "profile.html", profile=user, posts=posts, is_friend=is_friend, blocked=blocked
    )


@main_bp.route("/users/<int:user_id>/block", methods=["POST"])
@login_required
def toggle_user_block(user_id):
    if user_id == current_user.id:
        abort(400)
    target = db.session.get(User, user_id)
    if target is None:
        abort(404)
    block = UserBlock.query.filter_by(
        blocker_id=current_user.id, blocked_id=target.id
    ).first()
    if block:
        db.session.delete(block)
        flash(f"You unblocked {target.full_name}.", "success")
    else:
        db.session.add(UserBlock(blocker_id=current_user.id, blocked_id=target.id))
        if current_user.friends.filter_by(id=target.id).first():
            current_user.friends.remove(target)
        if target.friends.filter_by(id=current_user.id).first():
            target.friends.remove(current_user)
        FriendRequest.query.filter(
            or_(
                (FriendRequest.sender_id == current_user.id)
                & (FriendRequest.recipient_id == target.id),
                (FriendRequest.sender_id == target.id)
                & (FriendRequest.recipient_id == current_user.id),
            )
        ).delete(synchronize_session=False)
        flash(f"You blocked {target.full_name}.", "success")
    db.session.commit()
    return redirect(url_for("main.settings") if block else url_for("main.friends"))


@main_bp.route("/report", methods=["POST"])
@login_required
def report_content():
    target_type = request.form.get("target_type", "")
    reason = request.form.get("reason", "")
    try:
        target_id = int(request.form.get("target_id", ""))
    except (TypeError, ValueError):
        abort(400)
    if target_type == "user":
        target = db.session.get(User, target_id)
        valid_target = target is not None and target.id != current_user.id
    elif target_type == "post":
        target = db.session.get(Post, target_id)
        valid_target = (
            target is not None and target.author_id != current_user.id
            and can_view_post(target, current_user)
        )
    elif target_type == "story":
        target = db.session.get(Story, target_id)
        valid_target = (
            target is not None and target.author_id != current_user.id
            and target.expires_at > datetime.utcnow()
            and can_view_story(target, current_user)
        )
    else:
        abort(400)
    if not valid_target:
        abort(404)
    if reason not in {"Spam", "Harassment", "Hate", "Inappropriate", "Other"}:
        flash("Choose a valid reason for the report.", "error")
        return redirect(safe_return_url("main.feed"))
    existing = ContentReport.query.filter_by(
        reporter_id=current_user.id,
        target_type=target_type,
        target_id=target_id,
    ).first()
    if existing is None:
        db.session.add(ContentReport(
            reporter_id=current_user.id,
            target_type=target_type,
            target_id=target_id,
            reason=reason,
            details=(request.form.get("details", "") or "").strip()[:500],
        ))
        db.session.commit()
        flash("Thanks for reporting this. Our team will review it.", "success")
    else:
        flash("You have already reported this.", "success")
    return redirect(safe_return_url("main.feed"))


@main_bp.route("/profile/edit", methods=["GET", "POST"])
@login_required
def edit_profile():
    if request.method == "POST":
        avatar_file = request.files.get("avatar")
        if avatar_file and avatar_file.filename:
            extension = avatar_file.filename.rsplit(".", 1)[-1].lower()
            avatar_type = AVATAR_TYPES.get(extension)
            if not avatar_type:
                flash("Choose a PNG, JPEG, or GIF profile photo.", "error")
                return redirect(url_for("main.edit_profile"))
            photo_data = avatar_file.stream.read(MAX_AVATAR_BYTES + 1)
            valid_signature = (
                any(photo_data.startswith(signature) for signature in avatar_type[1])
                if isinstance(avatar_type[1], tuple)
                else photo_data.startswith(avatar_type[1])
            )
            if len(photo_data) > MAX_AVATAR_BYTES:
                flash("Profile photos must be 2 MB or smaller.", "error")
                return redirect(url_for("main.edit_profile"))
            if not valid_signature:
                flash("The selected file is not a valid image.", "error")
                return redirect(url_for("main.edit_profile"))
            photo = db.session.get(ProfilePhoto, current_user.id)
            if photo is None:
                photo = ProfilePhoto(user_id=current_user.id, data=photo_data,
                                     content_type=avatar_type[0])
                db.session.add(photo)
            else:
                photo.data = photo_data
                photo.content_type = avatar_type[0]
            current_user.avatar = f"{uuid4().hex}.{extension}"

        current_user.full_name = request.form.get("full_name", current_user.full_name).strip()
        current_user.bio = request.form.get("bio", "")
        current_user.location = request.form.get("location", "")
        current_user.website = request.form.get("website", "")
        cover = save_upload(request.files.get("cover"))
        if cover:
            current_user.cover = cover
        db.session.commit()
        return redirect(url_for("main.profile"))
    return render_template("profile_edit.html")


@main_bp.route("/friends")
@login_required
def friends():
    hidden_user_ids = blocked_user_ids(current_user.id)
    friend_ids = [row[0] for row in current_user.friends.with_entities(User.id).all()]
    incoming = FriendRequest.query.filter_by(
        recipient_id=current_user.id, status="pending"
    ).filter(~FriendRequest.sender_id.in_(hidden_user_ids)).all()
    outgoing = FriendRequest.query.filter_by(
        sender_id=current_user.id, status="pending"
    ).filter(~FriendRequest.recipient_id.in_(hidden_user_ids)).all()
    suggestions = User.query.filter(
        User.id != current_user.id,
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
        ~User.id.in_(hidden_user_ids),
        ~User.id.in_(friend_ids),
    ).limit(12).all()
    friends = current_user.friends.filter(
        ~User.id.in_(hidden_user_ids)
    ).order_by(User.full_name.asc()).all()
    return render_template("friends.html", incoming=incoming, outgoing=outgoing,
                           suggestions=suggestions, friends=friends)


@main_bp.route("/friend-request/<int:user_id>", methods=["POST"])
@login_required
def send_friend_request(user_id):
    target = db.session.get(User, user_id)
    if (not target or target.id == current_user.id
            or not target.is_verified or target.is_suspended
            or is_blocked_between(current_user.id, user_id)
            or current_user.friends.filter_by(id=user_id).first()):
        return redirect(url_for("main.friends"))
    target_preferences = UserPreference.query.filter_by(user_id=target.id).first()
    if target_preferences and target_preferences.friend_requests == "Friends of friends":
        target_friend_ids = [
            row[0] for row in target.friends.with_entities(User.id).all()
        ]
        if not current_user.friends.filter(User.id.in_(target_friend_ids)).first():
            flash("This person only accepts requests from friends of friends.", "error")
            return redirect(url_for("main.friends"))
    existing = FriendRequest.query.filter_by(sender_id=current_user.id, recipient_id=user_id,
                                              status="pending").first()
    if not existing:
        db.session.add(FriendRequest(sender_id=current_user.id, recipient_id=user_id))
        notification = Notification(
            recipient_id=user_id,
            actor_id=current_user.id,
            kind="friend",
            text=f"{current_user.full_name} sent you a friend request",
            link=url_for("main.friends"),
        )
        db.session.add(notification)
        db.session.commit()
        publish_notification(notification)
    return redirect(url_for("main.friends"))


@main_bp.route("/friend-request/<int:request_id>/<action>", methods=["POST"])
@login_required
def respond_friend_request(request_id, action):
    req = db.session.get(FriendRequest, request_id)
    if req and req.recipient_id == current_user.id:
        if action == "accept":
            req.status = "accepted"
            if req.sender.friends.filter_by(id=current_user.id).first() is None:
                req.sender.friends.append(current_user)
            if current_user.friends.filter_by(id=req.sender.id).first() is None:
                current_user.friends.append(req.sender)
            notification = Notification(
                recipient_id=req.sender_id,
                actor_id=current_user.id,
                kind="friend_accept",
                text=f"{current_user.full_name} accepted your friend request",
                link=url_for("main.friends"),
            )
            db.session.add(notification)
        elif action == "reject":
            req.status = "rejected"
        db.session.commit()
        if action == "accept":
            publish_notification(notification)
    return redirect(url_for("main.friends"))


@main_bp.route("/messages")
@main_bp.route("/messages/<int:conversation_id>")
@login_required
def messages(conversation_id=None):
    conversations = Conversation.query.join(Conversation.members).filter(
        User.id == current_user.id).order_by(Conversation.created_at.desc()).all()
    conversations = [
        item for item in conversations
        if item.is_group or all(
            member.id == current_user.id
            or not is_blocked_between(current_user.id, member.id)
            for member in item.members
        )
    ]
    conversation = None
    chat_messages = []
    if conversation_id is not None:
        conversation = db.session.get(Conversation, conversation_id)
        if (
            conversation is None or current_user not in conversation.members
            or (not conversation.is_group and any(
                member.id != current_user.id
                and is_blocked_between(current_user.id, member.id)
                for member in conversation.members
            ))
        ):
            abort(404)
        read_messages = conversation.messages.filter(
            Message.sender_id != current_user.id,
            Message.is_read.is_(False),
        ).all()
        read_message_ids = [message.id for message in read_messages]
        for message in read_messages:
            message.is_read = True
        mark_receipts_read(read_message_ids, current_user.id)
        mark_message_notifications_read(read_message_ids, current_user.id)
        if read_message_ids:
            db.session.commit()
            notification_count = Notification.query.filter_by(
                recipient_id=current_user.id, is_read=False
            ).count()
            socketio.emit(
                "notification:count",
                {"unread_count": notification_count},
                to=f"user:{current_user.id}",
            )
            for offset in range(0, len(read_message_ids), 100):
                socketio.emit("read", {
                    "conversation_id": conversation.id,
                    "message_ids": read_message_ids[offset:offset + 100],
                    "reader_id": current_user.id,
                }, to=str(conversation.id))
        chat_messages = conversation.messages.order_by(Message.created_at.asc()).all()

    conversation_peer = None
    if conversation:
        conversation_peer = next(
            (member for member in conversation.members if member.id != current_user.id),
            current_user,
        )

    q = request.args.get("q", "").strip()
    users_query = User.query.filter(
        User.id != current_user.id,
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
        ~User.id.in_(blocked_user_ids(current_user.id)),
    )
    if q:
        users_query = users_query.filter(
            User.full_name.ilike(f"%{q}%") | User.username.ilike(f"%{q}%")
        )
    users = users_query.limit(12).all()
    conversation_labels = {}
    latest_messages = {}
    unread_counts = {}
    for item in conversations:
        if item.is_group:
            conversation_labels[item.id] = item.name or "Group conversation"
        else:
            other_members = [
                member for member in item.members if member.id != current_user.id
            ]
            conversation_labels[item.id] = (
                other_members[0].full_name if other_members else "Saved messages"
            )
        latest_messages[item.id] = item.messages.order_by(
            Message.created_at.desc()
        ).first()
        unread_counts[item.id] = item.messages.filter(
            Message.sender_id != current_user.id,
            Message.is_read.is_(False),
        ).count()

    conversations.sort(
        key=lambda item: (
            latest_messages[item.id].created_at
            if latest_messages[item.id] else item.created_at
        ),
        reverse=True,
    )

    if q:
        query = q.casefold()
        conversations = [
            item for item in conversations
            if query in conversation_labels[item.id].casefold()
            or query in (latest_messages[item.id].content.casefold()
                         if latest_messages[item.id] else "")
            or any(query in member.full_name.casefold() for member in item.members)
        ]

    return render_template(
        "messaging.html",
        conversations=conversations,
        conversation=conversation,
        conversation_labels=conversation_labels,
        latest_messages=latest_messages,
        unread_counts=unread_counts,
        chat_messages=chat_messages,
        conversation_peer=conversation_peer,
        users=users,
        q=q,
    )


def get_or_create_conversation(first_user, second_user):
    expected_members = {first_user.id, second_user.id}
    candidates = Conversation.query.filter_by(is_group=False).join(
        Conversation.members
    ).filter(User.id == first_user.id).all()
    for candidate in candidates:
        member_ids = {member.id for member in candidate.members}
        if member_ids == expected_members and len(candidate.members) == len(expected_members):
            return candidate

    conversation = Conversation(is_group=False)
    conversation.members.append(first_user)
    if second_user.id != first_user.id:
        conversation.members.append(second_user)
    db.session.add(conversation)
    db.session.commit()
    return conversation


@main_bp.route("/conversation/start/<int:user_id>", methods=["POST"])
@login_required
def start_conversation(user_id):
    other = db.session.get(User, user_id)
    if (
        not other or not other.is_verified or other.is_suspended
        or is_blocked_between(current_user.id, user_id)
    ):
        return redirect(url_for("main.messages"))
    conversation = get_or_create_conversation(current_user, other)
    return redirect(url_for("main.messages", conversation_id=conversation.id))


@main_bp.route("/conversation/self", methods=["POST"])
@login_required
def start_self_conversation():
    conversation = get_or_create_conversation(current_user, current_user)
    return redirect(url_for("main.messages", conversation_id=conversation.id))


@main_bp.route("/conversation/<int:conversation_id>/message", methods=["POST"])
@login_required
def send_message(conversation_id):
    conversation = db.session.get(Conversation, conversation_id)
    content = (request.form.get("content") or "").strip()
    wants_json = request.accept_mimetypes.best == "application/json"
    if (
        conversation is None or current_user not in conversation.members
        or (not conversation.is_group and any(
            member.id != current_user.id
            and is_blocked_between(current_user.id, member.id)
            for member in conversation.members
        ))
    ):
        abort(404)
    if len(content) > 5000:
        if wants_json:
            return jsonify({"ok": False, "error": "Messages must be 5,000 characters or fewer."}), 400
        flash("Messages must be 5,000 characters or fewer.", "error")
        return redirect(url_for("main.messages", conversation_id=conversation_id))
    try:
        attachment = read_message_attachment(request.files.get("attachment"))
    except ValueError as error:
        if wants_json:
            return jsonify({"ok": False, "error": str(error)}), 400
        flash(str(error), "error")
        return redirect(url_for("main.messages", conversation_id=conversation_id))
    if not content and attachment is None:
        error = "Write a message or attach a photo or video."
        if wants_json:
            return jsonify({"ok": False, "error": error}), 400
        flash(error, "error")
        return redirect(url_for("main.messages", conversation_id=conversation_id))

    message = Message(
        conversation_id=conversation.id,
        sender_id=current_user.id,
        content=content,
        attachment=attachment[2] if attachment else "",
    )
    db.session.add(message)
    db.session.flush()
    if attachment:
        db.session.add(MessageMedia(
            message=message,
            content_type=attachment[1],
            data=attachment[0],
        ))
    create_message_receipts(message, conversation)
    notifications = create_message_notifications(message, conversation)
    db.session.commit()
    payload = message_payload(message)
    socketio.emit("message", payload, to=str(conversation.id))
    publish_message_notifications(message, notifications)
    if wants_json:
        return jsonify({"ok": True, "message": payload})
    return redirect(url_for("main.messages", conversation_id=conversation_id))


@main_bp.route("/stories")
@login_required
def stories():
    active = Story.query.join(User, User.id == Story.author_id).filter(
        Story.expires_at > datetime.utcnow(),
        User.is_suspended.is_(False),
    ).order_by(Story.created_at.asc()).all()
    active = [story for story in active if can_view_story(story, current_user)]
    groups_by_author = {}
    for story in active:
        group = groups_by_author.setdefault(story.author_id, {
            "author": story.author,
            "stories": [],
        })
        group["stories"].append(story)
    viewed_ids = {
        row[0] for row in StoryView.query.with_entities(StoryView.story_id).filter_by(
            viewer_id=current_user.id
        ).all()
    }
    story_groups = list(groups_by_author.values())
    for group in story_groups:
        group["unseen"] = any(
            story.id not in viewed_ids for story in group["stories"]
        )
    story_groups.sort(
        key=lambda group: group["stories"][-1].created_at, reverse=True
    )
    return render_template(
        "stories.html", stories=active, story_groups=story_groups, viewed_ids=viewed_ids
    )


@main_bp.route("/stories/<int:story_id>/view", methods=["POST"])
@login_required
def record_story_view(story_id):
    story = db.session.get(Story, story_id)
    if (
        story is None or story.expires_at <= datetime.utcnow()
        or not can_view_story(story, current_user)
    ):
        abort(404)
    if story.author_id != current_user.id:
        view = db.session.get(StoryView, (story.id, current_user.id))
        if view is None:
            db.session.add(StoryView(story_id=story.id, viewer_id=current_user.id))
        else:
            view.viewed_at = datetime.utcnow()
        db.session.commit()
    return jsonify({"ok": True})


@main_bp.route("/stories/create", methods=["POST"])
@login_required
def create_story():
    content = (request.form.get("content") or "").strip()
    audience = request.form.get("audience", "Public")
    if audience not in {"Public", "Friends", "Only me"}:
        flash("Choose a valid audience for the story.", "error")
        return redirect(url_for("main.stories"))
    if len(content) > 500:
        flash("Story captions must be 500 characters or fewer.", "error")
        return redirect(url_for("main.stories"))
    upload = request.files.get("media")
    media_name = ""
    media_type = "text"
    media_data = None
    content_type = None
    if upload and upload.filename:
        extension = upload.filename.rsplit(".", 1)[-1].lower()
        image_info = STORY_IMAGE_TYPES.get(extension)
        video_info = STORY_VIDEO_TYPES.get(extension)
        if not image_info and not video_info:
            flash("Choose an image or a supported video file for your story.", "error")
            return redirect(url_for("main.stories"))
        media_data = upload.stream.read(MAX_POST_MEDIA_BYTES + 1)
        if len(media_data) > MAX_POST_MEDIA_BYTES:
            flash("Story media must be 20 MB or smaller.", "error")
            return redirect(url_for("main.stories"))
        content_type, signature = image_info or video_info
        if isinstance(signature, tuple):
            valid_media = any(media_data.startswith(prefix) for prefix in signature)
        elif extension == "webp":
            valid_media = media_data.startswith(signature) and media_data[8:12] == b"WEBP"
        elif extension == "webm":
            valid_media = media_data.startswith(signature)
        elif extension in STORY_VIDEO_TYPES:
            valid_media = signature in media_data[:32]
        else:
            valid_media = media_data.startswith(signature)
        if not valid_media:
            flash("That file does not look like a supported image or video.", "error")
            return redirect(url_for("main.stories"))
        media_name = secure_filename(upload.filename)
        media_type = "video" if video_info else "image"
    if not content and not media_data:
        flash("Add a caption or upload a photo or video.", "error")
        return redirect(url_for("main.stories"))
    story = Story(author_id=current_user.id, content=content, media=media_name,
                  media_type=media_type)
    db.session.add(story)
    db.session.flush()
    db.session.add(StoryAudience(story_id=story.id, audience=audience))
    if media_data is not None and content_type:
        db.session.add(StoryMedia(
            story_id=story.id,
            content_type=content_type,
            data=media_data,
        ))
    db.session.commit()
    return redirect(url_for("main.stories"))


def event_is_accessible(event):
    if event.creator_id == current_user.id:
        return True
    if is_blocked_between(current_user.id, event.creator_id):
        return False
    invited = EventInvite.query.filter_by(
        event_id=event.id, user_id=current_user.id
    ).first()
    if invited:
        return True
    return bool(
        event.group_id
        and event.group.members.filter_by(id=current_user.id).first()
    )


@main_bp.route("/events")
@login_required
def events():
    group_ids = [
        row[0] for row in db.session.query(community_members.c.community_id).filter_by(
            user_id=current_user.id
        ).all()
    ]
    invited_event_ids = db.session.query(EventInvite.event_id).filter_by(
        user_id=current_user.id
    )
    query = Event.query.filter(
        or_(
            Event.creator_id == current_user.id,
            Event.id.in_(invited_event_ids),
            Event.group_id.in_(group_ids),
        ),
        Event.starts_at >= datetime.utcnow() - timedelta(hours=1),
    ).order_by(Event.starts_at.asc())
    upcoming = [event for event in query.limit(100).all() if event_is_accessible(event)]
    friends = current_user.friends.order_by(User.full_name.asc()).all()
    groups = Community.query.filter(
        or_(Community.owner_id == current_user.id, Community.id.in_(group_ids))
    ).order_by(Community.name.asc()).all()
    invitations = {
        invite.event_id: invite.status
        for invite in EventInvite.query.filter_by(user_id=current_user.id).all()
    }
    return render_template(
        "events.html", events=upcoming, friends=friends, groups=groups,
        invitations=invitations,
    )


@main_bp.route("/events/create", methods=["POST"])
@login_required
def create_event():
    title = (request.form.get("title") or "").strip()
    description = (request.form.get("description") or "").strip()
    location = (request.form.get("location") or "").strip()
    online_url = (request.form.get("online_url") or "").strip()
    if not title or len(title) > 160 or len(description) > 1000 or len(location) > 200:
        flash("Add a title and keep event details within the stated limits.", "error")
        return redirect(url_for("main.events"))
    try:
        starts_at = datetime.fromisoformat(
            (request.form.get("starts_at_utc") or "").replace("Z", "+00:00")
        )
        if starts_at.tzinfo is None:
            raise ValueError
        starts_at = starts_at.astimezone(timezone.utc).replace(tzinfo=None)
    except ValueError:
        flash("Choose a valid event date and time.", "error")
        return redirect(url_for("main.events"))
    if starts_at <= datetime.utcnow():
        flash("Choose a future date and time for the event.", "error")
        return redirect(url_for("main.events"))
    if online_url:
        parsed_url = urlsplit(online_url)
        if parsed_url.scheme not in {"http", "https"} or not parsed_url.netloc:
            flash("Use a complete http or https link for an online event.", "error")
            return redirect(url_for("main.events"))

    group = None
    group_id = request.form.get("group_id", "").strip()
    if group_id:
        try:
            group = db.session.get(Community, int(group_id))
        except ValueError:
            abort(400)
        if (
            group is None
            or (group.owner_id != current_user.id
                and not group.members.filter_by(id=current_user.id).first())
        ):
            abort(404)

    raw_invite_ids = request.form.getlist("invite_user_ids")
    if len(raw_invite_ids) > 100:
        flash("You can invite up to 100 friends to an event.", "error")
        return redirect(url_for("main.events"))
    try:
        invite_ids = {int(user_id) for user_id in raw_invite_ids}
    except ValueError:
        abort(400)
    friend_ids = {
        row[0] for row in current_user.friends.with_entities(User.id).all()
    }
    if not invite_ids.issubset(friend_ids):
        flash("You can only invite people who are your friends.", "error")
        return redirect(url_for("main.events"))
    if any(is_blocked_between(current_user.id, user_id) for user_id in invite_ids):
        flash("Remove blocked people from the invitation list.", "error")
        return redirect(url_for("main.events"))

    event = Event(
        creator_id=current_user.id,
        group=group,
        title=title,
        description=description,
        starts_at=starts_at,
        location=location,
        online_url=online_url,
    )
    db.session.add(event)
    db.session.flush()
    invite_ids.add(current_user.id)
    if group:
        group_member_ids = {
            row[0] for row in group.members.with_entities(User.id).all()
        }
        invite_ids.update(
            group_member_ids - {current_user.id} - blocked_user_ids(current_user.id)
        )
    notifications = []
    for user_id in invite_ids:
        db.session.add(EventInvite(
            event_id=event.id,
            user_id=user_id,
            status="going" if user_id == current_user.id else "invited",
        ))
        if user_id != current_user.id:
            notification = Notification(
                recipient_id=user_id,
                actor_id=current_user.id,
                kind="event",
                text=f"{current_user.full_name} invited you to {event.title}",
                link=url_for("main.events"),
            )
            db.session.add(notification)
            notifications.append(notification)
    db.session.commit()
    for notification in notifications:
        publish_notification(notification)
    flash("Your event is ready. Invitees can RSVP or add it to their calendar.", "success")
    return redirect(url_for("main.events"))


@main_bp.route("/events/<int:event_id>/rsvp", methods=["POST"])
@login_required
def rsvp_event(event_id):
    event = db.session.get(Event, event_id)
    status = request.form.get("status", "")
    if event is None or status not in {"going", "interested", "not_going"}:
        abort(404 if event is None else 400)
    if not event_is_accessible(event):
        abort(404)
    invite = db.session.get(EventInvite, (event.id, current_user.id))
    if invite is None:
        invite = EventInvite(event_id=event.id, user_id=current_user.id)
        db.session.add(invite)
    invite.status = status
    if event.creator_id != current_user.id:
        notification = Notification(
            recipient_id=event.creator_id,
            actor_id=current_user.id,
            kind="event_rsvp",
            text=f"{current_user.full_name} is {status.replace('_', ' ')} for {event.title}",
            link=url_for("main.events"),
        )
        db.session.add(notification)
    db.session.commit()
    if "notification" in locals():
        publish_notification(notification)
    return redirect(url_for("main.events"))


@main_bp.route("/events/<int:event_id>/calendar")
@login_required
def event_calendar(event_id):
    event = db.session.get(Event, event_id)
    if event is None or not event_is_accessible(event):
        abort(404)

    def escape_ical(value):
        return (
            value.replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r", "").replace("\n", "\\n")
        )

    starts_at = event.starts_at.strftime("%Y%m%dT%H%M%SZ")
    ends_at = (event.starts_at + timedelta(hours=1)).strftime("%Y%m%dT%H%M%SZ")
    description = escape_ical(event.description)
    if event.location:
        description += escape_ical(f"\n{event.location}")
    if event.online_url:
        description += escape_ical(f"\n{event.online_url}")
    calendar = "\r\n".join((
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Friend Hub//Events//EN",
        "BEGIN:VEVENT",
        f"UID:friend-hub-{event.id}@friendhub",
        f"DTSTAMP:{datetime.utcnow().strftime('%Y%m%dT%H%M%SZ')}",
        f"DTSTART:{starts_at}",
        f"DTEND:{ends_at}",
        f"SUMMARY:{escape_ical(event.title)}",
        f"DESCRIPTION:{description}",
        f"LOCATION:{escape_ical(event.location)}",
        *([f"URL:{escape_ical(event.online_url)}"] if event.online_url else []),
        "BEGIN:VALARM",
        "ACTION:DISPLAY",
        "TRIGGER:-PT1H",
        f"DESCRIPTION:{escape_ical(event.title)} starts in one hour",
        "END:VALARM",
        "END:VEVENT",
        "END:VCALENDAR",
        "",
    ))
    return Response(
        calendar,
        mimetype="text/calendar",
        headers={
            "Content-Disposition": f'attachment; filename="friend-hub-event-{event.id}.ics"'
        },
    )


@main_bp.route("/groups")
@login_required
def groups():
    communities = Community.query.order_by(Community.created_at.desc()).all()
    return render_template("groups.html", communities=communities)


@main_bp.route("/groups/create", methods=["POST"])
@login_required
def create_group():
    name = (request.form.get("name") or "").strip()
    if name:
        db.session.add(Community(name=name, description=request.form.get("description", ""),
                                 privacy=request.form.get("privacy", "Public"),
                                 owner_id=current_user.id))
        db.session.commit()
    return redirect(url_for("main.groups"))


@main_bp.route("/groups/<int:community_id>/membership", methods=["POST"])
@login_required
def toggle_group_membership(community_id):
    community = db.session.get(Community, community_id)
    if community is None:
        abort(404)
    if community.owner_id == current_user.id:
        flash("You manage this group.", "success")
    elif community.privacy != "Public":
        flash("Private groups require an invitation.", "error")
    else:
        membership = community.members.filter_by(id=current_user.id).first()
        if membership:
            community.members.remove(current_user)
            flash("You left the group.", "success")
        else:
            community.members.append(current_user)
            flash("You joined the group.", "success")
        db.session.commit()
    return redirect(url_for("main.groups"))


@main_bp.route("/pages")
@login_required
def pages():
    pages = Page.query.order_by(Page.created_at.desc()).all()
    return render_template("pages.html", pages=pages)


@main_bp.route("/pages/create", methods=["POST"])
@login_required
def create_page():
    name = (request.form.get("name") or "").strip()
    if name:
        db.session.add(Page(name=name, description=request.form.get("description", ""),
                            owner_id=current_user.id))
        db.session.commit()
    return redirect(url_for("main.pages"))


@main_bp.route("/pages/<int:page_id>/follow", methods=["POST"])
@login_required
def toggle_page_follow(page_id):
    page = db.session.get(Page, page_id)
    if page is None:
        abort(404)
    if page.owner_id == current_user.id:
        flash("You manage this page.", "success")
    elif page.followers.filter_by(id=current_user.id).first():
        page.followers.remove(current_user)
        db.session.commit()
        flash("You unfollowed the page.", "success")
    else:
        page.followers.append(current_user)
        db.session.commit()
        flash("You are now following the page.", "success")
    return redirect(url_for("main.pages"))


@main_bp.route("/marketplace")
@login_required
def marketplace():
    query = request.args.get("q", "").strip()
    listings = Listing.query
    if query:
        listings = listings.filter(Listing.title.ilike(f"%{query}%"))
    listings = listings.order_by(Listing.created_at.desc()).all()
    return render_template("marketplace.html", listings=listings)


@main_bp.route("/marketplace/create", methods=["POST"])
@login_required
def create_listing():
    title = (request.form.get("title") or "").strip()
    try:
        price = float(request.form.get("price") or 0)
    except ValueError:
        price = 0
    if title:
        db.session.add(Listing(seller_id=current_user.id, title=title,
                               description=request.form.get("description", ""), price=price,
                               category=request.form.get("category", "Other"),
                               location=request.form.get("location", ""),
                               image=save_upload(request.files.get("image"))))
        db.session.commit()
    return redirect(url_for("main.marketplace"))


@main_bp.route("/search")
@login_required
def search():
    q = request.args.get("q", "").strip()
    hidden_user_ids = blocked_user_ids(current_user.id)
    people = []
    people = User.query.filter(
        (User.full_name.ilike(f"%{q}%") | User.username.ilike(f"%{q}%")),
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
        ~User.id.in_(hidden_user_ids),
    ).all() if q else []
    posts = visible_posts_query(current_user).filter(
        Post.content.ilike(f"%{q}%")
    ).all() if q else []
    group_ids = [
        row[0] for row in db.session.query(community_members.c.community_id).filter_by(
            user_id=current_user.id
        ).all()
    ]
    groups = Community.query.filter(
        Community.name.ilike(f"%{q}%"),
        or_(Community.privacy == "Public", Community.owner_id == current_user.id,
            Community.id.in_(group_ids)),
    ).all() if q else []
    listings = Listing.query.filter(
        Listing.title.ilike(f"%{q}%"),
        ~Listing.seller_id.in_(hidden_user_ids),
    ).all() if q else []
    return render_template(
        "search.html", q=q, people=people, posts=posts, groups=groups, listings=listings
    )


@main_bp.route("/discover")
@login_required
def discover():
    hidden_user_ids = blocked_user_ids(current_user.id)
    friend_ids = {
        row[0] for row in current_user.friends.with_entities(User.id).all()
    }
    group_ids = {
        row[0] for row in db.session.query(community_members.c.community_id).filter_by(
            user_id=current_user.id
        ).all()
    }
    excluded_user_ids = set(hidden_user_ids) | friend_ids | {current_user.id}
    pending_requests = FriendRequest.query.filter(
        FriendRequest.status == "pending",
        or_(
            FriendRequest.sender_id == current_user.id,
            FriendRequest.recipient_id == current_user.id,
        ),
    ).all()
    excluded_user_ids.update(
        request.recipient_id if request.sender_id == current_user.id
        else request.sender_id for request in pending_requests
    )
    candidates = User.query.filter(
        User.id.notin_(excluded_user_ids),
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
    ).order_by(User.created_at.desc()).limit(100).all()
    people = []
    for candidate in candidates:
        candidate_friend_ids = {
            row[0] for row in candidate.friends.with_entities(User.id).all()
        }
        mutual_count = len(friend_ids & candidate_friend_ids)
        candidate_group_ids = {
            row[0] for row in db.session.query(community_members.c.community_id)
            .filter_by(user_id=candidate.id)
            .all()
        }
        shared_group_count = len(group_ids & candidate_group_ids)
        reasons = []
        if mutual_count:
            reasons.append(f"{mutual_count} mutual friend{'s' if mutual_count != 1 else ''}")
        if shared_group_count:
            reasons.append(f"{shared_group_count} shared group{'s' if shared_group_count != 1 else ''}")
        people.append({
            "user": candidate,
            "score": mutual_count * 2 + shared_group_count * 3,
            "reason": " · ".join(reasons) or "A verified member of Friend Hub",
        })
    people.sort(key=lambda item: (item["score"], item["user"].created_at), reverse=True)

    joined_groups = set(group_ids)
    groups = Community.query.filter(
        Community.privacy == "Public",
        Community.owner_id != current_user.id,
        ~Community.id.in_(joined_groups),
    ).order_by(Community.created_at.desc()).limit(50).all()
    group_suggestions = []
    for group in groups:
        member_ids = {
            row[0] for row in group.members.with_entities(User.id).all()
        }
        friend_members = len(friend_ids & member_ids)
        group_suggestions.append({
            "group": group,
            "score": friend_members,
            "reason": (
                f"{friend_members} of your friends are members"
                if friend_members else "A public community"
            ),
        })
    group_suggestions.sort(
        key=lambda item: (item["score"], item["group"].created_at), reverse=True
    )

    followed_page_ids = {
        row[0] for row in db.session.query(page_followers.c.page_id).filter_by(
            user_id=current_user.id
        ).all()
    }
    pages = Page.query.filter(
        Page.owner_id != current_user.id,
        ~Page.id.in_(followed_page_ids),
    ).order_by(Page.created_at.desc()).limit(50).all()
    page_suggestions = []
    for page in pages:
        follower_ids = {
            row[0] for row in page.followers.with_entities(User.id).all()
        }
        friend_followers = len(friend_ids & follower_ids)
        page_suggestions.append({
            "page": page,
            "score": friend_followers,
            "reason": (
                f"{friend_followers} of your friends follow this page"
                if friend_followers else "A page on Friend Hub"
            ),
        })
    page_suggestions.sort(
        key=lambda item: (item["score"], item["page"].created_at), reverse=True
    )
    return render_template(
        "discover.html",
        people=people[:12],
        groups=group_suggestions[:12],
        pages=page_suggestions[:12],
    )


@main_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    preferences = UserPreference.query.filter_by(user_id=current_user.id).first()
    notification_preferences = db.session.get(NotificationPreference, current_user.id)
    if request.method == "POST":
        action = request.form.get("action")
        if action == "privacy":
            audience = request.form.get("posts_audience", "")
            requests = request.form.get("friend_requests", "")
            if audience not in {"Public", "Friends", "Only me"} or requests not in {
                "Everyone", "Friends of friends"
            }:
                flash("Choose valid privacy options.", "error")
            else:
                if preferences is None:
                    preferences = UserPreference(user_id=current_user.id)
                    db.session.add(preferences)
                preferences.posts_audience = audience
                preferences.friend_requests = requests
                db.session.commit()
                flash("Privacy preferences saved.", "success")
        elif action == "theme":
            theme = request.form.get("theme", "")
            if theme not in {"light", "dark"}:
                flash("Choose a valid theme.", "error")
            else:
                theme_preference = db.session.get(ThemePreference, current_user.id)
                if theme_preference is None:
                    theme_preference = ThemePreference(user_id=current_user.id, theme=theme)
                    db.session.add(theme_preference)
                else:
                    theme_preference.theme = theme
                    theme_preference.updated_at = datetime.utcnow()
                db.session.commit()
                flash("Theme preference saved.", "success")
        elif action == "password":
            old = request.form.get("old_password", "")
            new = request.form.get("new_password", "")
            if current_user.check_password(old) and len(new) >= 8:
                current_user.set_password(new)
                db.session.commit()
                flash("Password updated.", "success")
            else:
                flash("Current password or new password is invalid.", "error")
        elif action == "notifications":
            if notification_preferences is None:
                notification_preferences = NotificationPreference(
                    user_id=current_user.id
                )
                db.session.add(notification_preferences)
            notification_preferences.message_notifications = (
                "on" in request.form.getlist("message_notifications")
            )
            notification_preferences.sound_enabled = (
                "on" in request.form.getlist("sound_enabled")
            )
            wants_browser_push = "on" in request.form.getlist("browser_push")
            has_push_subscription = PushSubscription.query.filter_by(
                user_id=current_user.id
            ).first() is not None
            notification_preferences.browser_push = (
                wants_browser_push and has_push_subscription
            )
            notification_preferences.show_previews = (
                "on" in request.form.getlist("show_previews")
            )
            if not notification_preferences.browser_push:
                PushSubscription.query.filter_by(user_id=current_user.id).delete()
            db.session.commit()
            if wants_browser_push and not has_push_subscription:
                flash("Enable browser push from this device before saving it.", "error")
            else:
                flash("Notification preferences saved.", "success")
        else:
            flash("Choose a settings section to update.", "error")
        preferences = UserPreference.query.filter_by(user_id=current_user.id).first()
        notification_preferences = db.session.get(
            NotificationPreference, current_user.id
        )
    theme_preference = db.session.get(ThemePreference, current_user.id)
    blocked_users = User.query.join(
        UserBlock, UserBlock.blocked_id == User.id
    ).filter(UserBlock.blocker_id == current_user.id).order_by(User.full_name).all()
    return render_template(
        "settings.html",
        preferences=preferences,
        notification_preferences=notification_preferences,
        theme_preference=theme_preference,
        blocked_users=blocked_users,
    )
