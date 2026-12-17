"""Tests for REST client."""

from functools import partial

import pytest

from api_agent.rest.client import _build_url, _is_path_allowed
from api_agent.rest.client import execute_request as _execute_request

# Client-level tests run without a request context; allowlist enforcement is covered
# in test_endpoint_guard.py / test_allowlist_enforcement.py.
execute_request = partial(_execute_request, endpoint_allowlist=None)


class TestIsPathAllowed:
    """Test path allowlist matching."""

    def test_exact_match(self):
        assert _is_path_allowed("/search", ["/search"]) is True

    def test_no_match(self):
        assert _is_path_allowed("/users", ["/search"]) is False

    def test_glob_star(self):
        assert _is_path_allowed("/api/v1/search", ["/api/*/search"]) is True
        assert _is_path_allowed("/api/v2/search", ["/api/*/search"]) is True
        assert _is_path_allowed("/api/search", ["/api/*/search"]) is False

    def test_multiple_patterns(self):
        patterns = ["/search", "/_search", "/api/*/query"]
        assert _is_path_allowed("/search", patterns) is True
        assert _is_path_allowed("/_search", patterns) is True
        assert _is_path_allowed("/api/v1/query", patterns) is True
        assert _is_path_allowed("/users", patterns) is False

    def test_empty_patterns(self):
        assert _is_path_allowed("/search", []) is False

    def test_nested_wildcard_pattern_matching(self):
        """Verify nested wildcard patterns match expected paths."""
        pattern = "/api/booking/search/*"

        # Should match
        assert _is_path_allowed("/api/booking/search/v1/hotels", [pattern]) is True
        assert _is_path_allowed("/api/booking/search/anything", [pattern]) is True

        # Should NOT match
        assert _is_path_allowed("/api/booking/search", [pattern]) is False
        assert _is_path_allowed("/api/booking/other", [pattern]) is False
        assert _is_path_allowed("/api/other/search/v1", [pattern]) is False


