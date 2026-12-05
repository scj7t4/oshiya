"""Entry point for ``python -m oshiya`` and the ``oshiya`` script."""

import logging
import sys
from collections.abc import Sequence

from oshiya.cli import run
from oshiya.logging.logging_configuration import setup_logger

logger = logging.getLogger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    setup_logger()
    logger.debug("oshiya starting")
    return run(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    sys.exit(main())
