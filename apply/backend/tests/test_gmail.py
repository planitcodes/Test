from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from sqlalchemy import select

from apply_app import gmail
from apply_app.models import Application, EmailRecord, SubmitState, utcnow
from apply_app.queue import PermanentError
from apply_app.settings_store import get_value
from mock_portals.app import deliver


@pytest.fixture
def connected(s):
    gmail.set_client(s, "x.apps.googleusercontent.com", "secret")
    q = parse_qs(urlsplit(gmail.authorization_url(s, "http://127.0.0.1:8085/gmail/callback")).query)
    assert q["scope"] == [gmail.SCOPE] and q["code_challenge_method"] == ["S256"]
    assert gmail.complete_authorization(s, "good", q["state"][0]) == "candidate@example.com"
    s.commit()


def test_oauth_rejects_a_forged_state(s):
    gmail.set_client(s, "x.apps.googleusercontent.com", "secret")
    gmail.authorization_url(s, "http://127.0.0.1:8085/gmail/callback")
    with pytest.raises(PermanentError):
        gmail.complete_authorization(s, "good", "forged")


@pytest.mark.parametrize(
    "subject,text,want",
    [
        ("Thank you for applying to Acme", "We received your application.", "confirmation"),
        (
            "Your application",
            "Thank you for applying. Unfortunately, we have decided to move forward with other candidates.",
            "rejection",
        ),
        ("Next steps", "We would like to invite you to an interview with the team.", "interview"),
        ("Schedule your phone screen", "Please schedule a call with our recruiter.", "interview"),
        ("Offer", "We are pleased to offer you the role.", "offer"),
        ("Verify your email", "Confirm your email to continue", "verification"),
        ("Weekly newsletter", "Ten markets to watch", "other"),
    ],
)
def test_classify(subject, text, want):
    assert gmail.classify(subject, text) == want


def mail(sender, text, links=(), subject="Verify your account"):
    return gmail.Mail("1", sender, subject, utcnow(), text, list(links))


def test_verification_link_must_return_to_the_portal():
    host = "acme.wd5.myworkdayjobs.com"
    good = f"https://{host}/acme/activate/abc"
    assert (
        gmail.pick_verification(
            mail("Acme <acme@myworkday.com>", "Acme: verify your account", [good]), host, "Acme"
        ).link
        == good
    )
    for bad in (
        mail("x@evil.example", "Acme: verify your account", [good]),
        mail("acme@myworkday.com", "Acme: verify your account", ["https://evil.example/verify"]),
        mail("other@myworkday.com", "Other Co: verify your account", [good]),
        mail("acme@notmyworkday.com", "Acme verify your account", [good]),
    ):
        v = gmail.pick_verification(bad, host, "Acme")
        assert v is None or not v.link


@pytest.mark.parametrize(
    "text,code",
    [
        ("Your verification code is 482913.", "482913"),
        ("Security code: AB12CD34", "AB12CD34"),
        ("Verify your account. Code of conduct attached", None),
    ],
)
def test_codes(text, code):
    v = gmail.pick_verification(mail("no-reply@acme.com", text), "careers.acme.com", "Acme")
    assert (v.code if v else None) == code


def sent(s, make_job, path, company, title) -> Application:
    a = s.get(Application, make_job(path, company=company, title=title, status="submitted"))
    a.submit_state, a.submitted_at, a.submit_started_at = SubmitState.CONFIRMED, utcnow(), utcnow()
    s.commit()
    return a


def test_sync_updates_the_right_application(s, connected, make_job):
    a = sent(s, make_job, "/a", "Northwind Capital", "Growth Associate")
    b = sent(s, make_job, "/b", "Contoso Partners", "Credit Associate")
    c = sent(s, make_job, "/c", "Contoso Partners", "Buyout Associate")
    deliver(
        "talent@northwind.example",
        "Interview invitation",
        "Northwind Capital would like to invite you to an interview.",
    )
    deliver(
        "jobs@contoso.example",
        "Your application",
        "Contoso Partners: unfortunately we will not be progressing your application for Credit Associate.",
    )
    deliver("jobs@contoso.example", "Update", "Contoso Partners: unfortunately you were not selected.")
    deliver("shop@store.example", "Your order", "Thank you for your interest. Application of the coupon failed.")
    assert gmail.sync(s) == {"interview": 1, "rejection": 1}
    assert (a.status, b.status, c.status) == ("interview", "rejected", "submitted")
    assert len(list(s.scalars(select(EmailRecord)))) == 2
    assert gmail.sync(s) == {}


def test_email_settles_an_unconfirmed_submission(s, connected, make_job):
    a = sent(s, make_job, "/a", "Northwind Capital", "Growth Associate")
    a.status, a.submit_state, a.submit_started_at, a.submitted_at = (
        "manual_intervention_required",
        SubmitState.SUBMITTING,
        utcnow() - timedelta(minutes=1),
        None,
    )
    s.commit()
    assert not gmail.confirmation_received(s, a)
    deliver("no-reply@northwind.example", "Thank you for applying", "Northwind Capital received your application.")
    assert gmail.confirmation_received(s, a)
    gmail.sync(s)
    assert (a.status, a.submit_state) == ("submitted", "confirmed")


def test_revoked_access_is_reported(s, connected, portal):
    gmail._save_token(s, {"access_token": "old", "expires_in": -100}, "1//mock-refresh")
    portal.flags["google_revoked"] = True
    with pytest.raises(gmail.NotConnected):
        gmail.sync(s)
    assert "Reconnect" in get_value(s, "gmail")["error"]


def test_disconnect_revokes_and_forgets(s, connected, portal):
    gmail.disconnect(s)
    assert portal.flags["google_revoke_called"] and not gmail.is_connected(s)
    with pytest.raises(gmail.NotConnected):
        gmail.Gmail(s)._access()
