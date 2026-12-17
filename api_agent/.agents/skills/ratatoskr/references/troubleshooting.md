# Troubleshooting ratatoskr

| Message or symptom | Cause and fix |
|---|---|
| `instance '...': host '...' is a private address, which ratatoskr blocks by default` (from `validate` or `up`) | The instance's `url` or `base_url` is `localhost`, `*.localhost` or a private IP. Add `env = { API_AGENT_BLOCK_PRIVATE_IPS = "false" }` to that instance if the user means to reach it (setup.md). |
| `Host 'localhost' resolves to private/internal IP: ...` or `Private/internal IP addresses are blocked: ...` | At query time: the target is on this machine or a private network. Add `env = { API_AGENT_BLOCK_PRIVATE_IPS = "false" }` to that instance (setup.md). |
| `Failed to load OpenAPI schema from <url>: <reason>` (or `GraphQL schema`) when listing tools | The client reached ratatoskr, but ratatoskr couldn't read the API's schema, so it offers no tools. `connection refused`: the API isn't running, or the port is wrong. `HTTP 404`: wrong path, or the API publishes no spec. `HTTP 401`/`403`: set the instance's `headers`. `not an OpenAPI 3.x document` or `Swagger 2.0`: point `url` at an OpenAPI 3.x spec; a REST API without one can't be used. Older versions gave no reason, and some clients showed only `Internal server error`. |
| `ratatoskr-multi: '...' has no API schema yet: <reason>` after `all instances ready` | The MCP server is up but its REST API's spec couldn't be read at start-up. Same reasons and fixes as the row above. No restart needed: it retries on each client request. |
| `Host '...' not in allowed target hosts` | The agent tried a host outside the instance's allowlist, often a REST API on a different host from its spec. Set `base_url`, or add the host to `allowed_hosts`. |
| `instance '...': undefined variable(s): ...` | A `${VAR}` in the file isn't set in the shell running `ratatoskr-multi`. Export it or run under `fnox exec --`. Don't paste the value into the file. |
| `ratatoskr-multi: port(s) already in use: name:port` | Something else is on that port. Pick another `port` or `base_port`. |
| `ratatoskr-multi: 'name' exited during start-up` / `not healthy: name` | Read that instance's `[name]` log lines above the message; usually a missing LLM key or a bad URL. |
| `file: 'version' must be 1`, `'name' must match ...`, `unknown key '...'` | The instances file is malformed; `ratatoskr-multi validate` lists every problem at once. |
| `Mutations are not allowed (read-only mode)` | GraphQL writes are never run. Tell the user; there is no switch. |
| `POST method not allowed (read-only mode). Use X-Allow-Unsafe-Paths header.` | REST writes need the client to send `X-Allow-Unsafe-Paths` with the allowed path globs. Only add it if the user wants writes. |
| `Endpoint '...' is not in the endpoint allowlist`, or the agent can't see an operation | The instance's `allow_endpoints` (or the client's `X-Allow-Endpoints`) excludes it. Widen it only if the user agrees. An `X-Allow-Endpoints` of `[]` or invalid JSON blocks everything. |
| Answer cut short, or "truncated" | Results are capped at about 32,000 characters. Ask for fewer fields or rows, or an aggregate. |
| Browser call gets 403 | Unlisted `Origin`. Set `API_AGENT_CORS_ALLOWED_ORIGINS`; MCP clients that aren't browsers are unaffected. |
| Tools named differently than expected | Names come from the target's hostname; see using.md. |
