<p align="center">
  <img src="https://raw.githubusercontent.com/stand-sure/ratatoskr/main/docs/ratatoskr-emblem.png" alt="Ratatoskr: a squirrel inside a ring of Yggdrasil's roots and branches" width="300">
</p>

<h1 align="center">Ratatoskr</h1>

<p align="center">
  <strong>No-code MCP server from any API spec. TOON compression. AI-powered response pruning.</strong>
</p>

<p align="center">
  <a href="https://pypi.org/project/api-agent-ratatoskr/"><img src="https://img.shields.io/pypi/v/api-agent-ratatoskr?color=blue" alt="PyPI"></a>
  <a href="https://pypi.org/project/api-agent-ratatoskr/"><img src="https://img.shields.io/pypi/pyversions/api-agent-ratatoskr" alt="Python"></a>
  <a href="https://github.com/stand-sure/ratatoskr/blob/main/LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT License"></a>
  <a href="https://scorecard.dev/viewer/?uri=github.com/stand-sure/ratatoskr"><img src="https://api.scorecard.dev/projects/github.com/stand-sure/ratatoskr/badge" alt="OpenSSF Scorecard"></a>
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> &middot;
  <a href="#try-the-demos">Demos</a> &middot;
  <a href="#how-it-works">How It Works</a> &middot;
  <a href="#providers">Providers</a> &middot;
  <a href="#reference">Reference</a> &middot;
  <a href="#development">Development</a>
</p>

---

