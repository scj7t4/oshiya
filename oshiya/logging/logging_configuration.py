import logging
import os
import sys

_raw_log_level = os.environ.get("LOG_LEVEL", "").strip() or "INFO"
# Accept level names in any case ("debug") as well as numeric levels ("10").
LOG_LEVEL: int | str = int(_raw_log_level) if _raw_log_level.isdigit() else _raw_log_level.upper()


def setup_logger():
    # Some libraries manipulate the logger levels, this makes sure they are all reset
    # to a default state:
    loggers = [logging.getLogger(name) for name in logging.root.manager.loggerDict]
    for logger in loggers:
        logger.setLevel(logging.NOTSET)
        logger.propagate = True
        # Iterate over a copy: removing from the list being iterated skips entries.
        for handler in logger.handlers[:]:
            logger.removeHandler(handler)

    log_file_location = os.environ.get("LOG_FILE", None)
    log_format = "%(asctime)-15s.%(msecs)03d [%(name)-24s][%(levelname)-8s] %(message)s"

    formatter = logging.Formatter(log_format, "%Y-%m-%dT%H:%M:%S")

    handlers: list[logging.Handler] = [logging.StreamHandler(stream=sys.stdout)]

    if log_file_location is not None:
        handlers.append(logging.FileHandler(log_file_location))

    root_logger = logging.getLogger()
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)

    for handler in handlers:
        handler.setFormatter(formatter)
        root_logger.addHandler(handler)

    root_logger.setLevel(LOG_LEVEL)
