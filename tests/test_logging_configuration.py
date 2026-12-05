import importlib
import logging
from collections.abc import Iterator

import pytest

from oshiya.logging import logging_configuration


@pytest.fixture
def reload_config(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Reload the module after the test so LOG_LEVEL reflects the real environment."""
    yield
    monkeypatch.undo()
    importlib.reload(logging_configuration)


@pytest.mark.usefixtures("reload_config")
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("debug", "DEBUG"),
        ("DEBUG", "DEBUG"),
        (" info ", "INFO"),
        ("10", 10),
        ("", "INFO"),
        ("   ", "INFO"),
    ],
)
def test_log_level_parsing(monkeypatch: pytest.MonkeyPatch, raw: str, expected: int | str) -> None:
    """
    Preconditions:
    - Environment variable LOG_LEVEL is set to the raw value (a level name in any
      case, a number, surrounding spaces, or empty/blank).
    Steps:
    1. Reload the logging configuration module so it reads LOG_LEVEL.
    Post Conditions:
    - LOG_LEVEL is the upper-case level name, the numeric level as an int, or
      "INFO" when the raw value is empty or blank.
    """
    # Arrange
    monkeypatch.setenv("LOG_LEVEL", raw)

    # Act
    importlib.reload(logging_configuration)

    # Assert
    assert expected == logging_configuration.LOG_LEVEL


@pytest.mark.usefixtures("reload_config")
def test_log_level_defaults_to_info_when_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Preconditions:
    - Environment variable LOG_LEVEL is not set.
    Steps:
    1. Reload the logging configuration module so it reads LOG_LEVEL.
    Post Conditions:
    - LOG_LEVEL is "INFO".
    """
    # Arrange
    monkeypatch.delenv("LOG_LEVEL", raising=False)

    # Act
    importlib.reload(logging_configuration)

    # Assert
    assert logging_configuration.LOG_LEVEL == "INFO"


@pytest.mark.usefixtures("restore_logging")
def test_setup_logger_removes_all_existing_handlers() -> None:
    """
    Preconditions:
    - The root logger has three extra handlers attached.
    - A library logger has three handlers attached.
    Steps:
    1. Call setup_logger().
    Post Conditions:
    - The root logger has exactly one handler: a StreamHandler.
    - The library logger has no handlers and propagates to the root logger.
    """
    # Arrange
    root = logging.getLogger()
    lib = logging.getLogger("oshiya.tests.somelib")
    for _ in range(3):
        root.addHandler(logging.NullHandler())
        lib.addHandler(logging.NullHandler())

    # Act
    logging_configuration.setup_logger()

    # Assert
    assert [type(h) for h in root.handlers] == [logging.StreamHandler]
    assert lib.handlers == []
    assert lib.propagate is True
