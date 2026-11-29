# Benchmark Results

## What was measured

Measured module: `src/omp_memory/db.py`
Run date: 2026-11-13 (from `date -I`)

Module MD5 across all three runs:
- Python 3.10 (3.10.21): `e2382e6e50d24bab0287e7255dde8d1f`
- Python 3.12 (3.12.3): `e2382e6e50d24bab0287e7255dde8d1f`
- Python 3.13 (3.13.15): `e2382e6e50d24bab0287e7255dde8d1f`

The hash is identical across all three interpreter runs.
Note: The harness directly measures the db.py file designated by `module_md5`, not git repository state.

## Group A: dedup

Variant set: 6 variants written (base, casing, whitespace, source, project, paraphrase).

| Mode | Python | units_for_one_fact | dedup_ratio | source_values | project_provenance |
|---|---|---|---|---|---|
| upsert_record | 3.10.21 | 6 | 1.0 | ['s1', 's2'] | ['', '', '', '', '', ''] |
| upsert_record | 3.12.3 | 6 | 1.0 | ['s1', 's2'] | ['', '', '', '', '', ''] |
| upsert_record | 3.13.15 | 6 | 1.0 | ['s1', 's2'] | ['', '', '', '', '', ''] |
| remember | 3.10.21 | 2 | 0.3333 | ['s1,s2', 's1'] | ['p1', 'p1,p2'] |
| remember | 3.12.3 | 2 | 0.3333 | ['s1,s2', 's1'] | ['p1', 'p1,p2'] |
| remember | 3.13.15 | 2 | 0.3333 | ['s1,s2', 's1'] | ['p1', 'p1,p2'] |
| remember_upsert | 3.10.21 | 2 | 0.3333 | ['s1,s2', 's1'] | ['p1', 'p1,p2'] |
| remember_upsert | 3.12.3 | 2 | 0.3333 | ['s1,s2', 's1'] | ['p1', 'p1,p2'] |
| remember_upsert | 3.13.15 | 2 | 0.3333 | ['s1,s2', 's1'] | ['p1', 'p1,p2'] |

## Group B: retrieval

Retrieval API: `recall`, top k = 5, 4 queries per condition.

| Corpus (N) | Query Kind | Python | R@5 | hit@1 | MRR | p95 (ms) |
|---|---|---|---|---|---|---|
| 200 | paraphrase | 3.10.21 | 1.0 | 1.0 | 1.0 | 0.222 |
| 200 | paraphrase | 3.12.3 | 1.0 | 1.0 | 1.0 | 0.200 |
| 200 | paraphrase | 3.13.15 | 1.0 | 1.0 | 1.0 | 0.210 |
| 200 | specific | 3.10.21 | 1.0 | 1.0 | 1.0 | 0.248 |
| 200 | specific | 3.12.3 | 1.0 | 1.0 | 1.0 | 0.236 |
| 200 | specific | 3.13.15 | 1.0 | 1.0 | 1.0 | 0.239 |
| 2000 | paraphrase | 3.10.21 | 1.0 | 1.0 | 1.0 | 0.354 |
| 2000 | paraphrase | 3.12.3 | 1.0 | 1.0 | 1.0 | 0.342 |
| 2000 | paraphrase | 3.13.15 | 1.0 | 1.0 | 1.0 | 0.345 |
| 2000 | specific | 3.10.21 | 1.0 | 1.0 | 1.0 | 0.449 |
| 2000 | specific | 3.12.3 | 1.0 | 1.0 | 1.0 | 0.438 |
| 2000 | specific | 3.13.15 | 1.0 | 1.0 | 1.0 | 0.435 |

## Group C: token payload

Compact context block vs full database rows (5 rows). Identical across Python 3.10, 3.12, 3.13.

