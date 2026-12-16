# Using a running ratatoskr

## The tools

Each instance exposes two tools, plus recipe tools it learns over time.

| Tool | Give it | Use it for |
|---|---|---|
| `<prefix>_query` | `question`: a plain-language question | Almost everything. The agent finds the right calls, follows references, and can join, filter and aggregate results in SQL. |
| `<prefix>_execute` | GraphQL: `query`, `variables`. REST: `method`, `path` and parameters. | A call you already know exactly, such as one the `_query` tool showed you. No LLM involved. |
| `r_<recipe>` | The recipe's own parameters, plus `return_directly` | Repeating a question it has answered before, with new values. No LLM, so fast and cheap. `return_directly=true` returns CSV. |

**Tool names come from the target's hostname, not the instance name.** Generic
parts (`com`, `io`, `is`, `net`, `org`, `api`, `dev`, `qa`, `internal`,
`privatecloud`) are dropped, and the rest are joined with `_` and cut to 32
characters. `https://swapi-graphql.netlify.app/graphql` gives
`swapi_graphql_netlify_app_query`; `https://api.github.com/graphql` gives
`github_query`. A client can choose the prefix with the `X-API-Name` header.

In Claude Code the full name also carries the server name given to
`claude mcp add`, for example `mcp__starwars__swapi_graphql_netlify_app_query`.

## Asking good questions

- Ask for the answer you want, in one question, including any filtering, sorting,
  counting or joining: "the 5 films with the most planets, with planet counts".
  The agent does the joins in SQL; several small questions cost more turns.
- Name the fields you need. Results are capped at about 32,000 characters, so
  "names and release dates" beats "everything about films".
- Say what to do about scale: "first 100", "only open invoices since June".
- If a result looks truncated or partial, ask a narrower follow-up rather than
  repeating the question.
- The agent has at most 30 turns per question (`API_AGENT_MAX_AGENT_TURNS`).

## Reading the answer

`_query` returns `ok`, the answer `data`, and the calls it made (`queries` for
GraphQL, `api_calls` for REST). Reuse those calls with `_execute` when you need
the same data again exactly. Output may be in TOON, a compact table format with a
`[success:true format:toon]` first line; read it as a table.

GraphQL results can include both `data` and `errors` (partial success). Report the
errors; don't treat the whole answer as failed.

## Safety you can rely on

- GraphQL: only queries run; mutations are refused.
- REST: only GET runs unless the client sends `X-Allow-Unsafe-Paths`, a JSON array
  of path globs such as `["/search", "/jobs/*/cancel"]`.
- If the instance has an endpoint allowlist, endpoints outside it are invisible to
  the agent and refused by `_execute`. A request for one fails with a clear error;
  tell the user which endpoint was refused rather than working around it.
