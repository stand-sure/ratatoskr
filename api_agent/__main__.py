"""API Agent MCP Server - Universal GraphQL/REST to MCP gateway."""

import argparse
import asyncio
import atexit
import os
from contextlib import asynccontextmanager
from typing import Literal, cast

import structlog
import uvicorn
from fastmcp import FastMCP
from starlette.datastructures import Headers
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__
from .config import settings
from .executor import _init_temp_file_limit
from .logging import configure_logging
from .metrics import init_metrics
from .middleware import DynamicToolNamingMiddleware
from .pool import pool
from .shutdown import shutdown_cleanup
from .tools import register_all_tools

_init_temp_file_limit()

configure_logging(log_format=settings.LOG_FORMAT, debug=settings.DEBUG)
logger = structlog.get_logger(__name__)

SUPPORTED_PROVIDERS = ("openai", "anthropic", "openai-compat")


class OriginGuard:
    """Reject browser requests whose Origin is not allowed (incl. DNS rebinding).

    CORS alone only stops the browser from *reading* responses; a cross-site page
    could still make a local server act. Requests without an Origin header
    (non-browser MCP clients) pass through.
    """

    def __init__(self, app: ASGIApp, allowed: list[str]) -> None:
        self.app = app
        self.allowed = allowed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and "*" not in self.allowed:
            origin = Headers(scope=scope).get("origin")
            if origin and origin not in self.allowed:
                await PlainTextResponse("Origin not allowed", status_code=403)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments. Values override env vars."""
    parser = argparse.ArgumentParser(
        prog="api-agent",
        description="Universal MCP server — turn any API into an MCP endpoint. "
        "Query in natural language, get results even when the API can't.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--provider",
        choices=SUPPORTED_PROVIDERS,
        default=None,
        help="LLM provider (default: openai). Overrides API_AGENT_PROVIDER env var.",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Model name (default: provider-specific). Overrides API_AGENT_MODEL_NAME.",
    )
    parser.add_argument(
        "--api-key",
        default=None,
        help="API key. Overrides API_AGENT_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY.",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="Custom LLM endpoint URL. Required for openai-compat provider.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help=f"Server port (default: {settings.PORT}).",
    )
    parser.add_argument(
        "--host",
        default=None,
        help=f"Server host (default: {settings.HOST}).",
    )
    parser.add_argument(
        "--transport",
        choices=("http", "streamable-http", "sse"),
        default=None,
        help=f"MCP transport (default: {settings.TRANSPORT}).",
    )
    parser.add_argument(
        "--profile",
        choices=("local",),
        default=None,
        help="Configuration profile. 'local' enables local-dev defaults "
        "(BLOCK_PRIVATE_IPS=false, LOG_FORMAT=console, SCHEMA_REDUCTION_ENABLED=false).",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        default=False,
        help="Enable debug logging.",
    )
    return parser.parse_args(argv)


def apply_cli_overrides(args: argparse.Namespace) -> None:
    """Apply CLI arguments as env var overrides before settings are used.

    CLI args take highest precedence: CLI > env vars > .env file > defaults.
    We set env vars so that the pydantic Settings() picks them up when
    modules import `settings` and create providers.
    """
    if args.provider:
        os.environ["API_AGENT_PROVIDER"] = args.provider
    if args.model:
        os.environ["API_AGENT_MODEL_NAME"] = args.model
    if args.api_key:
        os.environ["API_AGENT_API_KEY"] = args.api_key
    if args.base_url:
        os.environ["API_AGENT_BASE_URL"] = args.base_url
    if args.port:
        os.environ["API_AGENT_PORT"] = str(args.port)
    if args.host:
        os.environ["API_AGENT_HOST"] = args.host
    if args.transport:
        os.environ["API_AGENT_TRANSPORT"] = args.transport
    if args.profile:
        os.environ["API_AGENT_PROFILE"] = args.profile
    if args.debug:
        os.environ["API_AGENT_DEBUG"] = "true"


def create_app():
    """Create MCP server application."""
    mcp = FastMCP(settings.MCP_NAME)
    register_all_tools(mcp)
    mcp.add_middleware(DynamicToolNamingMiddleware())

    cors_origins = [o.strip() for o in settings.CORS_ALLOWED_ORIGINS.split(",") if o.strip()]
    # CORS spec forbids credentials with wildcard origins
    allow_credentials = "*" not in cors_origins
    middleware = [
        Middleware(OriginGuard, allowed=cors_origins),  # type: ignore[arg-type]
        Middleware(
            CORSMiddleware,  # type: ignore[arg-type]  # Starlette middleware typing
            allow_origins=cors_origins,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["*"],
            expose_headers=[
                "Content-Type",
                "Authorization",
                "MCP-Session-Id",
                "mcp-protocol-version",
            ],
            allow_credentials=allow_credentials,
            max_age=600,
        ),
    ]

    transport = cast(Literal["http", "streamable-http", "sse"], settings.TRANSPORT)
    app = mcp.http_app(middleware=middleware, transport=transport)

    async def health(request):
        """Liveness probe — confirms process is alive and responding."""
        return JSONResponse({"status": "ok"})

    async def ready(request):
        """Readiness probe — confirms server is configured and can accept traffic."""
        from .config import get_settings
        from .llm.factory import resolve_llm_endpoint
        from .schema.startup import schema_status

        checks = {"config": "ok"}
        try:
            s = get_settings()
            # openai-compat providers (Ollama, LM Studio, vLLM) don't require API keys
            api_key, _ = resolve_llm_endpoint(s)
            if not api_key and s.PROVIDER.lower() != "openai-compat":
                checks["config"] = "no API key configured"
        except Exception as exc:
            checks["config"] = str(exc)

        all_ok = all(v == "ok" for v in checks.values())
        body: dict = {"status": "ready" if all_ok else "not_ready", "checks": checks}
        # Informational only: this server is fine when its target API is down.
        if (schema := schema_status()) is not None:
            body["schema"] = schema
        return JSONResponse(body, status_code=200 if all_ok else 503)

    app.router.routes.append(Route("/health", health, methods=["GET"]))
    app.router.routes.append(Route("/ready", ready, methods=["GET"]))

    # Optional Prometheus /metrics endpoint
    prometheus_ok = init_metrics()
    if prometheus_ok:
        try:
            from prometheus_client import (
                CONTENT_TYPE_LATEST,
                generate_latest,
            )
            from starlette.responses import Response

            async def metrics_endpoint(request):
                return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

            app.router.routes.append(Route("/metrics", metrics_endpoint, methods=["GET"]))
            logger.info("prometheus_metrics_enabled", path="/metrics")
        except ImportError:
            pass

    async def startup():
        # Load pre-configured schemas into SCHEMA_STORE before accepting connections
        try:
            from .schema.startup import load_configured_schemas

            schema_count = await load_configured_schemas()
            if schema_count:
                logger.info("schema_store_loaded", count=schema_count)
        except Exception:
            logger.warning("schema_store_startup_failed", exc_info=True)

        # Load persisted recipes into the store before accepting connections
        try:
            from .recipe.store import init_recipe_store

            count = await init_recipe_store()
            if count:
                logger.info("recipe_persistence_loaded", count=count)
        except Exception:
            logger.warning("recipe_persistence_startup_failed", exc_info=True)

    # Starlette 1.0 removed on_startup/on_shutdown/add_event_handler. Wrap FastMCP's own
    # lifespan (it runs the MCP session manager) so ours brackets it: load stores before
    # the session manager accepts traffic, clean up after it has drained.
    inner_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(asgi_app):
        await startup()
        try:
            async with inner_lifespan(asgi_app) as state:
                yield state
        finally:
            await shutdown_cleanup(pool)

    app.router.lifespan_context = lifespan

    def _sync_cleanup():
        try:
            loop = asyncio.new_event_loop()
            loop.run_until_complete(shutdown_cleanup(pool))
            loop.close()
        except Exception:
            pass

    atexit.register(_sync_cleanup)

    return app


# How long uvicorn waits for open requests after SIGTERM/SIGINT before cancelling
# them and running the lifespan cleanup. Well below ratatoskr-multi's 10 s kill
# (and Kubernetes' default 30 s grace period), leaving cleanup about 5 s to finish.
GRACEFUL_SHUTDOWN_SECONDS = 5


def configure_from_cli(argv: list[str] | None = None) -> None:
    """Parse argv, export overrides to env, and refresh the shared settings.

    ``settings`` was built at import time, before argv was parsed, and every
    module already holds a reference to it — so it is reloaded in place rather
    than replaced (see ``config.reload_settings``).
    """
    from .config import reload_settings

    apply_cli_overrides(parse_args(argv))
    reload_settings()
    configure_logging(log_format=settings.LOG_FORMAT, debug=settings.DEBUG)


def main():
    """Run server with CLI argument support."""
    configure_from_cli()

    # Log profile overrides (U-1)
    from .config import _profile_overrides

    if _profile_overrides:
        logger.info(
            "profile_applied",
            profile=settings.PROFILE,
            overrides=", ".join(_profile_overrides),
        )

    logger.info("server_starting", host=settings.HOST, port=settings.PORT)
    logger.info(
        "provider_config",
        provider=settings.PROVIDER,
        model=settings.MODEL_NAME or "(default)",
    )
    logger.info("header_config", headers="X-Target-URL, X-API-Type, X-Target-Headers")
    # log_config=None keeps configure_logging's handler, which redacts URL credentials
    uvicorn.run(
        create_app(),
        host=settings.HOST,
        port=settings.PORT,
        log_level="info",
        log_config=None,
        timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_SECONDS,
    )


if __name__ == "__main__":
    main()
