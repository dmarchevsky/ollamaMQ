# review Specification

## Purpose

LLM conversation review: the discipline that keeps reviews off users' way, the transcript the model reads, standing auto-review rules, verdict badges, and what survives restarts.

## Requirements

### Requirement: Reviews never cost a user

A review SHALL start only on a backend with no user request in flight, none queued that it could serve, and quiet for `quiet_secs` (default 5 min) since the last user request finished; it SHALL load its model only where that model is resident or nothing is loaded, unless the backend has been quiet for `swap_idle_secs`; a running review SHALL not count against backend capacity — arriving user requests dispatch beside it at once — and only one review runs per backend.

#### Scenario: A user request overtakes a running review

- **WHEN** a user request arrives on a backend running a review
- **THEN** it is dispatched immediately, not held behind the review

### Requirement: Run now skips every wait but an unusable backend

**Run now** SHALL start a queued review at once on any online backend that has its model and is not loading or unloading one — past quiet windows, concurrency limits and the reviews-off switch — and if none qualifies the review SHALL stay queued and name the nearest reason across candidate backends.

#### Scenario: No home means stays queued

- **WHEN** run-now is pressed and every model-holding backend is offline or loading
- **THEN** the review stays queued and shows why

### Requirement: The transcript budget drops from the middle

Each reviewed turn SHALL show only the messages it added plus its reply; each message is cut to a per-message budget keeping head and tail, and the whole transcript is cut to a total by dropping turns from the middle (opening gets a third of the budget), leaving cut markers and a `shortened` flag; redacted turns appear as placeholders and an all-redacted conversation cannot be sent.

#### Scenario: Long conversation keeps its opening and its end

- **WHEN** a conversation exceeds the transcript budget
- **THEN** middle turns are dropped with markers and the review is marked shortened

### Requirement: Auto-review rules watch and claim once

A standing rule SHALL select conversations by backend, client and a case-insensitive label glob (unlabelled conversations never match a pattern), fire after a cooldown of quiet (default 30 min) within a 24 h lookback, claim every matching conversation once for good — even a failed review — and batch up to its size due conversations into one call, closing the batch when full or after its window.

#### Scenario: A failed automatic review does not retry forever

- **WHEN** an automatic review for a conversation fails
- **THEN** the rule keeps its claim and does not re-fire unless a re-run is asked

### Requirement: The verdict line becomes the badge

A finished automatic review ending in an `ATTENTION: YES/NO` line SHALL be badged needs-attention or nothing-flagged with that note surfaced; a review whose model wrote no verdict line gets no badge — a clean is never guessed.

#### Scenario: No verdict, no badge

- **WHEN** an automatic review finishes without a verdict line
- **THEN** the Reviews list shows it unbadged

### Requirement: Reviews, prompts and rules survive restarts

Each review SHALL persist as its own file outside log retention (with the prompt text it was sent), a review interrupted by shutdown SHALL be queued again at next start, the prompt library SHALL seed one generic prompt and never delete its last, and rule edits SHALL round-trip through `review_rules.yaml` with validation.

#### Scenario: Interrupted review comes back queued

- **WHEN** the proxy stops while a review is running
- **THEN** the next start re-queues that review
