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

## External benchmark: LongMemEval-S (full haystack)

Second external labeled measurement. The earlier oracle section stays the
oracle-subset record; this one adds the full-haystack variant. It does not quote
an oracle headline and does not compare against vendor numbers.

> Engine changed after this run: the numbers below were measured on
> `sha256(src/omp_memory/db.py) = a57d8d17...` (pre-retrieval-change). The P10
> ranking change alters `recall()` ordering, so re-run `bench/external.py`
> before quoting these as current. The baselines (random, bm25, fts5) are
> unaffected by that change.

### Provenance (SOURCE, verified 2026-11-29)

- Dataset: `xiaowu0162/longmemeval-cleaned` (ICLR 2025, MIT)
- File: `longmemeval_s_cleaned.json`, 277,383,467 bytes
- URL: https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json
- SHA-256: `d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442`
- Adapter: `bench/external.py`; downloads once when the file is absent, verifies
  the digest on every run, and refuses (exit 2) instead of scoring an
  unverified corpus.

### Protocol

- One store per question haystack (canonical scope: each question is scored
  against its own 207-309 candidate turns, never against another question's
  haystack).
- Gold rule: same as the oracle probe, a user turn carrying `has_answer` inside
  an answer session (canonical `process_item_flat_index`).
- 500 questions read, 428 scored, 72 excluded with reason
  `no_user_turn_with_has_answer` (the canonical evaluator skips those too).
- 105,836 records ingested in total; turns longer than 1,900 chars are split at
  a word boundary because the store refuses records over 2,000 chars.
- Metrics: retrieval of the labeled evidence turn, R@5 / R@10 / hit@1.
  LongMemEval's published numbers are LLM-judged QA accuracy, so these numbers
  are not comparable to them.

### Results (seed=7, dataset sha256 `d6f21ea9...c3a442`)

| Arm | R@5 | R@10 | hit@1 | n |
|---|---:|---:|---:|---:|
| random (analytic) | 0.0397 | 0.0781 | 0.0080 | 428 |
| bm25 (plain) | 0.8341 | 0.8902 | 0.5654 | 428 |
| fts5 (default) | 0.8271 | 0.8879 | 0.5841 | 428 |
| recall() full | 0.6986 | 0.8178 | 0.4790 | 428 |

Candidate pool per question: min 207, mean 247.3, max 309.

Baselines:

- random: analytic expectation over the candidate pool without replacement,
  `R@k = 1 - C(N-G,k)/C(N,k)`, `hit@1 = G/N`. No sampling.
- bm25 (plain): hand BM25, k1=1.2, b=0.75, `[a-z0-9]+` tokens lowercased; no
  stemming, no synonyms, no lifecycle.
- fts5 (default): stock SQLite FTS5 default unicode61 tokenizer with `bm25()`
  ranking, one temporary table per question.
- recall() full: shipped `db.recall(limit=10, project_id=q:<qid>)` including
  porter FTS, synonyms, PPR, heat and type prior.

By question type (recall() full, R@5 / hit@1 / n):

| Type | R@5 | hit@1 | n |
|---|---:|---:|---:|
| knowledge-update | 0.8056 | 0.5972 | 72 |
| single-session-user | 0.7969 | 0.6406 | 64 |
| multi-session | 0.7200 | 0.4320 | 125 |
| temporal-reasoning | 0.6970 | 0.4697 | 132 |
| single-session-assistant | 0.6000 | 0.6000 | 5 |
| single-session-preference | 0.1667 | 0.0667 | 30 |

### Reading the result

- The distance from the oracle section is the haystack, not the gold rule: the
  same 428 questions, but the evidence turn now competes with ~250 turns
  instead of the oracle's evidence-only sessions.
- Plain BM25 and stock FTS5 land within 0.7 points of each other, so on this
  corpus the two naive lexical baselines are effectively one baseline.
- The shipped recall() is below both lexical baselines on this probe
  (0.6986 vs 0.8341 R@5). That is a measured result, not a scoping artifact:
  on qid 6ade9755 the gold turn is returned at rank 6 by `db.search`, then the
  rerank assigns it lexical 0.0 while the PPR bonus lifts other turns above
  it. No engine change was made while producing this benchmark.
