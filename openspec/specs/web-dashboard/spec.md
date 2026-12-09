# web-dashboard Specification

## Purpose

The operator's dashboard at `/ui`: how it is gated, what it edits live (settings, backends, model policy), and how the Logs window and Activity history behave across restarts.

## Requirements

### Requirement: The dashboard is off until a credential exists

The web UI SHALL be disabled unless a password or `password_hash` is configured (file or `OLLAMA_MQ_UI_PASSWORD`); sign-in at `/ui/login` sets an in-memory session cookie, HTTP basic with the same credentials is accepted by scripts under `/ui/api/*`, and more than 10 failed sign-ins within 10 minutes SHALL answer `429` until the window passes. A `password_hash` wins over any plaintext password.

#### Scenario: Anonymous API is refused, login page answers

- **WHEN** a dashboard password is configured and an anonymous client hits `/ui/api/*` and then `/ui/login`
- **THEN** the API answers `401` and the login page answers `200`

#### Scenario: Password brute force slows down

- **WHEN** more than ten sign-in attempts fail within ten minutes
- **THEN** further attempts get `429` until the window passes

### Requirement: Settings page edits appconf.yaml live

The Settings page SHALL rewrite `appconf.yaml` on save (previous version kept as `.bak`, undo restores it), show each value's source with command-line/env values locked and a default-removal action, keep startup-only settings visibly restart-pending, and changing the admin password SHALL store an argon2id hash that wins over plaintext and signs other sessions out.

#### Scenario: Live keys take effect without restart

- **WHEN** metrics token, aliases or timeout limits are changed in Settings
- **THEN** they apply immediately while restart-only settings report pending

### Requirement: Backends page edits the backend list

The Backends page SHALL add backends by probing them first, disable a backend so new requests stop at once (running ones finish), remove as disable-plus-drop-at-restart, carry names and the per-backend log-capture switch into the saved file, and render read-only when backends came from `--backend-urls`.

#### Scenario: Disable stops new work

- **WHEN** a backend is disabled from the page
- **THEN** no new request is routed to it while in-flight requests complete

### Requirement: Model filtering rules serve or hide

Model policy SHALL be case-insensitive glob rules (per-all or per-backend) where hide rules always win, an allow mode honors only allow rules while rules of the other kind are kept across mode switches, a hidden model is left out of the merged listings and a request naming it gets an immediate `404 model not found`, and exact-name toggles from the model list add or remove single rules.

#### Scenario: Hidden model cannot be reached by alias spelling

- **WHEN** `llama3:latest` is hidden and a request asks for `llama3`
- **THEN** routing-matched visibility applies and the request is refused

### Requirement: The Logs window is time-bounded and journaled

The Logs list SHALL return the whole requested time window (no row-count limit), answer unmodified windows with `etag`/`304`, keep live rows over a journal that restores history after a restart (journalled rows only offer logs their files can still open), and keep log sequence numbers stable across in-memory eviction.

#### Scenario: Restart does not blank the panel

- **WHEN** the proxy restarts and the Logs page opens
- **THEN** retained journal history is listed and restorable rows still open their conversations
