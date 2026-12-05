import logging
from pathlib import Path

import pytest

from oshiya.resolve import FeatureMetadataError, read_metadata


def write(tmp_path: Path, text: str) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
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
    - Metadata with a descriptive key ("name") and an unsupported one ("madeUp").
    Steps:
    1. Read the metadata.
    Post Conditions:
    - A warning names "madeUp" and the feature; nothing is said about "name".
    """
    # Arrange
    feature_dir = write(tmp_path, '{"name": "Feat", "madeUp": 1}')

    # Act
    with caplog.at_level(logging.WARNING):
        read_metadata(feature_dir, "./feat")

    # Assert
    assert "'madeUp'" in caplog.text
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


def test_aliases_list_current_id_then_legacy_ids(tmp_path: Path) -> None:
    """
    Preconditions:
    - Metadata with id "new-name", currentId absent, and legacyIds ["old"].
    - Metadata with currentId "cur" as well.
    Steps:
    1. Read each and ask for its aliases.
    Post Conditions:
    - currentId (else id) comes first, then the legacy ids.
    """
    # Arrange
    plain = write(tmp_path / "plain", '{"id": "new-name", "legacyIds": ["old"]}')
    renamed = write(tmp_path / "renamed", '{"id": "x", "currentId": "cur", "legacyIds": ["old"]}')

    # Act
    plain_aliases = read_metadata(plain, "plain").aliases
    renamed_aliases = read_metadata(renamed, "renamed").aliases

    # Assert
    assert plain_aliases == ["new-name", "old"]
    assert renamed_aliases == ["cur", "old"]


def test_read_metadata_keeps_label_properties_without_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - Metadata with runtime keys (mounts, privileged, capAdd) and a key that is not
      carried (madeUp).
    Steps:
    1. Read the metadata.
    Post Conditions:
    - label_properties holds exactly the runtime keys, with their raw values.
    - Only the key that is not carried produces a warning.
    """
    # Arrange
    feature_dir = write(
        tmp_path,
        '{"mounts": [{"source": "s", "target": "/t", "type": "volume"}],'
        ' "privileged": true, "capAdd": ["SYS_PTRACE"], "madeUp": 1}',
    )

    # Act
    with caplog.at_level(logging.WARNING):
        metadata = read_metadata(feature_dir, "./feat")

    # Assert
    assert metadata.label_properties == {
        "mounts": [{"source": "s", "target": "/t", "type": "volume"}],
        "privileged": True,
        "capAdd": ["SYS_PTRACE"],
    }
    assert "'madeUp'" in caplog.text
    assert "'mounts'" not in caplog.text


@pytest.mark.parametrize(
    ("text", "expected"),
    [('{"deprecated": true}', True), ('{"deprecated": false}', False), ("{}", False)],
)
def test_read_metadata_parses_deprecated(
    tmp_path: Path, text: str, expected: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - Metadata that sets deprecated to true, to false, or leaves it out.
    Steps:
    1. Read the metadata.
    Post Conditions:
    - deprecated is the given value, false when absent, and the reader itself
      logs no warning (the graph builder warns when the feature is installed).
    """
    # Arrange
    feature_dir = write(tmp_path, text)

    # Act
    with caplog.at_level(logging.WARNING):
        metadata = read_metadata(feature_dir, "./feat")

    # Assert
    assert metadata.deprecated is expected
    assert caplog.text == ""


def test_read_metadata_rejects_undecodable_file(tmp_path: Path) -> None:
    """
    Preconditions:
    - A devcontainer-feature.json whose bytes are not valid UTF-8.
    Steps:
    1. Read the metadata.
    Post Conditions:
    - FeatureMetadataError (not UnicodeDecodeError) is raised and names the feature.
    """
    # Arrange
    (tmp_path / "devcontainer-feature.json").write_bytes(b'{"id": "\xff\xfe"}')

    # Act / Assert
    with pytest.raises(FeatureMetadataError, match="cannot read") as excinfo:
        read_metadata(tmp_path, "./feat")
    assert "'./feat'" in str(excinfo.value)


def test_read_metadata_ignores_python_field_names(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """
    Preconditions:
    - Metadata that spells a key the way the Python model does ("container_env")
      instead of the spec's "containerEnv".
    Steps:
    1. Read the metadata.
    Post Conditions:
    - The key is not used, and a warning says it is unsupported.
    """
    # Arrange
    feature_dir = write(tmp_path, '{"container_env": {"A": "b"}}')

    # Act
    with caplog.at_level(logging.WARNING):
        metadata = read_metadata(feature_dir, "./feat")

    # Assert
    assert metadata.container_env == {}
    assert "'container_env'" in caplog.text
