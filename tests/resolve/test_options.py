import pytest

from oshiya.resolve.metadata import FeatureMetadata
from oshiya.resolve.options import builtin_env, option_env, option_env_name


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


def test_builtin_env_derives_home_directories_from_the_users() -> None:
    """
    Preconditions:
    - A remote user "dev" and the default container user.
    Steps:
    1. Compute the built-in variables.
    Post Conditions:
    - Homes are /home/dev and /root.
    """
    # Arrange: inputs are passed directly.

    # Act
    env = builtin_env(remote_user="dev")

    # Assert
    assert env == {
        "_REMOTE_USER": "dev",
        "_REMOTE_USER_HOME": "/home/dev",
        "_CONTAINER_USER": "root",
        "_CONTAINER_USER_HOME": "/root",
    }
