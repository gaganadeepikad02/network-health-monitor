"""
email_utils.py - NetGuardian AI: real password-reset email delivery via Gmail SMTP.

Uses a Gmail App Password (not your real Gmail password) over SMTP_SSL.
Reads credentials from environment variables, loaded from .env by api.py.
"""

import os
import smtplib
from email.mime.text import MIMEText

EMAIL_ADDRESS = os.environ.get("EMAIL_ADDRESS")
EMAIL_APP_PASSWORD = os.environ.get("EMAIL_APP_PASSWORD")
SMTP_HOST = os.environ.get("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "465"))


def send_reset_email(to_email: str, token: str) -> bool:
    """
    Sends a real password reset email with the token. Returns True on success,
    False on failure (caller should fall back gracefully, e.g. log the token
    to console, rather than crash the request).
    """
    if not EMAIL_ADDRESS or not EMAIL_APP_PASSWORD:
        print("[EMAIL] EMAIL_ADDRESS/EMAIL_APP_PASSWORD not set - skipping real send.")
        return False

    subject = "NetGuardian AI - Password Reset"
    body = (
        "You requested a password reset for your NetGuardian AI account.\n\n"
        f"Your reset token is:\n\n{token}\n\n"
        "Paste this token into the Reset Password page. It expires in 30 minutes.\n\n"
        "If you didn't request this, you can safely ignore this email."
    )

    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = EMAIL_ADDRESS
    msg["To"] = to_email

    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT) as server:
            server.login(EMAIL_ADDRESS, EMAIL_APP_PASSWORD)
            server.sendmail(EMAIL_ADDRESS, [to_email], msg.as_string())
        return True
    except Exception as e:
        print(f"[EMAIL ERROR] Could not send reset email: {e}")
        return False