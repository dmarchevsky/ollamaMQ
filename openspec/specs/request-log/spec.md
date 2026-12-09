# request-log Specification

## Purpose

The conversation log: what is captured per conversation, how the delta files are written, sealed and read back, which switches opt traffic out, and how retention and deletion behave.

## Requirements

### Requirement: Per-conversation delta files

Each conversation SHALL have its own file under the log's `sessions/<day>/` folder named by client and session tag; each appended line carries the conversation header and only the turns changed since the last write, a streamed reply SHALL be stored as the one completion it amounts to, an idle tail SHALL be sealed into a zstd frame that a later resume continues, and an oversized file SHALL continue in numbered parts.

#### Scenario: Long agent session stays small

- **WHEN** a sixty-turn session resends its history every turn
- **THEN** each line stores only the added turns and the folded completion, not the repeated history

### Requirement: Capture opt-outs are one-way

A `redact_log` switch on a client, an API key, or a backend (response half), and the per-request `X-Redact-Log` header, SHALL keep body text out of the log while still storing the turn's structure — timeline, sizes, roles, status, token counts — and a key SHALL never opt text back in that its client switched off.

#### Scenario: Redacted turn keeps its shape

- **WHEN** a covered request finishes
- **THEN** its turn is logged with `redacted` set and no content field

### Requirement: The log flushes after quiet

A conversation SHALL be appended once it has been quiet for `request_log_flush_secs` (default 5 s), one line per quiet period carrying what changed — so a crash costs the last seconds, not the last minute.

#### Scenario: Idle conversation lands

- **WHEN** a conversation sees no traffic past the flush window
- **THEN** its changed turns are written out

### Requirement: Retention removes whole conversations

A sweep (every ten minutes) SHALL drop conversations whose last turn is older than `request_log_max_days` (default 30) and then the oldest until the store fits `request_log_max_total_bytes` (default 1 GiB), never touching a conversation still live in memory or with an open tail, and naming the budget when a read window cannot be covered.

#### Scenario: Age decides first

- **WHEN** conversations fall out of the day limit
- **THEN** they are removed whole, and byte pressure only trims what remains

### Requirement: Deleting a conversation removes it everywhere

Deleting a conversation (viewer or `DELETE /ui/api/conv`) SHALL remove it from memory, its own files, and any lines it left in shared one-shot or legacy files, recorded in `deleted.json` so it stays gone while those files exist; a deleted conversation that keeps talking starts a fresh history.

#### Scenario: Gone from every file

- **WHEN** an operator deletes a conversation whose stray turns also sit in a legacy chain
- **THEN** no reader can open it from any file afterwards

### Requirement: Log paths resolve next to the config

A relative `request_log_path` SHALL resolve from the folder holding `appconf.yaml`, missing directories SHALL be created at startup, and a configured path that cannot be opened SHALL fall back to the store folder beside the config with the substitution named in the log.

#### Scenario: Unusable container path still logs

- **WHEN** the configured path points at a folder the host does not have
- **THEN** capture runs to the fallback file and the startup log says where

### Requirement: The folded log reads back whole

A conversation SHALL be the fold of its lines oldest-first — later records replacing a turn's fields, referenced message lists and request templates resolved against the turns they name — so export paths can rebuild every request byte-for-byte; request and response headers SHALL never be stored, and list rows SHALL carry only truncated previews.

#### Scenario: Export rebuilds each request

- **WHEN** a folded, compressed conversation is exported
- **THEN** every request comes back whole, with no headers in the record
