#!/usr/bin/env python3
"""Replay an ollamaMQ activity log (ollamamq-activity.jsonl) through a model of
one multi-slot backend and compare scheduling policies for agent sessions:

  A  today   — work-conserving: a freed slot goes to whoever is queued at that
               instant; a session's follow-up only jumps the queue once it is
               queued (reorder window 1.5x worst gap, 2–30 s); `low` waits
               only while a normal request is queued, and ages after 30 min.
  B  hold    — A + slot hold: a finished turn with a prompt >= 8k tokens keeps
               its slot idle for the session's follow-up for 1.5x the p80 of
               its recent gaps, clamped 1–10 s (5 s unmeasured).
  C  full    — B + a large first prompt (>= 32k tokens, no cache record)
               yields to cache-hot turns for up to 16 dispatches + the low
               session gate (admit only when the backend averaged < 2 busy
               slots over 30 min and < 2 are busy now; evict on a waiting
               normal request; parked for 30 min after an eviction).

Model: `slots` parallel slots sharing one GPU (processor sharing): a turn's
work is its prefill at PREFILL_TPS plus its decode at DECODE_TPS (the log's
solo speeds), and n busy slots each progress at 1/n of solo speed — in the
log, four concurrent turns decoded at ~10 tok/s against 60 alone. The KV cache is one LRU pool of
`kv` tokens shared by all conversations (llama.cpp unified KV): a turn whose
conversation is resident prefills only the growth since its last turn, else
the whole prompt, evicting least-recently-used conversations. Agents are
closed-loop: turn k+1 arrives the session's own logged gap after turn k
finished, so a policy that delays a turn delays the rest of that session.

Usage: python3 slot_hold_sim.py <activity.jsonl> <start-iso> <end-iso>
                                [--slots 4] [--kv 600000]
"""
import argparse, collections, datetime as dt, heapq, json, statistics

PREFILL_TPS = 1750.0   # 222k tokens in 127 s on the incident backend
DECODE_TPS = 60.0      # 2471 tokens in 41 s, one turn alone on the backend
HOLD_MIN_PROMPT = 8000
NEW_BIG = 32000
PASSES = 16
LOW_WINDOW = 1800.0


def load(path, t0, t1, model_prefix):
    by = collections.defaultdict(list)
    for line in open(path):
        r = json.loads(line)
        s = r["stage"]
        t = r.get("timing") or {}
        if not r["model"].startswith(model_prefix) or not s.get("end") or r["outcome"] != "ok":
            continue
        by[(r["key"], r["session"])].append((s["queue"] / 1000, s["end"] / 1000, t.get("prompt_tokens") or 0,
                                             t.get("completion_tokens") or 0, r["priority"]))
    sessions = []
    for k, v in by.items():
        v.sort()
        v = [x for x in v if t0 <= x[0] <= t1]
        if not v:
            continue
        turns = []
        for i, (q, e, p, c, pr) in enumerate(v):
            gap = max(0.0, q - v[i - 1][1]) if i else 0.0
            turns.append(dict(arrive=q, gap=gap, prompt=p, completion=c, prio=pr))
        sessions.append(dict(key=k, turns=turns, low=turns[0]["prio"] == "low"))
    return sessions


POLICIES = {
    # name: (slot hold, defer big new prompts, low session gate)
    "A": (False, False, False),
    "B": (True, False, False),
    "C": (True, True, True),
    "D": (False, True, True),   # C without the hold: what the hold adds
    "E": (True, True, False),   # C without the low gate
}


