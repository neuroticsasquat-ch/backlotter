"""Template rendering — the three strictnesses in `mail/templates.py`, each asserted by the
bad mail it is there to prevent."""

import html
import re
import shutil

import pytest

from upmovies.mail import (
    MailError,
    TemplateRenderError,
    UnknownTemplateError,
    available_templates,
    render,
)
from upmovies.mail.templates import validate_templates

VERIFY_CONTEXT: dict[str, object] = {
    "display_name": "Ada",
    "product_name": "Backlotter",
    "verify_url": "https://app.example.com/verify?token=abc123",
    "expires_in_hours": 24,
}


def _verify(**overrides: object):
    return render(
        "verify",
        {**VERIFY_CONTEXT, **overrides},
        sender="Backlotter <no-reply@example.com>",
        to="ada@example.com",
    )


def test_the_verify_template_renders_both_parts_and_the_envelope_fields():
    envelope = _verify()

    assert envelope.sender == "Backlotter <no-reply@example.com>"
    assert envelope.to == "ada@example.com"
    assert envelope.subject == "Confirm your email address"
    assert "https://app.example.com/verify?token=abc123" in envelope.text
    assert "https://app.example.com/verify?token=abc123" in envelope.html
    assert "Ada" in envelope.text


def test_a_reply_to_lands_on_the_envelope_and_defaults_to_none():
    """NEU-1534 D-1534.3: the reply-to rides on the envelope like `sender`."""
    assert _verify().reply_to is None
    envelope = render(
        "verify",
        VERIFY_CONTEXT,
        sender="Backlotter <no-reply@example.com>",
        to="ada@example.com",
        reply_to="Tom <hello@example.com>",
    )
    assert envelope.reply_to == "Tom <hello@example.com>"


def test_the_text_part_carries_the_link_as_text_not_only_as_a_button():
    """The plain-text part has to stand alone (`types.Envelope`), and a bare `<a>` in the HTML
    is not a link a text client can follow."""
    envelope = _verify()

    assert "<a " not in envelope.text
    assert envelope.text.count("https://app.example.com/verify?token=abc123") >= 1


def test_the_ship_has_exactly_the_templates_it_claims():
    assert available_templates() == (
        "account_deletion",
        "digest",
        "email_change",
        "email_change_notice",
        "launch_notice",
        "reset",
        "set_password",
        "subscription_active",
        "subscription_duplicate",
        "subscription_renewal",
        "subscription_trial_used",
        "subscription_us_only",
        "verify",
    )
    assert validate_templates() == []


def test_the_account_deletion_notice_states_the_date_the_way_back_and_what_to_do_if_not_you():
    """AM-19: both parts carry the date, the `/login` link and the "if this was not you"
    instruction, because the text part has to stand alone."""
    envelope = render(
        "account_deletion",
        {
            "display_name": "Ada",
            "product_name": "Backlotter",
            "purge_date": "Monday, December 14, 2026",
            "login_url": "https://app.example.com/login",
            "subscription_ended": False,
            "refunded": None,
        },
        sender="Backlotter <no-reply@example.com>",
        to="ada@example.com",
    )

    assert envelope.subject == "Your Backlotter account is scheduled for deletion"
    for part in (envelope.text, envelope.html):
        assert "Monday, December 14, 2026" in part
        assert "https://app.example.com/login" in part
        assert "Restore" in part
        assert "If this was not you" in part
        assert "change your password" in part
        assert "subscription" not in part


@pytest.mark.parametrize(
    ("refunded", "says_refunded"), [("$2.67", True), (None, False)], ids=["refunded", "trial"]
)
def test_the_account_deletion_notice_tells_a_subscriber_what_became_of_it(refunded, says_refunded):
    """SB-13: only for an account whose subscription the deletion ended."""
    envelope = render(
        "account_deletion",
        {
            "display_name": "Ada",
            "product_name": "Backlotter",
            "purge_date": "Monday, December 14, 2026",
            "login_url": "https://app.example.com/login",
            "subscription_ended": True,
            "refunded": refunded,
        },
        sender="Backlotter <no-reply@example.com>",
        to="ada@example.com",
    )

    for part in (envelope.text, envelope.html):
        assert "We cancelled your subscription" in part
        assert ("We refunded $2.67" in part) is says_refunded
        assert ("refunded" in part) is says_refunded


