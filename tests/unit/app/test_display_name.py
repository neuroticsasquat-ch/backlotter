"""The one display-name type both routes that set a name validate through (NEU-2597, AM-4), and
the name a buyer's new account gets, which no route validates (NEU-3414)."""

import pytest
from pydantic import BaseModel, TypeAdapter, ValidationError

from upmovies.app.dto import DisplayName, DisplayNameChangeRequest, SignupRequest
from upmovies.app.services.account_service import buyer_display_name

_SIGNUP = {
    "email": "a@example.com",
    "password": "hunter2hunter2",
    "turnstile_token": "t",
}
_RENAME = {"current_password": "hunter2hunter2"}

_MODELS: list[tuple[type[BaseModel], dict[str, str]]] = [
    (SignupRequest, _SIGNUP),
    (DisplayNameChangeRequest, _RENAME),
]


@pytest.mark.parametrize(("model", "rest"), _MODELS)
@pytest.mark.parametrize("bad", ["", "x" * 101, "two\nlines", "tab\there", "del\x7f"])
def test_both_models_refuse_the_same_names(model, rest, bad):
    with pytest.raises(ValidationError):
        model(**rest, display_name=bad)


@pytest.mark.parametrize(("model", "rest"), _MODELS)
@pytest.mark.parametrize("good", ["x", "x" * 100, "Zoë O'Brien-Smith 🎬"])
def test_both_models_accept_the_same_names(model, rest, good):
    assert model(**rest, display_name=good).display_name == good


def test_both_models_carry_the_one_constraint():
    """The field definitions are equal, not merely equivalent on the cases above: a bound
    changed on one and not the other fails here."""
    signup = SignupRequest.model_fields["display_name"]
    rename = DisplayNameChangeRequest.model_fields["display_name"]
    assert signup.annotation is rename.annotation
    assert signup.metadata == rename.metadata


@pytest.mark.parametrize(
    ("given", "name"),
    [
        ("Ada Lovelace", "Ada Lovelace"),
        ("  Ada\n\tLovelace\x7f ", "Ada Lovelace"),
        ("x" * 101, "x" * 100),
        (None, "ada"),
        ("", "ada"),
        (" \x00\n", "ada"),
    ],
)
def test_a_buyers_name_is_made_to_fit_the_type(given, name):
    made = buyer_display_name(given, email="ada@example.com")

    assert made == name
    TypeAdapter(DisplayName).validate_python(made)
