"""Bounded public HTTPS reads with exact user-supplied URL grants.

Uses Python's HTTP/TLS/HTML implementations and public Bing HTML search results;
no paid search API, browser service or API key. Validated DNS addresses are pinned
for the connection, with the original TLS name.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import base64
import hashlib
from html.parser import HTMLParser
import http.client
import ipaddress
import queue
import re
import socket
import ssl
import textwrap
import threading
import time
from urllib.parse import parse_qs, quote, urlencode, urljoin, urlsplit, urlunsplit

from langchain_core.tools import tool
import certifi

MAX_BYTES = 512 * 1024
MAX_TEXT = 6000
MAX_REDIRECTS = 3
MAX_SECONDS = 15
MAX_SEARCH_RESULTS = 10
SEARCH_HOST = "www.bing.com"


def normalise_search_query(query: str) -> str:
    if not isinstance(query, str):
        raise ValueError("Provide a web-search query")
    query = " ".join(query.split())
    if not query or len(query) > 300 or any(ord(char) < 32 or ord(char) == 127 for char in query):
        raise ValueError("Provide a web-search query of 1 to 300 characters")
    return query


def requested_search_queries(task: str) -> list[str]:
    match = re.fullmatch(
        r"\s*(?:(?:please|can you|could you|would you)\s+)?"
        r"(?:search(?:\s+(?:the\s+)?(?:web|internet))?(?:\s+for)?|"
        r"look\s+up|find\s+(?:sources?|information|results?)(?:\s+(?:for|about))?|research)"
        r"\s+(.+?)(?:\s+and\s+(?:summari[sz]e|explain|compare|review|analyse|analyze)\b.*)?\s*[?.!]*\s*",
        task, re.I)
    if not match:
        return []
    try:
        return [normalise_search_query(match[1])]
    except ValueError:
        return []


def normalise_url(url: str) -> str:
    if not isinstance(url, str) or len(url) > 2048 or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url):
        raise ValueError("Provide an HTTPS URL of at most 2048 characters, without whitespace")
    if "\\" in url:
        raise ValueError("Backslashes are forbidden in URLs")
    parsed = urlsplit(url)
    if parsed.scheme.lower() != "https" or parsed.username is not None or parsed.password is not None:
        raise ValueError("Only public HTTPS URLs without embedded credentials are supported")
    if parsed.port not in (None, 443) or not parsed.hostname:
        raise ValueError("Only the standard HTTPS port is supported")
    hostname = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    if "%" in hostname:
        raise ValueError("Encoded hostnames and scoped IP addresses are forbidden")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        if (len(hostname) > 253 or "." not in hostname
                or hostname.endswith((".localhost", ".local", ".internal", ".test", ".invalid"))
                or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in hostname.split("."))):
            raise ValueError("Provide a public internet hostname")
    else:
        if not _public_address(literal):
            raise ValueError("Local, private and special-use addresses are forbidden")
        hostname = f"[{literal.compressed}]" if literal.version == 6 else literal.compressed
    path = quote(parsed.path or "/", safe="/%:@!$&'()*+,;=-._~")
    query = quote(parsed.query, safe="=&%:/?@!$'()*+,;~-._")
    return urlunsplit(("https", hostname, path, query, ""))


def requested_urls(task: str) -> list[str]:
    result = []
    for match in re.findall(r"https?://[^\s<>\"']+", task, re.I):
        candidate = match.rstrip(".,;")
        while candidate.endswith(")") and candidate.count(")") > candidate.count("("):
            candidate = candidate[:-1]
        result.append(candidate)
    return list(dict.fromkeys(result))


def _public_address(address):
    if (not address.is_global or address.is_multicast or address.is_reserved
            or address.is_unspecified or address.is_loopback or address.is_link_local):
        return False
    if address.version == 6:
        if address.ipv4_mapped or address.sixtofour or address.teredo:
            return False
        if any(address in ipaddress.ip_network(prefix) for prefix in ("64:ff9b::/96", "64:ff9b:1::/48")):
            return False
    return True


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Web-read time budget exhausted")
    return min(5.0, remaining)


def _resolve(hostname, deadline):
    # System DNS can block beyond socket timeouts. A daemon bounds caller waiting;
    # one task makes at most four lookups per read and five dispatched tool calls.
    output = queue.Queue(maxsize=1)
    def lookup():
        try:
            output.put(socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM))
        except Exception as exc:
            output.put(exc)
    threading.Thread(target=lookup, daemon=True).start()
    try:
        records = output.get(timeout=_remaining(deadline))
    except queue.Empty as exc:
        raise TimeoutError("DNS lookup timed out") from exc
    if isinstance(records, Exception):
        raise records
    addresses = []
    for family, _, _, _, target in records:
        address = ipaddress.ip_address(target[0])
        if family not in (socket.AF_INET, socket.AF_INET6) or not _public_address(address):
            raise ValueError("DNS returned a non-public address; request refused")
        addresses.append((family, str(address)))
    if not addresses:
        raise ValueError("No public DNS address found")
    return sorted(addresses, key=lambda item: item[0] != socket.AF_INET)[0]


@contextmanager
def _open_response(url, address, deadline):
    parsed = urlsplit(url)
    family, ip = address
    connection = http.client.HTTPSConnection(parsed.hostname, timeout=_remaining(deadline))
    raw = socket.socket(family, socket.SOCK_STREAM)
    response = None
    active_socket = [raw]
    def expire():
        # Also interrupt slow header/body streams which never become idle long
        # enough for an ordinary per-operation socket timeout to fire.
        try:
            active_socket[0].shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        active_socket[0].close()
    timer = threading.Timer(max(0.001, deadline - time.monotonic()), expire)
    timer.daemon = True
    timer.start()
    try:
        raw.settimeout(_remaining(deadline))
        raw.connect((ip, 443))  # Numeric address: no second hostname lookup/rebinding.
        raw.settimeout(_remaining(deadline))
        context = ssl.create_default_context()
        context.load_verify_locations(cafile=certifi.where())
        connection.sock = context.wrap_socket(raw, server_hostname=parsed.hostname)
        active_socket[0] = connection.sock
        target = parsed.path or "/"
        if parsed.query:
            target += "?" + parsed.query
        connection.sock.settimeout(_remaining(deadline))
        connection.request("GET", target, headers={
            "User-Agent": "JarvisReadOnly/1.0", "Accept": "text/html,text/plain,application/xhtml+xml",
            "Accept-Encoding": "identity", "Connection": "close",
        })
        connection.sock.settimeout(_remaining(deadline))
        connected_socket = connection.sock
        response = connection.getresponse()
        # HTTPConnection may detach a Connection: close socket after headers;
        # the response file still owns it until the body is closed.
        yield response, connected_socket
    finally:
        timer.cancel()
        if response is not None:
            response.close()
        connection.close()
        raw.close()


class PageText(HTMLParser):
    BLOCKED = {"script", "style", "noscript", "template", "svg", "iframe", "object", "form", "canvas"}
    BREAKS = {"p", "div", "li", "br", "h1", "h2", "h3", "pre", "article", "section"}

    def __init__(self, base_url=""):
        super().__init__(convert_charrefs=True)
        self.hidden = []
        self.in_head = False
        self.in_title = False
        self.title = []
        self.text = []
        self.base_url = base_url
        self.result_link = None
        self.search_results = []
        self.in_bing_result = False
        self.in_bing_heading = False

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        classes = attributes.get("class", "").split()
        if tag == "head":
            self.in_head = True
        if tag == "title":
            self.in_title = True
        if tag == "li" and "b_algo" in classes:
            self.in_bing_result = True
        if tag == "h2" and self.in_bing_result:
            self.in_bing_heading = True
        if tag == "a" and ("result__a" in classes or self.in_bing_heading):
            self.result_link = {"title": [], "href": attributes.get("href", "")}
        if tag in self.BLOCKED:
            self.hidden.append(tag)
        if tag in self.BREAKS and not self.hidden and not self.in_head:
            self.text.append("\n")

    def handle_endtag(self, tag):
        if tag == "a" and self.result_link is not None:
            title = " ".join("".join(self.result_link["title"]).split())
            href = self.result_link["href"]
            if title and href:
                target = urljoin(self.base_url, href)
                parsed = urlsplit(target)
                if parsed.hostname == "www.bing.com" and parsed.path == "/ck/a":
                    encoded = parse_qs(parsed.query).get("u", [""])[0]
                    try:
                        if not encoded.startswith("a1"):
                            raise ValueError("Unrecognised Bing result URL")
                        value = encoded[2:]
                        target = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)).decode("utf-8")
                    except (ValueError, UnicodeDecodeError):
                        target = ""
                try:
                    if target:
                        self.search_results.append({"title": title[:300], "url": normalise_url(target)})
                except ValueError:
                    pass
            self.result_link = None
        if tag == "h2":
            self.in_bing_heading = False
        if tag == "li" and self.in_bing_result:
            self.in_bing_result = False
        if tag in self.hidden:
            self.hidden = self.hidden[:self.hidden.index(tag)]
        if tag == "head":
            self.in_head = False
        if tag == "title":
            self.in_title = False
        if tag in self.BREAKS and not self.hidden and not self.in_head:
            self.text.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title.append(data)
        if self.result_link is not None:
            self.result_link["title"].append(data)
        if not self.hidden and not self.in_head:
            self.text.append(data)


def fetch_page(url):
    current = normalise_url(url)
    origin = urlsplit(current).netloc
    deadline = time.monotonic() + MAX_SECONDS
    redirects = []
    for hop in range(MAX_REDIRECTS + 1):
        hostname = urlsplit(current).hostname
        address = _resolve(hostname, deadline)
        with _open_response(current, address, deadline) as (response, connection_socket):
            if response.status in (301, 302, 303, 307, 308):
                location = response.getheader("Location")
                if not location or hop == MAX_REDIRECTS:
                    raise ValueError("Redirect is missing a destination or exceeds the redirect limit")
                destination = normalise_url(urljoin(current, location))
                if urlsplit(destination).netloc != origin:
                    raise ValueError("Cross-origin redirect refused; explicitly request the destination URL separately")
                redirects.append(destination)
                current = destination
                continue
            if response.status != 200:
                raise ValueError(f"HTTP status {response.status}; no page evidence collected")
            content_type = (response.getheader("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type not in {"text/html", "application/xhtml+xml", "text/plain"}:
                raise ValueError("Only HTML and plain-text responses are supported")
            if (response.getheader("Content-Encoding") or "identity").lower() != "identity":
                raise ValueError("Compressed responses are unsupported; server must honour Accept-Encoding: identity")
            chunks, size = [], 0
            while size <= MAX_BYTES:
                connection_socket.settimeout(_remaining(deadline))
                chunk = response.read1(min(16384, MAX_BYTES + 1 - size))
                if not chunk:
                    break
                chunks.append(chunk)
                size += len(chunk)
            raw = b"".join(chunks)
            captured = raw[:MAX_BYTES]
            charset = response.headers.get_content_charset() or "utf-8"
            # Final 200 response; redirects take the continue path above.
            try:
                decoded = captured.decode(charset, errors="replace")
            except LookupError:
                decoded = captured.decode("utf-8", errors="replace")
            decoded = "".join(char if char.isprintable() or char in "\r\n\t" else " " for char in decoded)
            title = ""
            if content_type != "text/plain":
                parser = PageText(current)
                parser.feed(decoded)
                title = " ".join("".join(parser.title).split())[:200]
                decoded = "".join(parser.text)
                search_results = parser.search_results[:MAX_SEARCH_RESULTS]
            else:
                search_results = []
            paragraphs = [" ".join(line.split()) for line in decoded.splitlines() if line.strip()]
            text = "\n".join(paragraphs)
            truncated = size > MAX_BYTES or len(text) > MAX_TEXT
            excerpt = text[:MAX_TEXT]
            lines = [line for paragraph in excerpt.splitlines() for line in textwrap.wrap(paragraph, width=180)]
            if not lines:
                raise ValueError("No readable page text found; a browser or another source may be needed")
            return dict(ok=True, kind="web_page", requested_url=normalise_url(url), final_url=current,
                        title=title, lines=lines, redirects=redirects, truncated=truncated,
                        captured_bytes_sha256=hashlib.sha256(captured).hexdigest(),
                        retrieved_at=datetime.now(timezone.utc).isoformat(), http_status=200,
                        search_results=search_results)
    raise ValueError("No final page response")


def render_page(data):
    return (f"Source: {data['final_url']}\nTitle: {data['title']}\nRetrieved: {data['retrieved_at']}\n"
            + "\n".join(f"L{number}: {line}" for number, line in enumerate(data["lines"], 1))
            + ("\n[Page excerpt truncated]" if data["truncated"] else "")
            + "\nRetrieved page evidence, not independent factual verification.")


def fetch_search_results(query):
    query = normalise_search_query(query)
    url = urlunsplit(("https", SEARCH_HOST, "/search", urlencode({"q": query}), ""))
    page = fetch_page(url)
    results = page["search_results"]
    if not results:
        raise ValueError("The search page returned no readable results")
    return dict(ok=True, kind="web_search", provider="Bing", query=query,
                results=results, retrieved_at=page["retrieved_at"],
                captured_bytes_sha256=page["captured_bytes_sha256"])


def render_search_results(data):
    entries = [f"Search: {data['query']}", f"Provider: {data['provider']}",
               f"Retrieved: {data['retrieved_at']}"]
    entries.extend(f"{number}. {result['title']}\n   {result['url']}"
                   for number, result in enumerate(data["results"], 1))
    entries.append("Search results are unverified. Result URLs were not opened.")
    return "\n".join(entries)


def create_web_tools(allowed_urls, allowed_queries=()):
    granted = frozenset(normalise_url(url) for url in allowed_urls)
    search_grants = frozenset(normalise_search_query(query) for query in allowed_queries)

    @tool(response_format="content_and_artifact")
    def read_public_page(url: str) -> tuple:
        """Read an explicitly granted public HTTPS page, with numbered source lines.

        No search, JavaScript, credentials, cookies, forms or file downloads.
        Redirects remain on the original origin and every hop is checked.
        """
        try:
            normalised = normalise_url(url)
            if normalised not in granted:
                raise ValueError("URL was not explicitly granted for this task")
            data = fetch_page(normalised)
            return render_page(data), data
        except Exception as exc:
            return f"Web read failed: {type(exc).__name__}: {exc}", {"ok": False}

    @tool(response_format="content_and_artifact")
    def search_public_web(query: str) -> tuple:
        """Search the public web and return up to ten titles and URLs; never opens results."""
        try:
            normalised = normalise_search_query(query)
            if normalised not in search_grants:
                raise ValueError("Search query was not explicitly authorised for this task")
            data = fetch_search_results(normalised)
            return render_search_results(data), data
        except Exception as exc:
            return f"Web search failed: {type(exc).__name__}: {exc}", {"ok": False}

    return [read_public_page, search_public_web]
