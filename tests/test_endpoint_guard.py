"""Call-time endpoint allowlist enforcement.

Schema filtering decides what the LLM is *shown*. These tests pin down what may be
*called*: every outbound path (direct execute tool, recipe runner, agent tools) must
refuse endpoints outside ALLOW_ENDPOINTS_* / X-Allow-Endpoints, and must refuse them
before any network I/O happens.
"""

import pytest

from api_agent.endpoint_guard import (
    graphql_refusal,
    grpc_refusal,
    mcp_refusal,
    rest_refusal,
)

# ---------------------------------------------------------------------------
# REST
# ---------------------------------------------------------------------------


class TestRestRefusal:
    def test_no_allowlists_allows_everything(self):
        assert rest_refusal("GET", "/admin/secrets", None, None, None) is None

    def test_config_only_refuses_outside(self):
        err = rest_refusal("GET", "/admin/secrets", None, ("GET /users/*",), None)
        assert err is not None
        assert "GET /admin/secrets" in err

    def test_config_only_allows_inside(self):
        assert rest_refusal("GET", "/users/42", None, ("GET /users/*",), None) is None

    def test_header_only_refuses_outside(self):
        assert rest_refusal("GET", "/admin", None, None, ("GET /users/*",)) is not None

    def test_intersection_requires_both(self):
        cfg = ("GET /users/*", "GET /orders/*")
        hdr = ("GET /orders/*",)
        assert rest_refusal("GET", "/users/1", None, cfg, hdr) is not None
        assert rest_refusal("GET", "/orders/1", None, cfg, hdr) is None

    def test_method_is_case_insensitive(self):
        assert rest_refusal("get", "/users/1", None, ("GET /users/*",), None) is None

    def test_method_is_part_of_the_key(self):
        assert rest_refusal("DELETE", "/users/1", None, ("GET /users/*",), None) is not None

    def test_template_pattern_matches_templated_call(self):
        cfg = ("GET /users/{id}",)
        assert rest_refusal("GET", "/users/{id}", {"id": 42}, cfg, None) is None

    def test_concrete_call_matches_glob_pattern(self):
        cfg = ("GET /users/*",)
        assert rest_refusal("GET", "/users/{id}", {"id": 42}, cfg, None) is None

    @pytest.mark.parametrize("value", ["../admin", "..", ".", "42/secrets", "a\\b"])
    def test_path_param_cannot_escape_its_segment(self, value):
        cfg = ("GET /users/*", "GET /users/{id}")
        assert rest_refusal("GET", "/users/{id}", {"id": value}, cfg, None) is not None

    @pytest.mark.parametrize("x", ["42/secrets", "../admin"])
    def test_chained_placeholder_cannot_smuggle_segments(self, x):
        """id="{x}" is substituted first, then x fills it — must not pass via the template."""
        cfg = ("GET /users/{id}",)
        params = {"id": "{x}", "x": x}
        assert rest_refusal("GET", "/users/{id}", params, cfg, None) is not None

    @pytest.mark.parametrize(
        "path",
        [
            "/users/../admin",
            "/users/./1",
            "/users//1",
            "/users/%2e%2e/admin",
            "/users/%2E%2E/admin",
            "/users/1%2fadmin",
            "/users/1%5cadmin",
            "/users/1?x=1",
            "/users/1#frag",
            "/users\\1",
        ],
    )
    def test_traversal_and_smuggling_refused(self, path):
        assert rest_refusal("GET", path, None, ("GET /users/*",), None) is not None

    def test_unsafe_path_shapes_allowed_when_no_allowlist(self):
        """No allowlist = no new behaviour (backwards compatible)."""
        assert rest_refusal("GET", "/users/../admin", None, None, None) is None

    def test_empty_tuple_blocks_all(self):
        assert rest_refusal("GET", "/users/1", None, (), None) is not None


# ---------------------------------------------------------------------------
# GraphQL
# ---------------------------------------------------------------------------


