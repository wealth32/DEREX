import base64
import json
from urllib.parse import parse_qs

from flask import Flask
import pytest

from derex.sms_service import SMSConfigurationError, send_verification_code


@pytest.fixture
def app():
    app = Flask(__name__)
    app.config.update(
        TWILIO_ACCOUNT_SID="AC123",
        TWILIO_AUTH_TOKEN="secret-token",
        TWILIO_FROM_NUMBER="+15005550006",
        OTP_TTL_MINUTES=10,
        SMS_TIMEOUT=5,
    )
    return app


def test_sms_service_posts_code_to_twilio(app, monkeypatch):
    captured = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"sid": "SM123"}).encode()

    def fake_urlopen(request, timeout):
        captured["request"] = request
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setattr("derex.sms_service.urlopen", fake_urlopen)
    with app.app_context():
        send_verification_code("+14155552671", "012345")

    request = captured["request"]
    assert request.full_url.endswith("/Accounts/AC123/Messages.json")
    assert request.get_method() == "POST"
    assert captured["timeout"] == 5
    assert parse_qs(request.data.decode()) == {
        "To": ["+14155552671"],
        "From": ["+15005550006"],
        "Body": ["Your DEREX verification code is 012345. It expires in 10 minutes."],
    }
    expected_auth = base64.b64encode(b"AC123:secret-token").decode()
    assert request.get_header("Authorization") == f"Basic {expected_auth}"


def test_sms_service_requires_all_twilio_settings(app):
    app.config["TWILIO_AUTH_TOKEN"] = None
    with app.app_context(), pytest.raises(SMSConfigurationError):
        send_verification_code("+14155552671", "012345")
