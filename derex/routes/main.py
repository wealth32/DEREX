from io import BytesIO
from datetime import datetime
import os
from uuid import uuid4
from xml.sax.saxutils import escape
from werkzeug.utils import secure_filename
from flask import (Blueprint, abort, render_template, request, redirect, url_for, flash,
                   jsonify, send_file, send_from_directory)
from flask_login import login_required, current_user
from ..extensions import db, socketio
from ..models import (Post, Comment, Reaction, User, FriendRequest, Notification,
                      Conversation, Message, Story, Community, Page, Listing,
                      UserPreference, ProfilePhoto, PostMedia, StoryMedia)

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


def save_upload(file):
    if not file or not file.filename:
        return ""
    ext = file.filename.rsplit(".", 1)[-1].lower()
    if ext not in ALLOWED:
        return ""
    name = f"{uuid4().hex}_{secure_filename(file.filename)}"
    file.save(os.path.join(main_bp.app.config["UPLOAD_FOLDER"], name))
    return name


@main_bp.app_context_processor
def inject_unread_notification_count():
    unread_count = 0
    if current_user.is_authenticated:
        unread_count = Notification.query.filter_by(
            recipient_id=current_user.id, is_read=False
        ).count()
    return {"unread": unread_count}


@main_bp.record
def record_app(setup_state):
    main_bp.app = setup_state.app


@main_bp.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(main_bp.app.config["UPLOAD_FOLDER"], filename)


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
    if post is None or not post.media:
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
    if story is None or not story.media:
        abort(404)
    media = db.session.get(StoryMedia, story_id)
    if media:
        return send_file(BytesIO(media.data), mimetype=media.content_type, conditional=True)
    filename = secure_filename(story.media)
    upload_path = os.path.join(main_bp.app.config["UPLOAD_FOLDER"], filename)
    if filename == story.media and os.path.isfile(upload_path):
        return send_from_directory(main_bp.app.config["UPLOAD_FOLDER"], filename)
    abort(404)


@main_bp.route("/feed")
@login_required
def feed():
    posts = Post.query.order_by(Post.created_at.desc()).all()
    users = User.query.filter(
        User.id != current_user.id,
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
    ).limit(6).all()
    active_stories = Story.query.filter(Story.expires_at > datetime.utcnow()).order_by(
        Story.created_at.desc()).all()
    story_users = []
    seen_story_authors = set()
    for story in active_stories:
        if story.author_id not in seen_story_authors:
            story_users.append(story)
            seen_story_authors.add(story.author_id)
    preferences = UserPreference.query.filter_by(user_id=current_user.id).first()
    return render_template("feed.html", posts=posts, users=users, story_users=story_users,
                           default_audience=preferences.posts_audience if preferences else "Public")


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
    return redirect(url_for("main.notifications"))


@main_bp.route("/post", methods=["POST"])
@login_required
def create_post():
    content = (request.form.get("content") or "").strip()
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
                audience=request.form.get("audience", "Public"),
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
    kind = request.form.get("kind", "Like")
    existing = Reaction.query.filter_by(post_id=post_id, user_id=current_user.id).first()
    if existing:
        if existing.kind == kind:
            db.session.delete(existing)
        else:
            existing.kind = kind
    else:
        db.session.add(Reaction(post_id=post_id, user_id=current_user.id, kind=kind))
        post = db.session.get(Post, post_id)
        if post and post.author_id != current_user.id:
            db.session.add(Notification(recipient_id=post.author_id, actor_id=current_user.id,
                                        kind="reaction",
                                        text=f"{current_user.full_name} reacted to your post",
                                        link=url_for("main.feed", _anchor=f"post-{post.id}")))
    db.session.commit()
    if request.accept_mimetypes.best == "application/json":
        return jsonify({"ok": True})
    return redirect(request.referrer or url_for("main.feed"))


@main_bp.route("/post/<int:post_id>/comment", methods=["POST"])
@login_required
def comment(post_id):
    content = (request.form.get("content") or "").strip()
    if content:
        db.session.add(Comment(post_id=post_id, user_id=current_user.id, content=content))
        post = db.session.get(Post, post_id)
        if post and post.author_id != current_user.id:
            db.session.add(Notification(recipient_id=post.author_id, actor_id=current_user.id,
                                        kind="comment",
                                        text=f"{current_user.full_name} commented on your post",
                                        link=url_for("main.feed", _anchor=f"post-{post.id}")))
        db.session.commit()
    return redirect(url_for("main.feed"))


