# Observability: Ratatoskr

When an agent's question is slow, costs too much or comes back wrong, you want to know where the time and the tokens
went. Ratatoskr counts requests, tokens and turns, times each stage, and can trace a single question from start to finish.

- **Service name (`service.name`):** `api-agent`; change it with `API_AGENT_SERVICE_NAME`
- **Health endpoints:** `/health` (the process answers) and `/ready` (the provider is configured; 503 if not), on the
  server's port, 3000 by default
- **Metrics endpoint:** `/metrics` on the same port, if the `prometheus` extra is installed
- **Logs:** structured, one JSON object per line; `API_AGENT_LOG_FORMAT=console` makes them readable

```mermaid
flowchart LR
    R["Ratatoskr"] -->|"metrics and traces, OTLP over HTTP"| C["OpenTelemetry collector"]
    P["Prometheus"] -->|"GET /metrics"| R
    C --> B["Grafana, Jaeger, Phoenix, ..."]
    P --> B
```

## Turn it on

There are two ways, and you can use both.

**Send to a collector.** One variable turns on both metrics and traces:

```bash
OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318 uv run api-agent
```

Use the collector's HTTP port and no path. Ratatoskr adds `/v1/metrics` and `/v1/traces`.

**Let Prometheus collect.** This gives you metrics only, and no variable is needed:

```bash
pip install "api-agent-ratatoskr[prometheus]"    # or, from a checkout: uv sync --extra prometheus
curl http://localhost:3000/metrics
```

The published Docker image doesn't include this extra, so `/metrics` isn't there. Use the collector with Docker.

`/metrics` has no sign-in and shares the port with the MCP server, which listens on all interfaces by default. Keep that
port off the public internet.

## Configuration

| Environment variable | Default | Purpose |
| --- | --- | --- |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset (off) | Base OTLP/HTTP endpoint. `API_AGENT_OTEL_EXPORTER_OTLP_ENDPOINT` also works |
| `API_AGENT_METRICS_EXPORT_INTERVAL_MS` | `30000` | How often metrics are sent to the collector |
| `API_AGENT_SERVICE_NAME` | `api-agent` | The `service.name` on metrics and traces. Give each instance its own |
| `API_AGENT_LOG_FORMAT` | `json` | `json` or `console` |

## Emitted metrics

The second column is the name to query in Prometheus when you collect from `/metrics`. A few of them repeat their unit,
and that is how the exporter writes them.

| OpenTelemetry name | Prometheus name | Type | Labels | Meaning |
| --- | --- | --- | --- | --- |
| `api_agent.requests.total` | `api_agent_requests_total` | counter | `protocol`, `status` | Questions answered |
| `api_agent.request.duration_ms` | `api_agent_request_duration_ms_milliseconds` | histogram | `protocol` | Time for a whole question |
| `api_agent.llm.tokens.total` | `api_agent_llm_tokens_total` | counter | `provider`, `token_type` | Tokens used |
| `api_agent.llm.turns` | `api_agent_llm_turns` | histogram | `agent_type` | Model turns per question |
| `api_agent.schema.fetch_duration_ms` | `api_agent_schema_fetch_duration_ms_milliseconds` | histogram | `protocol` | Time to get the API's schema |
| `api_agent.duckdb.duration_ms` | `api_agent_duckdb_duration_ms_milliseconds` | histogram | `operation` | Time for SQL over the results |
| `api_agent.toon.compressions.total` | `api_agent_toon_compressions_encodings_total` | counter | | Responses sent as TOON |
| `api_agent.toon.fallbacks.total` | `api_agent_toon_fallbacks_total` | counter | | Responses left as JSON, because TOON didn't help or failed |
| `api_agent.toon.chars_saved.total` | `api_agent_toon_chars_saved_chars_total` | counter | | Characters saved by TOON |
| `api_agent.toon.compression_ratio` | `api_agent_toon_compression_ratio` | histogram | | TOON size divided by JSON size; lower is better |
| `api_agent.schema_reduction.suspected_injection.total` | `api_agent_schema_reduction_suspected_injection_detections_total` | counter | `marker` | AI-shortened schemas thrown away because they looked like prompt injection |

Label values: `protocol` and `agent_type` are `graphql`, `rest`, `grpc` or `mcp`. `status` is `ok` or `error`.
`token_type` is `prompt` or `completion`. `operation` is `sql_query`.

Three things to know before you build a dashboard:

- A metric appears after its first use, so a fresh server shows few of them.
- Time buckets stop at 10 seconds. Questions often take longer, and a percentile then reads 10 seconds however long they
  took. Use the average for request time.
- All compression ratios fall in the lowest bucket, so use the average there too.

Some OpenAI-compatible servers don't report token usage. Nothing is counted for them, which isn't the same as zero cost.

## Emitted spans

Traces are sent only to a collector.

| Span | Attributes | Covers |
| --- | --- | --- |
| `agent.tool_loop` | `agent_type` | The model's whole run for one question |
| `schema.fetch` | `protocol` | Getting the API's schema |
| `mcp.call_tool` | `tool_name` | One call to an upstream MCP server |
| `duckdb.execute_sql` | | One SQL query over the results |
| `toon.encode` | `toon.original_chars`, `toon.toon_chars`, `toon.applied`, `toon.reduction_pct` | One attempt to compress a response |

To see each model call as well, install `openinference-instrumentation-openai` or
`openinference-instrumentation-anthropic` beside Ratatoskr. It finds them by itself. Those spans can include prompts and
answers, so send them only where that is acceptable.

## Quick debug queries

```promql
# Share of questions that fail, by kind of API
sum by (protocol) (rate(api_agent_requests_total{status="error"}[5m]))
  / sum by (protocol) (rate(api_agent_requests_total[5m]))

# Average time per question, in seconds
sum by (protocol) (rate(api_agent_request_duration_ms_milliseconds_sum[5m]))
  / sum by (protocol) (rate(api_agent_request_duration_ms_milliseconds_count[5m])) / 1000

# Tokens per hour, by provider
sum by (provider, token_type) (increase(api_agent_llm_tokens_total[1h]))

# Average size after TOON, where 0.6 means 40% smaller
sum(rate(api_agent_toon_compression_ratio_sum[1h])) / sum(rate(api_agent_toon_compression_ratio_count[1h]))
```

**LogQL**, if you ship the logs to Loki:

```logql
{service_name="api-agent"} | json | level="error"
```

## The short version

1. Set `OTEL_EXPORTER_OTLP_ENDPOINT` for metrics and traces, or install the `prometheus` extra and read `/metrics`.
2. Graph the error share, the average time and the tokens per hour.
3. Alert on any `api_agent_schema_reduction_suspected_injection_detections_total`, since it means an API's schema may
   be trying to steer the model.
