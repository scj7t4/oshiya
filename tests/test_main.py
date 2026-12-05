from pathlib import Path

import pytest

from oshiya.__main__ import main


@pytest.mark.usefixtures("restore_logging")
def test_main_runs_command_and_returns_its_exit_code(tmp_path: Path) -> None:
    """
    Preconditions:
    - The root logger's state is saved so it can be restored after the test.
    - The auth file in a temporary directory does not exist.
    Steps:
    1. Call main() with "logout ghcr.io --authfile <file>".
    Post Conditions:
    - main() returns 1, the logout command's code for "not logged in".
    """
    # Arrange
    argv = ["logout", "ghcr.io", "--authfile", str(tmp_path / "auth.json")]

    # Act
    exit_code = main(argv)

    # Assert
    assert exit_code == 1


@pytest.mark.usefixtures("restore_logging")
def test_main_without_command_exits_with_usage_error() -> None:
    """
    Preconditions:
    - The root logger's state is saved so it can be restored after the test.
    Steps:
    1. Call main() with no arguments.
    Post Conditions:
    - argparse exits with status 2 (usage error).
    """
    # Arrange: handled by the restore_logging fixture

    # Act / Assert
    with pytest.raises(SystemExit) as excinfo:
        main([])
    assert excinfo.value.code == 2
