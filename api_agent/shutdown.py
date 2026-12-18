"""Graceful shutdown: connection draining and temp cleanup.

SIGTERM/SIGINT are left to uvicorn, which stops serving, drains requests and
then exits the app lifespan; the lifespan runs ``shutdown_cleanup``.
"""

import asyncio
from typing import Any

import structlog

from .executor import cleanup_temp_files
from .metrics import shutdown_metrics

logger = structlog.get_logger(__name__)

_shutdown_done = False

# Cap on closing pooled HTTP clients and gRPC channels. With uvicorn's 5 s drain
# and the 2 s metrics flush (9 s in all), cleanup ends before ratatoskr-multi's 10 s kill.
POOL_CLOSE_SECONDS = 2.0


async def shutdown_cleanup(pool: Any) -> None:
    """Delete temp files, close pool connections and flush metrics.

    Temp files go first because they are quick and matter most. Idempotent: safe
    to call from both ASGI shutdown and atexit handlers.
    """
    global _shutdown_done
    if _shutdown_done:
        return
    _shutdown_done = True
    logger.info("shutdown_cleanup_start")
    cleanup_temp_files()
    try:
        await asyncio.wait_for(pool.close_all(), timeout=POOL_CLOSE_SECONDS)
    except TimeoutError:
        logger.warning("shutdown_pool_close_timeout", seconds=POOL_CLOSE_SECONDS)
    except Exception:
        logger.exception("shutdown_pool_close_error")
    shutdown_metrics()
    logger.info("shutdown_cleanup_complete")
