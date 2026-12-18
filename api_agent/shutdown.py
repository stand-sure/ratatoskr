"""Graceful shutdown: connection draining and temp cleanup.

SIGTERM/SIGINT are left to uvicorn, which stops serving, drains requests and
then exits the app lifespan; the lifespan runs ``shutdown_cleanup``.
"""

from typing import Any

import structlog

from .executor import cleanup_temp_files
from .metrics import shutdown_metrics

logger = structlog.get_logger(__name__)

_shutdown_done = False


async def shutdown_cleanup(pool: Any) -> None:
    """Close pool connections and clean up temp files.

    Idempotent: safe to call from both ASGI shutdown and atexit handlers.
    """
    global _shutdown_done
    if _shutdown_done:
        return
    _shutdown_done = True
    logger.info("shutdown_cleanup_start")
    try:
        await pool.close_all()
    except Exception:
        logger.exception("shutdown_pool_close_error")
    cleanup_temp_files()
    shutdown_metrics()
    logger.info("shutdown_cleanup_complete")
