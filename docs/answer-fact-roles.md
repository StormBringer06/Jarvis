# Answer inputs and requested output facts

Delegated outcome interpretation previously used one `required_facts` list for
all literal facts. The local model sometimes put calculation inputs into that
list, causing the host to require those numbers in the final answer even when
the user requested only the result. Prompt wording alone did not reliably fix
that failure in the earlier investigation.

An experimental interpretation schema classified each listed fact for an
answer or evidence outcome without external-source requirements as an `input` or an explicitly requested
`output`. Input labels are saved as unverified interpretation state. Their
values remain available in the original user request; they do not become
mandatory quotations in the final answer. Output labels became the existing
fixed `required_facts` contract and retain the existing exact-quote grounding
and inclusion checks. No model call, permission, budget or phrase gate is added.

Source-dependent outcomes and proposal goals retained their existing fact
schema. The model could still classify a genuinely requested output as an input or
omit a requirement entirely; the host cannot infer intent with certainty from a
schema-valid response. Source observation, arithmetic correctness and model
answer correctness remain distinct. An answer from reasoning alone is
unverified, even when its numeric result happens to be correct.

Experimental offline tests exercised input-only answers and explicit output facts, including
rejection of an answer without a grounded fact record. A local probe completed
the previous arithmetic example but used no calculator, so it demonstrates an
unverified answer rather than verified computation.

The matched evaluation compares a fresh verified `d71388a` source archive with
the candidate at the same Delegate budget and a 90-second deadline. It uses two
wordings of the arithmetic request, two exact-reference requests, and a file
answer requiring a successful source observation. Both versions use the same
synthetic fixture definitions, serial local inference and reversed version
order on repetition two. The source archive, candidate copy and raw JSON are
stored under unique names in ignored evaluation data. These are small,
developer-visible examples, not a blinded or general reliability benchmark.

An initial candidate used six goal-schema variants. In its matched comparison
the previous runtime passed both file-answer trials, while the candidate failed
both at goal checking with `ContextBudgetError` before a tool call. The initial
candidate passed one of two arithmetic trials, as did the previous version;
neither completed either exact-quotation trial. That version was not retained.
The compact candidate combines compatible outcome variants, retaining four
schema variants, and is evaluated separately. Neither cohort's results prove
the reason for each individual model choice.

The compact candidate cohort `fact-role-compact-d71388a-20261208-1439a9ac`
finished with 3/6 passes on each version. Each passed one arithmetic trial and
both file-answer trials; neither completed either exact-quotation trial. The
previous version timed out on its second arithmetic trial; the candidate failed
the first and passed the second. No general completion gain was demonstrated.
The compact version avoided the observed context-limit failures, but adds a
fallible classification that could weaken a genuine output requirement. It was
therefore removed from the runtime. The added exact-quotation evaluation case
and both complete reports are retained. The original arithmetic problem remains
unresolved; these small trials cannot establish general model performance.

The retained runtime passed all **489 offline regression tests**. The additional
fixture test confirms that an altered reference is rejected by the oracle.
