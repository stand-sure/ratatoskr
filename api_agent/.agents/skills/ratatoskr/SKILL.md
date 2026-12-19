---
name: ratatoskr
description: Query GraphQL, REST (OpenAPI), gRPC or MCP APIs in plain language through ratatoskr (PyPI api-agent-ratatoskr), and set it up. Use when an MCP server offers tools named like `<prefix>_query` / `<prefix>_execute` or `r_<recipe>`, when asked to put an API behind an AI assistant, to write or fix an `instances.toml`, or to run `ratatoskr-multi` or `api-agent`.
---

# ratatoskr

ratatoskr is an MCP server that answers plain-language questions about an API.
Each question starts an LLM agent that reads the API's schema, calls the API
(read-only by default), and can post-process the results with SQL in DuckDB.
One instance serves one API; `ratatoskr-multi` runs several from one TOML file.

## Pick the reference for the task

| Task | Read |
|---|---|
| Ask an API a question with the tools it exposes, pick between `_query`, `_execute` and `r_*` | [references/using.md](references/using.md) |
| Put one or more APIs behind ratatoskr: `instances.toml`, secrets, ports, Claude Code config | [references/setup.md](references/setup.md) |
| An error message, or a tool that refuses, times out or is missing | [references/troubleshooting.md](references/troubleshooting.md) |

## Rules that always apply

- **Never put a secret value in a file or a client config.** Instance files take
  `${VAR}` references, filled from the environment of the shell that runs
  `ratatoskr-multi up`. Ask the user to set the variable; don't ask for its value.
- **Writes are off by default.** GraphQL mutations are always refused, and REST
  POST/PUT/PATCH/DELETE are refused unless the client sends `X-Allow-Unsafe-Paths`.
  Don't switch writes on unless the user asks, and name the paths it opens.
- **Private addresses are refused by default** (localhost, 10/8, 172.16/12,
  192.168/16, 169.254/16, ::1, fc00::/7, fe80::/10). For an API on the user's own
  machine or network, turn the block off for that instance only: see setup.md.
- Check a file with `ratatoskr-multi validate <file>` before running `up`. When something
  doesn't work (no tools, auth errors, a port in use), run `ratatoskr-multi doctor <file>`
  (or with no file for `api-agent`) and act on the lines marked ✗ or ⚠. It never prints secrets.
  `ratatoskr-multi --version` (or `api-agent --version`) prints the installed version.
