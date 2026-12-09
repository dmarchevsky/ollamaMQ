# metrics Specification

## Purpose

The Prometheus surface: how it is exposed and guarded, how labels are bounded, where token and timing numbers come from, and what the proxy publishes about scheduling and cache waste.

## Requirements

### Requirement: Prometheus endpoint with optional token

`GET /metrics` SHALL serve Prometheus text format and stay outside the proxy-key auth rule; `settings.metrics_token` (or `OLLAMA_MQ_METRICS_TOKEN`) SHALL make it require `Authorization: Bearer <token>`, empty meaning open.

#### Scenario: Token guard bites

- **WHEN** `metrics_token` is set and a scraper calls `/metrics` without the bearer token, then with it
- **THEN** the keyless scrape gets `401` and the tokened scrape gets `200`

### Requirement: Label caps protect cardinality

The `client` and `model` label values SHALL each keep at most 200 distinct values, later ones collapsing to `other`, and label values SHALL be Prometheus-escaped.

#### Scenario: Churning identities do not explode the series set

- **WHEN** more than 200 distinct clients report traffic
- **THEN** the surplus renders under `other` instead of new series

### Requirement: Token usage is read from every response shape

Token counts SHALL be taken from OpenAI `usage`, Ollama `prompt_eval_count`/`eval_count`, and llama.cpp stream `timings` when present; while a stream runs each chunk carrying generated text SHALL count as one live estimate, topped up to the exact figure when the response ends.

#### Scenario: Ollama stream reports exact usage at the end

- **WHEN** an Ollama generation finishes and reports eval counts
- **THEN** the counters hold the exact prompt/completion totals, not the estimate

### Requirement: Scheduling decisions are observable

The metrics SHALL expose the scheduler's own signals: affinity outcomes (`hit`/`moved`), cache-scheduling actions (`held_back`/`reserved_first`), queue depth and oldest-wait gauges, per-client in-flight and fair-share score, per-backend capacity with its `source` (`detected`/`config`), and per-model concurrency limits.

#### Scenario: Sticky routing can be tuned from the numbers

- **WHEN** operators read `ollamamq_affinity_decisions_total`
- **THEN** hit-vs-moved ratios are available per outcome to guide `sticky_lag`

### Requirement: Cache waste is reported where it can be attributed

A `cache_waste_seconds` counter SHALL account prefill time lost to KV-cache evictions, contributed only by backends reporting per-request prefill telemetry, and SHALL render alongside the prompt totals the waste ratio divides by.

#### Scenario: Uninstrumented backends stay silent

- **WHEN** a backend reports no prefill telemetry
- **THEN** it contributes no waste series
