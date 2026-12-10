# Cache-aware hold-back — replay results

`cache_holdback_sim.py` replays request traces against a model of the serial
dispatch loop (single backend, fair-share RR with the 5-min half-life, LRU KV
prefix residency) and compares:

- **A — before**: plain fair-share round-robin (behaviour on `master`).
- **B — hold-back**: the cache rule — a conversation yields while (a) its last
  prefill on this backend was measured below 50% hit, (b) that backend reported
  KV usage, (c) at least `CACHE_GRACE=2` other conversations were served more
  recently, and (d) it has yielded fewer than `CACHE_HOLD_PASSES=16` times.
  First/second-turn conversations are never held (a fresh miss proves nothing).
- **C — shipped**: B plus the **slot reservation**: a session that finished a turn
  keeps queue priority for its own follow-up for an adaptive window — 1.5x the
  session's decaying worst turnaround, clamped 2–30 s (default 5 s unmeasured)
  — so an agent runs its whole cycle on its backend without another session
  interrupting. Turnarounds are measured from queue arrival minus previous
  completion, so queueing never inflates them; 64 reserved wins in a row force
  one ordinary fair round. B's hold additionally uses the **KV budget**: the
  hold triggers when the measured increment (evaluated + decoded last turn)
  does not fit the free KV, falling back to "cache not empty" only when the
  backend cannot size it. The window default is measured, not guessed: client
  turnaround in the request log is median 0.5 s, p99 4.1 s, max 4.3 s over 595
  continuations.

`simulate(..., dyn_gap)` models agent conversations whose next turn arrives a
fixed gap after their own response (the observed behaviour); otherwise arrivals
come from the log. Memory of the measured hit survives eviction exactly like
the real `conv_cache` (the proxy cannot see evictions).

## The screenshot incident (3 agent sessions, ~145k-token contexts, KV fits 2)

The Brainiac case: 3 conversations totalling 478k tokens — exactly the "Total
Context 478k" in the dashboard screenshot. Synthetic turns arrive 5 s after
each response, serialized on one backend.

| | re-prefills | avoidable prefill | wait mean |
|---|---|---|---|
| A before | 42 / 60 | 6.3M tok (3589 GPU s) | 187 s |
| B hold-back  | 10 / 60 | 1.5M tok ( 849 GPU s) |  67 s |

**−76% avoidable prefill, −71% total prefill, mean queue wait 187 s → 67 s.**
The four-agent variant (working set ~25% over capacity) still gives −18/−20%
for B; the reservation ties B there (with only 4 sessions, grace-2 already
hands the slot straight back to the session that just ran).

## Real busy hour (`logs-remote/logs/`, 484 requests, one backend, ~100% busy)

Organic traffic replayed at its logged arrival times; prompt bytes → tokens at
3.6 B/token; KV capacity and prefill rate swept because the log records neither.
**C (what ships) vs A:**

| KV size | prefill rate | prefill saved | avoidable waste saved | wait mean |
|---|---|---|---|---|
| 600 MB-equiv | 40k t/s | −43.7% | −67.6% (491 GPU s) | 869 → 683 s |
| 800 MB-equiv | 40k t/s | −50.4% | −80.3% (540 GPU s) | 856 → 674 s |
| 1200 MB-equiv | 40k t/s | −58.8% | −95.8% (607 GPU s) | 847 → 653 s |
| 800 MB-equiv | 20k t/s | −51.2% | −81.4% (1100 GPU s) | 1128 → 754 s |

The reservation is the dominant lever on organic traffic (B alone: −7 to −21%
waste): with sub-second client turnarounds, priority for the returning session
collapses the thrash to ~one miss per conversation (210 → 20 re-prefills at
800 MB). The first version of the hold-back (time valve + KV-pressure gate)
measured *worse* on this replay — the passes/grace formulation and the
reservation are what the numbers forced.

## How to reproduce

```
python3 cache_holdback_sim.py synthetic 1300 1750          # screenshot case (4 agents)
python3 cache_holdback_sim.py '<path>/ollamamq-requests.jsonl*' 800 40000
```

## Limits

- Token and byte models are estimates (3.6 B/token, SSE bytes ≈ 251 B/token
  out); absolute seconds are indicative, the A-vs-B *ratio on the same trace*
  is the real signal.
- The log contains no `timings` bodies and no `kv_cache_usage` series, so the
  residency model is LRU-in-token-bytes with a swept capacity, not the real
  halogen cache.
- Single-backend replay only; multi-backend fleets interact through the
  affinity map, which the hold-back leaves untouched.

## Slot hold + low gate — 2026-12-10 incident (`slot_hold_sim.py`)

This replays one 4-slot backend from 07:10 to 07:50 PST on 2026-12-10, using the
activity log (`srv/logs/ollamamq-activity.jsonl`). The window has 11 sessions and
97 turns.
- **Agents are closed-loop:** turn k+1 arrives the session's own logged gap after
  turn k ends.
- **The GPU is shared:** n busy slots each run at 1/n of solo speed (prefill
  1750 tok/s, decode 60 tok/s).
- **KV cache:** one LRU pool. The log does not record its size, so it is swept.
  At 800k tokens, policy A reproduces what the log shows: about 10 full
  re-prefills, and a p95 queue wait of about 200 s.

Policies:
- **A:** behaviour before this change.
- **B:** A plus the slot hold.
- **E:** B plus deferring large first prompts.
- **C:** E plus the low session gate.

| KV | policy | re-prefills | prefill s | wait mean | wait p95 | all done |
|---|---|---|---|---|---|---|
| 600k | A | 19 | 2528 | 64 s | 263 s | 4199 s |
| 600k | B | 17 | 2334 | 64 s | 424 s | 3885 s |
| 600k | E | 14 | 2090 | 51 s | 238 s | 3812 s |
| 600k | C | 16 | 2343 | 67 s | 238 s | 4431 s |
| 800k | A | 10 | 1678 | 38 s | 207 s | 3253 s |
| 800k | B | 9 | 1591 | 41 s | 241 s | 3167 s |
| 800k | E | 8 | 1484 | 38 s | 224 s | 3001 s |
| 800k | C | 3 | 1030 | 39 s | 150 s | 3245 s |

What the numbers show:
- **The hold works mechanically.** 70 holds were placed and 59 were used (84%).
  The idle cost was 47 slot-seconds in total.
- **E is the best general setting.** Against A it cuts prefill time by 12–17%,
  finishes all work 8–9% sooner, and keeps the mean wait equal or better.
- **The hold alone (B) raises p95 wait.** Requests already queued wait behind
  held slots. Deferring big new prompts (E) brings p95 back near A.
- **The low gate (C) moves low work out of the busy period.** That is its
  purpose: at 800k it is what removes most re-prefills (8 → 3, prefill −39%,
  p95 −28% vs A). It does not shorten total time, because the low session's work
  is pushed later.
- **Extra hold guards did not help.** Capping holds per backend, or skipping the
  hold while a request has waited 60–120 s, gave inconsistent results: one
  setting helped and a neighbouring one hurt. With 11 sessions, small changes
  cascade, so neither guard ships.

Limits: this is a coarse model with 97 turns. Read the direction of each change
from it, not the exact seconds.

```
python3 slot_hold_sim.py <ollamamq-activity.jsonl> 2026-12-10T07:10:00-08:00 \
    2026-12-10T07:50:00-08:00 --kv 600000 800000 [--policies ABCDE] \
    [--max-holds N] [--starve S]
```