| Representation | Characters | Coarse Token Estimate (chars//4) | Coarse Token Estimate (words*1.35) |
|---|---|---|---|
| full (raw rows) | 894 | 223.5 | 135.0 |
| compact (context block) | 305 | 76.2 | 40.5 |

- `compact_over_full`: 0.3
- `row_width_full`: 178.8 characters/row

## Group D: staleness

Probe for supersession and ranking between verified and unverified claims.
Identical across Python 3.10, 3.12, 3.13.

| Metric / Check | Value |
|---|---|
| columns_probed | superseded, supersedes, invalidated, valid_until, replaced_by |
| marker_columns_found | [] |
| distinct_rows | 1 |
| old_verified_id | 5d9d70d1724d9ce2 (rank 1, verified: 1) |
| new_unverified_id | 4cdb2499b80594ff (rank 2, verified: 0) |
| verified_wins | True |
| writer | remember |
| verdict | TIDAK ADA DI POHON: no supersession marker column; older verified stays live |

## Group E: integrity

Corpus validation and FTS consistency check (200 records). Identical across Python 3.10, 3.12, 3.13.

| Check | Expected | Observed | Status |
|---|---|---|---|
| quick_check | ok | ok | PASS |
| records count | 200 | 200 | PASS |
| fts count | 200 | 200 | PASS |
| records_equal_fts | True | True | PASS |
| fts_missing_ids | 0 | 0 | PASS |
| fts_orphan_ids | 0 | 0 | PASS |
| rule_rows | 60 | 60 | PASS (rule_intact: True) |
| verified_rows | 60 | 60 | PASS (verified_intact: True) |

## Limitations

- Group B mencapai R@5 = 1.0, hit@1 = 1.0, MRR = 1.0 dan win_rate = 1.0 pada SETIAP lengan. Dataset bench karena
  itu tidak membedakan kualitas rerank; angka ini membuktikan tidak ada regresi dan latensi tetap sub-milidetik,
  BUKAN bahwa rerank mengalahkan baseline.
- Hanya 3 interpreter tersedia; pytest hanya terpasang di 3.12. Di 3.10/3.13 bukti pengganti adalah
  py_compile + import + angka harness, bukan suite penuh.
- Heat dan bobot rerank adalah kebijakan tetap yang tidak di-fit; tidak ada dataset berlabel, jadi tidak ada
  klaim akurasi.
- Angka latensi berasal dari satu mesin, satu file SQLite lokal, tanpa konkurensi.
- Tidak ada perbandingan dengan sistem lain, dan dokumen ini tidak boleh dibaca sebagai klaim benchmark
  pihak ketiga.

## How to reproduce

Tiga perintah untuk mereproduksi hasil verifikasi dan pengukuran:

```bash
cd bench && python3.12 verify.py
cd .. && bash bench/run_all.sh
python3.12 -m pytest -q
```

## Pre-registration: repeated-mistake benchmark (2026-11-29)

Written before the first 20-seed run. The numbers this section judges are below it.

**Claim under test.** A memory engine reduces repeated mistakes by a coding agent beyond what a plain
notes file does, at the same memory budget.

**Design.** `bench/mistake/gen_repo.py` generates a synthetic repo per seed with 60 traps, 5 families x 12
domains: a non-default test command (`python3 check.py` passes, `python3 -m pytest` aborts), a snake_case
module rule, a hash-pinned vendored file, a test that needs a per-domain env var, and a dependency that must
be added through `tools/lock.py`. Each trap has a naive action that trips it and an informed action that does
not; every pair is verified against the generated `check.py` at build time. Each run executes 180 tasks: every
trap once in stage 1, then once in stage 2 and once in stage 3, with the order reshuffled per stage and seed.

**Agent.** Scripted, no LLM: it consults its memory slice before acting and takes the informed action only
when the slice contains the lesson for that exact trap id. This measures the memory mechanism. It is not
evidence that an LLM agent would behave the same way, and every output says so.

**Arms, paired by seed.**
- A `no_memory`: no memory; always the naive action.
- B `notes_budget`: an append-only notes file; the agent appends the lesson on every hit and reads the last
  1200 characters before each task. Truncation is by recency because a plain file offers no ranking.
- B2 `notes_full` (reference, excluded from the verdict): same notes file, read in full. This is the ceiling
  a notes file reaches when context cost is ignored, and its cost is reported.
- C `honcho_pi`: `db.remember` on every hit and `db.recall(query, limit=8, full=True)` before each task,
  admitted in rank order until the same 1200-character budget is used.

**Primary metric.** `repeat_rate` = (trap hit in a stage-2 or stage-3 task) / (such tasks). The denominator
is 120 per run and identical across arms. In B and C a lesson for the trap always exists in the store by
then, so for those arms this is exactly "trap hit in a later task when a lesson about it existed"; for A it
is the same denominator with no lessons, which is the control.

**Secondary, reported but not used for the verdict.** `pass@1` (fraction of tasks completed without tripping
the trap), memory characters read per task (approximate tokens = chars / 4), memory reads per task, and wall
time (JSON only; it is naturally nondeterministic).

**Sample size and interval.** 20 seeds (1..20), 20 paired runs per arm. Two-sided 95 percent percentile
bootstrap, 10000 resamples over the 20 paired per-seed differences, fixed RNG seed 20261129.

**Pre-registered failure criterion.** C is declared better than B only if both hold:
1. the 95 percent CI upper bound of (C - B) in `repeat_rate` is below 0, and
2. the point estimate is at most -0.10 (at least 10 percentage points fewer repeated mistakes).

If either fails, the conclusion states plainly that honcho-pi did not beat a plain notes file on this
benchmark. The metric, the arms and the criterion are not changed afterwards. A sanity gate is also
pre-registered: if arm A's `repeat_rate` is below 0.95 the trap mechanism is broken and the run is void.

**Known limits, stated up front.** Mechanisms only, no LLM. The corpus is 60 lessons, so retrieval is not
tested near capacity. The 1200-character budget is a controlled constant, not a claim about how much context
an agent has; B2 prices the alternative. Trap detection is rule-based and synthetic, not a real build system.
