# Setting up ratatoskr

## One API per instance (recommended)

Run one instance per API with `ratatoskr-multi`. Each instance holds only its own
API's credentials, gets its own host allowlist and recipe store, and listens on
`127.0.0.1`. Clients only need a URL.

The quickest way to write the file is the setup page,
https://www.stand--sure.com/ratatoskr.html. It works in the browser, sends nothing
anywhere and writes secrets only as `${VAR}`. Or write it by hand:

```toml
version = 1

[defaults]
provider = "anthropic"   # anthropic | openai | openai-compat; key from ANTHROPIC_API_KEY / OPENAI_API_KEY
# model = "..."          # optional, else the provider default
base_port = 3941         # instances without `port` get 3941, 3942, ...

[[instance]]
name = "billing"                                  # [a-z][a-z0-9_-]{0,39}; the MCP server name
title = "Billing"                                 # optional display name
type = "rest"                                     # graphql | rest | grpc | mcp
url = "https://docs.example.com/billing/openapi.json"   # GraphQL endpoint, OpenAPI spec, grpc(s)://host:port, or MCP server
base_url = "https://api.example.com/billing"      # REST only, if the API is not on the spec's origin
headers = { Authorization = "Bearer ${BILLING_TOKEN}" }
allowed_hosts = ["files.example.com"]             # optional extra hosts it may call
allow_endpoints = ["GET /invoices*"]              # optional; narrows what the agent sees and calls
# port = 4000
# env = { API_AGENT_MAX_AGENT_TURNS = "20" }      # any API_AGENT_* setting, this instance only
```

`[defaults]` can also take `host`, `state_dir` and `env` (applied to every
instance). `ratatoskr-multi schema` prints the full JSON Schema.

### Secrets

Every `${VAR}` is filled from the environment of the shell running `up`; an unset
variable stops start-up with `undefined variable(s)`. Never write a literal token,
password, or `?api_key=...` value into the file. With fnox:
`fnox exec -- ratatoskr-multi up instances.toml`.

The LLM key comes from that environment too (`ANTHROPIC_API_KEY`,
`OPENAI_API_KEY`, or `API_AGENT_API_KEY`). For `openai-compat` (Ollama, LM Studio,
vLLM), set the endpoint with `[defaults] env = { API_AGENT_BASE_URL = "http://localhost:11434/v1" }`.

### An API on this machine or a private network

ratatoskr refuses private and loopback targets, including names that resolve to
them, such as `localhost`. Turn the block off for that instance only:

```toml
[[instance]]
name = "local-api"
type = "graphql"
url = "http://localhost:5082/graphql"
env = { API_AGENT_BLOCK_PRIVATE_IPS = "false" }
```

Without it, `ratatoskr-multi validate` and `up` stop with "host '...' is a private
address" when the host is `localhost`, `*.localhost` or a private IP. They don't
look names up, so another name that resolves to a private address only fails at
query time.

Prefer this to `API_AGENT_PROFILE = "local"` in `[defaults]`, which turns the block
off for every instance and also changes logging and schema reduction.

### Run it

```bash
ratatoskr-multi validate instances.toml      # "ok: N instance(s)"
ratatoskr-multi up instances.toml            # waits for every /health; Ctrl+C stops all
ratatoskr-multi mcp-config instances.toml --format claude   # prints the lines below
claude mcp add --transport http billing http://127.0.0.1:3941/mcp
```

Without installing: `uvx --from api-agent-ratatoskr ratatoskr-multi ...`.
`--format json` (the default) prints `mcpServers` JSON for other clients.

Run `up` from a directory with no `.env` file unless you want it applied to every
instance; each instance reads `.env` from the current directory.

## One instance, many APIs (client-chosen target)

`api-agent` on its own serves whatever API each client names in headers:
`X-Target-URL`, `X-API-Type` (`graphql`, `rest`, `grpc`, `mcp`), optional
`X-Target-Headers` (JSON), `X-API-Name`, `X-Base-URL`, `X-Allow-Unsafe-Paths`,
`X-Allow-Endpoints`. Credentials then live in every client's config, so prefer
`ratatoskr-multi` unless the user needs this.

```bash
uvx --from api-agent-ratatoskr api-agent --host 127.0.0.1 --provider anthropic --port 3000   # http://localhost:3000/mcp
```

## Settings worth knowing

| Setting | Effect |
|---|---|
| `API_AGENT_ALLOW_ENDPOINTS_REST` / `_GRAPHQL` / `_GRPC` | Comma-separated globs: `GET /users/*`, `Query.users*`, `pkg.Service/*`. Set per instance with `allow_endpoints`. |
| `API_AGENT_ALLOWED_TARGET_HOSTS` | Hosts the instance may call. `ratatoskr-multi` sets it from `url`, `base_url` and `allowed_hosts`. |
| `API_AGENT_BLOCK_PRIVATE_IPS` | `true` by default; see above. |
| `API_AGENT_ENABLE_RECIPES` | `true` by default: successful questions become `r_*` tools. |
| `API_AGENT_MAX_AGENT_TURNS` | Turns per question, default 30. |
| `API_AGENT_HTTP_TOTAL_TIMEOUT`, `API_AGENT_HTTP_MAX_RESPONSE_BYTES` | Per-request time limit (60 s) and size limit (10 MB). |
