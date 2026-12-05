import pytest

from oshiya.build import Buildah, BuildahError


def test_missing_buildah_binary_is_reported() -> None:
    """
    Preconditions:
    - The buildah executable does not exist.
    Steps:
    1. Create a container.
    Post Conditions:
    - BuildahError says the executable was not found.
    """
    # Arrange
    buildah = Buildah(executable="/nonexistent/buildah")

    # Act
    with pytest.raises(BuildahError) as raised:
        buildah.from_image("debian:13")

    # Assert
    assert "not found" in str(raised.value)