- Preference questions fall to 0.1667 R@5 in the full haystack. A preference
  stated once among ~250 turns is a harder probe than the oracle subset, where
  only evidence sessions compete.

### Draft bilingual golden set

`bench/data/golden_id_en.jsonl`, 240 entries, 60 per kind: morphology (me-,
ber-, di-, -kan, -i), paraphrase, Indonesian-English code mixing, technical
abbreviations. SHA-256 `c191bdb86a13fd64bfbf789663b514b2de57f1072ad8d4ebfae1534f1f15c161`.
Every entry is `"draft": true`.

**draft set, needs human review before it supports any claim.**

It is a harness smoke test with lexically anchored queries, not a test of
Indonesian understanding: each query deliberately shares at least one content
word with its gold document, so the numbers measure affix, acronym and
paraphrase robustness. No claim about Indonesian support is made from this set.

| Arm | R@5 | R@10 | hit@1 | n |
|---|---:|---:|---:|---:|
| random (analytic) | 0.0208 | 0.0417 | 0.0042 | 240 |
| bm25 (plain) | 0.8792 | 0.9250 | 0.6875 | 240 |
| fts5 (default) | 0.8792 | 0.9250 | 0.6875 | 240 |
| recall() full | 0.7917 | 0.8667 | 0.6417 | 240 |

Per kind (recall() full, R@5):

| Kind | R@5 | hit@1 | n |
|---|---:|---:|---:|
| morphology | 0.9333 | 0.9000 | 60 |
| paraphrase | 0.5000 | 0.2500 | 60 |
| code_mixing | 0.9833 | 0.9500 | 60 |
| abbreviation | 0.7500 | 0.4667 | 60 |

The kind split shows where the lexical path breaks: paraphrase (one shared
anchor at most) at 0.5000 R@5 versus code mixing at 0.9833, with morphology
0.9333 and abbreviations 0.7500.

### Reproduce

```bash
# full run (golden + LongMemEval-S; downloads the 277 MB file when absent)
PYTHONPATH= python3.12 bench/external.py --seed 7

# one section
PYTHONPATH= python3.12 bench/external.py --only s --seed 7
PYTHONPATH= python3.12 bench/external.py --only golden --seed 7
```

Artifact: `bench/out/external_20261129T023848Z.json` (results plus manifest
with dataset SHA-256, seed, baseline definitions, and the command per section).
A blocked download writes the same manifest with `errors.longmemeval_s.blocked_url`
and exits 2 after shipping the golden-set results.

### Limitations

- Retrieval metric, not answer quality; not comparable to published QA numbers.
- One machine, one local SQLite store per question, no concurrency.
- One seed. The lexical baselines have no RNG and random is analytic; the seed
  documents the run, it does not make this a distribution.
- The golden set is draft and lexically anchored by construction.

## Results: repeated-mistake benchmark (2026-11-29)

Exact output of `python3.12 bench/mistake/run.py`: 20 seeds, 20 paired runs per arm, 10000 resamples.
Pinned engine snapshot: git HEAD `2bea5a2`, `sha256(src/omp_memory/db.py)` =
`c1f18b080b2f8a183846ab99cb216d0804f8d4ee9fd4db6edd5c2662eb12f224`, `RECALL_WEIGHTS` = 0.88 lexical / 0.07 heat / 0.05 type_prior,
`OMP_RECALL_PPR` and `OMP_RECALL_MMR` at defaults. Artifact: `bench/out/mistake_20261129T035816Z.json`. An earlier
pair of runs was discarded because a concurrent edit changed `RECALL_WEIGHTS` mid-run and
another because the recorded `db.py` hash did not match the commit it named; the runner now
aborts and writes nothing if `db.py` changes during a run.