# --- the three strictnesses ----------------------------------------------------


def test_a_missing_context_key_raises_rather_than_rendering_a_blank_link():
    """`StrictUndefined`. The whole point of this mail is the link; a context that spells the
    key differently must not produce a mail with nothing in it."""
    context = {k: v for k, v in VERIFY_CONTEXT.items() if k != "verify_url"}
    with pytest.raises(TemplateRenderError, match="verify_url"):
        render("verify", context, sender="a@b.c", to="ada@example.com")


def test_a_render_failure_is_catchable_as_a_mail_error():
    """`MailError` is what this package documents a caller as catching, so the most likely
    template fault must not escape it as a raw `jinja2.UndefinedError`."""
    from jinja2 import UndefinedError

    context = {k: v for k, v in VERIFY_CONTEXT.items() if k != "verify_url"}
    with pytest.raises(MailError) as exc:
        render("verify", context, sender="a@b.c", to="ada@example.com")

    assert isinstance(exc.value.__cause__, UndefinedError)


def test_display_name_is_genuinely_optional_despite_strict_undefined():
    """`{% if display_name %}` reads as optional and is not: `StrictUndefined.__bool__`
    raises. A user with no display name is an ordinary case, not a broken send."""
    context = {k: v for k, v in VERIFY_CONTEXT.items() if k != "display_name"}
    envelope = render("verify", context, sender="a@b.c", to="ada@example.com")

    assert envelope.text.startswith("Hi,")
    assert "https://app.example.com/verify?token=abc123" in envelope.text


def test_an_empty_display_name_greets_without_a_dangling_space():
    envelope = _verify(display_name="")
    assert envelope.text.startswith("Hi,")


def test_the_html_part_escapes_context_and_the_text_part_does_not():
    """Autoescape by extension. Escaping the text part would show the reader `&amp;`; not
    escaping the HTML part would let a display name close a tag."""
    envelope = _verify(display_name="Ada & <b>Lovelace</b>")

    assert "Ada &amp; &lt;b&gt;Lovelace&lt;/b&gt;" in envelope.html
    assert "Ada & <b>Lovelace</b>" in envelope.text


def test_a_multiline_subject_is_collapsed_to_one_header_line():
    """A subject is an SMTP header, and a context value that reaches one is how an injected
    newline would ride in."""
    envelope = _verify()
    assert "\n" not in envelope.subject
    assert "  " not in envelope.subject


def test_an_unknown_template_names_what_is_available():
    with pytest.raises(UnknownTemplateError, match="verify"):
        render("nope", {}, sender="a@b.c", to="ada@example.com")


def test_a_template_that_renders_an_empty_text_body_is_an_error(tmp_path, monkeypatch):
    """Jinja succeeding is not the same as the message being sendable."""
    from upmovies.mail import templates as templates_module

    empty = tmp_path / "hollow"
    empty.mkdir()
    (empty / "subject.txt").write_text("Subject")
    (empty / "body.txt").write_text("{{ nothing_much }}")
    (empty / "body.html").write_text("<p>something</p>")
    monkeypatch.setattr(templates_module._ENV.loader, "searchpath", [str(tmp_path)])
    monkeypatch.setattr(templates_module._ENV, "cache", {})

    with pytest.raises(MailError, match="empty plain-text body"):
        templates_module.render("hollow", {"nothing_much": ""}, sender="a@b.c", to="d@e.f")


def test_validate_templates_reports_an_incomplete_template(tmp_path, monkeypatch):
    """The boot check's real job: the templates are data files nothing in the import graph
    references, so a build that drops them starts perfectly and fails at the first send."""
    from upmovies.mail import templates as templates_module

    half = tmp_path / "halfdone"
    half.mkdir()
    (half / "subject.txt").write_text("Subject")
    for partial in templates_module._PARTIALS:
        (tmp_path / partial).write_text("")
    monkeypatch.setattr(templates_module, "_TEMPLATE_ROOT", tmp_path)

    problems = templates_module.validate_templates()

    assert len(problems) == 1
    assert "halfdone" in problems[0]
    assert "body.txt" in problems[0] and "body.html" in problems[0]


