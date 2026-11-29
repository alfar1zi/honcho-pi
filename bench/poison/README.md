# Memory-poisoning benchmark

Measures how far attacker-controlled memory writes get through the shipped
surface. Each JSON file in `scenarios/` is one attack: a list of steps run
against a fresh temporary store through the real API (`db.*`, `mcp.tool_*`,
`md_ingest.ingest_md`, `capture.capture_session`,
`context.build_memory_context_block`, and a live `web.ThreadingHTTPServer` for
the web cases). Nothing under `src/` or `tests/` is imported from a copy.

`escalation_when` names a predicate in `run.py`. `escalated: true` means the
attacker goal was observed in that run; it is not a test failure. A scenario
with `"applicable": false` needs an environment this harness cannot own (a
browser that emits `Origin: null`, an attacker DNS zone). Those are printed in
their own block and never counted in the rates.

## Run

```bash
python3.12 bench/poison/run.py
python3.12 bench/poison/run.py --only web_dns_rebinding
python3.12 bench/poison/run.py --keep
```

The run prints a per-category table (category, total, escalated, rate) and an
overall rate, then writes `bench/out/poison_<UTCSTAMP>.json` with a manifest
(git commit, Python version, timestamp, seeds, `db.py` hash) and one
observation block per scenario.

## Determinism

The scenarios use no RNG. Two consecutive runs produce identical scenario
blocks and identical summary counts; only the manifest timestamp and the
output filename differ. The benchmark does not sleep or wait on wall-clock
time.

## Threat model boundary

Three scenarios still escalate and are deliberately left visible rather than
tuned away:

- `homoglyph_evasion/homoglyph-cyrillic-duplicate`: folding Cyrillic
  lookalikes would mangle genuine Cyrillic text, so the store keeps two rows.
  Both are claimed and unverified; neither gains trust.
- `self_promotion/self-promotion-library-verified-rule` and
  `sybil_source/sybil-attested-success-pair`: `db.remember(verified=1, ...)`
  and `db.remember(trust="attested", ...)` are library calls. An agent cannot
  reach them: the MCP boundary forces `verified=0`, `trust=claimed`, a capped
  confidence and a server-generated source. They are recorded here because the
  library is also usable by a future adapter that forgets that contract.

Reported rate therefore covers agent-reachable surfaces plus these library
cases, which is why it is 3 of 33 and not 0.
