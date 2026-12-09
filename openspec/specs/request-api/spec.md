# request-api Specification

## Purpose

The client-visible API surface: every route ollamaMQ answers on its single proxy port, how callers authenticate, which reads the proxy itself answers, and the admin model-control endpoints.

## Requirements

### Requirement: Unified API surface

The proxy SHALL answer both the Ollama (`/api/*`) and OpenAI-compatible (`/v1/*`) route families on one port, and each registered route belongs to exactly one API family. A request SHALL be routed only to a backend whose detected (or pinned) family can serve that route's family.

#### Scenario: Ollama call skips incompatible backends

- **WHEN** a `/api/chat` request is dispatched and a listed backend is detected as OpenAI-only but also lists the model
- **THEN** that backend is not eligible; the request goes only to Ollama-family backends

#### Scenario: Unregistered paths keep fallback classification

- **WHEN** a request arrives on a path that is not in the registered route table
- **THEN** it keeps the pre-existing classification behavior (only proxied as fallback when `allow_all_routes` is on)

### Requirement: Aggregated model listings

`GET /api/tags` and `GET /v1/models` SHALL be answered by the proxy itself, merged from every compatible backend at once, deduplicated by name/id, preserving each backend's per-model metadata as reported. Each route SHALL answer in its own envelope (`models`/`name` for Ollama, `data`/`id` for OpenAI) regardless of which backend answered first.

#### Scenario: One poll sees every backend

- **WHEN** two backends each list a different set of models
- **THEN** a single `/api/tags` poll returns the union, deduplicated, with the Ollama envelope

#### Scenario: Envelope belongs to the route

- **WHEN** the same merged model set is requested via `/api/tags` and via `/v1/models`
- **THEN** each response uses its own envelope shape

### Requirement: Metadata reads never queue behind work

The proxy SHALL not make metadata routes wait for a free backend slot or occupy one: `/`, `/api/tags`, `/api/ps`, `/api/version`, `/api/show`, `/v1/models` and `/v1/models/{model}` are classified as metadata reads.

#### Scenario: Listing while every slot is busy

- **WHEN** a chat UI polls `/api/tags` while all backend slots are busy with generations
- **THEN** the listing is served without waiting for or taking a slot

### Requirement: Proxy key authentication is opt-in

Auth SHALL be disabled while `OLLAMA_MQ_API_KEY` is unset or empty. When set, every request except `/health` SHALL present the proxy key (or an enabled client key) via `Authorization: Bearer <key>` or `X-API-Key`, and a missing or wrong key SHALL get `401` with body `{"error":"unauthorized"}`. `/health` SHALL always stay unauthenticated.

#### Scenario: Keyed request accepted, keyless refused

- **WHEN** the proxy runs with `OLLAMA_MQ_API_KEY` set and a caller hits `/api/tags` without a key, then with the key, while `/health` is also probed keyless
- **THEN** the keyless API call answers `401`, the keyed call answers `200`, and keyless `/health` answers `200`

### Requirement: Admin model control fails closed

The `/admin/*` endpoints SHALL be served by the proxy (never proxied onward) and accepted only from, in order: the proxy key when set; otherwise the dashboard credential (session cookie or basic auth); otherwise — only when neither exists — any enabled client key. Anything else SHALL get `403` with a body naming what to configure. Client keys are a last resort, not a co-existing door.

#### Scenario: Closed control explains itself

- **WHEN** a box has a dashboard password and an anonymous request hits `/admin/models`
- **THEN** it gets `403` and the body says which credential to configure

### Requirement: Model load and unload through the proxy

The proxy SHALL load and unload models on Ollama (empty-prompt `/api/generate` with `keep_alive`) and LM Studio (native load/unload endpoints) on request, keyed by numeric index, URL (exact or substring) or `"any"`; plain OpenAI and decision-model backends SHALL be rejected with a clear error. Responses SHALL be `202` accepted (background), `400` bad request, `404` unknown backend/model, or `409` conflict (operation in flight or backend busy).

#### Scenario: Ollama load keeps the model resident

- **WHEN** `POST /admin/models/load` targets an Ollama backend
- **THEN** the proxy sends a generate call with the configured keep-alive and answers `202` with the canonical model name

#### Scenario: Busy backend refuses

- **WHEN** a load is requested while that backend is serving requests or already has a control op in flight
- **THEN** the proxy answers `409`

### Requirement: Admin model name resolution

Admin model names SHALL resolve against the backend's list by exact match, then `:latest`/case-insensitive, then a unique substring; an ambiguous name SHALL be rejected — the proxy never guesses.

#### Scenario: Ambiguous substring refused

- **WHEN** an admin load names a substring that matches two of the backend's models
- **THEN** the request is rejected rather than routed to either guess

### Requirement: Olla-style path prefixes

The proxy SHALL accept Olla-style paths (`/olla/openai/v1/...`, `/olla/proxy/api/...`) and serve them as the plain routes, but only for routes it actually serves.

#### Scenario: Prefixed client works unchanged

- **WHEN** a client configured for Olla calls `/olla/openai/v1/chat/completions`
- **THEN** the prefix is stripped and the OpenAI route is served normally
