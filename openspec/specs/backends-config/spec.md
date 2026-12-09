# backends-config Specification

## Purpose

The configuration surface: the `appconf.yaml` shape and its precedence rules, backend entry forms and their auth token, what a `models:` entry does, model aliases, and validation at parse time.

## Requirements

### Requirement: One YAML file with clear precedence

Instance configuration SHALL live in one YAML file with three sections — `backends`, `settings`, `models` — resolved as: command-line flags and environment variables > `appconf.yaml` > built-in defaults. `backends` and `settings` are read at startup only; explicit flags override their file counterparts.

#### Scenario: Flag beats file

- **WHEN** `--port` is given and `settings.port` is also set in the file
- **THEN** the flag value is what the proxy listens on

### Requirement: Config presence rules

A missing file at the default path (`appconf.yaml` in the working directory) SHALL be fine — defaults apply; an empty file SHALL be valid; a file explicitly named with `-c/--model-config` that does not exist SHALL be an error at startup.

#### Scenario: Explicit missing path fails loudly

- **WHEN** the proxy is started with `-c` pointing at a nonexistent file
- **THEN** startup exits with an error instead of silently using defaults

### Requirement: Backend entry forms and backend token

A backend entry SHALL be a plain URL string or an object with `url` plus optional `token` and `kind`; an object without `url` SHALL be rejected. The `token` SHALL be sent as `Authorization: Bearer <token>` on every request the proxy makes to that backend, filling in only when the proxied request carries no credentials of its own; `kind` SHALL pin the API family detection cannot make.

#### Scenario: Token only fills a gap

- **WHEN** a proxied client request already carries its own Authorization header
- **THEN** the client's credential is forwarded untouched and the backend token is not substituted

### Requirement: Model entries load additively and pin routing

`models:` entries SHALL be applied at startup and on Reload config, additively: resident models are skipped, loads run one at a time per backend waiting for it to go idle, and nothing is ever unloaded. A non-empty `backends:` selector SHALL pin routing for that model, failing `503` rather than routing elsewhere. An entry also makes the name routable on backends that cannot list it.

#### Scenario: Resident model is not loaded twice

- **WHEN** startup finds a configured model already loaded on its target
- **THEN** the load is skipped and reported, not repeated

#### Scenario: Pinned model never drifts

- **WHEN** a model with a non-empty `backends:` selector is requested while no pinned backend is eligible
- **THEN** the request fails `503` with the named error instead of routing elsewhere

### Requirement: Model aliases rewrite before routing

A request whose `model` matches `settings.model_aliases` (case-insensitive) SHALL be rewritten to the target before routing, model policy, logging and metrics — which therefore all see the real name; a non-aliased body SHALL pass through untouched, not re-encoded.

#### Scenario: Alias is invisible downstream

- **WHEN** a client requests an aliased name
- **THEN** the routed request, its metrics row and its log entry carry the target model's name

### Requirement: Settings validation at parse

Invalid setting values SHALL be rejected at parse time rather than misbehaving at runtime: `keep_alive: -1` means forever while anything below `-1` is an error; audit probability floors MUST be probabilities. Defaults SHALL apply to everything unset.

#### Scenario: Nonsense keep_alive refused at startup

- **WHEN** the config sets `keep_alive` below `-1`
- **THEN** parsing fails with an error before the proxy starts
