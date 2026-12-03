# Public web search and page retrieval

Jarvis can search the public web and read separately approved public HTTPS URLs.
It uses Python's HTTP/TLS/HTML implementations and Bing's public HTML search
results, without a paid search API, API key or browser service. Search-result
pages are not opened automatically; reading one requires a separate exact-URL grant.
JavaScript rendering, authenticated browsing and form submissions are unsupported.

## Commands

```powershell
# Search the public web; the exact query is the scope of --allow-web.
.\.venv\Scripts\python.exe main.py --general --allow-web --capability search_web --task "Python 3.14 release news"

# Read a page as deterministic source evidence: zero model calls.
.\.venv\Scripts\python.exe main.py --general --allow-web --url https://www.python.org/ --task "Read this page"

# Supply several URLs; each consumes one dispatched tool call.
.\.venv\Scripts\python.exe main.py --general --allow-web --url https://www.python.org/ --url https://docs.python.org/3/ --task "Read these pages"

# Summarise retrieved evidence with the local model.
.\.venv\Scripts\python.exe main.py --general --allow-web --capability general --url https://www.python.org/ --task "Summarise this page"

# URLs can also appear in the task itself.
.\.venv\Scripts\python.exe main.py --general --allow-web --task "Summarise https://www.python.org/"
```

Without `--allow-web`, deterministic page-reading/search specialists stop before
DNS, network or model calls. The general agent may call the model to choose its
next step, but cannot dispatch an unapproved network request. In the web app,
requestable tools pause for a host permission decision. Project read permission
grants no web access. For page reads,
`--allow-web` authorises only the exact URLs explicitly supplied with `--url` or
in the task. For the explicit `search_web` specialist, `--task` is the complete raw query,
without an instruction prefix. No recognised phrase grants or enables a search.
Terminal chat can pre-grant an exact query with `/allow-web --search QUERY`.
`--url` selects `read_web` by default; choose `--capability general` when
requesting model synthesis. Workbook and URL options belong in separate tasks.

In the terminal chat, use `/allow-web --search QUERY` before the next task to
grant one exact query. The local chat app asks separately for the exact query
before making the search request.

The web host can request a new exact URL/query decision when the model proposes
one, including a URL found by search. Approval for one URL/query never covers
another. Invalid/private URLs remain refused.

The general agent chooses whether and when to fetch a page from the task's
information needs; mentioning a URL does not force a fetch. It appends a trusted
list of actually retrieved URLs when reads occur. This confirms source retrieval, not that every generated
claim follows from that source. Summaries remain `unverified`.
Model prompts may receive further shortened excerpts to fit local context limits;
summaries disclose this and are marked partial when source text is shortened.

## Evidence and limits

`web_evidence` records requested/final URLs, title, UTC retrieval time, HTTP status,
redirects, numbered text lines, truncation, and a SHA-256 fingerprint of captured
response bytes. The fingerprint covers the captured bytes, not an uncaptured full
page when a byte limit was reached. Receipts and run logs remain local under the
ignored `data/` directory. URLs, including user-supplied query strings, appear in
those local audit records.

`web_search_evidence` records the provider, exact query, retrieval time, up to ten
result titles and public HTTPS URLs, and the captured response fingerprint.
Search results are untrusted data: their links are displayed but never followed
automatically. Each page must
be approved separately before Jarvis reads it.

- HTTPS on port 443 only. Embedded credentials, local/private/special-use addresses,
  encoded hostnames and scoped IP addresses are refused.
- Every DNS answer must be public. The validated numeric address is pinned to the
  connection, while TLS certificate and hostname checks use the original hostname.
- No environment proxy, cookies, saved browser state, authorisation headers or
  referrer headers are sent. The existing system trust configuration is supplemented
  by the pinned `certifi` bundle; certificate verification is never disabled.
- Up to three same-origin redirects. Each hop is revalidated and resolved afresh.
  Cross-origin redirects and HTTPS downgrades are refused; request a destination
  explicitly in a new task if necessary.
- A 15-second per-page deadline, bounded DNS waiting and socket timeouts, plus
  socket shutdown to interrupt slow header/body streams. A timed-out system DNS
  operation may finish in a daemon thread after the caller has stopped waiting.
- HTML/XHTML and plain text only. Compressed responses are refused; the request
  asks for identity encoding. PDF, spreadsheet and other downloads need separate
  capabilities.
- At most 512 KiB captured response bytes and 6000 extracted text characters per
  response. Page excerpts are labelled and yield a partial retrieval result.
- Search queries are limited to 300 characters; at most ten result titles and
  URLs are returned. The search provider may change page markup or return no results.
- Scripts, styles, forms, frames and similar non-content elements are omitted.
  Text extraction is deliberately basic: navigation may remain, and content loaded
  by JavaScript may be unavailable. Excerpts are not full-page verification.
- Tool/model budgets still apply: five dispatched tools and six model calls per
  task. Ordinary retrieval requires no model call; synthesis uses the local model.

The client sends GET requests only and does not execute page instructions. A server
controls its own GET behaviour, so this is a client-side read policy, not proof
that an arbitrary remote endpoint has no side effects. These application controls
are not a hardened network or operating-system sandbox.

## Next integrations

JavaScript rendering, authenticated browsing and external writes require separate
capabilities and concrete task-bound approvals.

References: [Python URL parsing and validation](https://docs.python.org/3/library/urllib.parse.html#url-parsing-security)
and [Python TLS contexts](https://docs.python.org/3/library/ssl.html#ssl.create_default_context).
