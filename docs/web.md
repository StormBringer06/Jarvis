# Public-page retrieval and URL-based research

Jarvis can read explicitly supplied public HTTPS URLs and record source evidence.
It uses Python's HTTP/TLS/HTML implementations and a certificate bundle, without
a paid search API or browser service. This is the first web capability: search,
JavaScript rendering, authenticated browsing and form submissions remain future work.

## Commands

```powershell
# Read a page as deterministic source evidence: zero model calls.
.\.venv\Scripts\python.exe main.py --general --allow-web --url https://www.python.org/ --task "Read this page"

# Supply several URLs; each consumes one dispatched tool call.
.\.venv\Scripts\python.exe main.py --general --allow-web --url https://www.python.org/ --url https://docs.python.org/3/ --task "Read these pages"

# Summarise retrieved evidence with the local model.
.\.venv\Scripts\python.exe main.py --general --allow-web --capability general --url https://www.python.org/ --task "Summarise this page"

# URLs can also appear in the task itself.
.\.venv\Scripts\python.exe main.py --general --allow-web --task "Summarise https://www.python.org/"
```

Without `--allow-web`, a page-reading/summary task stops before DNS, network or
model calls. Project read permission grants no web access. `--allow-web` authorises
only the exact URLs explicitly supplied with `--url` or in the task; without any
URLs it is refused. `--url` selects `read_web` by default; choose `--capability general`
when requesting model synthesis. Workbook and URL options belong in separate tasks.

The general agent deterministically fetches explicit source URLs before a requested
page summary, even if the model never requests a tool. It appends a trusted list of
actually retrieved URLs. This confirms source retrieval, not that every generated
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
  page. Partial captures/excerpts are labelled and yield a partial retrieval result.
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

A reviewed search/MCP adapter can discover source URLs behind the same host policy.
Discovered URLs will require their own authorisation policy rather than silently
expanding a user-supplied grant. Browser interactions, authentication and external
writes require separate capabilities and concrete task-bound approvals.

References: [Python URL parsing and validation](https://docs.python.org/3/library/urllib.parse.html#url-parsing-security)
and [Python TLS contexts](https://docs.python.org/3/library/ssl.html#ssl.create_default_context).
