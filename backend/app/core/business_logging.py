from __future__ import annotations

import logging


def get_business_logger(_name: str) -> logging.Logger:
    return logging.getLogger("uvicorn.error")


def log_step(logger: logging.Logger, scope: str, message: str, *args) -> None:
    logger.info("[%s] " + message, scope, *args)


def log_error(logger: logging.Logger, scope: str, message: str, *args) -> None:
    logger.exception("[%s] " + message, scope, *args)
