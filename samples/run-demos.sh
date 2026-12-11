#!/usr/bin/env bash
# Launch the demo instances (Star Wars, Dad Jokes, NASA APOD) on ports 3941-3943.
#
#   export ANTHROPIC_API_KEY="..."   # or API_AGENT_PROVIDER=openai + OPENAI_API_KEY
#   ./samples/run-demos.sh
#
# Connect MCP Inspector (Streamable HTTP) or Claude Code:
#   uv run ratatoskr-multi mcp-config samples/demo-instances.toml --format claude
# Ctrl+C stops all instances.
set -euo pipefail
cd "$(dirname "$0")/.."
export NASA_API_KEY="${NASA_API_KEY:-DEMO_KEY}"   # free, rate-limited; get one at api.nasa.gov
exec uv run ratatoskr-multi up samples/demo-instances.toml
