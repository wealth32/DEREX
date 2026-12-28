# DEREX

DEREX is a full-stack social networking platform built with Flask, SQLAlchemy, Flask-SocketIO, and a responsive custom interface.

Tagline: **CONNECT. SHARE. BELONG.**

## Features

- Registration with expiring, one-time phone verification codes by SMS; login, logout, remember-me sessions, protected routes, and CSRF protection
- Persistent posts, comments, reactions, media uploads, profiles, and friend requests
- Real-time-capable conversations using Flask-SocketIO, including private Saved messages to yourself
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

Copy `.env.example` to `.env` and set a persistent secret and database URL. In development, the verification code is displayed on the verification page. To send real SMS, create a Twilio account, configure its credentials and a verified sending number, and set `OTP_DEV_MODE=false`.

- `SECRET_KEY`: a strong random value
- `DATABASE_URL`: an SQLite or PostgreSQL URL
- `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and `TWILIO_FROM_NUMBER`: required for real SMS delivery
- `OTP_DEV_MODE`: displays OTP codes locally when SMS credentials are absent; keep disabled in production
- `APP_ENV=production`: disables development OTP fallback by default
- `BOOTSTRAP_ADMIN_EMAIL`: optional; the matching, verified sign-up email receives administrator access

Set `SESSION_COOKIE_SECURE=true` when serving DEREX over HTTPS. The generated development secret is temporary, so set `SECRET_KEY` to keep sessions valid across restarts.

## Tests

```powershell
python -m pytest -q tests/test_smoke.py
```
