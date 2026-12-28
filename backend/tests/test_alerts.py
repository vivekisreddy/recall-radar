"""Alert emails: who gets one, never twice, and the log fallback. Mail goes to a fake sender or the
log, so no network is needed (see conftest.py)."""

import logging

import pytest
from sqlalchemy import select
from test_api import seed

from recall_radar import alerts
from recall_radar.alerts import compose, send_pending, smtp_sender
from recall_radar.config import Settings, get_settings
from recall_radar.models import Alert, Item, Match, MatchStatus, Recall, RecallSource, User
from recall_radar.workers import tasks


@pytest.fixture
def recalls(db):
    seed(db)
    return {r.source: r for r in db.scalars(select(Recall))}


@pytest.fixture
def outbox():
    """A sender that keeps what it was asked to send."""

    class Outbox(list):
        def __call__(self, message):
            self.append(message)

    return Outbox()


def add_match(db, recall, email="ada@example.com", **fields):
    user = db.scalars(select(User).where(User.email == email)).one_or_none()
    if user is None:
        user = User(email=email, alert_email=fields.pop("alert_email", True))
        db.add(user)
        db.flush()
    item = Item(user_id=user.id, brand="Acme", model_number="XJ-200 B", model_norm="XJ200B")
    db.add(item)
    db.flush()
    match = Match(
        item_id=item.id,
        recall_id=recall.id,
        confidence=0.9,
        reasons={"signals": ["model_number"]},
        **fields,
    )
    db.add(match)
    db.commit()
    return match


def stored_alerts(db):
    db.expire_all()
    return db.scalars(select(Alert)).all()


def test_each_new_match_is_emailed_once_to_its_owner(db, recalls, outbox):
    cpsc = recalls[RecallSource.cpsc]
    mine = add_match(db, cpsc)
    add_match(db, recalls[RecallSource.nhtsa], email="bob@example.com")

    result = send_pending(db, sender=outbox)
    assert (result.sent, result.failed) == (2, 0)
    assert sorted(m["To"] for m in outbox) == ["ada@example.com", "bob@example.com"]
    message = next(m for m in outbox if m["To"] == "ada@example.com")
    assert " ".join(cpsc.title.split()) in message["Subject"]
    assert f"/recalls/{cpsc.id}" in message.get_content()

    rows = stored_alerts(db)
    assert {a.match_id for a in rows} >= {mine.id}
    assert all(a.channel == "email" and a.sent_at is not None for a in rows)

    assert send_pending(db, sender=outbox).sent == 0  # a second run alerts nobody again
    assert len(outbox) == 2


def test_a_match_that_arrives_later_is_alerted_on_the_next_run(db, recalls, outbox):
    add_match(db, recalls[RecallSource.cpsc])
    send_pending(db, sender=outbox)
    add_match(db, recalls[RecallSource.nhtsa])
    assert send_pending(db, sender=outbox).sent == 1
    assert len(outbox) == 2


def test_only_active_non_fda_matches_of_users_who_want_email_are_alerted(db, recalls, outbox):
    cpsc = recalls[RecallSource.cpsc]
    add_match(db, cpsc, email="dismissed@example.com", status=MatchStatus.dismissed)
    add_match(db, cpsc, email="resolved@example.com", status=MatchStatus.resolved)
    add_match(db, recalls[RecallSource.fda], email="fda@example.com")
    add_match(db, cpsc, email="optout@example.com", alert_email=False)
    add_match(db, cpsc, email="wanted@example.com")

    assert send_pending(db, sender=outbox).sent == 1
    assert [m["To"] for m in outbox] == ["wanted@example.com"]


def test_an_existing_alert_row_blocks_a_second_send(db, recalls, outbox):
    match = add_match(db, recalls[RecallSource.cpsc])
    user_id = db.scalars(select(Item.user_id)).one()
    db.add(Alert(user_id=user_id, match_id=match.id, channel="email"))  # another worker's claim
    db.commit()
    assert send_pending(db, sender=outbox).sent == 0
    assert outbox == []