class TestGraphqlRefusal:
    CFG = ("Query.users", "Query.user")

    def test_no_allowlists_allows_anything(self):
        assert graphql_refusal("{ secrets { key } }", None, None) is None

    def test_allowed_root_field(self):
        assert graphql_refusal("{ users { id } }", self.CFG, None) is None

    def test_named_query_operation(self):
        assert graphql_refusal("query Q($id: ID!) { user(id: $id) { id } }", self.CFG, None) is None

    def test_refuses_root_field_outside(self):
        err = graphql_refusal("{ users { id } secrets { key } }", self.CFG, None)
        assert err is not None
        assert "Query.secrets" in err

    def test_alias_does_not_launder_field(self):
        assert graphql_refusal("{ users: secrets { key } }", self.CFG, None) is not None

    def test_root_fragment_spread_is_resolved(self):
        q = "query { ...F } fragment F on Query { secrets { key } }"
        assert graphql_refusal(q, self.CFG, None) is not None

    def test_nested_fragment_spread_is_resolved(self):
        q = "{ ...A } fragment A on Query { ...B } fragment B on Query { secrets { key } }"
        assert graphql_refusal(q, self.CFG, None) is not None

    def test_inline_fragment_on_root_is_resolved(self):
        assert graphql_refusal("{ ... on Query { secrets { key } } }", self.CFG, None) is not None

    def test_fragment_cycle_does_not_hang(self):
        q = "{ ...A } fragment A on Query { ...B } fragment B on Query { ...A users { id } }"
        assert graphql_refusal(q, self.CFG, None) is None

    def test_allowed_fragment_spread_passes(self):
        q = "{ ...F } fragment F on Query { users { id } }"
        assert graphql_refusal(q, self.CFG, None) is None

    def test_nested_fields_are_not_checked(self):
        """Only root fields are endpoints; selections below them are data shape."""
        assert graphql_refusal("{ users { secrets { key } } }", self.CFG, None) is None

    def test_introspection_refused_under_allowlist(self):
        assert graphql_refusal("{ __schema { types { name } } }", self.CFG, None) is not None
        assert graphql_refusal('{ __type(name: "User") { name } }', self.CFG, None) is not None

    def test_typename_allowed(self):
        assert graphql_refusal("{ __typename users { id } }", self.CFG, None) is None

    def test_mutation_refused_under_allowlist(self):
        assert graphql_refusal("mutation { users { id } }", ("Query.*",), None) is not None

    def test_subscription_refused_under_allowlist(self):
        assert graphql_refusal("subscription { users { id } }", ("Query.*",), None) is not None

    def test_unparseable_refused_under_allowlist(self):
        assert graphql_refusal("{ users { id ", self.CFG, None) is not None

    def test_multiple_operations_all_checked(self):
        q = "query A { users { id } } query B { secrets { key } }"
        assert graphql_refusal(q, self.CFG, None) is not None

    def test_intersection(self):
        assert graphql_refusal("{ user { id } }", self.CFG, ("Query.users",)) is not None
        assert graphql_refusal("{ users { id } }", self.CFG, ("Query.users",)) is None


# ---------------------------------------------------------------------------
# gRPC + MCP
# ---------------------------------------------------------------------------


class TestGrpcRefusal:
    CFG = ("helloworld.Greeter/*",)

    def test_no_allowlists(self):
        assert grpc_refusal("admin.Admin/Wipe", None, None) is None

    def test_allowed(self):
        assert grpc_refusal("helloworld.Greeter/SayHello", self.CFG, None) is None

    def test_leading_slash_normalised(self):
        assert grpc_refusal("/helloworld.Greeter/SayHello", self.CFG, None) is None

    def test_refused(self):
        err = grpc_refusal("admin.Admin/Wipe", self.CFG, None)
        assert err is not None
        assert "admin.Admin/Wipe" in err


class TestMcpRefusal:
    def test_allowed(self):
        assert mcp_refusal("read_file", ("read_*",), None) is None

    def test_refused(self):
        assert mcp_refusal("delete_file", ("read_*",), None) is not None

    def test_no_allowlists(self):
        assert mcp_refusal("delete_file", None, None) is None
