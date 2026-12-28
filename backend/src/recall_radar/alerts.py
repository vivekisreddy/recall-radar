"""Email users about new matches.

A match is alerted once per channel. The `alerts` row is written before the message goes out (its
unique key on match and channel makes a second worker skip it) and deleted again if the send
fails, so a failure is retried on the next run. Without SMTP settings the message is written to
the log under the "log" channel, so switching to SMTP later still emails those matches.

openFDA recalls are not alerted: FDA says its data must not drive public alerts (decisions.md #4).
"""

import logging
import smtplib
from collections.abc import Callable
from dataclasses import dataclass
from email.message import EmailMessage

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from recall_radar.config import Settings, get_settings
from recall_radar.models import Alert, Item, Match, MatchStatus, Recall, RecallSource, User

log = logging.getLogger(__name__)

CHANNEL_EMAIL = "email"
CHANNEL_LOG = "log"

# Stop a run after this many sends fail in a row: the mail server is probably down.
MAX_CONSECUTIVE_FAILURES = 3

SIGNAL_TEXT = {
    "upc": "the same UPC",
    "model_number": "the same model number",
    "vehicle": "the same make, model and year",
}

Sender = Callable[[EmailMessage], None]


@dataclass
class AlertResult:
    sent: int = 0
    failed: int = 0


def item_name(item: Item) -> str:
    vehicle = " ".join(
        str(part) for part in (item.vehicle_year, item.vehicle_make, item.vehicle_model) if part
    )
    product = " ".join(part for part in (item.brand, item.model_number) if part)
    return item.nickname or vehicle or product or f"UPC {item.upc}"


def compose(
    user: User, item: Item, recall: Recall, match: Match, settings: Settings
) -> EmailMessage:
    base = settings.app_url.rstrip("/")
    signals = [SIGNAL_TEXT.get(s, s) for s in match.reasons.get("signals", [])]
    severity = f", severity: {recall.severity.value}" if recall.severity else ""
    lines = [
        f"A recall may apply to your {item_name(item)}.",
        "",
        recall.title,
        f"Agency: {recall.source.value.upper()}{severity}",
    ]
    if recall.hazard:
        lines += ["", f"Hazard: {recall.hazard}"]
    if recall.remedy:
        lines += ["", f"What to do: {recall.remedy}"]
    lines += [
        "",
        f"We matched it on {' and '.join(signals) or 'your item details'} "
        f"({round(match.confidence * 100)}% sure). Check that it is really yours before acting.",
        "",
        f"Details: {base}/recalls/{recall.id}",
        f"All your matches: {base}/matches",
    ]
    message = EmailMessage()
    message["From"] = settings.smtp_from
    message["To"] = user.email
    message["Subject"] = "Recall alert: " + " ".join(recall.title.split())  # no newlines in headers
    message.set_content("\n".join(lines))
    return message


def smtp_sender(settings: Settings) -> Sender:
    def send(message: EmailMessage) -> None:
        implicit_tls = settings.smtp_port == 465
        connect = smtplib.SMTP_SSL if implicit_tls else smtplib.SMTP
        with connect(settings.smtp_host, settings.smtp_port, timeout=20) as smtp:
            if settings.smtp_starttls and not implicit_tls:
                smtp.starttls()
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password or "")
            smtp.send_message(message)

    return send


def log_sender(message: EmailMessage) -> None:
    log.info(
        "alert (SMTP_HOST not set, not emailed)\nTo: %s\nSubject: %s\n\n%s",
        message["To"],
        message["Subject"],
        message.get_content(),
    )


def send_pending(db: Session, limit: int = 200, sender: Sender | None = None) -> AlertResult:
    """Alert up to `limit` active matches that have not been alerted on this channel yet."""
    settings = get_settings()
    channel = CHANNEL_EMAIL
    if sender is None and settings.smtp_host:
        sender = smtp_sender(settings)
    elif sender is None:
        channel, sender = CHANNEL_LOG, log_sender

    rows = db.execute(
        select(Match, Item, Recall, User)
        .join(Item, Match.item_id == Item.id)
        .join(Recall, Match.recall_id == Recall.id)
        .join(User, Item.user_id == User.id)
        .where(
            Match.status == MatchStatus.active,
            User.alert_email.is_(True),
            Recall.source != RecallSource.fda,
            ~exists().where(Alert.match_id == Match.id, Alert.channel == channel),
        )
        .order_by(Match.created_at, Match.id)
        .limit(limit)
    ).all()
    # Build every message first: nothing below touches the ORM rows again.
    work = [
        (user.id, match.id, compose(user, item, recall, match, settings))
        for match, item, recall, user in rows
    ]

    result = AlertResult()
    streak = 0
    for user_id, match_id, message in work:
        claim = db.scalar(
            insert(Alert)
            .values(user_id=user_id, match_id=match_id, channel=channel)
            .on_conflict_do_nothing()
            .returning(Alert.id)
        )
        db.commit()
        if claim is None:  # another worker got there first
            continue
        try:
            sender(message)
        except Exception:
            db.execute(delete(Alert).where(Alert.id == claim))
            db.commit()
            result.failed += 1
            streak += 1
            log.exception("alert failed", extra={"match_id": str(match_id)})
            if streak >= MAX_CONSECUTIVE_FAILURES:
                break
            continue
        streak = 0
        db.execute(update(Alert).where(Alert.id == claim).values(sent_at=func.now()))
        db.commit()
        result.sent += 1

    log.info("alerts finished", extra={"sent": result.sent, "failed": result.failed})
    return result