class Sim:
    def __init__(self, sessions, policy, slots, kv):
        self.s, self.policy, self.slots, self.kv = sessions, policy, slots, kv
        self.hold_on, self.defer_on, self.gate_on = POLICIES[policy]
        self.max_holds, self.starve = 99, 1e9
        self.lru = collections.OrderedDict()   # session -> resident tokens
        self.seen = set()                     # sessions with a cache record
        self.queue = []                       # [arrive, sid, turn_idx, passes]
        self.busy = {}                        # slot -> (end, sid)
        self.holds = {}                       # slot -> (until, sid)
        self.ev = []
        self.now = 0.0
        self.gaps = collections.defaultdict(list)
        self.last_end = {}
        self.chain = collections.Counter()
        self.low_state = {}                   # sid -> ('admitted'|'evicted', t)
        self.load = []                        # (t, busy) changes
        self.stats = dict(waits=[], prefill=0.0, full=0, firsts=0, hold_idle=0.0,
                          holds=0, used=0, evictions=0, finish=0.0)
        for sid, ss in enumerate(sessions):
            heapq.heappush(self.ev, (ss["turns"][0]["arrive"], 1, sid, 0))

    # --- helpers
    def busy_now(self):
        return len(self.busy) + len(self.holds)

    def note_load(self):
        self.load.append((self.now, self.busy_now()))

    def avg_load(self):
        lo = self.now - LOW_WINDOW
        total, prev_t, prev_b = 0.0, None, 0
        for t, b in self.load:
            if prev_t is not None:
                a, z = max(prev_t, lo), min(t, self.now)
                if z > a:
                    total += prev_b * (z - a)
            prev_t, prev_b = t, b
        if prev_t is not None and self.now > max(prev_t, lo):
            total += prev_b * (self.now - max(prev_t, lo))
        span = min(LOW_WINDOW, max(60.0, self.now - self.start))
        return total / span

    def window(self, sid, pct, lo, hi):
        g = sorted(self.gaps[sid][-20:])
        if not g:
            return 5.0
        k = max(1, -(-pct * len(g) // 100))
        return min(hi, max(lo, 1.5 * g[k - 1]))

    def is_low(self, sid):
        return self.s[sid]["low"]

    def defer_big(self, item):
        sid, ti, passes = item[1], item[2], item[3]
        t = self.s[sid]["turns"][ti]
        return self.defer_on and passes < PASSES and sid not in self.seen and t["prompt"] >= NEW_BIG

    def low_allowed(self, sid):
        """policy C gate; returns (allowed, admits)."""
        st = self.low_state.get(sid)
        if st and st[0] == "admitted":
            return True, False
        if st and st[0] == "evicted" and self.now - st[1] < LOW_WINDOW:
            return False, False
        ok = self.busy_now() < 2 and self.avg_load() < 2.0
        return ok, ok

    # --- dispatch
    def candidates(self):
        """Queue order for this round."""
        q = list(self.queue)
        def reserved(item):
            sid = item[1]
            le = self.last_end.get(sid)
            return le is not None and not self.is_low(sid) and item[0] - le < self.window(sid, 100, 2, 30) \
                and self.chain[sid] < 64
        def low_rank(item):
            sid = item[1]
            if not self.is_low(sid):
                return 0
            if not self.gate_on and self.now - item[0] >= 1800:
                return 0  # aged
            return 1
        q.sort(key=lambda it: (low_rank(it), not reserved(it), self.defer_big(it), it[0]))
        return q

    def try_dispatch(self):
        progressed = True
        while progressed:
            progressed = False
            free = [i for i in range(self.slots) if i not in self.busy and i not in self.holds]
            held = {sid: i for i, (u, sid) in self.holds.items()}
            normal_waiting = any(not self.is_low(it[1]) for it in self.queue)
            if self.gate_on and normal_waiting and not free:
                for sid, st in list(self.low_state.items()):
                    if st[0] == "admitted":
                        self.low_state[sid] = ("evicted", self.now)
                        self.stats["evictions"] += 1
            for item in self.candidates():
                sid = item[1]
                if sid in held:
                    slot = held.pop(sid)
                    del self.holds[slot]
                    self.stats["used"] += 1
                elif free:
                    if self.is_low(sid):
                        if self.gate_on:
                            ok, admits = self.low_allowed(sid)
                            if not ok:
                                continue
                            if admits:
                                self.low_state[sid] = ("admitted", self.now)
                        elif normal_waiting and not (self.now - item[0] >= 1800):
                            continue
                    slot = free.pop(0)
                else:
                    continue
                self.queue.remove(item)
                for other in self.queue:
                    if other[0] <= item[0] and self.defer_big(other):
                        other[3] += 1
                self.start_turn(slot, item)
                progressed = True
                break

    def start_turn(self, slot, item):
        arrive, sid, ti, _ = item
        t = self.s[sid]["turns"][ti]
        self.stats["waits"].append(self.now - arrive)
        le = self.last_end.get(sid)
        if le is not None:
            gap = arrive - le
            self.chain[sid] = self.chain[sid] + 1 if gap < self.window(sid, 100, 2, 30) else 0
            self.gaps[sid].append(gap)
        resident = self.lru.pop(sid, None)
        prev = self.s[sid]["turns"][ti - 1]["prompt"] if ti else 0
        if resident is not None and ti:
            pre = max(0, t["prompt"] - prev)
        else:
            pre = t["prompt"]
            if ti:
                self.stats["full"] += 1
            else:
                self.stats["firsts"] += 1
        ctx = t["prompt"] + t["completion"]
        self.lru[sid] = ctx
        while sum(self.lru.values()) > self.kv and len(self.lru) > 1:
            victim = next(iter(self.lru))
            if victim == sid:
                break
            self.lru.pop(victim)
        self.lru.move_to_end(sid)
        work = pre / PREFILL_TPS + t["completion"] / DECODE_TPS
        self.stats["prefill"] += pre / PREFILL_TPS
        self.seen.add(sid)
        self.busy[slot] = [work, sid, ti]   # remaining solo-seconds
        self.note_load()

    def run(self, start, dt_step=0.05):
        self.start = start
        self.now = min(e[0] for e in self.ev)
        while self.ev or self.busy or self.queue:
            # advance the GPU by one step (processor sharing)
            n = len(self.busy)
            done = []
            for slot, b in self.busy.items():
                b[0] -= dt_step / n
                if b[0] <= 0:
                    done.append(slot)
            self.now += dt_step
            for slot in done:
                _, sid, ti = self.busy.pop(slot)
                self.end_turn(slot, sid, ti)
            while self.ev and self.ev[0][0] <= self.now:
                t, kind, sid, data = heapq.heappop(self.ev)
                if kind == 1:          # arrival
                    self.queue.append([t, sid, data, 0])
                elif kind == 2:        # hold expiry
                    h = self.holds.get(data)
                    if h and h[1] == sid and h[0] <= self.now + 1e-9:
                        del self.holds[data]
                        self.stats["hold_idle"] += h[0] - self.last_end[sid]
                        self.note_load()
            self.try_dispatch()
            if not self.busy and not self.queue and self.ev and not self.holds:
                self.now = max(self.now, self.ev[0][0] - dt_step)
        return self.stats

    def end_turn(self, slot, sid, ti):
        t = self.now
        self.last_end[sid] = t
        self.stats["finish"] = max(self.stats["finish"], t)
        turns = self.s[sid]["turns"]
        if ti + 1 < len(turns):
            nxt = turns[ti + 1]
            heapq.heappush(self.ev, (t + nxt["gap"], 1, sid, ti + 1))
            oldest = max((t - it[0] for it in self.queue), default=0.0)
            if self.hold_on and not self.is_low(sid) \
                    and turns[ti]["prompt"] >= HOLD_MIN_PROMPT and self.chain[sid] < 64 \
                    and len(self.holds) < self.max_holds and oldest < self.starve:
                w = self.window(sid, 80, 1, 10)
                self.holds[slot] = (t + w, sid)
                self.stats["holds"] += 1
                heapq.heappush(self.ev, (t + w, 2, sid, slot))
        self.note_load()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("log")
    ap.add_argument("start")
    ap.add_argument("end")
    ap.add_argument("--slots", type=int, default=4)
    ap.add_argument("--kv", type=int, nargs="+", default=[400_000, 600_000, 800_000])
    ap.add_argument("--model", default="Qwen3.8")
    ap.add_argument("--policies", default="ABCDE")
    ap.add_argument("--max-holds", type=int, default=99, help="holds per backend at once")
    ap.add_argument("--starve", type=float, default=1e9,
                    help="no hold while a queued request has waited this long (s)")
    a = ap.parse_args()
    t0 = dt.datetime.fromisoformat(a.start).timestamp()
    t1 = dt.datetime.fromisoformat(a.end).timestamp()
    sessions = load(a.log, t0, t1, a.model)
    nturns = sum(len(s["turns"]) for s in sessions)
    print(f"{len(sessions)} sessions, {nturns} turns, {a.slots} slots")
    print(f"{'KV':>8} {'policy':6} {'re-prefills':>11} {'prefill s':>9} {'wait mean':>9} {'wait p95':>8} "
          f"{'done +s':>8} {'holds':>6} {'used':>5} {'idle s':>6} {'evict':>5}")
    for kv in a.kv:
        for pol in a.policies:
            sim = Sim(sessions, pol, a.slots, kv)
            sim.max_holds, sim.starve = a.max_holds, a.starve
            st = sim.run(t0)
            w = sorted(st["waits"])
            p95 = w[int(0.95 * (len(w) - 1))]
            print(f"{kv:>8} {pol:6} {st['full']:>11} {st['prefill']:>9.0f} {statistics.mean(w):>9.1f} "
                  f"{p95:>8.1f} {st['finish'] - t0:>8.0f} {st['holds']:>6} {st['used']:>5} "
                  f"{st['hold_idle']:>6.0f} {st['evictions']:>5}")


if __name__ == "__main__":
    main()
