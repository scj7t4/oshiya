"""Entry point for ``python -m oshiya``."""

import logging
import sys

from oshiya.logging.logging_configuration import setup_logger

logger = logging.getLogger(__name__)


def main() -> int:
    setup_logger()
    logger.debug("oshiya starting")
    return 0


if __name__ == "__main__":
    sys.exit(main())
