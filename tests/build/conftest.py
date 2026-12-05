import json
import subprocess
from dataclasses import dataclass, field
from typing import Any

import pytest

from oshiya.build import Buildah


@dataclass
class FakeBuildah:
    """A subprocess runner that records each buildah command and answers like buildah.

    ``from`` answers ctr-1, ctr-2 ...; ``commit`` answers img-1, img-2 ....
    ``image_config`` is what ``buildah inspect`` reports; ``fail_on`` is a subcommand
    that exits non-zero; ``fail_on_nth`` is (subcommand, n) to fail only its nth call.
    """

    image_config: dict[str, Any] = field(default_factory=dict)
    fail_on: str | None = None
    fail_on_nth: tuple[str, int] | None = None
    calls: list[list[str]] = field(default_factory=list)
    containers: int = 0
    images: int = 0

    def __call__(self, command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append(command)
        subcommand = command[1]
        if self.fail_on_nth and subcommand == self.fail_on_nth[0]:
            self.fail_on_nth = (subcommand, self.fail_on_nth[1] - 1)
            if self.fail_on_nth[1] == 0:
                raise subprocess.CalledProcessError(3, command, stderr="boom\n")
        if subcommand == self.fail_on:
            raise subprocess.CalledProcessError(3, command, stderr="boom\n")
        out = {"inspect": json.dumps({"OCIv1": {"config": self.image_config}})}.get(subcommand, "")
        if subcommand == "from":
            self.containers += 1
            out = f"ctr-{self.containers}\n"
        elif subcommand == "commit":
            self.images += 1
            out = f"img-{self.images}\n"
        return subprocess.CompletedProcess(command, 0, stdout=out, stderr="")

    def subcommands(self) -> list[str]:
        return [call[1] for call in self.calls]


@pytest.fixture
def fake() -> FakeBuildah:
    return FakeBuildah()


@pytest.fixture
def buildah(fake: FakeBuildah) -> Buildah:
    return Buildah(runner=fake)
