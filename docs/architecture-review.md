# Architecture review — 3 December 2026

This review covers the supported browser/CLI paths, context and history selection,
Ollama adapter, registry, permissions, tool implementations, file approvals,
SQLite persistence, Windows launcher/pickers, local Git MCP and retained prototypes.
It uses code inspection and offline regressions. Live local-model evaluations are
reported separately; passing host tests is not a certificate of model competence.

## Overall assessment

The core boundary is coherent: the model requests registered operations, the host
authorises exact effects/scopes, adapters validate inputs, and writes require an
immutable review followed by byte verification. Task history, source observations
and factual correctness remain distinct. Inference stays in Ollama; no paid API,
new document capability or external integration was added.

The previous routing layer was inconsistent with that boundary. Phrase matching
could prevent the model from requesting an operation even when the host could
safely present it for approval. That was a genuine architectural problem, not
merely a weak-model limitation.

## Implemented after explaining the design

| Previous behaviour | Current behaviour |
| --- | --- |
| Project names, file suffixes and action words determined project scope | The LLM chooses General, a registered ID or clarification in Infer mode |
| Project-name mentions could override a manually selected project | Explicit General/project choices are authoritative; Infer enables dynamic switching |
| Capability phrases chose specialist workflows in normal CLI requests | Natural language uses the agent; only arithmetic syntax and explicit specialist options bypass it |
| Creation vocabulary determined whether project creation was offered | The registered capability can request its own exact host approval, independent of wording |
| Search grammar determined which query could reach a popup | The model proposes a bounded query; each exact query gets its own decision |
| Page requests were restricted to URLs extracted from the initial message | The model can propose a validated public URL, including a search result; each URL needs approval |
| Project creation assumed no old file tools were registered | An approved transition retires previous file registrations before binding the new root; receipts survive |
| Context classification had no shared execution budget | Classification consumes the same model-call budget as action/argument generation and retries |

Context inference receives bounded project/attachment metadata, a weak recent-ID
hint and at most two earlier user requests from the same chat. It receives no
other projects' assistant read results or other chats' conversations. IDs, action
shape and explicit modes are checked by code. Invalid/unfinished inference asks
for clarification; it never selects a project through a lexical fallback.

The old word gates in `project_selection.py`, `choose_capability`, project-creation
eligibility and search-query extraction have been removed. The retained source
prototype uses an explicit test mode instead of phrase-triggered inspection.
Remaining regular expressions parse/validate arithmetic syntax, URLs, filenames,
cell references, citations, approval tokens or API routes. Source-inspection term
ranking influences a bounded static excerpt, not tool eligibility or permission.

## Code clean-ups and correctness fixes

- Coordinator system instructions now reach the actual model during action and
  argument generation. Previously the JSON adapter silently discarded them.
- Removed the contradictory `/no_think` message hint; the Ollama reasoning option
  remains the authority. No private reasoning is exposed as a user reply.
- Cancellation blocks even pre-granted computation before dispatch, and the
  coordinator stops starting further inference after cancellation.
- Setup and manual router evaluation scripts no longer register projects, create
  folders or run inference merely because test discovery imports them.
- Regression cleanup cancels outstanding application approval waiters before
  releasing the temporary database.
- Removed unused imports and an unreachable duplicate URL check, corrected stale
  comments and sidebar scope labels, and declared the already-used Windows
  shortcut dependency (`pywin32`, Windows only).

## Important retained limits

- Six model-call attempts and twenty dispatched tool calls per task; inference
  and retries share that allowance. Infer mode costs a context call. Literal
  arithmetic syntax requires neither context classification nor inference.
- One-shot CLI file/Git pre-grants require an explicit `--project NAME`; semantic
  selection alone cannot receive a pre-grant.
- Scope is one selected project per task, with a host-controlled transition after
  approved project creation. This is not autonomous, unrestricted filesystem access.
- Projects own attachment references; chats own turns. Only short, same-scope
  conversation excerpts reach the execution agent. Snapshots are task-local and
  do not restore grants when a chat is resumed.
- File tools use bounded formats, protected paths and linked-path checks. These
  are application controls, not an OS sandbox. The sensitive-filename denylist can
  reject benign names and cannot identify every secret by content.
- A source declaration proves only that an observation exists. The model can
  misclassify a source-based output as generated or misinterpret real evidence.
- XLSX formulas are validated within a restricted profile, not recalculated.
  Approved bytes and supported syntax are verified; business correctness is not.
- `source_workflow.py` and `router.py` retain unsupported prototype evaluation
  paths. Normal UI/CLI routing does not use them. The explicit source specialist
  still imports reusable helpers from the prototype module.

## Further improvements considered, not implemented

1. **Measure model/protocol quality first.** Compare installed local models and
   reasoning settings on context, tool choice, typed arguments and final outputs.
   The previous Qwen3 4B failures must not be hidden by reintroducing read gates.
   Consider combining action and argument generation only if evaluations show
   reliable schema handling and better latency within the same budgets.
2. **Separate reusable source helpers from the prototype graph.** Move citation
   schemas/validation into a small production module, then retire unsupported
   graph/router code through an explicit compatibility decision. Likewise move
   shared result records out of the coordinator to reduce cross-layer imports.
3. **Use structured host reviews internally.** The host currently generates a
   review twice on browser proposals and parses its token from display text.
   A typed review object would simplify that lifecycle without changing approval.
4. **Improve context retention deliberately.** Two short turns and a shrinking
   tool-text budget can omit needed evidence. Any persistent source cache needs
   explicit scope, version/freshness and renewed-permission rules; copying old
   assistant prose into trusted memory would be unsound. Tool-catalogue growth
   also needs token-aware measurement: truncating descriptions and tool results
   by characters does not guarantee that the whole prompt fits the model context.
5. **Tighten UI/runtime lifecycle contracts.** The single-process app shares the
   selected chat between tabs. An inferred sidebar destination can become stale
   without a mode change. Carrying the displayed destination in attachment
   requests and adding graceful launcher shutdown would improve predictability.
6. **Improve diagnostics without exposing reasoning.** Record the failed stage,
   selected tool and generation outcome separately from receipts. This would
   distinguish context, argument and final-answer exhaustion in live evaluations.

These are proposals, not promises of new functionality or changes silently made
as part of this review. Existing approval, path, format and resource limits remain
host-owned even when model-led routing becomes more flexible.

## Live evaluation findings

Final offline verification: **305 regression tests passed**, alongside the
JavaScript syntax check and local documentation link/fence checks. These tests
exercise host boundaries with scripted model outputs and temporary databases.

The refreshed scoped attachment-read path passed with an unpredictable reference
code from a temporary file. The complete inferred-chat version also passed: the
chat remained in Infer mode, the model chose the attached project's context,
read the real fixture and answered correctly within five shared model calls.
Read approval was simulated only for temporary fixture scopes; no personal files
or registry were used.

The metadata-only context evaluation is deliberately retained as a failing
baseline. With the final non-thinking, single-choice schema, Qwen3 4B selected
General for a knowledge question and the correct project for an attachment
request, but selected that project for a writing request that merely quoted its
name. A private-reasoning comparison exhausted its allowance on two cases and
was not adopted. No phrase exception was added to hide either failure. These
small checks demonstrate execution and model limitations, not broad reliability.
