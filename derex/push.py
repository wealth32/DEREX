import json

from pywebpush import WebPushException, webpush
from requests.exceptions import RequestException

from .extensions import db
from .models import NotificationPreference, PushSubscription


def send_push_notification(app, user_id, payload):
    with app.app_context():
        preference = db.session.get(NotificationPreference, user_id)
        if preference is None or not preference.browser_push:
            return
        subscriptions = PushSubscription.query.filter_by(user_id=user_id).all()
        expired = []
        for subscription in subscriptions:
            details = {
                "endpoint": subscription.endpoint,
                "keys": {
                    "p256dh": subscription.p256dh,
                    "auth": subscription.auth,
                },
            }
            try:
                webpush(
                    subscription_info=details,
                    data=json.dumps(payload),
                    vapid_private_key=app.config["VAPID_PRIVATE_KEY"],
                    vapid_claims={"sub": app.config["VAPID_CLAIMS_EMAIL"]},
                )
            except WebPushException as error:
                status = (
                    error.response.status_code
                    if error.response is not None else None
                )
                app.logger.warning(
                    "Web Push delivery failed for user %s (status %s)",
                    user_id,
                    status,
                )
                if status in {404, 410}:
                    expired.append(subscription)
            except RequestException:
                app.logger.exception("Web Push request failed for user %s", user_id)
        for subscription in expired:
            db.session.delete(subscription)
        if expired:
            db.session.commit()