class TestBuildUrl:
    """Test URL building."""

    def test_simple_path(self):
        url = _build_url("/users", base_url="https://api.example.com")
        assert url == "https://api.example.com/users"

    def test_path_params(self):
        url = _build_url(
            "/users/{id}", base_url="https://api.example.com", path_params={"id": "123"}
        )
        assert url == "https://api.example.com/users/123"

    def test_query_params(self):
        url = _build_url(
            "/users", base_url="https://api.example.com", query_params={"limit": 10, "offset": 0}
        )
        assert "limit=10" in url
        assert "offset=0" in url

    def test_query_params_filters_none(self):
        url = _build_url(
            "/users", base_url="https://api.example.com", query_params={"limit": 10, "offset": None}
        )
        assert "limit=10" in url
        assert "offset" not in url

    def test_no_base_url_raises(self):
        with pytest.raises(ValueError, match="No base URL provided"):
            _build_url("/users", base_url="")

    def test_base_url_query_goes_after_the_path(self):
        base = "https://api.nasa.gov/planetary?api_key=K"
        assert _build_url("/apod", base) == "https://api.nasa.gov/planetary/apod?api_key=K"
        assert (
            _build_url("/apod", base, query_params={"date": "2024-01-01"})
            == "https://api.nasa.gov/planetary/apod?api_key=K&date=2024-01-01"
        )

    def test_base_url_query_wins_over_call_params(self):
        """The base URL is the operator's; a guessed api_key must not replace theirs."""
        url = _build_url(
            "/apod", "https://api.example.com?api_key=K", query_params={"api_key": "guess", "n": 1}
        )
        assert url == "https://api.example.com/apod?api_key=K&n=1"

    @pytest.mark.parametrize(
        ("path", "path_params", "expected"),
        [
            ("/apod?api_key=guess&d=1", None, "/apod?api_key=K&d=1"),
            ("/apod?api%5Fkey=guess", None, "/apod?api_key=K"),
            ("/items/a#b", None, "/items/a?api_key=K"),
            ("/items/{id}", {"id": "a#b?api_key=guess"}, "/items/a%23b%3Fapi_key=guess?api_key=K"),
            ("/files/{p}", {"p": "src/a.py"}, "/files/src/a.py?api_key=K"),
        ],
    )
    def test_path_cannot_displace_base_url_query(self, path, path_params, expected):
        url = _build_url(path, "https://api.example.com?api_key=K", path_params)
        assert url == "https://api.example.com" + expected

    def test_query_in_path_joins_query_params(self):
        url = _build_url("/users?a=1", "https://api.example.com", query_params={"b": 2})
        assert url == "https://api.example.com/users?a=1&b=2"

    @pytest.mark.parametrize(
        ("query", "expected"),
        [
            ("rest_route=", "rest_route=/wp/v2/posts&n=1"),
            ("rest_route={path}&k=K", "rest_route=/wp/v2/posts&k=K&n=1"),
            ("url=https%3A%2F%2Fx.io{path}", "url=https%3A%2F%2Fx.io/wp/v2/posts&n=1"),
            # no doubled slash
            ("url=https://x.io/{path}", "url=https://x.io/wp/v2/posts&n=1"),
            ("url=https%3A%2F%2Fx.io%2F{path}", "url=https%3A%2F%2Fx.io%2Fwp/v2/posts&n=1"),
            # unambiguous without {path}, as before 3.4.3
            ("rest_route=/", "rest_route=/wp/v2/posts&n=1"),
            ("rest_route=/x", "rest_route=/x/wp/v2/posts&n=1"),
            ("k=K&url=https://x.io", "k=K&url=https://x.io/wp/v2/posts&n=1"),
            ("url=https%3A%2F%2Fx.io", "url=https%3A%2F%2Fx.io/wp/v2/posts&n=1"),
        ],
    )
    def test_base_url_that_routes_by_query(self, query, expected):
        """WordPress's ?rest_route= and ?url= proxies take the path inside the query."""
        url = _build_url("/wp/v2/posts", f"https://s.example/?{query}", query_params={"n": 1})
        assert url == f"https://s.example/?{expected}"

    @pytest.mark.parametrize("query", ["code=QUJD==", "code=/QUJD"])
    def test_key_that_looks_like_a_route_is_not_one(self, query):
        assert _build_url("/apod", f"https://h/v1?{query}") == f"https://h/v1/apod?{query}"

    def test_routed_path_cannot_add_params(self):
        base = "https://s/?k=K&rest_route="
        url = _build_url("/posts/{id}", base, {"id": "1&k=guess"})
        assert url == "https://s/?k=K&rest_route=/posts/1%26k=guess"
        url = _build_url("/posts/1&rest_route=/users?k=guess&n=1", base)
        assert url == "https://s/?k=K&rest_route=/posts/1%26rest_route=/users&n=1"

    @pytest.mark.parametrize(
        "name", ["rest.route", "rest route", "rest_route[]", "rest[route", "k"]
    )
    def test_php_spellings_cannot_replace_base_params(self, name):
        """PHP reads all of these as rest_route, last one wins."""
        from urllib.parse import quote

        base = "https://s/?k=K&rest_route="
        expected = "https://s/?k=K&rest_route=/posts"
        assert _build_url("/posts", base, query_params={name: "/users"}) == expected
        assert _build_url(f"/posts?{quote(name)}=/users", base) == expected

    @pytest.mark.parametrize("target", ["https://x.io", "x.io"])
    def test_proxied_path_survives_the_proxys_decoding(self, target):
        """A ?url= proxy decodes the value once; what it then requests must be our path."""
        from urllib.parse import parse_qs, urlsplit

        base = f"https://p/?url={target}{{path}}"
        for path, params, upstream in (
            ("/posts/{id}", {"id": "1?admin=1"}, "/posts/1%3Fadmin=1"),
            ("/posts/%252e%252e/users", None, "/posts/%252e%252e/users"),
            ("/a%20b", None, "/a%20b"),
        ):
            query = parse_qs(urlsplit(_build_url(path, base, params)).query)
            assert query == {"url": [f"{target}{upstream}"]}

    def test_bracketed_params_with_different_keys_are_kept(self):
        base = "https://h/v1?page[size]=100"
        url = _build_url("/x?page[number]=2", base, query_params={"filter[a]": 1, "page": 9})
        assert url == "https://h/v1/x?page[size]=100&page[number]=2&filter%5Ba%5D=1"

    @pytest.mark.parametrize("query", ["path={path}", "path=", "path=api/v1{path}"])
    def test_path_param_is_escaped_once(self, query):
        """Only a URL the server will fetch needs its escapes protected."""
        url = _build_url("/users/john%20doe", f"https://h/api.php?{query}")
        assert url.endswith("/users/john%20doe")

    def test_trailing_encoded_url_is_not_a_route(self):
        base = "https://h/v1?redirect_uri=https%3A%2F%2Fapp"
        assert _build_url("/x", base) == "https://h/v1/x?redirect_uri=https%3A%2F%2Fapp"

    def test_quotes_in_path_are_encoded(self):
        """A quote would end the URL for log scrubbing, exposing a key behind it."""
        url = _build_url("/u/{n}", "https://h/?rest_route={path}&k=K", {"n": "O'B\"x"})
        assert url == "https://h/?rest_route=/u/O%27B%22x&k=K"

    def test_invalid_base_url_error_hides_query(self):
        with pytest.raises(ValueError, match="no host") as e:
            _build_url("/x", "https://?api_key=REALKEY")
        assert "REALKEY" not in str(e.value)

    # --- Bug fix regression tests ---

    def test_base_url_with_path_prefix_preserved(self):
        """Bug 1: urljoin drops base path prefixes like /v2."""
        url = _build_url("/users", base_url="https://api.example.com/v2")
        assert url == "https://api.example.com/v2/users"

    def test_base_url_with_deep_path_prefix(self):
        """Bug 1: Deeper path prefixes must also survive."""
        url = _build_url(
            "/items/{id}", base_url="https://api.example.com/v2/admin", path_params={"id": "42"}
        )
        assert url == "https://api.example.com/v2/admin/items/42"

    def test_base_url_with_trailing_slash_and_bare_path(self):
        """Bug 1: Preserve single slash when base_url already ends with '/' and path has no leading slash."""
        url = _build_url("users", base_url="https://api.example.com/v2/")
        assert url == "https://api.example.com/v2/users"

    def test_base_url_with_trailing_slash_and_leading_slash_path(self):
        """Bug 1: Avoid double slashes when both base_url and path provide separators."""
        url = _build_url("/users", base_url="https://api.example.com/v2/")
        assert url == "https://api.example.com/v2/users"

    def test_relative_base_url_raises(self):
        """Bug 3: Relative server URLs like /v2 lack a netloc and should raise."""
        with pytest.raises(ValueError, match="base URL"):
            _build_url("/users", base_url="/v2")

    def test_multi_value_query_params(self):
        """Bug 4: List-valued query params need doseq=True."""
        from urllib.parse import parse_qs, urlparse

        url = _build_url(
            "/search",
            base_url="https://api.example.com",
            query_params={"ids": [1, 2, 3], "q": "foo"},
        )
        # Must NOT produce the mangled form ids=%5B1%2C+2%2C+3%5D
        assert "%5B" not in url

        parsed = urlparse(url)
        query = parse_qs(parsed.query)
        assert query == {"ids": ["1", "2", "3"], "q": ["foo"]}


