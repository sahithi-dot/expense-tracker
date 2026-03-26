import smtplib
from email.mime.text import MIMEText
import os
from dotenv import load_dotenv

load_dotenv()

EMAIL_USER = os.getenv("EMAIL_USER")
EMAIL_PASS = os.getenv("EMAIL_PASS")


def send_reset_email(to_email: str, token: str):
    subject = "Password Reset Request"

    reset_link = f"http://localhost:8501/reset?token={token}"

    body = f"""
    Hi,

    Click the link below to reset your password:

    {reset_link}

    This link will expire in 15 minutes.

    If you did not request this, ignore this email.
    """

    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = EMAIL_USER
    msg["To"] = to_email

    try:
        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(EMAIL_USER, EMAIL_PASS)
        server.send_message(msg)
        server.quit()

        print("Email sent successfully")

    except Exception as e:
        print("Email error:", e)