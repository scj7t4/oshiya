"""Load devcontainer.json into a DevContainerConfig."""

from pathlib import Path

from oshiya.parse.jsonc import loads_jsonc
from oshiya.parse.models import DevContainerConfig


def parse_devcontainer_text(text: str) -> DevContainerConfig:
    """Parse devcontainer.json content.

    Raises ``json.JSONDecodeError`` for invalid JSONC and
    ``pydantic.ValidationError`` for missing, mistyped or unsupported keys.
    """
    return DevContainerConfig.model_validate(loads_jsonc(text))


def parse_devcontainer(path: Path) -> DevContainerConfig:
    """Read and parse a devcontainer.json file."""
    return parse_devcontainer_text(path.read_text(encoding="utf-8-sig"))