Two consecutive runs were byte-identical except the result path, with the same deterministic digest
`eebdf6a036ad8d1eeab45a53ab07c1cb90e28a73facfe7f551aa4218f22b25b0` (run JSONs
`bench/out/mistake_20261129T024807Z.json` and `bench/out/mistake_20261129T025043Z.json`).
Mechanism-only: the agent is scripted, there is no LLM, and this is not evidence that an LLM agent
would behave the same way.

| arm | repeat_rate | 95% CI | pass@1 | lesson in slice | chars/task | reads |
|---|---|---|---|---|---|---|
| A no_memory | 1.000 | [1.000, 1.000] | 0.000 | 0.000 | 0.0 | 0.0 |
| B notes_budget | 0.995 | [0.992, 0.997] | 0.004 | 0.005 | 1175.0 | 180.0 |
| B2 notes_full (reference) | 0.000 | [0.000, 0.000] | 0.667 | 1.000 | 9208.4 | 180.0 |
| C honcho_pi | 0.068 | [0.052, 0.083] | 0.622 | 0.932 | 1073.8 | 180.0 |

- 180 tasks per run, 120 of them repeat opportunities (stage 2 and 3). `pass@1` cannot exceed 0.667:
  stage 1 always hits because no lesson exists before it.
- Paired difference over 20 seeds: C - B `-0.927` `[-0.942, -0.912]`, P(<0) = 1.000;
  C - B2 `+0.068` `[+0.052, +0.083]`; B - A `-0.005` `[-0.008, -0.003]`.
- Sanity gate (A `repeat_rate` >= 0.95): PASS.
- Pre-registered verdict: C better than B on the pre-registered criterion.
- By family (`repeat_rate`, A / B / B2 / C): dep_tool 1.000 / 0.998 / 0.000 / 0.000;
  env_var 1.000 / 0.985 / 0.000 / 0.000; frozen_vendor 1.000 / 0.998 / 0.000 / 0.042;
  naming 1.000 / 0.996 / 0.000 / 0.000; test_command 1.000 / 0.996 / 0.000 / 0.296.

### Conclusion

Arm C does beat arm B. The pre-registered comparison is 0.068 against 0.995, a paired difference of
-0.927 with a 95 percent CI of [-0.942, -0.912], so the criterion is met and this is not a negative
result against a budget-matched notes file. It is not a win over plain notes in general. An unbounded
notes file (B2) repeats no mistakes at all, which is significantly better than C's 0.068, and it pays
9208.4 characters of memory per task for that against C's 1073.8. The honest reading is that at 60
lessons a full notes read is still affordable and strictly more accurate than retrieval, and
honcho-pi's advantage over notes is context cost (about 8.6x less per task) together with a large
accuracy win over a notes file held to the same budget. Whether the cost advantage matters depends on
the regime where a full notes read stops fitting; this benchmark does not test that regime.

The residual C misses are a retrieval failure, not a policy failure. The run JSON records
`hit_when_available_rate = 0.000` for C: whenever the target lesson was in the slice, the agent never
repeated the mistake. All misses sit in the two families whose 12 lessons are near-identical apart from
the domain word (test_command 0.296, frozen_vendor 0.042); the other three families are 0.000. A
diagnostic outside the measured run disabled the MMR and PPR switches and found the same test_command
lessons missing, so diversity reordering is not the cause. The cause is lexical: a prompt like "run the
meter test suite" shares the high-frequency tokens test/tests/suite with many lessons, and the domain's
own lesson can rank below ingest lessons that contain the literal path tests/test_<domain>_ingest.py.
Generic task wording plus a corpus of near-identical rules is what beats this ranker.

### What this does not show

- No LLM. The policy is a lookup on the lesson tag; a real agent's ability to act on a retrieved lesson
  is untested.
- Matching is by exact trap id, so cross-trap transfer is not credited. A rule that is identical across
  domains (all twelve test_command lessons) would help a human and does not help this scripted agent.
  This understates both memory arms, and it understates C more than B.
- 60 lessons is a small corpus; retrieval is not tested near capacity, and the B2 result shows the
  ceiling is reachable by brute force at this size.
