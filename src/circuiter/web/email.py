"""Transactional email helper for Feedback / Contact Us notifications (Resend HTTP API or SMTP)."""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any

import httpx


def email_delivery_config() -> dict[str, Any]:
    """Return current feedback email configuration status (never exposes secrets)."""
    recipient = (os.environ.get("CIRCUITER_CONTACT_EMAIL") or "").strip()
    if not recipient:
        admins = [e.strip() for e in (os.environ.get("CIRCUITER_ADMIN_EMAILS") or "").split(",") if e.strip()]
        recipient = admins[0] if admins else ""

    resend_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    smtp_host = (os.environ.get("SMTP_HOST") or "").strip()
    smtp_user = (os.environ.get("SMTP_USER") or "").strip()
    smtp_pass = (os.environ.get("SMTP_PASSWORD") or "").strip()
    from_addr = (
        os.environ.get("CIRCUITER_FROM_EMAIL")
        or os.environ.get("SMTP_FROM")
        or smtp_user
        or "Circuiter Feedback <onboarding@resend.dev>"
    ).strip()

    if resend_key and recipient:
        provider = "resend"
    elif smtp_host and recipient and (smtp_user or not smtp_pass):
        provider = "smtp"
    else:
        provider = "none"

    return {
        "configured": provider != "none",
        "provider": provider,
        "recipient_configured": bool(recipient),
        "from_address": from_addr if provider != "none" else "",
    }


def _send_via_resend(
    *,
    api_key: str,
    from_addr: str,
    to_addr: str,
    subject: str,
    text_body: str,
    reply_to: str | None = None,
) -> tuple[bool, str]:
    payload: dict[str, Any] = {
        "from": from_addr,
        "to": [to_addr],
        "subject": subject,
        "text": text_body,
    }
    if reply_to:
        payload["reply_to"] = reply_to
    try:
        resp = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=10.0,
        )
        if 200 <= resp.status_code < 300:
            return True, ""
        return False, f"Resend HTTP {resp.status_code}: {resp.text[:200]}"
    except Exception as exc:
        return False, f"Resend error: {exc}"


def _send_via_smtp(
    *,
    host: str,
    port: int,
    user: str,
    password: str,
    from_addr: str,
    to_addr: str,
    subject: str,
    text_body: str,
    reply_to: str | None = None,
    use_ssl: bool = False,
) -> tuple[bool, str]:
    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(text_body)

    try:
        ctx = ssl.create_default_context()
        if use_ssl or port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=10, context=ctx) as server:
                if user and password:
                    server.login(user, password)
                server.send_message(msg)
        else:
            allow_plaintext = os.environ.get("SMTP_ALLOW_PLAINTEXT", "0").strip().lower() in (
                "1",
                "true",
                "yes",
            )
            with smtplib.SMTP(host, port, timeout=10) as server:
                server.ehlo()
                if server.has_extn("starttls"):
                    server.starttls(context=ctx)
                    server.ehlo()
                elif not allow_plaintext:
                    return False, "SMTP error: server does not support STARTTLS (refusing plaintext)."
                if user and password:
                    server.login(user, password)
                server.send_message(msg)
        return True, ""
    except Exception as exc:
        return False, f"SMTP error: {exc}"


def send_feedback_email(
    *,
    feedback_id: str,
    name: str,
    sender_email: str,
    category: str,
    message: str,
    user_id: str | None = None,
    page_url: str = "",
) -> tuple[bool, str]:
    """Send a feedback notification email to the configured owner address.

    Returns ``(sent, error_message)``. Never raises so DB persistence always succeeds.
    """
    recipient = (os.environ.get("CIRCUITER_CONTACT_EMAIL") or "").strip()
    if not recipient:
        admins = [e.strip() for e in (os.environ.get("CIRCUITER_ADMIN_EMAILS") or "").split(",") if e.strip()]
        recipient = admins[0] if admins else ""

    if not recipient:
        return False, "CIRCUITER_CONTACT_EMAIL (or CIRCUITER_ADMIN_EMAILS) is not configured"

    clean_cat = (category or "general").strip().title()
    clean_name = (name or "Anonymous").strip() or "Anonymous"
    clean_sender = (sender_email or "").strip()
    subject = f"[Circuiter {clean_cat}] Message from {clean_name}"
    body_lines = [
        f"New {clean_cat} message on Circuiter",
        "=" * 48,
        f"Feedback ID: {feedback_id}",
        f"From:        {clean_name}" + (f" <{clean_sender}>" if clean_sender else " (no email provided)"),
        f"Account ID:  {user_id or 'guest'}",
        f"Category:    {clean_cat}",
    ]
    if page_url:
        body_lines.append(f"Page:        {page_url}")
    body_lines.extend(["", "Message:", "-" * 48, message.strip(), ""])
    text_body = "\n".join(body_lines)

    resend_key = (os.environ.get("RESEND_API_KEY") or "").strip()
    if resend_key:
        from_addr = (
            os.environ.get("CIRCUITER_FROM_EMAIL")
            or "Circuiter Feedback <onboarding@resend.dev>"
        ).strip()
        return _send_via_resend(
            api_key=resend_key,
            from_addr=from_addr,
            to_addr=recipient,
            subject=subject,
            text_body=text_body,
            reply_to=clean_sender or None,
        )

    smtp_host = (os.environ.get("SMTP_HOST") or "").strip()
    if smtp_host:
        try:
            smtp_port = int(os.environ.get("SMTP_PORT", "587"))
        except ValueError:
            smtp_port = 587
        smtp_user = (os.environ.get("SMTP_USER") or "").strip()
        smtp_pass = (os.environ.get("SMTP_PASSWORD") or "").strip()
        use_ssl = os.environ.get("SMTP_USE_SSL", "").strip().lower() in ("1", "true", "yes")
        from_addr = (os.environ.get("CIRCUITER_FROM_EMAIL") or os.environ.get("SMTP_FROM") or smtp_user or recipient).strip()
        return _send_via_smtp(
            host=smtp_host,
            port=smtp_port,
            user=smtp_user,
            password=smtp_pass,
            from_addr=from_addr,
            to_addr=recipient,
            subject=subject,
            text_body=text_body,
            reply_to=clean_sender or None,
            use_ssl=use_ssl,
        )

    return False, "No email provider configured (set RESEND_API_KEY or SMTP_HOST)"
