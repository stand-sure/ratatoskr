#!/bin/sh
[ -n "${PORT:-}" ] || PORT=3000
[ -n "${HOST:-}" ] || HOST=0.0.0.0
export PORT HOST
# Run the venv built at image build time directly. `uv run` would re-sync
# the default (dev) dependency group at startup, which downloads packages
# and fails outright on a read-only root filesystem.
exec /app/.venv/bin/python -m api_agent