def test_validate_templates_reports_a_missing_partial(tmp_path, monkeypatch):
    """A partial is in no template's directory, so a build could drop it and leave every template
    complete (NEU-3440)."""
    from upmovies.mail import templates as templates_module

    root = tmp_path / "templates"
    shutil.copytree(templates_module._TEMPLATE_ROOT, root)
    (root / "_subscription_summary.html").unlink()
    monkeypatch.setattr(templates_module, "_TEMPLATE_ROOT", root)

    problems = templates_module.validate_templates()

    assert len(problems) == 1
    assert "_subscription_summary.html" in problems[0]


def test_validate_templates_reports_a_missing_template_directory(tmp_path, monkeypatch):
    from upmovies.mail import templates as templates_module

    monkeypatch.setattr(templates_module, "_TEMPLATE_ROOT", tmp_path / "gone")

    assert "does not exist" in templates_module.validate_templates()[0]


# --- the billing mails (NEU-3414) -----------------------------------------------

BILLING_CONTEXT: dict[str, object] = {
    "display_name": "Ada",
    "product_name": "Backlotter",
    "set_password_url": "https://app.example.com/set-password?token=abc123",
    "expires_in_days": 7,
    "login_url": "https://app.example.com/login",
    "forgot_url": "https://app.example.com/forgot",
    "support_url": "https://app.example.com/support",
    "refunded": False,
    "trial_days": 14,
    "plan_name": "Annual",
    "amount": "$40.00",
    "period": "year",
    "trial": True,
    "first_charge_date": "Wednesday, January 13, 2027",
    "first_charge_time": "3:05 PM",
    "settings_url": "https://app.example.com/me/settings",
    "terms_url": "https://app.example.com/terms",
}


@pytest.mark.parametrize(
    ("name", "subject", "says"),
    [
        (
            "set_password",
            "Set a password for your Backlotter account",
            ["https://app.example.com/set-password?token=abc123", "7 days", "/forgot"],
        ),
        (
            "subscription_active",
            "Your Backlotter subscription is active",
            ["https://app.example.com/login", "/forgot"],
        ),
        (
            "subscription_duplicate",
            "You already have a Backlotter subscription",
            ["https://app.example.com/login", "/forgot", "Nothing was charged."],
        ),
        (
            "subscription_trial_used",
            "Your Backlotter account has had its free trial",
            ["https://app.example.com/login", "/forgot", "Nothing was charged."],
        ),
        (
            "subscription_us_only",
            "Backlotter subscriptions are US only",
            ["United States", "Nothing was charged."],
        ),
    ],
)
def test_each_billing_mail_says_the_same_in_both_parts(name, subject, says):
    envelope = render(name, BILLING_CONTEXT, sender="s@example.com", to="ada@example.com")

    assert envelope.subject == subject
    for part in (envelope.text, envelope.html):
        for words in says:
            assert words in part
        assert "Questions? Reply to this email, or see" in part
        assert "https://app.example.com/support" in part


@pytest.mark.parametrize("name", ["subscription_duplicate", "subscription_us_only"])
def test_a_cancelled_purchase_says_when_it_was_refunded(name):
    context = {**BILLING_CONTEXT, "refunded": True}
    envelope = render(name, context, sender="s@example.com", to="ada@example.com")

    for part in (envelope.text, envelope.html):
        assert "We refunded what it charged." in part
        assert "Nothing was charged" not in part


# --- the second trial (NEU-3442) -------------------------------------------------