def test_a_failed_send_is_forgotten_so_the_next_run_retries_it(db, recalls, outbox):
    add_match(db, recalls[RecallSource.cpsc])

    def down(message):
        raise ConnectionRefusedError("mail server is down")

    result = send_pending(db, sender=down)
    assert (result.sent, result.failed) == (0, 1)
    assert stored_alerts(db) == []

    assert send_pending(db, sender=outbox).sent == 1


def test_a_run_gives_up_after_several_failures_in_a_row(db, recalls):
    for n in range(alerts.MAX_CONSECUTIVE_FAILURES + 2):
        add_match(db, recalls[RecallSource.cpsc], email=f"user{n}@example.com")
    tried = []

    def down(message):
        tried.append(message["To"])
        raise ConnectionRefusedError("mail server is down")

    result = send_pending(db, sender=down)
    assert result.failed == len(tried) == alerts.MAX_CONSECUTIVE_FAILURES
    assert stored_alerts(db) == []


def test_without_smtp_settings_alerts_go_to_the_log_once(db, recalls, caplog, outbox):
    add_match(db, recalls[RecallSource.cpsc])
    caplog.set_level(logging.INFO, logger="recall_radar.alerts")

    assert send_pending(db).sent == 1
    assert "ada@example.com" in caplog.text
    assert " ".join(recalls[RecallSource.cpsc].title.split()) in caplog.text
    (row,) = stored_alerts(db)
    assert (row.channel, row.sent_at is not None) == ("log", True)

    assert send_pending(db).sent == 0
    # Logging is not delivery: once mail is configured the match still gets its email.
    assert send_pending(db, sender=outbox).sent == 1
    assert sorted(a.channel for a in stored_alerts(db)) == ["email", "log"]


def test_with_smtp_settings_the_smtp_sender_is_used(db, recalls, outbox, monkeypatch):
    add_match(db, recalls[RecallSource.cpsc])
    monkeypatch.setattr(get_settings(), "smtp_host", "mail.test")
    monkeypatch.setattr(alerts, "smtp_sender", lambda settings: outbox)
    assert send_pending(db).sent == 1
    assert len(outbox) == 1
    assert [a.channel for a in stored_alerts(db)] == ["email"]


def test_smtp_sender_upgrades_to_tls_and_logs_in(monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def starttls(self):
            calls.append("starttls")

        def login(self, user, password):
            calls.append(("login", user, password))

        def send_message(self, message):
            calls.append(("send", message["To"]))

    monkeypatch.setattr(alerts.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(alerts.smtplib, "SMTP_SSL", FakeSMTP)
    message = compose_for_test()

    smtp_sender(Settings(smtp_host="mail.test", smtp_user="u", smtp_password="p"))(message)
    assert calls == [
        ("connect", "mail.test", 587),
        "starttls",
        ("login", "u", "p"),
        ("send", "ada@example.com"),
    ]

    calls.clear()
    local = Settings(smtp_host="localhost", smtp_port=1025, smtp_starttls=False, smtp_user=None)
    smtp_sender(local)(message)
    assert calls == [("connect", "localhost", 1025), ("send", "ada@example.com")]

    calls.clear()
    tls = Settings(smtp_host="mail.test", smtp_port=465, smtp_user=None, smtp_password=None)
    smtp_sender(tls)(message)
    assert calls == [("connect", "mail.test", 465), ("send", "ada@example.com")]


def compose_for_test():
    recall = Recall(
        source=RecallSource.cpsc, source_id="1", title="Space heaters\r\nBcc: spy@example.com"
    )
    item = Item(brand="Acme", model_number="XJ-200 B")
    match = Match(confidence=0.9, reasons={"signals": ["model_number", "upc"]})
    return compose(User(email="ada@example.com"), item, recall, match, get_settings())


def test_the_email_names_the_item_and_cannot_be_used_to_inject_headers():
    message = compose_for_test()
    assert "\n" not in message["Subject"]
    assert message["Bcc"] is None
    body = message.get_content()
    assert "your Acme XJ-200 B" in body
    assert "the same model number and the same UPC" in body
    assert "90% sure" in body


def test_send_alerts_task_reports_what_it_did(db, recalls):
    add_match(db, recalls[RecallSource.cpsc])
    assert tasks.send_alerts() == {"sent": 1, "failed": 0}
    assert tasks.send_alerts() == {"sent": 0, "failed": 0}
