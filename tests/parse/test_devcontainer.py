import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError

from oshiya.parse import DevContainerConfig, parse_devcontainer
from oshiya.parse import parse_devcontainer_text as parse_text

FIXTURES = Path(__file__).parent / "fixtures"


def test_parse_devcontainer_reads_all_supported_keys() -> None:
    """
    Preconditions:
    - A JSONC fixture file sets image, features (with options), remoteUser,
      containerUser and overrideFeatureInstallOrder, using comments and trailing commas.
    Steps:
    1. Parse the fixture file with parse_devcontainer.
    Post Conditions:
    - The config holds the image, both features with their options, both users and
      the install order override.
    """
    # Arrange
    path = FIXTURES / "full.jsonc"

    # Act
    config = parse_devcontainer(path)

    # Assert
    assert config == DevContainerConfig(
        image="mcr.microsoft.com/devcontainers/base:debian",
        features={
            "ghcr.io/devcontainers/features/node:1": {"version": "lts", "installYarn": False},
            "ghcr.io/devcontainers/features/git:1": {},
        },
        overrideFeatureInstallOrder=["ghcr.io/devcontainers/features/git:1"],
        remoteUser="vscode",
        containerUser="root",
    )


def test_parse_devcontainer_text_defaults_optional_keys() -> None:
    """
    Preconditions:
    - A document sets only image.
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - features is empty and override_feature_install_order is None.
    """
    # Arrange
    text = '{"image": "debian:trixie"}'

    # Act
    config = parse_text(text)

    # Assert
    assert config.image == "debian:trixie"
    assert config.features == {}
    assert config.override_feature_install_order is None


@pytest.mark.parametrize("key", ["name", "remoteEnv", "postCreateCommand", "build"])
def test_parse_devcontainer_text_rejects_unsupported_top_level_key(key: str) -> None:
    """
    Preconditions:
    - A document sets image plus a top-level key oshiya does not support.
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - ValidationError is raised, naming the unsupported key.
    """
    # Arrange
    text = f'{{"image": "debian:trixie", "{key}": "x"}}'

    # Act / Assert
    with pytest.raises(ValidationError, match=rf"{key}\n\s+Extra inputs are not permitted"):
        parse_text(text)


def test_parse_devcontainer_text_requires_image() -> None:
    """
    Preconditions:
    - A document sets features but no image.
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - ValidationError is raised, naming the image key.
    """
    # Arrange
    text = '{"features": {}}'

    # Act / Assert
    with pytest.raises(ValidationError, match=r"image\n\s+Field required"):
        parse_text(text)


def test_parse_devcontainer_text_names_feature_with_bad_option() -> None:
    """
    Preconditions:
    - A document has a feature whose option value is a list, which is neither
      a string nor a boolean.
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - ValidationError is raised, naming the feature ref and the option.
    """
    # Arrange
    text = '{"image": "debian:trixie", "features": {"ghcr.io/a/b:1": {"version": []}}}'

    # Act / Assert
    with pytest.raises(
        ValidationError, match=re.escape("features.`ghcr.io/a/b:1`") + r"[\s\S]*option 'version'"
    ):
        parse_text(text)


def test_parse_devcontainer_text_rejects_invalid_json() -> None:
    """
    Preconditions:
    - A document is not valid JSONC (missing value after a key).
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - json.JSONDecodeError is raised.
    """
    # Arrange
    text = '{"image": }'

    # Act / Assert
    with pytest.raises(json.JSONDecodeError):
        parse_text(text)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("1", "1"), ("0", "0"), ("2", "2"), ("1.5", "1.5"), ("1.0", "1"), ("true", True)],
)
def test_parse_devcontainer_text_stringifies_numeric_option_values(
    raw: str, expected: str | bool
) -> None:
    """
    Preconditions:
    - A document has a feature whose option is set to a raw JSON value: a number
      or a real boolean.
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - Numbers are their string form (integers without ".0") and a real boolean
      stays a boolean, never a boolean made from a number.
    """
    # Arrange
    text = f'{{"image": "debian:trixie", "features": {{"ghcr.io/a/b/c:1": {{"version": {raw}}}}}}}'

    # Act
    config = parse_text(text)

    # Assert
    value = config.features["ghcr.io/a/b/c:1"]["version"]
    assert value == expected
    assert type(value) is type(expected)


def test_parse_devcontainer_text_keeps_the_string_true_as_a_string() -> None:
    """
    Preconditions:
    - A document has a feature whose option is the JSON string "true".
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - The value is the string "true", not a boolean.
    """
    # Arrange
    text = '{"image": "debian:trixie", "features": {"ghcr.io/a/b/c:1": {"flag": "true"}}}'

    # Act
    config = parse_text(text)

    # Assert
    assert config.features["ghcr.io/a/b/c:1"]["flag"] == "true"
    assert isinstance(config.features["ghcr.io/a/b/c:1"]["flag"], str)


@pytest.mark.parametrize("raw", ["null", "[1]", '{"a": 1}'])
def test_parse_devcontainer_text_rejects_non_scalar_option_values(raw: str) -> None:
    """
    Preconditions:
    - A document has a feature whose option is null, a list or an object.
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - ValidationError is raised, naming the option.
    """
    # Arrange
    text = f'{{"image": "debian:trixie", "features": {{"ghcr.io/a/b/c:1": {{"myopt": {raw}}}}}}}'

    # Act / Assert
    with pytest.raises(ValidationError, match="option 'myopt'"):
        parse_text(text)


def test_parse_devcontainer_text_explains_deprecated_string_feature_value() -> None:
    """
    Preconditions:
    - A document gives a feature a bare string value (the deprecated shorthand).
    Steps:
    1. Parse the document with parse_devcontainer_text.
    Post Conditions:
    - ValidationError is raised, naming the feature, saying the string form is
      deprecated and suggesting a version options object.
    """
    # Arrange
    text = '{"image": "debian:trixie", "features": {"ghcr.io/a/b/c": "1.2"}}'

    # Act / Assert
    with pytest.raises(ValidationError) as error:
        parse_text(text)
    message = str(error.value)
    assert "'ghcr.io/a/b/c'" in message
    assert "deprecated" in message
    assert "{\"version\": '1.2'}" in message
