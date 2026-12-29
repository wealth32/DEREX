# DEREX

DEREX is a full-stack social networking platform built with Flask, SQLAlchemy, Flask-SocketIO, and a responsive custom interface.

Tagline: **CONNECT. SHARE. BELONG.**

## Features

- Registration with email, username, and password; login, logout, remember-me sessions, protected routes, and CSRF protection. Phone number is optional.
- Persistent posts, comments, reactions, media uploads, profiles, and friend requests
- Private and group conversations using Flask-SocketIO, with image/video attachments, message delivery/read receipts, typing indicators, and live notifications
- Optional Web Push notifications with per-account message, sound, preview, and browser-notification preferences
- Stories, groups, public pages, marketplace listings, global search, settings, notifications, and admin controls
- SQLite development database and PostgreSQL-compatible SQLAlchemy configuration

## Run locally

```powershell
python -m pip install -r requirements.txt
New-Item -ItemType Directory -Force instance, uploads
python run.py
```

Open `http://127.0.0.1:5000`.

## Configuration

Copy `.env.example` to `.env` and set a persistent secret and database URL.

- `SECRET_KEY`: a strong random value
- `DATABASE_URL`: an SQLite or PostgreSQL URL
- `BOOTSTRAP_ADMIN_EMAIL`: optional; the matching sign-up email receives administrator access

Set `SESSION_COOKIE_SECURE=true` when serving DEREX over HTTPS. The generated development secret is temporary, so set `SECRET_KEY` to keep sessions valid across restarts.

## Render preview

The root `render.yaml` defines a Render web service and PostgreSQL database. Render generates the production session secret.

The Blueprint currently uses Render's free plans for a no-cost preview. Free web services sleep when idle, and free PostgreSQL databases expire after 30 days; do not use this setup for permanent user data. Uploaded media also uses the web service's temporary filesystem. Upgrade the database and add durable media storage before using DEREX as a production service.

The messaging page uses Socket.IO over a Gunicorn threaded worker with WebSocket support, and `/healthz` provides the deployment health check.

## Messaging and browser push

The app keeps its existing SQLAlchemy database and creates the additional
notification-preference, push-subscription, message-receipt, and
message-notification tables during startup. Existing messages and notifications
are preserved. An authenticated socket session joins only its own notification
room; conversation rooms are joined only after server-side membership and
blocking checks. Run the development server with `python run.py` so Flask-SocketIO
can serve WebSocket connections.

Browser push is optional. It requires HTTPS (localhost is treated as secure by
modern browsers), a VAPID key pair, and an email in `VAPID_CLAIMS_EMAIL`. Generate
the keys from a private directory so the private key is not added to the
repository:

```powershell
vapid --gen --applicationServerKey
```

Set `VAPID_PUBLIC_KEY` to the printed Application Server Key, `VAPID_PRIVATE_KEY`
to the contents of the generated `private_key.pem`, and
`VAPID_CLAIMS_EMAIL` to a contact such as `mailto:admin@example.com`. Store the
private key as a secret environment variable in Render; never commit it. The
settings page asks for browser permission only after a user explicitly chooses
to enable it. If permission is denied, Friend Hub does not prompt again.

Render's configured one-worker `gthread` command and `simple-websocket`
dependency support Socket.IO/WebSocket connections for the current single
service instance. Keep one worker per instance; before running multiple
instances or workers, configure a shared Socket.IO message queue (such as
Redis) so rooms and notifications are shared across processes.

## Tests

```powershell
python -m pytest -q tests/test_smoke.py
```

If dependency installation is being run with a Python version other than the
project's `.python-version`, use the pinned project runtime; some database
adapter wheels are not published for every newly released Python version.
