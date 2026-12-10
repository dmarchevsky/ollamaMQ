# queue-scheduling Specification

## Purpose

Who runs next: caller identity and per-client queues, fair-share dispatch, priority levels, memory and concurrency bounds, cache-aware ordering, and recognition of context-compaction calls.

## Where it lives

`src/dispatcher.rs` (priority ladder, `resolve_priority`, fair-share dispatch loop), `src/web.rs` (operator pin endpoint), `src/web/overview.rs` (status counters), `src/web/` front-end.

## Requirements

### Requirement: Per-client queues with identity fallback

Each caller SHALL be identified by client API key, else `X-User-ID`, else the source address as `ip-<address>` (`settings.ip_identity`; with it off, keyless callers share `anonymous`). Each identity SHALL have its own FIFO queue capped at 100 waiting requests; beyond the cap the proxy SHALL answer `429`.

#### Scenario: Queue overflow refuses

- **WHEN** more than 100 requests from one identity are waiting in its queue
- **THEN** further requests are answered `429` instead of growing the queue

#### Scenario: Keyless callers queue by address

- **WHEN** requests arrive with no key and no `X-User-ID` and `ip_identity` is on
- **THEN** each source address gets its own queue keyed `ip-<address>`

### Requirement: Fair-share dispatch

A client's turn SHALL be decided by a recent-load score that every dispatch adds to and that halves every 5 minutes; requests SHALL be charged at dispatch regardless of outcome, so a client whose requests always fail cannot keep jumping the queue.

#### Scenario: Idle user returns on fair terms

- **WHEN** a previously heavy user has been idle long enough for its score to decay
- **THEN** it re-enters the rotation without paying for its past traffic

### Requirement: Bounded queue memory

Request bodies SHALL be capped per request by `settings.max_body_bytes` (default 64 MiB, `413` beyond it; `/api/blobs/{digest}` keeps its own 1 GiB allowance) and across all queues by `settings.max_queued_bytes` (default 512 MiB, `503` beyond it). A request SHALL always be admitted when the queues are empty, so an oversized body cannot lock the proxy out of progress.

#### Scenario: Oversized body refused at admission

- **WHEN** a request body exceeds `max_body_bytes`
- **THEN** the proxy answers `413` and nothing enters a queue

### Requirement: Session priority levels

`X-Session-Priority: high` SHALL move a conversation first inside its own client's queue only; `top` SHALL be considered first on the whole board and may take one extra dispatch on a warm-but-full backend; `low` SHALL queue last inside its own client and defer between clients. Priority claims SHALL count only for authenticated requests, SHALL be clamped by `settings.client_priority`, and an operator pin SHALL beat the client's claim in both directions.

#### Scenario: high stays inside its own queue

- **WHEN** a session claims `high`
- **THEN** it jumps its own client's queue but no other client moves

#### Scenario: Keyless claim ignored

- **WHEN** a keyless (`ip-` identity) request sends `X-Session-Priority`
- **THEN** the claim has no effect on the order others wait in

#### Scenario: low lines up behind normal inside its client

- **WHEN** one client queues a `low` task ahead of a normal task
- **THEN** the normal task dispatches first

### Requirement: Fail-fast for unsatisfiable requests

If no online backend can ever serve a queued request (wrong API family everywhere, or the model absent from all), the proxy SHALL answer `503` after `settings.stuck_timeout` seconds instead of queueing forever. Requests merely waiting for a busy or loading backend SHALL be unaffected.

#### Scenario: Impossible model dies quickly

- **WHEN** a request names a model no online backend serves and `stuck_timeout` elapses
- **THEN** the proxy answers `503` and frees the queue slot

### Requirement: Per-backend and per-model concurrency caps

In-flight requests per backend SHALL be bounded by `settings.max_concurrent_per_backend` (default 1) and, per model, by `models[].max_concurrent_requests`; the per-model budget SHALL be keyed on the model's base name so publisher- or quant-suffixed spellings draw on the same budget.

#### Scenario: Spelling cannot double the budget

- **WHEN** the same model is requested as `x`, `org/x` and `org/x@q8_0`
- **THEN** all three share the configured per-model limit

### Requirement: Cache-aware hold-back

On backends that report KV-cache telemetry, a conversation whose last prefill hit below 50% and whose estimated next-turn increment does not fit the free KV SHALL queue behind the conversations that backend served most recently; a held request SHALL yield at most 16 times. Anything unmeasured (no telemetry, new conversation) SHALL fall back to the plain fair order, leaving an uninstrumented fleet scheduled exactly as before.

#### Scenario: Cold conversation gives way

- **WHEN** a cold conversation's next prefill would evict a hot resident context
- **THEN** it lines up behind the recently served conversations instead of forcing a re-prefill swap

### Requirement: Warm-session reservation

A session that just finished a turn SHALL keep queue priority for its own follow-up over an adaptive window (1.5x the session's worst recent pause, clamped 2–30 s), for at most 64 reserved dispatches in a row, so an agent can run a whole cycle on one warm cache without starving anyone forever.

#### Scenario: Agent keeps its backend

- **WHEN** a session sends its next request within its turnaround window
- **THEN** its follow-up is dispatched ahead of other waiting users' work on that backend

### Requirement: Compaction recognition and attachment

The proxy SHALL recognize context-summarization calls by known client prompt sentences or the explicit `X-Compaction: 1` marker, and attach each summary to its parent conversation — via `X-Compaction-Of: <tag>` or a clear recency winner — inheriting that conversation's affinity, priority and log row; an unattachable summary SHALL stay an explicitly unlinked row.

#### Scenario: Quoted marker is ordinary traffic

- **WHEN** a request merely quotes a summarization sentence inside message text
- **THEN** it is not labeled a compaction

#### Scenario: Header settles the link

- **WHEN** a compaction carries `X-Compaction-Of` naming a live session tag
- **THEN** it takes that conversation's affinity and priority; a tag matching nothing is dropped rather than guessed around

#### Scenario: Bounded scan ignores lookalikes

- **WHEN** a summarization sentence appears beyond the head window or JSON-escaped inside message text
- **THEN** the request is not recognized as a compaction

#### Scenario: Summary prefill is not cache waste

- **WHEN** an attached compaction cold-prefills on a warm backend
- **THEN** its prefill is excluded from that backend's cache-waste accounting

### Requirement: Low priority defers to normal work

A client whose next queued task is `low` SHALL be dispatched only when no other client waits with a normal-or-above task, or none of those can route at the moment. A `low` claim SHALL survive every `settings.client_priority` mode — it is deference, not privilege — and SHALL buy none of `top`'s privileges. A `low` task that has waited 30 minutes SHALL be scheduled as `normal`, so it can never starve.

#### Scenario: scheduled work costs no one a turn

- **WHEN** one client waits with `low` while another client waits with a normal task
- **THEN** the normal client is dispatched first and the `low` task keeps waiting

#### Scenario: low takes the free capacity

- **WHEN** every waiting task of every other client cannot currently be routed (no eligible backend)
- **THEN** the `low` task dispatches instead of leaving capacity idle

#### Scenario: aged low takes a normal turn

- **WHEN** a `low` task has been queued for 30 minutes
- **THEN** it is scheduled as a `normal` task