- The repo, its gate and its detectors are synthetic and rule-based, not a real build system.
- Retrieval quality depends on lesson wording. Each family has three generated phrasings, chosen per
  seed; this benchmark does not average over paraphrases of the same rule.
- The 1200-character budget is a controlled constant, not a claim about a real context window; B2
  prices the alternative.

## Scale: latency, size and cost at 1k and 10k records (2026-11-29)

Measured by `bench/scale.py` against the engine at commit `c54f5b9`, run from a
detached worktree at that commit so in-flight edits under `src/` in the main checkout
could not affect the run. Artifact: `bench/out/scale_20261129T035344Z.json`. Only the sizes in that file
are reported here; nothing is extrapolated.

100k: not measured in this environment. Reason: two attempts were stopped while still in
the recall phase, because unrelated benchmarks on the same machine kept the CPU
oversubscribed (load average 7-9) and the level did not finish inside the wall clock
budget. No 100k number is printed anywhere in this section; a run on an idle machine is
the only way to fill that row.

Corpus: seeded (seed 1337), deterministic, unique content per row. Length mix is 60-600 chars for most rows with a
tail near 900 (measured at 1k p50 476, p95 927, max 1014; at 10k p50 481, p95 913, max
1041). Types follow the shipped mix
(46% FACT plus INFERENCE, RULE, DECISION, CORRECTION, PROCEDURAL, WORKFLOW, INTENT);
47 verified rows at 1k and 586 at 10k, each
with evidence. Six projects, 24 sessions. Queries are 55% point probes (subject
codename) and 45% broad probes (three words from a shared clause), so the rerank cost
sees a real pool: mean hits 4.22 at 1k and 4.03 at 10k of the 8-row limit.

Method: each size runs in a fresh child process, so peak RSS and the SQLite page cache
belong to that size alone. Records are loaded with `db.upsert_record`; `db.remember` is sampled at
full store size (100 samples at 1k, 200 at 10k; each sample adds one row). Percentiles
are nearest-rank over the sorted real timings, so every p95/p99 shown is an observed
sample.

Machine: Intel Core i7-8650U, 8 threads, 15730 MB RAM, Linux 7.0.0-42-generic,
CPython 3.12.3, SQLite 3.45.1, WAL on local disk. Load average at manifest start
[5.48, 8.01, 7.96]; per level [9.75, 9.60, 8.40] at 1k and [8.15, 9.20, 8.31] at 10k.

### Latency (ms)

| records | operation | n | p50 | p95 | p99 |
|---|---|---|---|---|---|
| 1000 | bulk_load_upsert | 1000 | 0.32 | 0.99 | 9.25 |
| 1000 | remember (sampled) | 100 | 38.29 | 81.28 | 108.43 |
| 1000 | recall | 150 | 6.04 | 117.90 | 137.08 |
| 1000 | recall explain | 150 | 4.69 | 83.37 | 115.44 |
| 1000 | digest | 20 | 4.35 | 5.87 | 8.20 |
| 1000 | apply_decay | 5 | 128.01 | 163.83 | 163.83 |
| 1000 | pack export | 3 | 39.98 | 41.56 | 41.56 |
| 1000 | pack import | 2 | 237.21 | 359.98 | 359.98 |
| 1000 | startup (import) | 5 | 80.26 | 111.80 | 111.80 |
| 1000 | startup (cli stats) | 3 | 169.29 | 173.28 | 173.28 |
| 10000 | bulk_load_upsert | 10000 | 1.76 | 6.21 | 11.93 |
| 10000 | remember (sampled) | 200 | 68.16 | 139.77 | 178.76 |
| 10000 | recall | 150 | 15.26 | 128.09 | 166.25 |
| 10000 | recall explain | 150 | 14.31 | 112.15 | 132.85 |
| 10000 | digest | 20 | 57.12 | 65.57 | 66.10 |
| 10000 | apply_decay | 5 | 1520.4 | 1542.4 | 1542.4 |
| 10000 | pack export | 3 | 391.36 | 402.40 | 402.40 |
| 10000 | pack import | 2 | 1937.4 | 1969.0 | 1969.0 |
| 10000 | startup (import) | 5 | 78.89 | 113.27 | 113.27 |
| 10000 | startup (cli stats) | 3 | 670.75 | 990.01 | 990.01 |