> **Ratatoskr** is a polyglot-LLM fork of [agoda-com/api-agent](https://github.com/agoda-com/api-agent) — Agoda's universal API-to-MCP bridge. This fork adds first-class **Anthropic** and **OpenAI-compatible** (Ollama, LM Studio, vLLM) provider support alongside the original OpenAI backend. All credit for the core architecture goes to the [Agoda engineering team](https://medium.com/agoda-engineering/how-to-convert-any-api-to-mcp-with-zero-code-and-zero-deployments-using-apiagent-fa494de8eaee).

---

## Why

AI agents need to call APIs, but wiring each one up as an MCP server is tedious boilerplate. Worse, raw JSON responses waste tokens on structural punctuation (braces, quotes, colons) that dilute the model's attention on actual data. And when APIs return massive payloads, the agent burns context window on data it doesn't need.

**Ratatoskr solves all three problems:**

1. **Zero-code MCP servers** -- Point at an OpenAPI spec, GraphQL endpoint, or protobuf definition. Ratatoskr introspects the schema and exposes it as MCP tools automatically.
2. **TOON compression** -- Reformats JSON responses into [Token-Optimized Output Notation](https://toonformat.dev/), cutting 30-60% of tokens while improving LLM reasoning quality.
3. **AI response agent** -- For large payloads, an internal AI agent prunes the response down to just the data that answers the question asked, with untrusted-schema markers that help protect against prompt injection.

Part of a trio of AI agent infrastructure tools: [AgentGit](https://github.com/stand-sure/stand-sure-ai) (identity), Phlegyas (authorization), and Ratatoskr (capability/tooling).

---

Point at any GraphQL or REST API. Ask questions in natural language. The agent fetches data, stores it in DuckDB, and runs SQL post-processing. Rankings, filters, JOINs work **even if the API doesn't support them**.

## What Makes It Different

**Zero config.** No custom MCP code per API. Point at a GraphQL endpoint or OpenAPI spec — schema introspected automatically.

**SQL post-processing.** API returns 10,000 unsorted rows? Agent ranks top 10. No GROUP BY? Agent aggregates. Need JOINs across endpoints? Agent combines.

**Safe by default.** Read-only. Mutations blocked unless explicitly allowed.

**Recipe learning.** Successful queries become cached pipelines. Reuse instantly without LLM reasoning.

**Polyglot LLM.** Run with OpenAI, Anthropic (Claude), or any OpenAI-compatible endpoint — same capabilities, your choice of model.

## Quick Start

### 1. Install

```bash
uv tool install api-agent-ratatoskr --with toon_format
```

This puts two commands on your PATH: `ratatoskr-multi` (one server per API, from a file) and `api-agent` (a single server). `toon_format` turns on [TOON compression](#token-optimized-output-toon); without it, results are sent as plain JSON.

Other ways: `pipx install api-agent-ratatoskr && pipx inject api-agent-ratatoskr toon_format`, or run it once without installing: `uvx --from api-agent-ratatoskr ratatoskr-multi --help`. There is also a [Docker image](#single-server-or-docker).

### 2. Describe your API

Save this as `instances.toml`:

```toml
version = 1

[defaults]
provider = "anthropic"   # or "openai"
base_port = 3941

[[instance]]
name = "rickandmorty"
type = "graphql"         # graphql | rest | grpc | mcp
url = "https://rickandmortyapi.com/graphql"
```

Add an `[[instance]]` for each API. For a REST API, `url` is its OpenAPI 3.x spec. The [setup page](https://www.stand--sure.com/ratatoskr.html) can write this file for you. For a local model, see [Local models](#local-models-ollama-lm-studio-vllm); [Running multiple APIs](#running-multiple-apis) covers credentials and the other options.

### 3. Start it

```bash
export ANTHROPIC_API_KEY=your_key     # or OPENAI_API_KEY
ratatoskr-multi doctor instances.toml # optional: checks keys, ports and schemas first
ratatoskr-multi up instances.toml     # http://127.0.0.1:3941/mcp
```

`doctor` lists each problem with its fix: a missing or misdirected LLM key, a busy port, a schema that won't load, `toon_format` not installed, an out-of-date agent skill or release. Without a file it checks the environment a lone `api-agent` would run in. It never prints a key or a URL's credentials and exits 1 if any line is marked ✗ (a port already served by a running ratatoskr is only a warning, so you can run it while `up` is running). `--offline` skips the PyPI and schema fetches.

### 4. Connect your MCP client

```bash
ratatoskr-multi mcp-config instances.toml --format claude   # prints the `claude mcp add` command
ratatoskr-multi mcp-config instances.toml                   # JSON for other clients
```

### 5. Ask questions

- *"Show characters from Earth, only alive ones, group by species"*
- *"Top 10 characters by episode count"*
- *"Compare alive vs dead by species, only species with 10+ characters"*

The agent introspects the schema, generates the queries and runs SQL post-processing.

### Single server or Docker

`api-agent` runs one server on port 3000, and each MCP client says which API it wants in its headers. It has no login and listens on every network interface by default, so these commands keep it on this machine:

```bash
# OpenAI (default)
OPENAI_API_KEY=your_key api-agent --host 127.0.0.1

# Anthropic (Claude)
ANTHROPIC_API_KEY=your_key api-agent --host 127.0.0.1 --provider anthropic

# Local model (Ollama, LM Studio, vLLM)
api-agent --host 127.0.0.1 --provider openai-compat --base-url http://localhost:11434/v1 --model llama3

# Docker (TOON included)
docker run -p 127.0.0.1:3000:3000 -e OPENAI_API_KEY=your_key ghcr.io/stand-sure/ratatoskr:latest
```

```json
{
  "mcpServers": {
    "rickandmorty": {
      "url": "http://localhost:3000/mcp",
      "headers": {
        "X-Target-URL": "https://rickandmortyapi.com/graphql",
        "X-API-Type": "graphql"
      }
    }
  }
}
```

## Agent skill

The package includes an [Agent Skill](https://agentskills.io) that teaches coding agents (Claude Code, Codex, Cursor, ...) to use and set up ratatoskr: picking between `_query`, `_execute` and recipe tools, writing `instances.toml`, keeping secrets as `${VAR}`, and the error messages you are likely to see.

```bash
uvx --from api-agent-ratatoskr ratatoskr-multi skill install                         # ~/.agents/skills/ratatoskr
uvx --from api-agent-ratatoskr ratatoskr-multi skill install --dest ~/.claude/skills # Claude Code
ratatoskr-multi skill path                                                            # where it is in the package
```

`install` copies the skill and records what it wrote. Running it again after an upgrade updates an untouched copy, but it never overwrites a directory it did not create, or one you have edited (unless `--force`). In a project that depends on ratatoskr, [`library-skills`](https://library-skills.io) also finds it at `api_agent/.agents/skills/ratatoskr`.

## Try the Demos

Three public APIs included — just bring an LLM key:

```bash
# Set your LLM key (Anthropic by default, or override with API_AGENT_PROVIDER=openai)
export ANTHROPIC_API_KEY="your_key"

export NASA_API_KEY=DEMO_KEY   # rate-limited; free keys at api.nasa.gov

# Get the demo file and launch all three instances
curl -O https://raw.githubusercontent.com/stand-sure/ratatoskr/main/samples/demo-instances.toml
ratatoskr-multi up demo-instances.toml
```

From a checkout of this repo, `./samples/run-demos.sh` does the same.

Then connect [MCP Inspector](https://github.com/modelcontextprotocol/inspector) to any instance:

```bash
# Star Wars (GraphQL) — characters, films, planets, species, starships
npx @modelcontextprotocol/inspector --transport http --server-url http://127.0.0.1:3941/mcp

# Dad Jokes (GraphQL) — random jokes, search
npx @modelcontextprotocol/inspector --transport http --server-url http://127.0.0.1:3942/mcp

# NASA APOD (REST) — Astronomy Picture of the Day
npx @modelcontextprotocol/inspector --transport http --server-url http://127.0.0.1:3943/mcp
```

**Sample questions to try:**

| Demo | Try asking... |
|------|--------------|
| Star Wars | *"List all films with their directors, sorted by release date"* |
| Star Wars | *"Which planet has the most characters? Show top 5"* |
| Dad Jokes | *"Find me jokes about cats"* |
| NASA APOD | *"What was the astronomy picture on 2024-01-01?"* |

## Running multiple APIs

Two ways to serve several APIs:

| | One instance, many APIs | One instance per API (recommended) |
|---|---|---|
| How | MCP client config sends `X-Target-URL`, `X-Target-Headers`, ... per server entry | each instance has `API_AGENT_DEFAULT_*` set; the client config is just a URL |
| Credentials | live in every client's config | live only on the server, per instance |
| Isolation | shared allowlists, recipes, model | each instance has its own `ALLOWED_TARGET_HOSTS`, endpoint allowlist, recipe store, model |

### `ratatoskr-multi` (no Docker)

Describe the instances in a TOML file ([`samples/demo-instances.toml`](https://github.com/stand-sure/ratatoskr/blob/main/samples/demo-instances.toml); JSON Schema: `ratatoskr-multi schema` or [`samples/ratatoskr-instances.schema.json`](https://github.com/stand-sure/ratatoskr/blob/main/samples/ratatoskr-instances.schema.json)). To fill in a form instead, use the [setup page](https://www.stand--sure.com/ratatoskr.html). It builds this file and the `claude mcp add` lines in your browser, sends nothing anywhere, and writes secrets only as `${VAR}` references.

```toml
version = 1

[defaults]
provider = "anthropic"   # LLM key comes from the environment (ANTHROPIC_API_KEY)
base_port = 3941         # instances without `port` get 3941, 3942, ...

[[instance]]
name = "billing"                                  # [a-z][a-z0-9_-]*
type = "rest"                                     # graphql | rest | grpc | mcp
url = "https://docs.example.com/billing/openapi.json"
base_url = "https://api.example.com/billing"      # only if not the spec's own origin
headers = { Authorization = "Bearer ${BILLING_TOKEN}" }
allow_endpoints = ["GET /invoices*"]              # optional, narrows what the LLM can call
```

```bash
fnox exec -- ratatoskr-multi up instances.toml          # or: export BILLING_TOKEN=...; ratatoskr-multi up ...
ratatoskr-multi mcp-config instances.toml --format claude   # prints `claude mcp add ...` lines
ratatoskr-multi mcp-config instances.toml                   # or mcpServers JSON for other clients
```

What it does for each instance:

- binds to `127.0.0.1` (set `defaults.host` to change) and checks the port is free
- sets `ALLOWED_TARGET_HOSTS` to the hosts of `url` and `base_url` (add more with `allowed_hosts`), so its credentials cannot be sent elsewhere
- gives it its own recipe store under `defaults.state_dir` (`~/.cache/ratatoskr/instances/<name>/`)
- waits for every `/health`, prefixes each log line with `[name]`, and stops all instances on Ctrl+C or if one exits

`${VAR}` in the file is filled from **your** environment when you run `up` (an undefined variable is an error), so keep secrets out of the file. This is separate from the client-header placeholders (`API_AGENT_HEADER_ENV_INTERPOLATION`), which instances do not enable. Instances also read a `.env` file in the directory you start from, so run `up` from a directory without one unless you mean it to apply to every instance.

### Docker Compose

[`docker-compose.yml`](https://github.com/stand-sure/ratatoskr/blob/main/docker-compose.yml) is a template with one service per API (loopback-only ports, read-only root filesystem, the image's own health check). Copy a service block per API.

### Kubernetes

Deploy one Deployment/Service per API from [`deploy/`](https://github.com/stand-sure/ratatoskr/tree/main/deploy/), each with its own `API_AGENT_DEFAULT_*`, `API_AGENT_ALLOWED_TARGET_HOSTS` and secret.

## More Examples

**REST API (Petstore):**
```json
{
  "mcpServers": {
    "petstore": {
      "url": "http://localhost:3000/mcp",
      "headers": {
        "X-Target-URL": "https://petstore3.swagger.io/api/v3/openapi.json",
        "X-API-Type": "rest"
      }
    }
  }
}
```

**Your own API with auth:**
```json
{
  "mcpServers": {
    "myapi": {
      "url": "http://localhost:3000/mcp",
      "headers": {
        "X-Target-URL": "https://api.example.com/graphql",
        "X-API-Type": "graphql",
        "X-Target-Headers": "{\"Authorization\": \"Bearer YOUR_TOKEN\"}"
      }
    }
  }
}
```

---

## How It Works

```mermaid
sequenceDiagram
    participant U as User
    participant M as MCP Server
    participant A as Agent
    participant G as Target API

    U->>M: Question + Headers
    M->>G: Schema introspection
    G-->>M: Schema
    M->>A: Schema + question
    A->>G: API call
    G-->>A: Data stored in DuckDB
    A->>A: SQL post-processing
    A-->>M: Summary
    M-->>U: {ok, data, queries[]}
```

## Architecture

```mermaid
flowchart TB
    subgraph Client["MCP Client"]
        H["Headers: X-Target-URL, X-API-Type"]
    end

    subgraph MCP["MCP Server (FastMCP)"]
        Q["{prefix}_query"]
        E["{prefix}_execute"]
        R["r_{recipe} (dynamic)"]
    end

    subgraph Agent["Agents (Polyglot LLM)"]
        GA["GraphQL Agent"]
        RA["REST Agent"]
    end

    subgraph Exec["Executors"]
        HTTP["HTTP Client"]
        Duck["DuckDB"]
    end

    Client -->|NL + headers| MCP
    Q -->|graphql| GA
    Q -->|rest| RA
    E --> HTTP
    R -->|"no LLM"| HTTP
    R --> Duck
    GA --> HTTP
    RA --> HTTP
    GA --> Duck
    RA --> Duck
    HTTP --> API[Target API]
```

**Stack:** [FastMCP](https://github.com/jlowin/fastmcp) &middot; [OpenAI](https://platform.openai.com/docs) / [Anthropic](https://docs.anthropic.com) / OpenAI-compatible &middot; [DuckDB](https://duckdb.org)

---

## Token-Optimized Output (TOON)

API responses are automatically compressed using [TOON format](https://toonformat.dev/) before being sent to the LLM. TOON strips JSON's structural punctuation (braces, quotes, colons) that creates noise tokens diluting LLM attention, concentrating the model's focus on actual field names and values. Typical reduction: 30-60% fewer tokens with improved reasoning quality.

- **Default-on** for tool results and SQL query output
- Needs the `toon_format` package: included in the Docker image; with a PyPI install, add it (`--with toon_format`)
- Graceful JSON fallback if TOON produces larger output or `toon_format` isn't installed
- Disable globally: `API_AGENT_TOON_TOOL_RESULTS_ENABLED=false`

---

## Recipe Learning

Agent learns reusable patterns from successful queries:

1. **Executes** — API calls + SQL via LLM reasoning
2. **Extracts** — LLM converts trace into parameterized template
3. **Caches** — Stores recipe keyed by (API, schema hash)
4. **Exposes** — Recipe becomes MCP tool (`r_{name}`) callable without LLM

```mermaid
flowchart LR
    subgraph First["First Query via {prefix}_query"]
        Q1["'Top 5 users by age'"]
        A1["Agent reasons"]
        E1["API + SQL"]
        R1["Recipe extracted"]
    end

    subgraph Tools["MCP Tools"]
        T["r_get_top_users<br/>params: {limit}"]
    end

    subgraph Reuse["Direct Call"]
        Q2["r_get_top_users({limit: 10})"]
        X["Execute directly"]
    end

    Q1 --> A1 --> E1 --> R1 --> T
    Q2 --> T --> X
```

Recipes auto-expire on schema changes. Disable with `API_AGENT_ENABLE_RECIPES=false`.

---

## Providers

Ratatoskr supports multiple LLM providers through a thin abstraction layer.

### OpenAI (default)

```bash
OPENAI_API_KEY=sk-... uv run api-agent --host 127.0.0.1
```

### Anthropic (Claude)

```bash
# Via CLI
uv run api-agent --host 127.0.0.1 --provider anthropic --api-key sk-ant-...

# Via env vars
API_AGENT_PROVIDER=anthropic ANTHROPIC_API_KEY=sk-ant-... uv run api-agent --host 127.0.0.1

# Custom model
uv run api-agent --host 127.0.0.1 --provider anthropic --model claude-opus-4-20250514
```

### Local Models (Ollama, LM Studio, vLLM)

```bash
# Ollama
uv run api-agent --host 127.0.0.1 --provider openai-compat \
  --base-url http://localhost:11434/v1 \
  --model llama3

# LM Studio
uv run api-agent --host 127.0.0.1 --provider openai-compat \
  --base-url http://localhost:1234/v1 \
  --model local-model

# vLLM
uv run api-agent --host 127.0.0.1 --provider openai-compat \
  --base-url http://gpu-server:8000/v1 \
  --model mistral-7b
```

With `ratatoskr-multi`, put the same settings in the instances file:

```toml
[defaults]
provider = "openai-compat"
model = "llama3"
env = { API_AGENT_BASE_URL = "http://localhost:11434/v1" }
```

> **Note:** Local models must support tool/function calling for full functionality.
> If an endpoint doesn't support tools, the agent will retry without them (graceful degradation).

---

## Reference

### Headers

| Header                 | Required | Description                                                |
| ---------------------- | -------- | ---------------------------------------------------------- |
| `X-Target-URL`         | Yes      | GraphQL endpoint OR OpenAPI spec URL                       |
| `X-API-Type`           | Yes      | `graphql` or `rest`                                        |
| `X-Target-Headers`     | No       | JSON auth headers, e.g. `{"Authorization": "Bearer xxx"}`  |
| `X-API-Name`           | No       | Override tool name prefix (default: auto-generated)        |
| `X-Base-URL`           | No       | Override base URL for REST API calls. Its query string is sent with every call; for APIs that route by query, put `{path}` where the path goes (`https://example.com/?rest_route={path}`) |
| `X-Allow-Unsafe-Paths` | No       | Header string containing JSON array of `fnmatch` globs (`*`, `?`) for POST/PUT/DELETE/PATCH |
| `X-Poll-Paths`         | No       | Header string containing JSON array of polling path patterns (enables poll tool) |
| `X-Include-Result`     | No       | Include full uncapped `result` field in output             |
| `X-Allow-Endpoints`    | No       | JSON array of glob patterns narrowing the endpoint allowlist (fails closed: `[]` or invalid blocks all) |

#### Where credentials can go

Target headers carry credentials, so the URLs they travel to are checked:

- `X-Base-URL` (and `API_AGENT_DEFAULT_BASE_URL`) gets the same checks as `X-Target-URL`: allowed scheme, no private/metadata IPs, and `API_AGENT_ALLOWED_TARGET_HOSTS` when set. For REST, list both the spec host and the API host there.
- An OpenAPI `servers` entry is used only if it is on the spec's own origin (relative entries are resolved against the spec URL). A server on another origin is ignored with a `openapi_server_cross_origin_ignored` warning; set `X-Base-URL` or `API_AGENT_DEFAULT_BASE_URL` to use it. Specs loaded from local files are trusted.
- `API_AGENT_DEFAULT_TARGET_HEADERS` are sent only to the default target: if a client supplies its own `X-Target-URL` or `X-Base-URL`, the defaults are withheld (`default_target_headers_withheld`).

#### Header value examples

`X-Allow-Unsafe-Paths` and `X-Poll-Paths` use the same escaping format: JSON array encoded as a header string.

**MCP config (JSON):**
```json
{
  "headers": {
    "X-Allow-Unsafe-Paths": "[\"/search\", \"/api/*/query\", \"/jobs/*/cancel\"]",
    "X-Poll-Paths": "[\"/search\", \"/trips/*/status\"]"
  }
}
```

**`X-Allow-Unsafe-Paths` pattern examples:**
- `"/search"` exact path
- `"/api/*/query"` one wildcard segment
- `"/jobs/*"` any suffix under `/jobs/`

**`X-Poll-Paths` pattern examples:**
- `"/search"` exact polling path
- `"/trips/*/status"` wildcard polling path

`X-Poll-Paths` enables polling guidance/tooling; `X-Allow-Unsafe-Paths` controls unsafe method allowlist.

#### Environment placeholders (`${NAME}`)

To keep secrets and per-environment URLs out of version-controlled MCP client configs, set
`API_AGENT_HEADER_ENV_INTERPOLATION=true` on the server. `${NAME}` in `X-Target-URL`,
`X-Base-URL` and `X-Target-Headers` values is then filled from the server env var
`API_AGENT_HDR_<NAME>`:

```bash
API_AGENT_HEADER_ENV_INTERPOLATION=true
API_AGENT_HDR_MY_TOKEN=s3cret
```
```json
{ "headers": { "X-Target-Headers": "{\"Authorization\": \"Bearer ${MY_TOKEN}\"}" } }
```

Only `API_AGENT_HDR_*` variables are readable — header values come from the client, so
`${API_AGENT_API_KEY}` (or any other unprefixed name) is left untouched rather than handing
server secrets to a client-chosen host. Unknown names stay literal. Expanded URLs still pass
the SSRF checks, and other headers are never expanded.

**Escaping quick check (same for both headers):**
- wrong: `"X-Allow-Unsafe-Paths": "["/search"]"`
- right: `"X-Allow-Unsafe-Paths": "[\"/search\"]"`

### MCP Tools

**Core tools** (2 per API):

| Tool               | Input                                                          | Output                          |
| ------------------ | -------------------------------------------------------------- | ------------------------------- |
| `{prefix}_query`   | Natural language question                                      | `{ok, data, queries/api_calls}` |
| `{prefix}_execute` | GraphQL: `query`, `variables` / REST: `method`, `path`, params | `{ok, data}`                    |

Tool names auto-generated from URL (e.g., `example_query`). Override with `X-API-Name`.

**Recipe tools** (dynamic, added as recipes are learned):

| Tool               | Input                              | Output |
| ------------------ | ---------------------------------- | ------ |
| `r_{recipe_slug}`  | flat recipe-specific params, `return_directly` (bool) | CSV or `{ok, data, executed_queries/calls}` |

Cached pipelines, no LLM reasoning. Appear after successful queries. Clients notified via `tools/list_changed`.

### CLI Arguments

| Argument       | Description                                              |
| -------------- | -------------------------------------------------------- |
| `--provider`   | LLM provider: `openai`, `anthropic`, or `openai-compat`  |
| `--model`      | Model name (default: provider-specific)                  |
| `--api-key`    | API key (overrides env vars)                             |
| `--base-url`   | Custom LLM endpoint (required for `openai-compat`)       |
| `--port`       | Server port (default: 3000)                              |
| `--host`       | Server host (default: 0.0.0.0)                           |
| `--transport`  | MCP transport: `http`, `streamable-http`, `sse`           |
| `--profile`    | Config profile: `local` (relaxes security for local dev)  |
| `--debug`      | Enable debug logging                                     |

CLI arguments override environment variables.

### Configuration (env vars)

| Variable                       | Required | Default                   | Description                        |
| ------------------------------ | -------- | ------------------------- | ---------------------------------- |
| `API_AGENT_PROVIDER`           | No       | `openai`                  | LLM provider (`openai`, `anthropic`, `openai-compat`) |
| `API_AGENT_API_KEY`            | **Yes**  | -                         | API key for `PROVIDER`. If unset, the provider's own variable is used: `ANTHROPIC_API_KEY` for `anthropic`, `OPENAI_API_KEY` otherwise |
| `API_AGENT_BASE_URL`           | No*      | -                         | Custom LLM endpoint (*required for `openai-compat`) |
| `API_AGENT_MODEL_NAME`         | No       | (provider default)        | Model name                         |
| `API_AGENT_PORT`               | No       | 3000                      | Server port                        |
| `API_AGENT_ENABLE_RECIPES`     | No       | true                      | Enable recipe learning & caching   |
| `API_AGENT_RECIPE_CACHE_SIZE`  | No       | 64                        | Max cached recipes (LRU eviction)  |
| `API_AGENT_ALLOW_ENDPOINTS_REST` | No     | -                         | CSV glob patterns for REST endpoint allowlist |
| `API_AGENT_ALLOW_ENDPOINTS_GRAPHQL` | No  | -                         | CSV glob patterns for GraphQL endpoint allowlist |
| `API_AGENT_ALLOW_ENDPOINTS_GRPC` | No     | -                         | CSV glob patterns for gRPC endpoint allowlist |
| `API_AGENT_PROFILE`            | No       | -                         | Config profile (`local` = relax for local dev) |
| `API_AGENT_HEADER_ENV_INTERPOLATION` | No | false                    | Fill `${NAME}` in target URL/headers from `API_AGENT_HDR_<NAME>` ([details](#environment-placeholders-name)) |
| `API_AGENT_SCHEMA_REDUCTION_PROVIDER` | No | (inherits `PROVIDER`)    | LLM provider for schema reduction  |
| `API_AGENT_SCHEMA_REDUCTION_MODEL` | No    | (provider default)        | Model for schema reduction         |
| `API_AGENT_SCHEMA_REDUCTION_API_KEY` | No  | (inherits `API_KEY`)     | API key for schema reduction LLM. If `SCHEMA_REDUCTION_PROVIDER` differs from `PROVIDER`, `API_KEY` is inherited only together with `BASE_URL` (a gateway); otherwise that provider's own variable is used. If you set this key and `BASE_URL`, set `SCHEMA_REDUCTION_BASE_URL` too, or schema reduction is skipped |
| `API_AGENT_SCHEMA_REDUCTION_BASE_URL` | No | (inherits `BASE_URL`)    | Endpoint for schema reduction LLM (same rule) |
| `API_AGENT_CORS_ALLOWED_ORIGINS` | No     | (empty)                   | Comma-separated browser origins allowed to call the server; requests from any other `Origin` get 403. Empty refuses all browsers, `*` allows any. Non-browser MCP clients are unaffected. |
| `API_AGENT_HTTP_MAX_RESPONSE_BYTES` | No  | 10000000                  | Max size of any outbound response (spec, API call) |
| `API_AGENT_HTTP_TOTAL_TIMEOUT` | No       | 60                        | Max wall-clock seconds per outbound request |
| `OTEL_EXPORTER_OTLP_ENDPOINT`  | No       | -                         | OpenTelemetry metrics and traces   |

**Provider defaults:**

| Provider        | Default model               | API key env var     |
| --------------- | --------------------------- | ------------------- |
| `openai`        | `gpt-4o`                    | `OPENAI_API_KEY`    |
| `anthropic`     | `claude-sonnet-4-20250514`  | `ANTHROPIC_API_KEY` |
| `openai-compat` | `gpt-4o`                    | `OPENAI_API_KEY` (optional; sent to your endpoint if set) |

### Local development

Use `PROFILE=local` (or `--profile local`) to set sensible defaults for local dev:

```bash
# All three of these are set automatically:
#   BLOCK_PRIVATE_IPS=false    (allow localhost targets)
#   LOG_FORMAT=console         (human-readable logs)
#   SCHEMA_REDUCTION_ENABLED=false  (no cloud key needed)

uv run api-agent --host 127.0.0.1 --profile local \
  --provider openai-compat \
  --base-url http://localhost:11434/v1 \
  --model llama3
```

Explicit env vars always override profile defaults (e.g., `BLOCK_PRIVATE_IPS=true` wins even with `PROFILE=local`).

---

## Endpoint Allowlisting

Large APIs (500+ endpoints) can overwhelm LLM context, and agents should only reach what they are permitted to. Endpoint allowlisting does both: it filters schemas **before the LLM sees them**, and it is **enforced at call time** on every outbound path (the `_execute` tool, recipe tools and the agents' own calls), before any request is sent.

### Config (ops ceiling)

Set per-protocol env vars with comma-separated [fnmatch](https://docs.python.org/3/library/fnmatch.html) glob patterns:

```bash
API_AGENT_ALLOW_ENDPOINTS_REST="GET /users/*,GET /accounts/*"
API_AGENT_ALLOW_ENDPOINTS_GRAPHQL="Query.users*,Query.accounts*"
API_AGENT_ALLOW_ENDPOINTS_GRPC="myapp.UserService/*,myapp.AccountService/*"
```

### Per-session header (narrows config)

Clients send `X-Allow-Endpoints` as a JSON array of glob patterns:

```json
{ "X-Allow-Endpoints": "[\"GET /users/*\"]" }
```

**Intersection semantics:** When both config and header are set, an endpoint must match a pattern from **each**. The header can only narrow the config ceiling, never widen it.

**The header fails closed.** An absent or blank header means "no narrowing". An explicit empty list `[]`, invalid JSON, a non-list value, or a list containing any non-string entry **blocks every endpoint** for that request (and logs a warning).

### Match target format

| Protocol | Format | Examples |
| -------- | ------ | -------- |
| REST     | `METHOD /path` | `GET /users/*`, `POST /search`, `* /api/v2/*` |
| GraphQL  | `Query.fieldName` | `Query.users`, `Query.account*` |
| gRPC     | `package.Service/Method` | `myapp.UserService/*`, `myapp.*/Get*` |
| MCP      | `tool_name` | `read_*`, `list_files` |

REST calls are matched on the concrete path (and on the OpenAPI template when every path parameter is a single segment). While an allowlist is active, paths with `.`/`..`/empty segments, encoded `.` `/` `\`, `?` or `#` are refused. GraphQL documents are parsed: every root field of every operation (through fragments and aliases) must be allowed, only `query` operations pass, and `__schema`/`__type` introspection is refused.

### Behavior

- **No config + no header** = all endpoints exposed (default)
- **Header is `[]` or invalid** = nothing exposed or callable for that request
- **Allowlist active, some match** = agent sees only matching endpoints
- **Allowlist active, none match** = clear error returned (agent does not run)
- **`search_schema()`** operates on the filtered schema — blocked endpoints are invisible

---

## Roadmap

Planned improvements (contributions welcome):

- [ ] **Streaming responses** — Stream agent reasoning and partial results to MCP clients
- [ ] **Mutation support** — Controlled write operations with confirmation flows
- [ ] **Schema caching** — Cache introspected schemas to reduce startup latency
- [ ] **Multi-API joins** — Query across multiple APIs in a single request
- [ ] **Recipe sharing** — Export/import learned recipes between instances
- [ ] **WebSocket subscriptions** — Support GraphQL subscriptions for real-time data
- [ ] **Plugin system** — Custom pre/post-processing hooks for API responses

## Development

```bash
git clone https://github.com/stand-sure/ratatoskr.git
cd ratatoskr
uv sync --group dev --group toon
uv run pytest tests/ -v      # Tests (1412 passing)
uv run ruff check api_agent/  # Lint
uv run ty check               # Type check
```

## Kubernetes

Kustomize manifests are in `deploy/`:

```
deploy/
  base/          # Deployment + Service (1 replica)
  overlays/
    production/  # 2 replicas, PDB, topology spread
```

**Requirements:** Kubernetes >= 1.21 (production overlay uses `policy/v1` PodDisruptionBudget).

**Probes:**
- `/health` — liveness (process alive)
- `/ready` — readiness (config valid, API key present for cloud providers; `openai-compat` providers like Ollama/vLLM don't require a key)

## Observability

See where the time and the tokens go. Ratatoskr counts requests, tokens and turns, times each stage, and can trace one question from start to finish.

- **Collector:** set `OTEL_EXPORTER_OTLP_ENDPOINT` to send OpenTelemetry metrics and traces. Works with Jaeger, Zipkin, Grafana Tempo and Arize Phoenix.
- **Prometheus:** install the `prometheus` extra and read `/metrics` on the server's port.

[Observability](https://github.com/stand-sure/ratatoskr/blob/main/docs/observability.md) lists every metric and span, with starter queries.

---

## Origin & Attribution

Ratatoskr is a fork of **[api-agent](https://github.com/agoda-com/api-agent)** by [Agoda](https://github.com/agoda-com), licensed under the [MIT License](https://github.com/stand-sure/ratatoskr/blob/main/LICENSE).

The core architecture — FastMCP server, dynamic tool naming, agent orchestration, DuckDB post-processing, and recipe learning — is entirely Agoda's work. Ratatoskr extends it with:

- **Polyglot LLM support** — Anthropic, OpenAI, and OpenAI-compatible providers via a pluggable `LLMProvider` abstraction
- **Token-Optimized Output (TOON)** — Strips JSON punctuation noise to improve LLM attention quality with 30-60% fewer tokens
- **Schema reduction** — 3-layer pipeline (keyword ranking, TOON, AI) using any configured LLM provider, not just Anthropic
- **Local dev profile** — `PROFILE=local` collapses three manual overrides into one env var
- **Expanded test coverage** — 1412 tests covering orchestration, safety boundaries, configuration contracts, and provider SDK surfaces
- **GraphQL partial success fix** — Returns both `data` and `errors` when both present, per the GraphQL specification

The name **Ratatoskr** comes from the Norse squirrel who runs up and down Yggdrasil carrying messages between realms — a fitting metaphor for a universal API-to-LLM bridge.

### Trademark

**Ratatoskr™** and the Ratatoskr icons are trademarks of the project maintainers, used for this software. The MIT License covers the code, not the name or icons: a fork needs its own name and icons. See [TRADEMARK.md](https://github.com/stand-sure/ratatoskr/blob/main/TRADEMARK.md).

**Upstream:** [agoda-com/api-agent](https://github.com/agoda-com/api-agent) &middot; [Blog post](https://medium.com/agoda-engineering/how-to-convert-any-api-to-mcp-with-zero-code-and-zero-deployments-using-apiagent-fa494de8eaee)
