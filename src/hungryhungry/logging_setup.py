"""Shared logging configuration for scripts and the nightly batch."""

from __future__ import annotations

import logging
import sys

from hungryhungry import config


def get_logger(name: str) -> logging.Logger:
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger  # already configured (e.g. re-imported)

    logger.setLevel(logging.INFO)
    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
    )

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    file_handler = logging.FileHandler(config.LOGS_DIR / "hungryhungry.log")
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    return logger
