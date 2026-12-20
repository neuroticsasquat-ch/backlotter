"""The images job's start-up guard (NEU-3106, spec §6.2): the endpoint and both keys, or it does
not start."""

import pytest
from pydantic import SecretStr

from upmovies.config import get_settings
from upmovies.ingest.images import validate_images_configuration

COMPLETE = {
    "images_s3_endpoint": "https://account.r2.cloudflarestorage.com",
    "images_access_key_id": SecretStr("access"),
    "images_secret_access_key": SecretStr("secret"),
}


def _settings(**overrides):
    return get_settings().model_copy(update={**COMPLETE, **overrides})


def test_a_complete_configuration_passes():
    validate_images_configuration(_settings())


def test_every_missing_credential_is_named_at_once():
    settings = _settings(
        images_s3_endpoint=None, images_access_key_id=None, images_secret_access_key=None
    )

    with pytest.raises(ValueError) as raised:
        validate_images_configuration(settings)

    message = str(raised.value)
    assert "IMAGES_S3_ENDPOINT" in message
    assert "IMAGES_ACCESS_KEY_ID" in message
    assert "IMAGES_SECRET_ACCESS_KEY" in message


@pytest.mark.parametrize(
    "unset",
    [
        {"images_s3_endpoint": ""},
        {"images_access_key_id": SecretStr("")},
        {"images_secret_access_key": SecretStr("")},
    ],
)
def test_an_empty_value_counts_as_unset(unset):
    """Compose passes an unconfigured setting as `""`, not as an absent variable."""
    with pytest.raises(ValueError):
        validate_images_configuration(_settings(**unset))
