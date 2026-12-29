from datetime import datetime, timedelta
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from .extensions import db, login_manager


friendships = db.Table(
    "friendships",
    db.Column("user_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
    db.Column("friend_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
)

community_members = db.Table(
    "community_members",
    db.Column("community_id", db.Integer, db.ForeignKey("community.id"), primary_key=True),
    db.Column("user_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
)

page_followers = db.Table(
    "page_followers",
    db.Column("page_id", db.Integer, db.ForeignKey("page.id"), primary_key=True),
    db.Column("user_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    username = db.Column(db.String(40), unique=True, nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    phone = db.Column(db.String(30))
    date_of_birth = db.Column(db.Date)
    gender = db.Column(db.String(30))
    bio = db.Column(db.String(500), default="")
    location = db.Column(db.String(120), default="")
    website = db.Column(db.String(255), default="")
    avatar = db.Column(db.String(255), default="")
    cover = db.Column(db.String(255), default="")
    is_verified = db.Column(db.Boolean, default=False)
    is_active_account = db.Column(db.Boolean, default=True)
    is_admin = db.Column(db.Boolean, default=False)
    is_suspended = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    friends = db.relationship("User", secondary=friendships,
                              primaryjoin=(friendships.c.user_id == id),
                              secondaryjoin=(friendships.c.friend_id == id),
                              lazy="dynamic")

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class UserPreference(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, unique=True)
    posts_audience = db.Column(db.String(20), nullable=False, default="Public")
    friend_requests = db.Column(db.String(30), nullable=False, default="Everyone")
    user = db.relationship("User", backref=db.backref("preferences", uselist=False))


class ProfilePhoto(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    content_type = db.Column(db.String(40), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)


@login_manager.user_loader
def load_user(user_id):
    return db.session.get(User, int(user_id))


class FriendRequest(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    recipient_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    status = db.Column(db.String(20), default="pending")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    sender = db.relationship("User", foreign_keys=[sender_id])
    recipient = db.relationship("User", foreign_keys=[recipient_id])


class Post(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    content = db.Column(db.Text, default="")
    media = db.Column(db.String(255), default="")
    media_type = db.Column(db.String(20), default="")
    feeling = db.Column(db.String(80), default="")
    location = db.Column(db.String(120), default="")
    audience = db.Column(db.String(20), default="Public")
    background = db.Column(db.String(20), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    author = db.relationship("User")
    comments = db.relationship("Comment", backref="post", lazy="dynamic",
                               cascade="all, delete-orphan")
    reactions = db.relationship("Reaction", backref="post", lazy="dynamic",
                                cascade="all, delete-orphan")
    media_blob = db.relationship("PostMedia", back_populates="post", uselist=False,
                                  cascade="all, delete-orphan")


class PostMedia(db.Model):
    post_id = db.Column(db.Integer, db.ForeignKey("post.id"), primary_key=True)
    content_type = db.Column(db.String(40), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    post = db.relationship("Post", back_populates="media_blob")

class Reaction(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey("post.id"), nullable=False)
    kind = db.Column(db.String(20), default="Like")
    user = db.relationship("User")
    __table_args__ = (db.UniqueConstraint("user_id", "post_id", name="unique_post_reaction"),)


class Comment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    post_id = db.Column(db.Integer, db.ForeignKey("post.id"), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    user = db.relationship("User")


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    actor_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    kind = db.Column(db.String(40), nullable=False)
    text = db.Column(db.String(255), nullable=False)
    link = db.Column(db.String(255), default="/")
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    recipient = db.relationship("User", foreign_keys=[recipient_id])
    actor = db.relationship("User", foreign_keys=[actor_id])


class NotificationPreference(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    message_notifications = db.Column(db.Boolean, nullable=False, default=True)
    sound_enabled = db.Column(db.Boolean, nullable=False, default=True)
    browser_push = db.Column(db.Boolean, nullable=False, default=False)
    show_previews = db.Column(db.Boolean, nullable=False, default=True)
    user = db.relationship("User")


class PushSubscription(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    endpoint = db.Column(db.Text, nullable=False)
    endpoint_hash = db.Column(db.String(64), nullable=False, unique=True)
    p256dh = db.Column(db.String(255), nullable=False)
    auth = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    user = db.relationship("User")


class Conversation(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), default="")
    is_group = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    messages = db.relationship("Message", backref="conversation",
                               lazy="dynamic", cascade="all, delete-orphan")
    members = db.relationship("User", secondary="conversation_member")


conversation_member = db.Table(
    "conversation_member",
    db.Column("conversation_id", db.Integer, db.ForeignKey("conversation.id"), primary_key=True),
    db.Column("user_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
)


class Message(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey("conversation.id"), nullable=False)
    sender_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    content = db.Column(db.Text, default="")
    attachment = db.Column(db.String(255), default="")
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    sender = db.relationship("User")
    media_blob = db.relationship(
        "MessageMedia", back_populates="message", uselist=False,
        cascade="all, delete-orphan",
    )
    delivery_receipts = db.relationship(
        "MessageReceipt", back_populates="message", cascade="all, delete-orphan"
    )
    notification_links = db.relationship(
        "MessageNotification", back_populates="message", cascade="all, delete-orphan"
    )


class MessageMedia(db.Model):
    message_id = db.Column(
        db.Integer, db.ForeignKey("message.id"), primary_key=True
    )
    content_type = db.Column(db.String(40), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    message = db.relationship("Message", back_populates="media_blob")


class MessageReceipt(db.Model):
    message_id = db.Column(
        db.Integer, db.ForeignKey("message.id"), primary_key=True
    )
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    delivered_at = db.Column(db.DateTime)
    read_at = db.Column(db.DateTime)
    message = db.relationship("Message", back_populates="delivery_receipts")
    user = db.relationship("User")


class MessageNotification(db.Model):
    message_id = db.Column(
        db.Integer, db.ForeignKey("message.id"), primary_key=True
    )
    recipient_id = db.Column(
        db.Integer, db.ForeignKey("user.id"), primary_key=True
    )
    notification_id = db.Column(
        db.Integer, db.ForeignKey("notification.id"), nullable=False, unique=True
    )
    message = db.relationship("Message", back_populates="notification_links")


class Story(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    author_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    content = db.Column(db.String(500), default="")
    media = db.Column(db.String(255), default="")
    media_type = db.Column(db.String(20), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    expires_at = db.Column(db.DateTime, default=lambda: datetime.utcnow() + timedelta(hours=24))
    author = db.relationship("User")
    media_blob = db.relationship("StoryMedia", back_populates="story", uselist=False,
                                 cascade="all, delete-orphan")
    audience_setting = db.relationship(
        "StoryAudience", back_populates="story", uselist=False, cascade="all, delete-orphan"
    )
    views = db.relationship("StoryView", back_populates="story", cascade="all, delete-orphan")


class StoryMedia(db.Model):
    story_id = db.Column(db.Integer, db.ForeignKey("story.id"), primary_key=True)
    content_type = db.Column(db.String(40), nullable=False)
    data = db.Column(db.LargeBinary, nullable=False)
    story = db.relationship("Story", back_populates="media_blob")


class Community(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, default="")
    privacy = db.Column(db.String(20), default="Public")
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    cover = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    owner = db.relationship("User")
    members = db.relationship("User", secondary=community_members, lazy="dynamic")


class Page(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, default="")
    owner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    avatar = db.Column(db.String(255), default="")
    cover = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    owner = db.relationship("User")
    followers = db.relationship("User", secondary=page_followers, lazy="dynamic")


class Listing(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    seller_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.Text, default="")
    price = db.Column(db.Float, nullable=False)
    category = db.Column(db.String(80), default="Other")
    location = db.Column(db.String(120), default="")
    image = db.Column(db.String(255), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    seller = db.relationship("User")


class UserBlock(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    blocker_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    blocked_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    blocker = db.relationship("User", foreign_keys=[blocker_id])
    blocked = db.relationship("User", foreign_keys=[blocked_id])
    __table_args__ = (
        db.UniqueConstraint("blocker_id", "blocked_id", name="unique_user_block"),
        db.CheckConstraint("blocker_id != blocked_id", name="block_not_self"),
    )


class ContentReport(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    reporter_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    target_type = db.Column(db.String(20), nullable=False)
    target_id = db.Column(db.Integer, nullable=False)
    reason = db.Column(db.String(40), nullable=False)
    details = db.Column(db.String(500), default="")
    status = db.Column(db.String(20), nullable=False, default="open")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    reporter = db.relationship("User")
    __table_args__ = (
        db.UniqueConstraint(
            "reporter_id", "target_type", "target_id", name="unique_content_report"
        ),
    )


class ThemePreference(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    theme = db.Column(db.String(10), nullable=False, default="light")
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    user = db.relationship("User")


class StoryAudience(db.Model):
    story_id = db.Column(db.Integer, db.ForeignKey("story.id"), primary_key=True)
    audience = db.Column(db.String(20), nullable=False, default="Public")
    story = db.relationship("Story", back_populates="audience_setting")


class StoryView(db.Model):
    story_id = db.Column(db.Integer, db.ForeignKey("story.id"), primary_key=True)
    viewer_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    viewed_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    story = db.relationship("Story", back_populates="views")
    viewer = db.relationship("User")


class Event(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    creator_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    group_id = db.Column(db.Integer, db.ForeignKey("community.id"))
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.String(1000), default="")
    starts_at = db.Column(db.DateTime, nullable=False)
    location = db.Column(db.String(200), default="")
    online_url = db.Column(db.String(500), default="")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    creator = db.relationship("User")
    group = db.relationship("Community")
    invitations = db.relationship(
        "EventInvite", back_populates="event", cascade="all, delete-orphan"
    )


class EventInvite(db.Model):
    event_id = db.Column(db.Integer, db.ForeignKey("event.id"), primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    status = db.Column(db.String(20), nullable=False, default="invited")
    invited_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    event = db.relationship("Event", back_populates="invitations")
    user = db.relationship("User")
