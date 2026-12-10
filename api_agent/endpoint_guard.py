"""Call-time endpoint allowlist enforcement.

``filtering`` trims the schema the LLM is *shown*. This module decides what may be
*called*: every outbound path (direct ``_execute`` tool, recipe runner, agent tools)
asks it before any network I/O. Same patterns, same intersection semantics
(``filtering.is_endpoint_allowed``), same endpoint keys as the schema filters:

- REST:    ``"METHOD /path"``          (``filter_openapi_spec``)
- GraphQL: ``"Query.field"``           (``filter_graphql_schema``)
- gRPC:    ``"package.Service/Method"`` (``filter_grpc_services``)
- MCP:     ``"tool_name"``

Each ``*_refusal`` returns ``None`` when the call may proceed, else an error message.
With no allowlist configured (both pattern sets ``None``) nothing new is refused.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Literal

import structlog
from graphql import (
    FieldNode,
    FragmentDefinitionNode,
    FragmentSpreadNode,
    GraphQLError,
    InlineFragmentNode,
    OperationDefinitionNode,
    OperationType,
    SelectionSetNode,
    parse,
)

from .config import settings
from .filtering import is_endpoint_allowed, matches_any_pattern, parse_config_allowlist

if TYPE_CHECKING:
    from .context import RequestContext

logger = structlog.get_logger(__name__)

Protocol = Literal["rest", "graphql", "grpc", "mcp"]
Patterns = tuple[str, ...] | None
EndpointAllowlist = tuple[Patterns, Patterns]

_CONFIG_SETTING: dict[str, str] = {
    "rest": "ALLOW_ENDPOINTS_REST",
    "graphql": "ALLOW_ENDPOINTS_GRAPHQL",
    "grpc": "ALLOW_ENDPOINTS_GRPC",
    "mcp": "ALLOW_ENDPOINTS_MCP",
}

_HINT = "Check {setting} config and X-Allow-Endpoints header."


def allowlist_for(protocol: Protocol, ctx: RequestContext | None) -> EndpointAllowlist:
    """Resolve (config, header) patterns exactly as the agents' schema filters do."""
    config = parse_config_allowlist(getattr(settings, _CONFIG_SETTING[protocol]))
    header = (ctx.allow_endpoints or None) if ctx is not None else None
    return config, header


def _active(config: Patterns, header: Patterns) -> bool:
    return config is not None or header is not None


def _refuse(protocol: Protocol, key: str, config: Patterns, header: Patterns, why: str = "") -> str:
    refused_by = [
        name
        for name, pats in (("config", config), ("header", header))
        if not matches_any_pattern(key, pats)
    ]
    # Endpoint key and which list refused it; never the pattern values themselves.
    logger.warning(
        "endpoint_refused",
        protocol=protocol,
        endpoint=key,
        refused_by=refused_by,
        reason=why or None,
    )
    detail = f" ({why})" if why else ""
    return f"Endpoint '{key}' is not in the endpoint allowlist{detail}. " + _HINT.format(
        setting=_CONFIG_SETTING[protocol]
    )


# ---------------------------------------------------------------------------
# REST
# ---------------------------------------------------------------------------

# Encoded '.', '/', '\' — would let a path match one pattern and resolve to another.
_ENCODED_SMUGGLE = re.compile(r"%(2e|2f|5c)", re.IGNORECASE)


def _unsafe_path_shape(path: str) -> str | None:
    if any(ch in path for ch in ("?", "#", "\\")):
        return "path must not contain '?', '#' or '\\'"
    if _ENCODED_SMUGGLE.search(path):
        return "path must not contain encoded '.', '/' or '\\'"
    segments = path.split("/")[1:] if path.startswith("/") else path.split("/")
    for seg in segments[:-1] if segments and segments[-1] == "" else segments:
        if seg in ("", ".", ".."):
            return "path must not contain empty, '.' or '..' segments"
    return None


def _substitute(path: str, path_params: dict[str, Any] | None) -> str:
    # Mirrors rest.client._build_url so we check the path that is actually requested.
    if path_params:
        for key, value in path_params.items():
            path = path.replace(f"{{{key}}}", str(value))
    return path


def _params_are_single_segments(path_params: dict[str, Any] | None) -> bool:
    # Every value, not just those whose placeholder is in the template: substitution is
    # sequential, so id="{x}" lets a later key fill a placeholder the template never had.
    for value in (path_params or {}).values():
        text = str(value)
        if any(ch in text for ch in "/\\{}") or text in ("", ".", ".."):
            return False
    return True


