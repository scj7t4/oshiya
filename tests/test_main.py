import pytest

from oshiya.__main__ import main


@pytest.mark.usefixtures("restore_logging")
def test_main_exits_zero() -> None:
    """
    Preconditions:
    - The root logger's state is saved so it can be restored after the test.
    Steps:
    1. Call main() with no arguments.
    Post Conditions:
    - main() returns exit code 0.
    """
    # Arrange: handled by the restore_logging fixture

    # Act
    exit_code = main()

    # Assert
    assert exit_code == 0