### Store size and load

| records | db (MB) | WAL (MB) | peak RSS (MB) | load (s) | load rec/s | pack (MB) |
|---|---|---|---|---|---|---|
| 1000 | 3.37 | 5.28 | 33.3 | 0.56 | 1780 | 0.06 |
| 10000 | 28.56 | 23.06 | 88.2 | 22.63 | 442 | 0.55 |

Level wall clock (all phases, concurrency included): 28.8 s at 1k, 85.3 s at 10k. `WAL` is read before any checkpoint, so it reflects the whole
load; `PRAGMA wal_checkpoint(TRUNCATE)` returns it to the DB file. Peak RSS is the level
process's own high-water mark, pack export included.

### Concurrency (one file, 4 writers x 60 writes, 2 readers)

| records | writes committed | reads completed | busy/locked failures | wall (s) |
|---|---|---|---|---|
| 1000 | 240/240 | 330 | 0 | 9.75 |
| 10000 | 240/240 | 420 | 0 | 18.94 |

Writers use `db.remember` (BEGIN IMMEDIATE) and readers run `db.recall` in a loop; the
30 s busy timeout absorbed every contention point, so no operation failed.

### Cost

honcho-pi makes zero LLM calls. Every operation above is local SQLite and Python work:
no tokens, no provider, no per-operation money. Estimates for other systems' pricing are
out of scope and are not reported.

### What these two sizes say

- `db.remember` p50 is 38.3 ms at 1k and 68.2 ms at 10k: the pure-Python similarity probe,
  not storage, sets the floor, and it is the most expensive common write.
- `db.apply_decay` is O(records) with a timestamp parse per row: 128.0 ms at 1k and
  1520.4 ms at 10k. It is a maintenance pass, not a request-path call.
- `db.recall` p50 is 6.0 ms at 1k and 15.3 ms at 10k, but p95 is 117.9 ms and 128.1 ms:
  broad probes rerank up to eight hits, and that tail is where the cost lives. At 10k
  `explain=True` measured 14.3 ms p50 against 15.3 ms for plain recall, i.e. no
  measurable extra cost.
- `db.digest` holds its char budget (1966 chars at 1k, 1963 at 10k) and costs 4.4 ms then
  57.1 ms.
- Process startup (interpreter plus `import omp_memory.db`) is 80.3 ms at 1k and 78.9 ms
  at 10k, i.e. mostly interpreter cost; the CLI `stats` path adds store work and reaches
  670.8 ms at 10k.
- One pack of the 10k store is 0.55 MB, exported in 391.4 ms and imported in 1937.4 ms.
- Four writers and two readers on one file committed all 240 writes at both sizes with
  zero busy or locked failures; the 30 s busy timeout is wide enough that contention
  never surfaced.

### Limitations

- Two sizes, one machine, one local file, WAL on disk, measured at load average 8-10.
  The same 1k level took 28.8 s here and up to twice that during development while peer
  benchmarks ran, so small deltas are noise and the absolute numbers are upper bounds.
- The corpus is synthetic. Length and type mix are controlled, but no real transcript
  distribution was sampled.
- `remember` samples add rows: the level ends with 1000 rows at 1k and 10000 at 10k,
  i.e. the corpus plus the samples.
- Absolute times include OS page-cache effects; the first level of a run pays for a cold
  file, the later levels do not.

### Reproduce

```bash
cd /home/farizi/Documents/project/honcho-pi
python3.12 bench/scale.py --sizes 1000,10000 --budget 1500
```

Exits 0, prints the tables above and writes `bench/out/scale_<UTCSTAMP>.json` with the
machine spec and the seed. Add `--sizes 1000,10000,100000 --budget 1800` on an idle
machine to fill the 100k row. `--budget N` caps total wall clock; a size whose projection
exceeds the remaining budget is written as `not_measured` with the projection in the
manifest rather than a fabricated number.
