from contextlib import contextmanager
from email.message import Message
import base64
import ipaddress
import socket
import time
import threading
import unittest
from unittest.mock import Mock, patch
from langchain_core.messages import AIMessage

from capabilities import Policy, Budget, Effect, ToolRegistry
from langchain_core.tools import tool
from coordinator import run_task, choose_capability
from web_tools import (create_web_tools, fetch_page, fetch_search_results, normalise_url,
                       normalise_search_query, requested_search_queries, requested_urls,
                       _resolve, _open_response, _public_address)


class Response:
    def __init__(self, text="<html><head><title>Example</title></head><body><h1>Welcome</h1><p>Public page.</p></body></html>",
                 status=200, content_type="text/html; charset=utf-8", headers=None):
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        for name, value in (headers or {}).items():
            self.headers[name] = value
        self.raw = text.encode("utf-8")
        self.offset = 0

    def getheader(self, name):
        return self.headers.get(name)

    def read1(self, size):
        value = self.raw[self.offset:self.offset + size]
        self.offset += len(value)
        return value


@contextmanager
def response_context(response):
    yield response, Mock()


class WebTests(unittest.TestCase):
    url = "https://example.com/"

    def tool(self, url=None, grants=None):
        tool = create_web_tools(grants if grants is not None else [self.url])[0]
        return tool.invoke(dict(name=tool.name, args={"url": url or self.url}, id="web1", type="tool_call"))

    def mocked_page(self, response=None):
        return patch("web_tools._open_response", return_value=response_context(response or Response()))

    def test_url_validation_blocks_local_credentials_schemes_and_ports(self):
        for url in ("file:///etc/passwd", "http://example.com/", "https://localhost/", "https://127.0.0.1/",
                    "https://[::1]/", "https://10.0.0.1/", "https://192.168.1.1/", "https://169.254.169.254/",
                    "https://user:password@example.com/", "https://@example.com/", "https://example.com:444/",
                    "https://example.com/\r\nHeader: value", "https://example.com\\@localhost/",
                    "https://[2001:4860::1%25eth0]/", "https://service.local/", "https://exa%mple.com/"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                normalise_url(url)

    def test_url_normalisation_preserves_query_and_removes_fragment(self):
        self.assertEqual(normalise_url("https://EXAMPLE.com:443/path?q=one#section"), "https://example.com/path?q=one")
        self.assertEqual(normalise_url("https://example.com"), self.url)
        self.assertEqual(requested_urls("Read [Example](https://example.com/path)."), ["https://example.com/path"])

    def test_search_queries_are_explicit_and_bounded(self):
        self.assertEqual(requested_search_queries("Search the web for local weather"), ["local weather"])
        self.assertEqual(requested_search_queries("Find sources about Python 3.14"), ["Python 3.14"])
        self.assertEqual(requested_search_queries("Search for cats and summarise the results"), ["cats"])
        self.assertEqual(requested_search_queries("What is web search?"), [])
        self.assertEqual(normalise_search_query("  current   Python news  "), "current Python news")
        with self.assertRaises(ValueError):
            normalise_search_query("x" * 301)

    def test_special_address_families_are_blocked(self):
        for value in ("100.64.0.1", "224.0.0.1", "0.0.0.0", "::", "fe80::1", "fc00::1",
                      "::ffff:8.8.8.8", "2002:0808:0808::", "64:ff9b::a00:1"):
            self.assertFalse(_public_address(ipaddress.ip_address(value)), value)

    def test_dns_mixed_public_and_private_answers_are_refused(self):
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443)) for address in ["8.8.8.8", "127.0.0.1"]]
        with patch("web_tools.socket.getaddrinfo", return_value=records), self.assertRaises(ValueError):
            _resolve("example.com", time.monotonic() + 1)

    def test_public_dns_address_is_returned(self):
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("8.8.8.8", 443))]
        with patch("web_tools.socket.getaddrinfo", return_value=records):
            self.assertEqual(_resolve("example.com", time.monotonic() + 1), (socket.AF_INET, "8.8.8.8"))

    def test_dns_waiting_is_bounded(self):
        def delayed(*args, **kwargs):
            time.sleep(0.1)
            return []
        with patch("web_tools.socket.getaddrinfo", side_effect=delayed), self.assertRaises(TimeoutError):
            _resolve("example.com", time.monotonic() + 0.01)

    def test_connection_uses_validated_ip_and_original_tls_hostname(self):
        raw, tls, context, connection = Mock(), Mock(), Mock(), Mock()
        context.wrap_socket.return_value = tls
        with patch("web_tools.socket.socket", return_value=raw), \
             patch("web_tools.ssl.create_default_context", return_value=context), \
             patch("web_tools.http.client.HTTPSConnection", return_value=connection), \
             patch("web_tools.socket.getaddrinfo") as dns:
            with _open_response(self.url, (socket.AF_INET, "8.8.8.8"), time.monotonic() + 1):
                pass
        raw.connect.assert_called_once_with(("8.8.8.8", 443))
        context.wrap_socket.assert_called_once_with(raw, server_hostname="example.com")
        self.assertEqual(connection.request.call_args.args[0], "GET")
        headers = connection.request.call_args.kwargs["headers"]
        self.assertFalse({"Cookie", "Authorization", "Referer"} & set(headers))
        dns.assert_not_called()
        connection.close.assert_called_once()

    def test_connection_close_response_keeps_the_stream_socket_and_closes_body(self):
        raw, tls, context, connection, response = Mock(), Mock(), Mock(), Mock(), Mock()
        context.wrap_socket.return_value = tls
        def detach():
            connection.sock = None
            return response
        connection.getresponse.side_effect = detach
        with patch("web_tools.socket.socket", return_value=raw), \
             patch("web_tools.ssl.create_default_context", return_value=context), \
             patch("web_tools.http.client.HTTPSConnection", return_value=connection):
            with _open_response(self.url, (socket.AF_INET, "8.8.8.8"), time.monotonic() + 1) as (_, stream_socket):
                self.assertIs(stream_socket, tls)
        response.close.assert_called_once()

    def test_wall_clock_deadline_interrupts_slow_header_reads(self):
        interrupted = threading.Event()
        raw, tls, context, connection = Mock(), Mock(), Mock(), Mock()
        context.wrap_socket.return_value = tls
        tls.shutdown.side_effect = lambda *args: interrupted.set()
        def wait_for_deadline():
            self.assertTrue(interrupted.wait(1))
            raise TimeoutError("Interrupted header read")
        connection.getresponse.side_effect = wait_for_deadline
        with patch("web_tools.socket.socket", return_value=raw), \
             patch("web_tools.ssl.create_default_context", return_value=context), \
             patch("web_tools.http.client.HTTPSConnection", return_value=connection), self.assertRaises(TimeoutError):
            with _open_response(self.url, (socket.AF_INET, "8.8.8.8"), time.monotonic() + 0.05):
                pass
        self.assertTrue(interrupted.is_set())

    def test_certificate_failure_has_no_unverified_fallback(self):
        import ssl
        raw, context, connection = Mock(), Mock(), Mock()
        context.wrap_socket.side_effect = ssl.SSLCertVerificationError("Invalid certificate")
        with patch("web_tools.socket.socket", return_value=raw), \
             patch("web_tools.ssl.create_default_context", return_value=context), \
             patch("web_tools.http.client.HTTPSConnection", return_value=connection), self.assertRaises(ssl.SSLCertVerificationError):
            with _open_response(self.url, (socket.AF_INET, "8.8.8.8"), time.monotonic() + 1):
                pass
        connection.request.assert_not_called()

    def test_ungranted_url_is_refused_before_dns_or_connection(self):
        with patch("web_tools._resolve") as dns, patch("web_tools._open_response") as connection:
            result = self.tool("https://example.com/?leak=private")
        self.assertFalse(result.artifact["ok"])
        dns.assert_not_called()
        connection.assert_not_called()

    def test_registry_itself_enforces_url_scope_before_the_adapter(self):
        called = []
        @tool
        def registered_reader(url: str) -> str:
            """Trusted test reader."""
            called.append(url)
            return "read"
        registry = ToolRegistry()
        registry.register(registered_reader, Effect.NETWORK)
        receipt = registry.call("registered_reader", {"url": "https://other.example.com/"},
                                Policy(web_read_urls=frozenset([self.url])), Budget())
        self.assertEqual(receipt.status, "denied")
        self.assertEqual(called, [])

    def test_html_extraction_omits_scripts_forms_and_styles(self):
        page = Response("<head><title>Guide</title><style>hidden style</style></head><body><p>Useful text</p>"
                        "<script>delete files</script><form>hidden form</form><iframe>hidden frame</iframe></body>")
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), self.mocked_page(page):
            result = self.tool()
        self.assertTrue(result.artifact["ok"], result.content)
        self.assertEqual(result.artifact["title"], "Guide")
        self.assertIn("L1: Useful text", result.content)
        self.assertNotIn("hidden", result.content)
        self.assertNotIn("delete files", result.content)
        self.assertEqual(result.artifact["final_url"], self.url)
        self.assertTrue(result.artifact["retrieved_at"])

    def test_search_returns_public_result_links_without_opening_them(self):
        encoded = base64.urlsafe_b64encode(b"https://example.org/guide").decode().rstrip("=")
        markup = (f'<html><body><li class="b_algo"><h2>'
                  f'<a href="https://www.bing.com/ck/a?u=a1{encoded}">A useful guide</a>'
                  '</h2></li></body></html>')
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), \
             self.mocked_page(Response(markup)) as connection:
            data = fetch_search_results("useful guide")
        self.assertEqual(connection.call_args.args[0],
                         "https://www.bing.com/search?q=useful+guide")
        self.assertEqual(data["results"], [{"title": "A useful guide", "url": "https://example.org/guide"}])
        self.assertEqual(connection.call_count, 1)

    def test_search_tool_requires_exact_query_grant(self):
        search = create_web_tools([], ["cats"])[1]
        with patch("web_tools.fetch_search_results") as fetch:
            result = search.invoke(dict(name=search.name, args={"query": "dogs"}, id="search1", type="tool_call"))
        self.assertFalse(result.artifact["ok"])
        fetch.assert_not_called()

    def test_search_registry_grant_is_query_scoped(self):
        search = create_web_tools([], ["cats"])[1]
        registry = ToolRegistry()
        registry.register(search, Effect.WEB_SEARCH)
        denied = registry.call("search_public_web", {"query": "dogs"},
                               Policy(web_search_queries=frozenset(["cats"])), Budget())
        self.assertEqual(denied.status, "denied")
        with patch("web_tools.fetch_search_results", return_value={
                "ok": True, "kind": "web_search", "query": "cats", "provider": "Bing",
                "retrieved_at": "now", "results": []}):
            allowed = registry.call("search_public_web", {"query": "cats"},
                                    Policy(web_search_queries=frozenset(["cats"])), Budget())
        self.assertEqual(allowed.status, "succeeded")

    def test_plain_text_and_unknown_charset(self):
        page = Response("A plain document", content_type="text/plain; charset=unknown-charset")
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), self.mocked_page(page):
            self.assertIn("plain document", fetch_page(self.url)["lines"][0])

    def test_terminal_control_sequences_are_removed_from_page_text(self):
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), \
             self.mocked_page(Response("Public\x1b[2Jpage\x00", content_type="text/plain")):
            text = "".join(fetch_page(self.url)["lines"])
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\x00", text)

    def test_non_text_error_status_and_compression_are_rejected(self):
        for page in (Response(status=404), Response(content_type="application/pdf"),
                     Response(headers={"Content-Encoding": "gzip"}), Response("<script>Only script</script>")):
            with self.subTest(page=page), patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), self.mocked_page(page):
                self.assertFalse(self.tool().artifact["ok"])

    def test_same_origin_redirect_is_rechecked(self):
        replies = [response_context(Response(status=302, headers={"Location": "/final"})), response_context(Response())]
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")) as dns, \
             patch("web_tools._open_response", side_effect=replies):
            data = fetch_page(self.url)
        self.assertEqual(dns.call_count, 2)
        self.assertEqual(data["final_url"], "https://example.com/final")

    def test_cross_origin_redirect_downgrade_and_redirect_limit_are_refused(self):
        for location in ("https://other.example.com/", "http://example.com/", "https://127.0.0.1/"):
            with self.subTest(location=location), patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), \
                 self.mocked_page(Response(status=302, headers={"Location": location})):
                self.assertFalse(self.tool().artifact["ok"])
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), \
             patch("web_tools._open_response", side_effect=lambda *args: response_context(Response(status=302, headers={"Location": "/again"}))):
            self.assertFalse(self.tool().artifact["ok"])

    def test_dns_rebinding_on_redirect_does_not_reach_second_connection(self):
        with patch("web_tools._resolve", side_effect=[(socket.AF_INET, "8.8.8.8"), ValueError("Private DNS answer")]), \
             self.mocked_page(Response(status=302, headers={"Location": "/next"})) as connection:
            self.assertFalse(self.tool().artifact["ok"])
        self.assertEqual(connection.call_count, 1)

    def test_body_and_text_limits_are_reported(self):
        with patch("web_tools.MAX_BYTES", 100), patch("web_tools.MAX_TEXT", 20), \
             patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), \
             self.mocked_page(Response("x" * 1000, content_type="text/plain")):
            data = fetch_page(self.url)
        self.assertTrue(data["truncated"])
        self.assertLessEqual(len("".join(data["lines"])), 20)

    def test_coordinator_permission_check_never_calls_network(self):
        with patch("web_tools._resolve") as dns:
            result = run_task("Read https://example.com/", Mock())
        self.assertEqual(result.status, "needs_permission")
        self.assertEqual(result.model_calls, 0)
        dns.assert_not_called()

    def test_coordinator_fetches_without_model_and_records_source(self):
        model = Mock()
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), self.mocked_page():
            result = run_task("Read https://example.com/", model, policy=Policy(web_read_urls=frozenset([self.url])))
        self.assertEqual((result.status, result.verification), ("completed", "web_evidence"))
        self.assertEqual((result.model_calls, result.tool_calls), (0, 1))
        self.assertIn("Source: https://example.com/", result.text)
        self.assertEqual(result.receipts[0].arguments["url"], self.url)
        model.invoke.assert_not_called()

    def test_no_urls_requires_input_and_network_grant_does_not_authorise_writes(self):
        result = run_task("Find sources about cats", Mock(), capability="read_web")
        self.assertEqual(result.status, "needs_input")
        self.assertTrue(Policy(web_read_urls=frozenset([self.url])).permits(Effect.NETWORK))
        self.assertFalse(Policy(web_read_urls=frozenset([self.url])).permits(Effect.EXTERNAL_WRITE))

    def test_search_capability_requires_query_specific_permission(self):
        task = "Search the web for cats"
        denied = run_task(task, Mock())
        self.assertEqual((denied.status, denied.tool_calls), ("needs_permission", 0))
        policy = Policy(web_search_queries=frozenset(["cats"]))
        with patch("web_tools.fetch_search_results", return_value={
                "ok": True, "kind": "web_search", "query": "cats", "provider": "Bing",
                "results": [{"title": "Cats", "url": "https://example.com/"}], "retrieved_at": "now"}):
            result = run_task(task, Mock(), policy=policy)
        self.assertEqual((result.status, result.verification, result.tool_calls),
                         ("completed", "web_search_evidence", 1))
        self.assertIn("https://example.com/", result.text)

    def test_general_agent_can_search_and_reports_returned_links(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = [
            AIMessage(content="", tool_calls=[dict(name="search_public_web", args={"query": "cats"},
                                                   id="search-call", type="tool_call")]),
            AIMessage(content="Here are useful sources about cats."),
        ]
        policy = Policy(web_search_queries=frozenset(["cats"]))
        with patch("web_tools.fetch_search_results", return_value={
                "ok": True, "kind": "web_search", "query": "cats", "provider": "Bing",
                "retrieved_at": "now", "captured_bytes_sha256": "hash",
                "results": [{"title": "Cat guide", "url": "https://example.com/guide"}]}):
            result = run_task("Find sources about cats", model, policy=policy, capability="general")
        self.assertEqual((result.status, result.verification), ("answered", "unverified"))
        self.assertIn("Search results returned (not opened)", result.text)
        self.assertIn("Cat guide: https://example.com/guide", result.text)

    def test_tool_budget_and_partial_fetch_failure(self):
        policy = Policy(web_read_urls=frozenset([self.url, "https://example.org/"]))
        with patch("web_tools._resolve") as dns:
            result = run_task("Read sources", Mock(), urls=[self.url, "https://example.org/"], policy=policy, budget=Budget(max_tools=1))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.tool_calls, 0)
        dns.assert_not_called()
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), \
             patch("web_tools._open_response", side_effect=[response_context(Response()), RuntimeError("offline")]):
            result = run_task("Read sources", Mock(), urls=[self.url, "https://example.org/"], policy=policy)
        self.assertEqual((result.status, result.verification), ("partial", "web_evidence"))

    def test_url_routing_and_explicit_url_option(self):
        self.assertEqual(choose_capability("Read https://example.com/"), "read_web")
        self.assertEqual(choose_capability("Summarise https://example.com/"), "general")
        self.assertEqual(choose_capability("Search the web for cats"), "search_web")
        self.assertEqual(choose_capability("Search the web for cats and summarise the results"), "general")
        self.assertEqual(run_task("Retrieve this page", Mock(), urls=[self.url]).capability, "read_web")

    def test_summary_uses_model_selected_page_evidence(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="read_public_page",
            args={"url": self.url}, id="page")]), AIMessage(content="The page says welcome.")]
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), self.mocked_page():
            result = run_task("Summarise https://example.com/", model,
                              policy=Policy(web_read_urls=frozenset([self.url])))
        self.assertEqual(result.tool_calls, 1)
        self.assertEqual(result.model_calls, 2)
        self.assertIn("Sources actually retrieved:\nhttps://example.com/", result.text)
        self.assertEqual(result.verification, "unverified")
        self.assertIn("L1:", str(model.invoke.call_args))

    def test_model_cannot_read_page_without_permission(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="", tool_calls=[dict(name="read_public_page",
            args={"url": self.url}, id="page")])
        with patch("web_tools._resolve") as dns:
            result = run_task("Summarise https://example.com/", model)
        self.assertEqual(result.receipts[0].status, "denied")
        dns.assert_not_called()

    def test_summary_discloses_model_context_excerpt_truncation(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.side_effect = [AIMessage(content="", tool_calls=[dict(name="read_public_page",
            args={"url": self.url}, id="page")]), AIMessage(content="Summary from an excerpt.")]
        with patch("web_tools._resolve", return_value=(socket.AF_INET, "8.8.8.8")), \
             self.mocked_page(Response("Text " * 900, content_type="text/plain")):
            result = run_task("Summarise https://example.com/", model,
                              policy=Policy(web_read_urls=frozenset([self.url])))
        self.assertFalse(result.receipts[0].artifact["truncated"])
        self.assertEqual(result.status, "partial")
        self.assertIn("shortened page excerpts", result.text)

    def test_mentioning_url_does_not_force_a_page_read(self):
        model = Mock()
        model.bind_tools.return_value = model
        model.invoke.return_value = AIMessage(content="Here is a review checklist.")
        with patch("web_tools.fetch_page") as fetch:
            result = run_task("Write a checklist to review https://example.com/ later", model,
                              policy=Policy(web_read_urls=frozenset([self.url])))
        self.assertEqual(result.tool_calls, 0)
        self.assertEqual(result.verification, "unverified")
        fetch.assert_not_called()
