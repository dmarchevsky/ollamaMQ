# clients-auth Specification

## Purpose

Who may use the proxy and as whom: the registered-client registry and its API keys, how identities are resolved and sanitised, blocking, VIP/boost, and the `clients.yaml` store.

## Requirements

### Requirement: Client key identifies the queue owner

A request presenting a client API key (via `Authorization: Bearer` or `X-Api-Key`) SHALL queue under that client's name regardless of any `X-User-ID` it sends, and the key SHALL be removed before forwarding so it never reaches a backend. A disabled client still resolves — as disabled.

#### Scenario: The key wins over the header

- **WHEN** a request carries a valid client key and a different `X-User-ID`
- **THEN** it queues under the key's client, not the header value

### Requirement: Key rules and uniqueness

Client keys are either proxy-generated (`omq-…`) or any string the operator chooses (8–256 printable characters); keys and client names SHALL be unique across the registry, and malformed names or keys SHALL be rejected.

#### Scenario: Duplicate key refused

- **WHEN** an operator adds a key another client already owns
- **THEN** the addition is rejected

### Requirement: Reserved names cannot be claimed keyless

A keyless request whose `X-User-ID` matches a registered client name SHALL be queued apart as `unverified:<name>`, with none of that client's queue position, priority or stats. Keyless identity values SHALL be sanitised — clipped to 64 characters, control characters and whitespace runs collapsed, `:` stripped so the reserved namespace cannot be forged — while the original header still reaches the backend unchanged.

#### Scenario: Forged claim lands in its own lane

- **WHEN** `X-User-ID: alice` arrives without alice's key
- **THEN** it queues as `unverified:alice`

### Requirement: Blocking means disabling and dropping

Blocking a registered client SHALL disable it: its keys get `403` and its queued requests are dropped. A historical user-block on a name that is now a client SHALL be converted to disabled at startup; unregistered ids and IPs remain blocked as entries of their own.

#### Scenario: Blocked client's key gets 403

- **WHEN** a request presents the key of a blocked (disabled) client
- **THEN** the proxy answers `403`

### Requirement: VIP, boost and renames live with the client

VIP and boost SHALL persist with a registered client and be restored at startup; renaming a client SHALL move its live state — queued requests, counters, fair-share position, VIP/boost — to the new name, and deleting it SHALL return the name to an ordinary id and clear its flags.

#### Scenario: Rename keeps the queue

- **WHEN** a client with waiting requests and VIP is renamed
- **THEN** the queue and flags continue under the new name without losing state

### Requirement: clients.yaml is the store and never silently resets

Client changes SHALL be saved immediately with an atomic replace to `settings.clients_file`, written owner-only (`0600`); a hand-editable YAML form (a bare key string) SHALL load with generated ids, legacy JSON SHALL migrate, and a file that exists but cannot be parsed SHALL stop the proxy rather than be overwritten.

#### Scenario: Corrupt store stops startup

- **WHEN** `clients.yaml` exists but fails to parse
- **THEN** startup fails instead of serving from an empty registry