class TestExecuteRequest:
    """Test request execution and method blocking."""

    @pytest.mark.asyncio
    async def test_blocks_post_by_default(self):
        result = await execute_request(
            "POST",
            "/users",
            base_url="https://api.example.com",
            body={"name": "test"},
            allow_unsafe=False,
        )
        assert result["success"] is False
        assert "not allowed" in result["error"]

    @pytest.mark.asyncio
    async def test_blocks_put_by_default(self):
        result = await execute_request(
            "PUT",
            "/users/123",
            base_url="https://api.example.com",
            body={"name": "test"},
            allow_unsafe=False,
        )
        assert result["success"] is False
        assert "not allowed" in result["error"]

    @pytest.mark.asyncio
    async def test_blocks_delete_by_default(self):
        result = await execute_request(
            "DELETE",
            "/users/123",
            base_url="https://api.example.com",
            allow_unsafe=False,
        )
        assert result["success"] is False
        assert "not allowed" in result["error"]

    @pytest.mark.asyncio
    async def test_blocks_patch_by_default(self):
        result = await execute_request(
            "PATCH",
            "/users/123",
            base_url="https://api.example.com",
            body={"name": "test"},
            allow_unsafe=False,
        )
        assert result["success"] is False
        assert "not allowed" in result["error"]

    @pytest.mark.asyncio
    async def test_no_base_url_returns_error(self):
        result = await execute_request("GET", "/users", base_url="")
        assert result["success"] is False
        assert "No base URL" in result["error"]

    @pytest.mark.asyncio
    async def test_post_allowed_with_matching_path(self):
        # POST is allowed when path matches allow_unsafe_paths
        result = await execute_request(
            "POST",
            "/search",
            base_url="https://api.example.com",
            body={"query": "test"},
            allow_unsafe_paths=["/search", "/_search"],
        )
        # Will fail with connection error (no real server) but NOT blocked
        assert "not allowed" not in result.get("error", "")

    @pytest.mark.asyncio
    async def test_post_blocked_with_non_matching_path(self):
        result = await execute_request(
            "POST",
            "/users",
            base_url="https://api.example.com",
            body={"name": "test"},
            allow_unsafe_paths=["/search"],
        )
        assert result["success"] is False
        assert "not allowed" in result["error"]

    @pytest.mark.asyncio
    async def test_post_allowed_with_glob_pattern(self):
        result = await execute_request(
            "POST",
            "/api/v1/search",
            base_url="https://api.example.com",
            body={"query": "test"},
            allow_unsafe_paths=["/api/*/search"],
        )
        # Will fail with connection error but NOT blocked
        assert "not allowed" not in result.get("error", "")

    @pytest.mark.asyncio
    async def test_nested_search_pattern(self):
        """Test nested wildcard pattern for search APIs."""
        # Should match /api/booking/search/v1/hotels
        result = await execute_request(
            "POST",
            "/api/booking/search/v1/hotels",
            base_url="https://api.example.com",
            body={"query": "test"},
            allow_unsafe_paths=["/api/booking/search/*"],
        )
        # Will fail with connection error but NOT blocked
        assert "not allowed" not in result.get("error", "")