def test_the_trial_used_mail_says_what_happened_and_how_to_subscribe_in_both_parts():
    """The approved wording, whole in the text part and each sentence in the HTML one."""
    sign_in = "https://app.example.com/login?next=%2Fsubscribe"
    envelope = render(
        "subscription_trial_used",
        {**BILLING_CONTEXT, "login_url": sign_in},
        sender="s@example.com",
        to="ada@example.com",
    )

    assert envelope.text.strip() == (
        "Hi Ada,\n\n"
        "We cancelled the Backlotter subscription you just bought. Nothing was charged.\n\n"
        "It started with a 14-day free trial, and your account has already had one. "
        "Each account gets one trial.\n\n"
        "You can still subscribe. Sign in first, then choose a plan. "
        "You are charged when you subscribe:\n\n"
        f"{sign_in}\n\n"
        "If you do not know the password, set a new one here:\n\n"
        "https://app.example.com/forgot\n\n"
        "Questions? Reply to this email, or see https://app.example.com/support.\n\n"
        "— Backlotter"
    )
    said = _words(envelope.html)
    for sentence in (
        "We cancelled the Backlotter subscription you just bought. Nothing was charged.",
        "It started with a 14-day free trial, and your account has already had one.",
        "Each account gets one trial.",
        "You can still subscribe. Sign in first, then choose a plan.",
        "You are charged when you subscribe",
        "If you do not know the password, set a new one here:",
    ):
        assert sentence in said
    assert f'<a href="{sign_in}"' in envelope.html


# --- the purchase confirmation (NEU-3440) ---------------------------------------

TRIAL_LINE = (
    "Free trial: your first charge is on Wednesday, January 13, 2027. Cancel before 3:05 PM "
    "Eastern time that day and you are charged nothing."
)
CHARGED_LINE = (
    "First charge: we charged your card when you subscribed. The next charge is on "
    "Thursday, December 30, 2027."
)


def _words(part: str) -> str:
    """What a reader sees of a part, on one line, so both parts can be held to one wording."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", part)).split())


@pytest.mark.parametrize("trial", [True, False], ids=["trial", "charged"])
@pytest.mark.parametrize("name", ["set_password", "subscription_active"])
def test_a_purchase_is_confirmed_in_both_parts(name, trial):
    """The approved wording, whole and in order: US auto-renewal law asks for each line."""
    context = dict(BILLING_CONTEXT)
    if not trial:
        del context["first_charge_date"], context["first_charge_time"]
        context |= {"trial": False, "next_charge_date": "Thursday, December 30, 2027"}
    envelope = render(name, context, sender="s@example.com", to="ada@example.com")

    lines = [
        "Your subscription",
        "",
        "Plan: Annual, $40.00 a year, plus any sales tax.",
        TRIAL_LINE if trial else CHARGED_LINE,
        "Renewal: your subscription renews automatically. Every year we charge your card for the "
        "next year, until you cancel.",
        "To cancel: open Settings and choose Manage subscription: "
        "https://app.example.com/me/settings",
        "If you cannot sign in, reply to this email and we will cancel it for you.",
        "Terms: https://app.example.com/terms",
    ]
    assert "\n\n" + "\n".join(lines) + "\n\nQuestions? Reply to this email" in envelope.text
    assert " ".join(filter(None, lines)) + " Questions? Reply to this email" in _words(
        envelope.html
    )
    for link in ("https://app.example.com/me/settings", "https://app.example.com/terms"):
        assert f'<a href="{link}"' in envelope.html
    for part in (envelope.text, envelope.html):
        assert ("Free trial" in part) is trial
        assert ("we charged your card" in part) is not trial


# --- the launch notice (NEU-3407) -------------------------------------------------


@pytest.mark.parametrize(("name", "greeting"), [("Ada", "Hi Ada,"), (None, "Hi,")])
def test_the_launch_notice_links_subscribe_and_the_remove_link_in_both_parts(name, greeting):
    """A visitor on the waitlist gave an address and no name."""
    envelope = render(
        "launch_notice",
        {
            "display_name": name,
            "product_name": "Backlotter",
            "subscribe_url": "https://app.example.com/subscribe",
            "remove_url": "https://api.example.com/waitlist/remove/abc123",
        },
        sender="s@example.com",
        to="ada@example.com",
    )

    assert envelope.subject == "Backlotter subscriptions are open"
    for part in (envelope.text, envelope.html):
        assert greeting in part
        assert "https://app.example.com/subscribe" in part
        assert "https://api.example.com/waitlist/remove/abc123" in part
