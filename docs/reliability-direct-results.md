# Local orchestration comparison

Model: `qwen3:4b`; digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.

Seed: `20261206`. Base revision: `e412ab48f6d4fb79928fbb74629468a583cc6ecb`.

Temporary project fixtures use simulated permission decisions and separate exact-write approval. No personal files, external service or paid API is used. Runtime defaults are unchanged.

| Profile | Passed / runs | Deadlines | Estimated native overflow | Median seconds |
| --- | ---: | ---: | ---: | ---: |
| split_direct_reduced_short | 5/8 | 0 | 0 | 9.7 |

| Case | split_direct_reduced_short |
| --- | --- |
| file_read | 2/2 |
| report_supplied | 2/2 |
| report_creation | 0/2 |
| historical_recall | 1/2 |

`full`/`reduced` describe the catalogue; the final `full`/`short` describes conversation history. The manually reduced catalogue is an experimental upper bound, identical for all requests; it is not a production routing policy. Short history omits human/assistant ledger entries, including selected-call bookkeeping, while preserving scope, retained-source inventory, the current request and actual tool results. It tests a compression configuration, not token count alone.

Native profiles request tool calls with arguments in one generation, with reasoning disabled. Split profiles retain separate action and argument calls; composition reasoning remains enabled unless the profile contains `direct`. Both use the same evidence-ledger representation, coordinator, tool schemas, validation, permissions and six-call task budget. Native and split prompts differ, so these compare adapter configurations, not protocol alone.

Estimated native catalogue overflow stops before inference. It is a context-feasibility failure under the host's conservative estimator, not a measured server-context limit or evidence of an incorrect model answer. Deadline observations are censored and final counters are unknown. A fast incomplete task is a failure. Temperature zero does not establish determinism. Small fixture counts do not establish broad intelligence or factual reliability.