def rest_refusal(
    method: str,
    path: str,
    path_params: dict[str, Any] | None,
    config: Patterns,
    header: Patterns,
) -> str | None:
    """Refuse a REST call outside the allowlist.

    Allowed when the concrete (substituted) path matches, or when the template path
    matches, every path_param value is a single segment free of '{'/'}', and the
    concrete path has as many segments as the template. Traversal and
    encoded separators are refused outright while an allowlist is active.
    """
    if not _active(config, header):
        return None

    method = method.upper()
    template = "/" + path.lstrip("/")
    concrete = _substitute(template, path_params)
    concrete_key = f"{method} {concrete}"

    shape_problem = _unsafe_path_shape(concrete)
    if shape_problem or not _params_are_single_segments(path_params):
        return _refuse(
            "rest", concrete_key, config, header, shape_problem or "path parameter spans segments"
        )

    if is_endpoint_allowed(concrete_key, config, header):
        return None
    same_shape = template.count("/") == concrete.count("/")
    if (
        template != concrete
        and same_shape
        and is_endpoint_allowed(f"{method} {template}", config, header)
    ):
        return None
    return _refuse("rest", concrete_key, config, header)


# ---------------------------------------------------------------------------
# GraphQL
# ---------------------------------------------------------------------------

_INTROSPECTION_ROOTS = {"__schema", "__type"}


def _root_fields(
    selection_set: SelectionSetNode,
    fragments: dict[str, FragmentDefinitionNode],
    seen: set[str],
) -> list[str]:
    names: list[str] = []
    for sel in selection_set.selections:
        if isinstance(sel, FieldNode):
            names.append(sel.name.value)  # real field name; aliases are ignored
        elif isinstance(sel, InlineFragmentNode):
            names.extend(_root_fields(sel.selection_set, fragments, seen))
        elif isinstance(sel, FragmentSpreadNode):
            name = sel.name.value
            if name in seen:
                continue
            seen.add(name)
            frag = fragments.get(name)
            if frag is None:
                names.append(f"...{name}")  # unknown fragment: refuse rather than guess
            else:
                names.extend(_root_fields(frag.selection_set, fragments, seen))
    return names


def graphql_refusal(query: str, config: Patterns, header: Patterns) -> str | None:
    """Refuse a GraphQL document touching any root field outside the allowlist.

    Every operation is checked; fragment spreads and inline fragments at the root are
    resolved; aliases are ignored. Only ``query`` operations may pass, ``__schema`` /
    ``__type`` are refused (they would reveal the filtered schema) and an unparseable
    document is refused — all only while an allowlist is active.
    """
    if not _active(config, header):
        return None

    try:
        doc = parse(query)
    except GraphQLError as e:
        return _refuse(
            "graphql", "<unparseable>", config, header, f"could not parse query: {e.message}"
        )

    fragments = {d.name.value: d for d in doc.definitions if isinstance(d, FragmentDefinitionNode)}
    operations = [d for d in doc.definitions if isinstance(d, OperationDefinitionNode)]
    if not operations:
        return _refuse("graphql", "<no operation>", config, header, "document has no operation")

    for op in operations:
        if op.operation is not OperationType.QUERY:
            key = f"{op.operation.value.capitalize()}.*"
            return _refuse("graphql", key, config, header, "only query operations are allowed")
        for field in _root_fields(op.selection_set, fragments, set()):
            if field == "__typename":
                continue
            key = f"Query.{field}"
            if field in _INTROSPECTION_ROOTS:
                return _refuse("graphql", key, config, header, "introspection is not allowed")
            if not is_endpoint_allowed(key, config, header):
                return _refuse("graphql", key, config, header)
    return None


# ---------------------------------------------------------------------------
# gRPC + MCP
# ---------------------------------------------------------------------------


def grpc_refusal(method_path: str, config: Patterns, header: Patterns) -> str | None:
    """Refuse a gRPC method (``package.Service/Method``) outside the allowlist."""
    if not _active(config, header):
        return None
    key = method_path.lstrip("/")
    return (
        None if is_endpoint_allowed(key, config, header) else _refuse("grpc", key, config, header)
    )


def mcp_refusal(tool_name: str, config: Patterns, header: Patterns) -> str | None:
    """Refuse an MCP tool call outside the allowlist."""
    if not _active(config, header):
        return None
    return (
        None
        if is_endpoint_allowed(tool_name, config, header)
        else _refuse("mcp", tool_name, config, header)
    )
