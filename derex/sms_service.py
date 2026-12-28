import base64
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import current_app


class SMSConfigurationError(RuntimeError):
    pass


def send_verification_code(phone_number, code):
    settings = current_app.config
    credentials = {
        "TWILIO_ACCOUNT_SID": settings.get("TWILIO_ACCOUNT_SID"),
        "TWILIO_AUTH_TOKEN": settings.get("TWILIO_AUTH_TOKEN"),
        "TWILIO_FROM_NUMBER": settings.get("TWILIO_FROM_NUMBER"),
    }
    missing = [key for key, value in credentials.items() if not value]
    if missing:
        raise SMSConfigurationError(
            "SMS delivery is not configured. Missing: " + ", ".join(missing)
        )

    account_sid = credentials["TWILIO_ACCOUNT_SID"]
    auth = base64.b64encode(
        f"{account_sid}:{credentials['TWILIO_AUTH_TOKEN']}".encode("utf-8")
    ).decode("ascii")
    request = Request(
        f"https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json",
        data=urlencode({
            "To": phone_number,
            "From": credentials["TWILIO_FROM_NUMBER"],
            "Body": (
                f"Your DEREX verification code is {code}. "
                f"It expires in {settings['OTP_TTL_MINUTES']} minutes."
            ),
        }).encode("ascii"),
        headers={
            "Authorization": f"Basic {auth}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=settings["SMS_TIMEOUT"]) as response:
            result = json.loads(response.read())
    except HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")
        raise URLError(f"SMS provider rejected the request: {detail}") from error

    if not result.get("sid"):
        raise URLError("SMS provider did not confirm the message.")
