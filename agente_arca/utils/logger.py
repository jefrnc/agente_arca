"""Logging to stderr (stdout is reserved for CLI output and the MCP stdio transport)."""

import logging
import os
import sys


def mask_secret(value: str, visible_chars: int = 2) -> str:
    if not value:
        return ""
    if len(value) <= visible_chars * 2:
        return "*" * len(value)
    return f"{value[:visible_chars]}{'*' * (len(value) - visible_chars * 2)}{value[-visible_chars:]}"


class SensitiveFilter(logging.Filter):
    """Masks the Clave Fiscal if it ever reaches a log message."""

    def filter(self, record: logging.LogRecord) -> bool:
        secret = os.getenv("ARCA_CLAVE_FISCAL", "")
        if len(secret) > 3:
            message = record.getMessage()
            if secret in message:
                record.msg = message.replace(secret, mask_secret(secret))
                record.args = None
        return True


def setup_logging(level: str = "INFO") -> logging.Logger:
    log = logging.getLogger("agente_arca")
    log.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not log.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"))
        log.addHandler(handler)
        log.addFilter(SensitiveFilter())
    return log


logger = setup_logging(os.getenv("LOG_LEVEL", "INFO"))
