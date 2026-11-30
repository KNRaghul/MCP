"""Stderr-only logging for MCP servers.

stdout is the JSON-RPC wire under the stdio transport, so every log record in this
repository is routed to stderr. Call `configure_logging` once, before the server starts.
"""

from __future__ import annotations

import logging
import os
import sys

_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"


def configure_logging(level: str | None = None) -> None:
    """Route the root logger (and therefore uvicorn, httpx and mcp) to stderr only.

    Args:
        level: Log level name. Falls back to $MCP_LOG_LEVEL, then INFO.
    """
    resolved = (level or os.environ.get("MCP_LOG_LEVEL") or "INFO").upper()
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(logging.Formatter(_FORMAT))
    root.addHandler(handler)
    root.setLevel(resolved)
    # httpx logs every request at INFO; keep it quiet unless debugging.
    logging.getLogger("httpx").setLevel(max(logging.WARNING, root.level))
    logging.captureWarnings(True)


def get_logger(name: str) -> logging.Logger:
    """Return a namespaced logger (handlers come from `configure_logging`)."""
    return logging.getLogger(name)
