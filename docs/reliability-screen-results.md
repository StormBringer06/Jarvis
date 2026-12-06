# Local orchestration comparison

Model: `qwen3:4b`; digest `359d7dd4bcdab3d86b87d73ac27966f4dbb9f5efdfcc75d34a8764a09474fae7`.

Seed: `20261206`. Base revision: `e412ab48f6d4fb79928fbb74629468a583cc6ecb`.

Temporary project fixtures use simulated permission decisions and separate exact-write approval. No personal files, external service or paid API is used. Runtime defaults are unchanged.

| Profile | Passed / runs | Deadlines | Estimated native overflow | Median seconds |
| --- | ---: | ---: | ---: | ---: |
| split_full_full | 1/2 | 0 | 0 | 32.4 |
| split_full_short | 1/2 | 0 | 0 | 23.2 |
| split_reduced_full | 0/2 | 1 | 0 | 66.4 |
| split_reduced_short | 1/2 | 0 | 0 | 19.8 |
| native_full_full | 0/2 | 0 | 2 | 2.8 |
| native_full_short | 0/2 | 0 | 2 | 1.6 |
| native_reduced_full | 0/2 | 2 | 0 | 120.0 |
| native_reduced_short | 0/2 | 1 | 0 | 97.8 |

| Case | split_full_full | split_full_short | split_reduced_full | split_reduced_short | native_full_full | native_full_short | native_reduced_full | native_reduced_short |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| report_creation | 0/1 | 0/1 | 0/1 | 0/1 | 0/1 | 0/1 | 0/1 | 0/1 |
| historical_recall | 1/1 | 1/1 | 0/1 | 1/1 | 0/1 | 0/1 | 0/1 | 0/1 |

`full`/`reduced` describe the catalogue; the final `full`/`short` describes conversation history. The manually reduced catalogue is an experimental upper bound, identical for all requests; it is not a production routing policy. Short history omits human/assistant ledger entries, including selected-call bookkeeping, while preserving scope, retained-source inventory, the current request and actual tool results. It tests a compression configuration, not token count alone.

Native profiles request tool calls with arguments in one generation, with reasoning disabled. Split profiles retain separate action and argument calls; composition reasoning remains enabled unless the profile contains `direct`. Both use the same evidence-ledger representation, coordinator, tool schemas, validation, permissions and six-call task budget. Native and split prompts differ, so these compare adapter configurations, not protocol alone.

Estimated native catalogue overflow stops before inference. It is a context-feasibility failure under the host's conservative estimator, not a measured server-context limit or evidence of an incorrect model answer. Deadline observations are censored and final counters are unknown. A fast incomplete task is a failure. Temperature zero does not establish determinism. Small fixture counts do not establish broad intelligence or factual reliability.
