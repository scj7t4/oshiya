import logging
from pathlib import Path

import pytest

from oshiya.resolve import FeatureMetadataError, read_metadata


def write(tmp_path: Path, text: str) -> Path:
    (tmp_path / "devcontainer-feature.json").write_text(text)
    return tmp_path


def test_read_metadata_reads_used_keys_from_jsonc(tmp_path: Path) -> None:
    """
    Preconditions:
    - A devcontainer-feature.json with comments and a trailing comma, holding
      options, containerEnv, dependsOn and installsAfter.
    Steps:
    1. Read the metadata.
    Post Conditions:
    - Every used key is available in its typed form.
    """
    # Arrange
    feature_dir = write(
        tmp_path,
        """{
          // a comment
          "id": "feat",
          "options": {"version": {"type": "string", "default": "lts"},
                      "flag": {"type": "boolean", "default": true}},
          "containerEnv": {"FOO": "bar"},
          "dependsOn": {"ghcr.io/o/r/common:1": {"x": "y"}},
          "installsAfter": ["ghcr.io/o/r/other"],
        }""",
    )

    # Act
    metadata = read_metadata(feature_dir, "feat")

    # Assert
    assert metadata.options["version"].default == "lts"
    assert metadata.options["flag"].default is True
    assert metadata.container_env == {"FOO": "bar"}
    assert metadata.depends_on == {"ghcr.io/o/r/common:1": {"x": "y"}}
    assert metadata.installs_after == ["ghcr.io/o/r/other"]


def test_read_metadata_warns_about_unsupported_keys(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - Metadata with a descriptive key ("name") and an unsupported one ("mounts").
    Steps:
    1. Read the metadata.
    Post Conditions:
    - A warning names "mounts" and the feature; nothing is said about "name".
    """
    # Arrange
    feature_dir = write(tmp_path, '{"name": "Feat", "mounts": []}')

    # Act
    with caplog.at_level(logging.WARNING):
        read_metadata(feature_dir, "./feat")

    # Assert
    assert "'mounts'" in caplog.text
    assert "'./feat'" in caplog.text
    assert "'name'" not in caplog.text


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("{not json", "cannot read"),
        ("[]", "not a JSON object"),
        ('{"options": {"a": {"type": "number"}}}', "invalid"),
        ('{"installsAfter": "x"}', "invalid"),
    ],
)
def test_read_metadata_rejects_bad_metadata(tmp_path: Path, text: str, message: str) -> None:
    """
    Preconditions:
    - A metadata file that is not JSON, not an object, or has a wrongly typed value.
    Steps:
    1. Read the metadata.
    Post Conditions:
    - FeatureMetadataError is raised, names the feature, and says what is wrong.
    """
    # Arrange
    feature_dir = write(tmp_path, text)

    # Act / Assert
    with pytest.raises(FeatureMetadataError, match=message) as excinfo:
        read_metadata(feature_dir, "./feat")
    assert "'./feat'" in str(excinfo.value)
