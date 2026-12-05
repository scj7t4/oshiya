"""Parse stage: devcontainer.json (JSONC) to a typed config model."""

from oshiya.parse.devcontainer import parse_devcontainer, parse_devcontainer_text
from oshiya.parse.models import DevContainerConfig

__all__ = ["DevContainerConfig", "parse_devcontainer", "parse_devcontainer_text"]
