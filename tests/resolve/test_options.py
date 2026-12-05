import logging
from types import SimpleNamespace

import pytest

from oshiya.resolve.metadata import FeatureMetadata
from oshiya.resolve.options import builtin_env, install_env, option_env, option_env_name


@pytest.mark.parametrize(
    ("option", "variable"),
    [
        ("version", "VERSION"),
        ("install-tools", "INSTALL_TOOLS"),
        ("1st.opt", "_ST_OPT"),
        ("_x", "_X"),
    ],
)
def test_option_names_become_variable_names(option: str, variable: str) -> None:
    """
    Preconditions:
    - An option name in the given spelling.
    Steps:
    1. Convert it to a variable name.
    Post Conditions:
    - The name is upper case, non-word characters are "_", and leading digits and
      underscores collapse to one "_".
    """
    # Arrange: the parameters are the input.

    # Act
    result = option_env_name(option)

    # Assert
    assert result == variable


def test_user_options_override_defaults_and_booleans_are_lower_case_text() -> None:
    """
    Preconditions:
    - A feature declares a string default, a boolean default and an option with none.
    - The user overrides the string and sets the boolean to false.
    Steps:
    1. Compute the install environment for the options.
    Post Conditions:
    - Values are the user's over the defaults, booleans are "false"/"true", and the
      option with no default and no value is absent.
    """
    # Arrange
    metadata = FeatureMetadata.model_validate(
        {
            "options": {
                "version": {"type": "string", "default": "latest"},
                "flag": {"type": "boolean", "default": True},
                "bare": {"type": "string"},
            }
        }
    )

    # Act
    env = option_env(metadata, {"version": "1.2", "flag": False}, "feat")

    # Assert
    assert env == {"VERSION": "1.2", "FLAG": "false"}


def test_builtin_env_names_the_remote_and_container_users() -> None:
    """
    Preconditions:
    - A remote user "dev" and a container user "root".
    Steps:
    1. Compute the built-in variables.
    Post Conditions:
    - Only the two user names are set; the home directories are looked up at install time.
    """
    # Arrange: inputs are passed directly.

    # Act
    env = builtin_env("dev", "root")

    # Assert
    assert env == {"_REMOTE_USER": "dev", "_CONTAINER_USER": "root"}


def test_non_ascii_letters_become_underscores_in_variable_names() -> None:
    """
    Preconditions:
    - An option name containing a non-ASCII letter.
    Steps:
    1. Convert it to a variable name.
    Post Conditions:
    - The letter becomes "_", so the name is a valid POSIX variable name.
    """
    # Arrange: the option name below is the input.

    # Act
    result = option_env_name("vérsion")

    # Assert
    assert result == "V_RSION"


def test_builtins_win_over_colliding_options_and_a_warning_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """
    Preconditions:
    - A feature with an option named "_remote_user" set to "evil".
    - Built-in variables _REMOTE_USER=vscode.
    Steps:
    1. Compute the install environment.
    Post Conditions:
    - _REMOTE_USER is "vscode" and a warning names the feature and the variable.
    """
    # Arrange
    feature = SimpleNamespace(
        metadata=FeatureMetadata.model_validate({}),
        options={"_remote_user": "evil"},
        fetched=SimpleNamespace(ref=SimpleNamespace(raw="ghcr.io/a/b/c:1")),
    )

    # Act
    with caplog.at_level(logging.WARNING):
        env = install_env(feature, {"_REMOTE_USER": "vscode"})  # type: ignore[arg-type]

    # Assert
    assert env["_REMOTE_USER"] == "vscode"
    assert "ghcr.io/a/b/c:1" in caplog.text
    assert "_REMOTE_USER" in caplog.text
