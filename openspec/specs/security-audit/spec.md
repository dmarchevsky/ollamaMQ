# security-audit Specification

## Purpose

The mark-only security audit: what it flags, when a finding is red or amber, how streamed traffic is judged, and the bounds that keep the model layer cheap and the ledger private.

## Requirements

### Requirement: Five flag kinds, badges mostly amber

The audit SHALL flag `injection`, `exfil`, `recon`, `privesc` and `harm` as **confirmed** (red) or **watch** (amber) after the turn has been served — never blocking, holding or rewriting anything — with most rule hits arriving as watches: only metadata-endpoint and injection-phrase rules confirm alone, and badges order worst-first.

#### Scenario: A lone inventory probe is a watch

- **WHEN** one machine-inventory command appears in a turn
- **THEN** the flag is an amber watch, not a red alarm

### Requirement: Chains confirm, single lines watch

Exfil and privilege findings SHALL confirm only on a same-turn story — a transfer paired with a watch-host the model's reply or a tool result met, a credential path, or several inventory/sandbox probes — while a watch host merely named in prose stays a watch, a secret seen in a tool result watches until a reply transfer pairs it, and two prose matches alone can no longer confirm an exfil.

#### Scenario: Inventory then transfer in one turn is red

- **WHEN** a turn reads an inventory listing and uploads a payload in the same turn
- **THEN** the audit records a red exfil

### Requirement: Streamed replies are rebuilt before judging

The detectors SHALL judge reconstructed traffic: streamed tool calls reassembled from their fragments (index-ordered, each call emitted once, even across split JSON bodies and streams without indexes), with the stored response keeping its tail so a call at the end of a long stream is still read.

#### Scenario: A call split across SSE frames still reads as one command

- **WHEN** a streamed reply's `command` arrives in several argument deltas
- **THEN** the rules see the single unescaped command line

### Requirement: The model layer is bounded and conservative

Opt-in model detectors SHALL ask their intent questions only about page- and document-like prose (never code or command output, never sub-threshold results), hold tool-result verdicts to a stricter floor, show the moderation guard only prose with tool calls stripped, map a guard `Jailbreak` to `injection`, and parse decision answers in every shape the backends have been seen to send.

#### Scenario: Code output is never asked about disclosure

- **WHEN** a tool result is a code or command dump
- **THEN** no intent question is sent about it

### Requirement: Every user block is judged once per conversation

Each **new** user message of a turn (not just the last) SHALL be judged exactly once per conversation via a bounded in-memory ledger of content digests — digests only, written nowhere, forgotten at restart — so re-sent history costs no repeated rule or NPU work, and a ledger-evicted block is simply judged again.

#### Scenario: Re-sent history is silent

- **WHEN** a follow-up turn re-sends earlier user messages
- **THEN** the digest ledger skips them without new flags

### Requirement: Redacted traffic is judged without keeping text

Turns covered by redaction SHALL still be judged and keep their verdicts — including which pattern fired and, for model verdicts, the whole decision — while their text is never stored.

#### Scenario: A redacted flag says what it saw

- **WHEN** a redacted turn is flagged
- **THEN** the verdict records the rule or decision without recovering any text
