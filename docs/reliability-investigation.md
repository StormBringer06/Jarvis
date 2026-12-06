# Local model reliability investigation

This investigation started on 6 December 2026. It changes evaluation tools only;
Jarvis's runtime, local inference policy, budgets and permissions are unchanged.

## Questions and method

`evaluations.reliability` compares eight configurations of the installed model:
split action/argument generation versus native tool-call emission, a full versus
manually reduced catalogue, and full versus shortened conversation history.
The same seeded source facts and six earlier fictional garden conversations are
supplied to each configuration. The task wording varies between repetitions.
Short history omits human/assistant ledger entries, including selected-call
bookkeeping, preserving current scope, source inventories, the current request
and all actual tool results. Scoped locator extraction still uses original
messages. This tests a particular compression configuration, not token count
alone; it does not isolate the effect of earlier conversation length perfectly.

The manual shortlist offers the file reader, file listing and new-text proposal,
plus any registered source-recall tools. It is identical across requests. This is
an upper-bound test of reduced choice, not an implemented router or a proposal
to recognise requests through phrases. It cannot fulfil arbitrary non-text tasks.

All task trials use the production coordinator, permission-controlled registry,
temporary databases and projects, with separately reviewed and approved fixture
writes. Report success requires the real file, exact owner and random reference,
declared source observations and successful approved bytes. Recall requires the
historical code from an actual retained-source receipt and a completed answer.
Native profiles supply arguments in one call rather than a separate generation.
They retain the common evidence ledger, rather than introducing native chat
history as another variable. Native and split instructions necessarily differ;
this compares adapters, not protocol alone. Native reasoning is disabled, whereas
the initial split profiles retain private composition reasoning. Follow-up direct
composition controls are needed before attributing differences to that setting.

Native schemas are budgeted in full before inference using the host's conservative
estimator. If the estimated schemas, instructions, request and reserves do not fit,
the trial stops with an explicit context error. That is a preflight-policy result,
not a measured server-context limit or a model answer failure. Task limits
remain six model calls, twenty tool calls and a 120-second worker deadline.
Overruns retain partial safe measurements with unknown final call counters.

`evaluations.native_probe` separately checks native emission through the Ollama
client without LangChain or tool execution. It asks for a read with one or three
tool definitions, two wordings and a 512-token generation allowance. Only counts,
argument validity, requested-path correctness and timing are retained. It neither
opens a source nor proves that a complete agent task would succeed.

## Reproduction

Run local model jobs one at a time with Ollama running. No model is downloaded.
Full JSON stays in ignored `data/evaluations`. Aggregate exports omit model prose,
prompts, file bodies, approval tokens and private reasoning.

```powershell
.\.venv\Scripts\python.exe -m evaluations.reliability --output data/evaluations/reliability-screen.json
.\.venv\Scripts\python.exe -m evaluations.reliability_report data/evaluations/reliability-screen.json --output docs/reliability-screen-results.md
.\.venv\Scripts\python.exe -m evaluations.native_probe --output data/evaluations/native-probe.json
```

The screening run overlapped with offline tests, and a Git integration test
timed out under that load. Screening latency is consequently provisional.
Offline verification is repeated without live inference competing for resources.
These small synthetic trials do not establish general model competence, and a
fast incomplete answer is not a successful optimisation.

## Results and decision

The installed model was `qwen3:4b`, digest
`359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.
No model or tokenizer was downloaded. See the complete
[16-run screening table](reliability-screen-results.md) and
[eight direct-composition controls](reliability-direct-results.md).

| Check | Outcome |
| --- | --- |
| Split calls, full catalogue, both history configurations | Recall passed 2/2; source reports passed 0/2 |
| Split calls, reduced catalogue, both history configurations | Recall passed 1/2; source reports passed 0/2 |
| Native calls, full catalogue | Four trials stopped at conservative preflight, without inference |
| Native calls, reduced catalogue | 0/4 task passes; three deadlines, one completed failure |
| Direct Ollama native emission probe | 2/4 valid requested read calls; two exhausted 512 tokens without a call |
| Direct composition, reduced catalogue and short history | Reads 2/2; supplied reports 2/2; source reports 0/2; recall 1/2 |

The direct-composition controls completed 5/8 checks without a deadline overrun
(9.7-second median). Both source reports were actually created and approved in
the fixture. One preserved the exact required facts; the other did not. Neither
declared the requested source observations. Counting only file creation would
have hidden these failures. Inline-fact reports needed no source observation and
passed both wordings. This distinguishes a functioning tool/write lifecycle from
reliable source use, provenance declarations and multi-step completion.

The raw native probe passed the explicit wording with one tool, failed that
wording with three tools, failed the second wording with one tool, then passed
it with three. That supports neither a claim of unsupported native calls nor a
consistent catalogue-size benefit. It demonstrates fragility on this small test.
It used a short instruction, no history, no tool execution and no LangChain;
these failures therefore cannot all be blamed on Jarvis's permission routing or
its two-call protocol. They still do not prove a universal model ceiling.

Full native catalogues were estimated at roughly 9,100 tokens before instructions
in the report fixture, above the host's 7,168-token input allowance. These were
**estimator rejections**, not observed Ollama truncation or physical window limits.
The direct probes report actual prompt counts, but their smaller/different
prompts do not calibrate the complete catalogue. Token-estimate calibration is a
separate worthwhile investigation; these data do not justify simply relaxing the
reserve or claiming the full native catalogue is intrinsically impossible.

**Keep the current coordinator, registry, permission UI and split adapter.** No
tested replacement is reliable enough to adopt. No semantic router, natural-
language phrase gate, forced read sequence, bigger budget or production prompt
change was introduced. Smaller catalogues might help future scaling, but this
manual shortlist did not resolve current reliability, so it does not justify a
new routing architecture by itself.

The next useful evidence would be a controlled comparison with another local
model on these same source/inline/recall cases, subject to available hardware and
an agreed download. That would test whether capability improves without changing
the host architecture. The present results establish limitations of the tested
model/adapter configurations, not that every possible orchestration must fail.

To reproduce the additional controls:

```powershell
.\.venv\Scripts\python.exe -m evaluations.reliability --profiles split_direct_reduced_short --cases file_read report_supplied report_creation historical_recall --repetitions 2 --output data/evaluations/reliability-direct-controls.json
.\.venv\Scripts\python.exe -m evaluations.reliability_report data/evaluations/reliability-direct-controls.json --output docs/reliability-direct-results.md
```

## Verification and provenance

The final offline suite passed **356 tests** with inference idle. New regressions
cover native permission denial/cancellation through the real fixture controller,
context preflight, exhausted output, task-bound configuration, evidence retention,
safe aggregate/probe exports, and supplied-report checks against actual approved
bytes. A deliberately wrong supplied reference fails even when a file is created.
The earlier load-related Git timeout was not resolved by weakening its deadline.

The trials record the model digest, fixture seed, base revision and source hashes.
Screening preceded the addition of the direct-composition profile and supplied-
report case, so its harness hashes differ from the later control run. Existing
factorial defaults remain unchanged. Full JSON remains local and ignored:

| Report | SHA-256 |
| --- | --- |
| `reliability-screen.json` | `30aa50c428799ac10cf59a688ecce658068fe4ac5603cabeeb3fd1d97173e305` |
| `reliability-direct-controls.json` | `4677e3d9f935a7df5c0ab6f79ee03ff548df7409b3af754b5c2b54bb419d7c55` |
| `native-probe.json` | `d69d0e0f2f8e571841cb521bc4d491e6cc15868cb1e75a6ea7c7a481db6687bd` |