@main_bp.route("/profile")
@main_bp.route("/profile/<username>")
@login_required
def profile(username=None):
    user = current_user if username is None else User.query.filter_by(username=username).first_or_404()
    posts = Post.query.filter_by(author_id=user.id).order_by(Post.created_at.desc()).all()
    is_friend = current_user.friends.filter_by(id=user.id).first() is not None
    return render_template("profile.html", profile=user, posts=posts, is_friend=is_friend)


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
    incoming = FriendRequest.query.filter_by(recipient_id=current_user.id, status="pending").all()
    outgoing = FriendRequest.query.filter_by(sender_id=current_user.id, status="pending").all()
    suggestions = User.query.filter(
        User.id != current_user.id,
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
    ).limit(12).all()
    friends = current_user.friends.order_by(User.full_name.asc()).all()
    return render_template("friends.html", incoming=incoming, outgoing=outgoing,
                           suggestions=suggestions, friends=friends)


@main_bp.route("/friend-request/<int:user_id>", methods=["POST"])
@login_required
def send_friend_request(user_id):
    target = db.session.get(User, user_id)
    if (not target or target.id == current_user.id
            or not target.is_verified or target.is_suspended):
        return redirect(url_for("main.friends"))
    existing = FriendRequest.query.filter_by(sender_id=current_user.id, recipient_id=user_id,
                                              status="pending").first()
    if not existing:
        db.session.add(FriendRequest(sender_id=current_user.id, recipient_id=user_id))
        db.session.add(Notification(recipient_id=user_id, actor_id=current_user.id,
                                    kind="friend",
                                    text=f"{current_user.full_name} sent you a friend request",
                                    link=url_for("main.friends")))
        db.session.commit()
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
            db.session.add(Notification(
                recipient_id=req.sender_id,
                actor_id=current_user.id,
                kind="friend_accept",
                text=f"{current_user.full_name} accepted your friend request",
                link=url_for("main.friends"),
            ))
        elif action == "reject":
            req.status = "rejected"
        db.session.commit()
    return redirect(url_for("main.friends"))


@main_bp.route("/messages")
@main_bp.route("/messages/<int:conversation_id>")
@login_required
def messages(conversation_id=None):
    conversations = Conversation.query.join(Conversation.members).filter(
        User.id == current_user.id).order_by(Conversation.created_at.desc()).all()
    conversation = None
    chat_messages = []
    if conversation_id is not None:
        conversation = db.session.get(Conversation, conversation_id)
        if conversation is None or current_user not in conversation.members:
            abort(404)
        read_messages = conversation.messages.filter(
            Message.sender_id != current_user.id,
            Message.is_read.is_(False),
        ).all()
        read_message_ids = [message.id for message in read_messages]
        for message in read_messages:
            message.is_read = True
        if read_message_ids:
            db.session.commit()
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
    if not other or not other.is_verified or other.is_suspended:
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
    if conversation is None or current_user not in conversation.members:
        abort(404)
    if len(content) > 5000:
        flash("Messages must be 5,000 characters or fewer.", "error")
        return redirect(url_for("main.messages", conversation_id=conversation_id))
    if content:
        db.session.add(Message(
            conversation_id=conversation.id,
            sender_id=current_user.id,
            content=content,
        ))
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
    return redirect(url_for("main.messages", conversation_id=conversation_id))


@main_bp.route("/stories")
@login_required
def stories():
    active = Story.query.filter(Story.expires_at > datetime.utcnow()).order_by(
        Story.created_at.desc()).all()
    return render_template("stories.html", stories=active)


@main_bp.route("/stories/create", methods=["POST"])
@login_required
def create_story():
    content = (request.form.get("content") or "").strip()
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
    if content or media_data:
        story = Story(author_id=current_user.id, content=content, media=media_name,
                      media_type=media_type)
        db.session.add(story)
        db.session.flush()
        if media_data is not None and content_type:
            db.session.add(StoryMedia(
                story_id=story.id,
                content_type=content_type,
                data=media_data,
            ))
        db.session.commit()
    return redirect(url_for("main.stories"))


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
    people = []
    people = User.query.filter(
        (User.full_name.ilike(f"%{q}%") | User.username.ilike(f"%{q}%")),
        User.is_verified.is_(True),
        User.is_suspended.is_(False),
    ).all() if q else []
    posts = Post.query.filter(Post.content.ilike(f"%{q}%")).all() if q else []
    groups = Community.query.filter(Community.name.ilike(f"%{q}%")).all() if q else []
    listings = Listing.query.filter(Listing.title.ilike(f"%{q}%")).all() if q else []
    return render_template("search.html", q=q, people=people, posts=posts,
                           groups=groups, listings=listings)


@main_bp.route("/settings", methods=["GET", "POST"])
@login_required
def settings():
    preferences = UserPreference.query.filter_by(user_id=current_user.id).first()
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
        elif action == "password":
            old = request.form.get("old_password", "")
            new = request.form.get("new_password", "")
            if current_user.check_password(old) and len(new) >= 8:
                current_user.set_password(new)
                db.session.commit()
                flash("Password updated.", "success")
            else:
                flash("Current password or new password is invalid.", "error")
        else:
            flash("Choose a settings section to update.", "error")
        preferences = UserPreference.query.filter_by(user_id=current_user.id).first()
    return render_template("settings.html", preferences=preferences)
