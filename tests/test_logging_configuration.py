import importlib
import logging
import re
from collections.abc import Iterator

import pytest

from oshiya.logging import logging_configuration

# Matches setup_logger's format: "<time> [<name>][<level>] <message>".
LOG_LINE_RE = re.compile(r"\[(?P<name>[^\]]+)\]\[(?P<level>[^\]]+)\] (?P<message>.*)")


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


@pytest.mark.usefixtures("restore_logging")
@pytest.mark.parametrize(
    ("root_level", "logger_name", "expected"),
    [
        (logging.INFO, "oras.logger", []),
        (logging.DEBUG, "oras.logger", [("oras.logger", "DEBUG", "token needed")]),
        (logging.INFO, "oras", []),
        (logging.INFO, "orasx", [("orasx", "ERROR", "token needed")]),
        (logging.INFO, "oshiya.cli", [("oshiya.cli", "ERROR", "token needed")]),
    ],
)
def test_setup_logger_demotes_oras_records_to_debug(
    capsys: pytest.CaptureFixture[str], root_level: int, logger_name: str, expected: list
) -> None:
    """
    Preconditions:
    - The root logger's state is saved so it can be restored after the test.
    - setup_logger() has been called, then the root level is set to INFO or DEBUG.
    Steps:
    1. Log an ERROR from a logger that is or is not under "oras".
    Post Conditions:
    - Records from "oras" and its children are hidden at INFO and shown as DEBUG
      at DEBUG.
    - Records from other loggers (including names that merely start with "oras")
      are shown at their own level.
    """
    # Arrange
    logging_configuration.setup_logger()
    logging.getLogger().setLevel(root_level)
    capsys.readouterr()

    # Act
    logging.getLogger(logger_name).error("token needed")

    # Assert
    shown = [
        (m["name"].strip(), m["level"].strip(), m["message"])
        for m in LOG_LINE_RE.finditer(capsys.readouterr().out)
    ]
    assert shown == expected
