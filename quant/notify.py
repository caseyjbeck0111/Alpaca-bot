"""Email (if SMTP secrets are set) plus the GitHub job summary."""
import os
import smtplib
from email.message import EmailMessage


def summary(text):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(text + "\n")


def email(subject, body, html=None):
    """Send to ALERT_EMAIL. Returns False (and does nothing) if not configured."""
    user, pw = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASS")
    to = os.environ.get("ALERT_EMAIL") or user
    if not (user and pw and to):
        print(f"(email not configured) {subject}")
        return False
    host = os.environ.get("SMTP_HOST") or ("smtp.mail.me.com" if user.endswith(("@icloud.com", "@me.com"))
                                           else "smtp.gmail.com")
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, user, to
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP(host, 587, timeout=30) as s:
            s.starttls()
            s.login(user, pw)
            s.send_message(msg)
        return True
    except Exception as e:  # an email failure must never stop trading
        print(f"email failed: {e}")
        return False
