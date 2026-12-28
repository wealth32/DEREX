from sqlalchemy import and_, or_

from .extensions import db
from .models import Post, Story, User, UserBlock


def is_blocked_between(first_user_id, second_user_id):
    if first_user_id == second_user_id:
        return False
    return UserBlock.query.filter(
        or_(
            and_(
                UserBlock.blocker_id == first_user_id,
                UserBlock.blocked_id == second_user_id,
            ),
            and_(
                UserBlock.blocker_id == second_user_id,
                UserBlock.blocked_id == first_user_id,
            ),
        )
    ).first() is not None


def blocked_user_ids(user_id):
    blocked = db.session.query(UserBlock.blocked_id).filter_by(blocker_id=user_id)
    blockers = db.session.query(UserBlock.blocker_id).filter_by(blocked_id=user_id)
    return {row[0] for row in blocked.union(blockers).all()}


def can_view_audience(author_id, audience, viewer):
    authenticated = viewer is not None and getattr(viewer, "is_authenticated", True)
    if authenticated and viewer.id == author_id:
        return True
    if authenticated and is_blocked_between(author_id, viewer.id):
        return False
    if audience == "Public":
        return True
    if audience == "Friends" and authenticated:
        author = db.session.get(User, author_id)
        return bool(author and author.friends.filter_by(id=viewer.id).first())
    return False


def visible_posts_query(viewer):
    query = Post.query.join(User, User.id == Post.author_id).filter(
        User.is_suspended.is_(False)
    )
    if viewer is None or not viewer.is_authenticated:
        return query.filter(Post.audience == "Public")

    friend_ids = [
        row[0] for row in viewer.friends.with_entities(User.id).all()
    ]
    visible_audience = or_(
        Post.audience == "Public",
        Post.author_id == viewer.id,
        and_(Post.audience == "Friends", Post.author_id.in_(friend_ids)),
    )
    blocked_by_viewer = db.session.query(UserBlock.blocked_id).filter_by(
        blocker_id=viewer.id
    )
    blocked_viewer = db.session.query(UserBlock.blocker_id).filter_by(
        blocked_id=viewer.id
    )
    return query.filter(
        visible_audience,
        ~Post.author_id.in_(blocked_by_viewer),
        ~Post.author_id.in_(blocked_viewer),
    )


def can_view_post(post, viewer):
    return bool(
        post and not post.author.is_suspended
        and can_view_audience(post.author_id, post.audience, viewer)
    )


def can_view_story(story, viewer):
    if (
        story is None or story.author.is_suspended
    ):
        return False
    audience = (
        story.audience_setting.audience
        if story.audience_setting is not None else "Public"
    )
    return can_view_audience(story.author_id, audience, viewer)
