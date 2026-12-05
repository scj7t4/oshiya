import json
import subprocess
from dataclasses import dataclass, field
from typing import Any

import pytest

from oshiya.build import Buildah


@dataclass
class FakeBuildah:
    """A subprocess runner that records each buildah command and answers like buildah.

    ``image_config`` is what ``buildah inspect`` reports; ``fail_on`` is a subcommand
    that exits non-zero.
    """

    image_config: dict[str, Any] = field(default_factory=dict)
    fail_on: str | None = None
    calls: list[list[str]] = field(default_factory=list)

    def __call__(self, command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(command)
        subcommand = command[1]
        if subcommand == self.fail_on:
            raise subprocess.CalledProcessError(3, command, stderr="boom\n")
        out = {
            "from": "ctr-1\n",
            "inspect": json.dumps({"OCIv1": {"config": self.image_config}}),
        }.get(subcommand, "")
        return subprocess.CompletedProcess(command, 0, stdout=out, stderr="")

    def subcommands(self) -> list[str]:
        return [call[1] for call in self.calls]


@pytest.fixture
def fake() -> FakeBuildah:
    return FakeBuildah()


@pytest.fixture
def buildah(fake: FakeBuildah) -> Buildah:
    return Buildah(runner=fake)
