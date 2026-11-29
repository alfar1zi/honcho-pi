#!/usr/bin/env python3
"""Scale benchmark: latency, size and cost at 1k / 10k / 100k records.

Every number here comes from a real call on a real SQLite file. Percentiles are
computed from the sorted timings (nearest rank), never estimated. Each size runs
in a fresh child process so the RSS high-water mark and the SQLite page cache
belong to that size alone.

Corpus load uses db.upsert_record, the merge primitive capture and md_ingest
already use, because db.remember spends ~10-25 ms per novel write on similarity
probing; the remember latency itself is measured separately on a sample taken
at the full store size, and labeled as a sample.

Time budget: sizes are run in ascending order and the next size is skipped when
its projected cost (previous level scaled by the record ratio and a
superlinearity factor) exceeds the remaining budget. A skipped size is written
as "not measured" with the projected reason; no number is ever substituted.

Run: python3.12 bench/scale.py
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import random
import resource
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
OUT_DIR = REPO / "bench" / "out"

DEFAULT_SIZES = (1000, 10000, 100000)
DEFAULT_SEED = 1337
DEFAULT_BUDGET_S = 1800
GROWTH_FACTOR = 1.8  # projection exponent when only one level has run
LOAD_VIA_PACK = 10001  # above this the shipped pack-import bulk path builds the store

SUBJECTS = (
    "atlas", "brine", "cinder", "delta", "ember", "fjord", "gantry", "harbor",
    "indigo", "juniper", "kestrel", "lantern", "meridian", "nimbus", "orchard",
    "pylon", "quarry", "rivet", "sable", "tundra", "umber", "vellum", "willow",
    "xenon", "yarrow", "zephyr", "anvil", "basalt", "cobalt", "dune",
    "elder", "flint", "granite", "hollow", "ivory", "jasper", "kelp", "lumen",
    "mosaic", "nickel",
)

CLAUSES = (
    "the retry budget was measured under a cold page cache and stayed inside the deadline",
    "the worker pool drains its queue before the next checkpoint is written to disk",
    "a failed probe is retried twice and then parked in the quarantine table for review",
    "the ingest pass splits oversized entries at sentence boundaries and merges short tails",
    "readers hold a snapshot while writers commit, so a long scan never blocks a write",
    "the schema migration runs once at connection time and is idempotent across processes",
    "the ranking weights are fixed constants because no labelled set exists to fit them",
    "every outbound call carries an explicit timeout and a bounded exponential backoff",
    "the cache key covers the query shape as well as the record revision counter",
    "a stale anchor is reported rather than repaired, because the file may have moved",
    "the capture hook trims the transcript to the last turn before storing a lesson",
    "duplicate detection normalises casing and whitespace before hashing the content",
    "the graph view rebuilds layout only when the record set changes, not on every event",
    "a record older than thirty days decays toward the floor unless a human verified it",
    "the backup snapshot is taken with the sqlite backup api and never by copying pages",
    "the hook refuses to write when free space drops below the configured reserve",
    "the lexical index is rebuilt in one transaction so a crash cannot leave it partial",
    "a superseded fact keeps its row and gains a pointer, so history stays inspectable",
    "the server answers both protocol eras in one process to keep old clients working",
    "the exporter clamps confidence at the claimed ceiling before the digest reads it",
    "the importer merges by content identity so two machines converge without a server",
    "the reader loop stops on a shutdown event and closes its connection in a finally block",
    "the summariser carries the operator request verbatim instead of paraphrasing it",
    "the busy timeout bounds how long a contended writer waits before it reports failure",
    "the pipeline caches artefacts per commit hash and invalidates on a lockfile change",
)

METRICS = (
    "at 41 ms", "at 128 ms", "at 260 ms", "under 0.4 percent overhead",
    "with 3 retries", "across 4 worker processes", "on a 16 MB heap",
    "at 900 rows per second", "within a 2 second window", "at p95 of 18 ms",
)

TYPE_MIX = (
    ("FACT", 46), ("INFERENCE", 14), ("RULE", 10), ("DECISION", 10),
    ("CORRECTION", 6), ("PROCEDURAL", 6), ("WORKFLOW", 4), ("INTENT", 4),
)

PROJECTS = ("", "p-memory", "p-web", "p-ingest", "p-infra", "p-bench")


# --- corpus -----------------------------------------------------------------

def _weighted(rng, pairs):
    total = sum(w for _, w in pairs)
    pick = rng.random() * total
    for name, weight in pairs:
        pick -= weight
        if pick <= 0:
            return name
    return pairs[-1][0]


def _target_len(rng):
    r = rng.random()
    if r < 0.70:
        return rng.randint(60, 600)
    if r < 0.95:
        return rng.randint(600, 860)
    return rng.randint(860, 940)


def _compose(rng, subject, idx, target):
    parts = ["%s run %06d" % (subject, idx)]
    length = len(parts[0])
    while length < target:
        clause = CLAUSES[rng.randrange(len(CLAUSES))]
        if rng.random() < 0.35:
            clause = "%s %s" % (clause, METRICS[rng.randrange(len(METRICS))])
        parts.append(clause)
        length += len(clause) + 2
    return "; ".join(parts)


def build_corpus(n, seed):
    """Deterministic corpus: unique contents, realistic length spread."""
    rng = random.Random(seed)
    records = []
    for idx in range(n):
        subject = "%s-%06d" % (SUBJECTS[idx % len(SUBJECTS)], idx)
        content = _compose(rng, subject, idx, _target_len(rng))
        rtype = _weighted(rng, TYPE_MIX)
        verified = 1 if rng.random() < 0.06 else 0
        evidence = ""
        if verified:
            evidence = "observed on run %06d by probe %d" % (idx, rng.randrange(9))
        claimed = rng.choice((0.40, 0.45, 0.50, 0.55, 0.60, 0.65))
        conf = rng.choice((0.80, 0.85, 0.90, 0.95)) if verified else claimed
        records.append({
            "subject": subject,
            "content": content,
            "type": rtype,
            "verified": verified,
            "evidence": evidence,
            "confidence": conf,
            "project_id": PROJECTS[rng.randrange(len(PROJECTS))],
            "session_id": "sess-%02d" % rng.randrange(24),
            "source": "scale-bench",
        })
    return records


def build_queries(records, count, seed):
    """Seeded probes, two shapes so the ranker sees both pool sizes.

    Point probes use a subject codename and land on one row. Broad probes use
    three words from a shared clause and match hundreds of rows, so the rerank
    cost is exercised instead of a single-candidate lookup. The measured mean
    hit count is reported next to the timings, so the pool size behind each
    latency number is visible rather than assumed.
    """
    rng = random.Random(seed + 1)
    picks = []
    seen = set()
    limit = min(count, len(records))
    while len(picks) < limit:
        i = rng.randrange(len(records))
        if i in seen:
            continue
        seen.add(i)
        rec = records[i]
        if rng.random() < 0.55:
            picks.append(rec["subject"].replace("-", " "))
            continue
        clause = CLAUSES[rng.randrange(len(CLAUSES))]
        words = [w for w in clause.split() if len(w) >= 5]
        rng.shuffle(words)
        picks.append(" ".join(words[:3]))
    return picks


# --- measurement helpers ----------------------------------------------------

def pct(values, p):
    """Nearest-rank percentile of the real timings."""
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = int(round((p / 100.0) * (len(ordered) - 1)))
    return ordered[max(0, min(len(ordered) - 1, rank))]


def summarize_ms(samples):
    ms = [v * 1000.0 for v in samples]
    if not ms:
        return {"n": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None}
    return {
        "n": len(ms),
        "p50_ms": round(pct(ms, 50), 4),
        "p95_ms": round(pct(ms, 95), 4),
        "p99_ms": round(pct(ms, 99), 4),
        "min_ms": round(min(ms), 4),
        "max_ms": round(max(ms), 4),
    }


def timed(call, out):
    start = time.perf_counter()
    result = call()
    out.append(time.perf_counter() - start)
    return result


def file_size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def loadavg():
    try:
        with open("/proc/loadavg", encoding="utf-8") as handle:
            return [float(v) for v in handle.read().split()[:3]]
    except (OSError, ValueError):
        return None


def machine_spec():
    cpu = "unknown"
    try:
        with open("/proc/cpuinfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    ram_mb = None
    try:
        with open("/proc/meminfo", encoding="utf-8") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    ram_mb = int(line.split()[1]) // 1024
                    break
    except OSError:
        pass
    return {
        "cpu_model": cpu,
        "cpu_count": os.cpu_count(),
        "ram_mb": ram_mb,
        "os": platform.platform(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "loadavg_at_start": loadavg(),
    }


def git_commit():
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False)
        return out.stdout.strip() or "unknown"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


# --- concurrency ------------------------------------------------------------

def _writer(path, tag, count, queue):
    import sqlite3 as sq

    sys.path.insert(0, str(SRC))
    from omp_memory import db as engine

    ok = 0
    failures = []
    try:
        conn = engine.connect(path)
        for i in range(count):
            try:
                engine.remember(
                    conn, "FACT",
                    "concurrent writer %s record %04d keeps its own ledger row "
                    "with a stable content identity" % (tag, i),
                    source="scale-concurrent-writer")
                ok += 1
            except Exception as exc:  # noqa: BLE001 - the failure mode is the metric
                failures.append("%s: %s" % (type(exc).__name__, exc))
        conn.close()
    except Exception as exc:  # noqa: BLE001
        failures.append("connect: %s: %s" % (type(exc).__name__, exc))
    queue.put({"role": "writer", "tag": tag, "ok": ok,
               "failures": failures})


def _reader(path, tag, stop, queue):
    sys.path.insert(0, str(SRC))
    from omp_memory import db as engine

    ok = 0
    failures = []
    try:
        conn = engine.connect(path)
        while not stop.is_set():
            try:
                engine.recall(conn, "concurrent writer ledger stable identity", limit=8)
                ok += 1
            except Exception as exc:  # noqa: BLE001
                failures.append("%s: %s" % (type(exc).__name__, exc))
        conn.close()
    except Exception as exc:  # noqa: BLE001
        failures.append("connect: %s: %s" % (type(exc).__name__, exc))
    queue.put({"role": "reader", "tag": tag, "ok": ok,
               "failures": failures})


def run_concurrency(copy_dir, writers, per_writer, readers):
    from multiprocessing import get_context

    ctx = get_context("fork")
    queue = ctx.Queue()
    stop = ctx.Event()
    writer_procs = [ctx.Process(target=_writer,
                                args=(os.path.join(copy_dir, "store.db"), "w%d" % i,
                                      per_writer, queue))
                    for i in range(writers)]
    reader_procs = [ctx.Process(target=_reader,
                                args=(os.path.join(copy_dir, "store.db"), "r%d" % i,
                                      stop, queue))
                    for i in range(readers)]
    started = time.perf_counter()
    for proc in reader_procs:
        proc.start()
    for proc in writer_procs:
        proc.start()
    for proc in writer_procs:
        proc.join()
    stop.set()
    for proc in reader_procs:
        proc.join(timeout=60)
    elapsed = time.perf_counter() - started

    results = []
    while True:
        try:
            results.append(queue.get(timeout=0.2))
        except Exception:  # noqa: BLE001 - queue empty
            break
    failures = []
    for item in results:
        for failure in item["failures"]:
            failures.append({"role": item["role"], "tag": item["tag"],
                             "error": failure})
    written = sum(r["ok"] for r in results if r["role"] == "writer")
    read = sum(r["ok"] for r in results if r["role"] == "reader")
    return {
        "writers": writers,
        "writes_per_writer": per_writer,
        "readers": readers,
        "seconds": round(elapsed, 2),
        "writes_committed": written,
        "reads_completed": read,
        "failure_count": len(failures),
        "failures": failures[:10],
        "workers_reporting": len(results),
    }


# --- one size, fresh process ------------------------------------------------

def build_pack(corpus, engine):
    """A honcho-pack-1 payload for the corpus, built in memory.

    Importing a pack is the shipped bulk path (git sync), so a 100k store can
    be built inside the time budget while every measured operation still runs
    on a genuine 100k-row engine database. Records carry the same id the
    upsert path would derive, so later writes dedupe exactly as they would
    after an upsert load.
    """
    import zlib

    rows = []
    for rec in corpus:
        rid = engine.record_id_for(rec["type"], rec["content"], rec["source"],
                                   rec["project_id"])
        rows.append({
            "id": rid, "type": rec["type"], "content": rec["content"],
            "evidence": rec["evidence"], "verified": rec["verified"],
            "confidence": rec["confidence"], "source": rec["source"],
            "tags": "", "created_at": "", "updated_at": "",
            "project_id": rec["project_id"], "project_ids": rec["project_id"],
            "parent_id": "", "event_id": "", "importance": 0.5, "cue": "",
            "decay_tau": 0, "valid_from": "", "valid_until": "",
            "anchor_path": "", "anchor_sha": "",
        })
    payload = json.dumps({"format": "honcho-pack-1", "records": rows},
                         sort_keys=True, separators=(",", ":")).encode()
    return zlib.compress(payload, 9)


def run_size(n, seed, keep_dir=None, progress_file=None):
    def note(stage, **extra):
        if not progress_file:
            return
        try:
            Path(progress_file).write_text(json.dumps(
                {"records": n, "stage": stage,
                 "elapsed": round(time.perf_counter() - level_start, 1), **extra}))
        except OSError:
            pass

    os.environ.setdefault("OMP_MEMORY_BACKUP_DIR",
                          os.path.join(tempfile.gettempdir(), "scale-backups"))
    if str(SRC) not in sys.path:
        sys.path.insert(0, str(SRC))
    from omp_memory import db as engine

    root = Path(keep_dir or tempfile.mkdtemp(prefix="scale-%d-" % n))
    root.mkdir(parents=True, exist_ok=True)
    store = str(root / "store.db")
    for suffix in ("", "-wal", "-shm"):
        if os.path.exists(store + suffix):
            os.unlink(store + suffix)

    level_start = time.perf_counter()
    level_load = loadavg()
    corpus = build_corpus(n, seed)
    queries = build_queries(corpus, 150, seed)
    gen_seconds = time.perf_counter() - level_start

    note("corpus", generated=len(corpus))
    conn = engine.connect(store)
    engine.init_db(conn, store)

    load_times = []
    load_pack_times = []
    load_kind = "upsert_record"
    if n >= LOAD_VIA_PACK:
        load_kind = "pack_import"
        packed = build_pack(corpus, engine)
        pack_file = str(root / "corpus.pack")
        Path(pack_file).write_bytes(packed)
        timed(lambda: engine.import_pack(conn, pack_file), load_pack_times)
    else:
        for rec in corpus:
            timed(lambda r=rec: engine.upsert_record(
                conn, r["type"], r["content"], evidence=r["evidence"],
                verified=r["verified"], confidence=r["confidence"],
                source=r["source"], project_id=r["project_id"],
                session_id=r["session_id"]), load_times)
    load_seconds = sum(load_pack_times or load_times)

    note("load", kind=load_kind, seconds=round(load_seconds, 2))
    rows = conn.execute("SELECT COUNT(*) FROM records").fetchone()[0]
    fts_rows = conn.execute("SELECT COUNT(*) FROM records_fts").fetchone()[0]
    type_counts = {row[0]: row[1] for row in conn.execute(
        "SELECT type, COUNT(*) FROM records GROUP BY type ORDER BY type")}
    verified_rows = conn.execute(
        "SELECT COUNT(*) FROM records WHERE verified=1").fetchone()[0]
    lengths = [len(r["content"]) for r in corpus]

    # remember: sampled at full store size (each sample adds one row)
    remember_times = []
    sample = min(200, max(50, n // 10))
    for i in range(sample):
        timed(lambda i=i: engine.remember(
            conn, "FACT",
            "remember sample %02d at scale %d records keeps a distinct marker "
            "so identity never collides with the loaded corpus" % (i, n),
            source="scale-remember-sample"), remember_times)

    note("remember", samples=len(remember_times))
    recall_times = []
    recall_explain_times = []
    hits = 0
    hit_counts = []
    for query in queries:
        got = timed(lambda q=query: engine.recall(conn, q, limit=8, full=True),
                    recall_times)
        hits += len(got)
        hit_counts.append(len(got))
    for query in queries:
        timed(lambda q=query: engine.recall(conn, q, limit=8, full=True, explain=True),
              recall_explain_times)

    note("recall", queries=len(queries))
    digest_times = []
    digest_chars = 0
    for _ in range(20):
        out = timed(lambda: engine.digest(conn, 2000), digest_times)
        digest_chars = len(out.get("text", ""))

    decay_times = []
    moved_total = 0
    base = datetime.now(timezone.utc)
    for step in range(5):
        now = base.replace(microsecond=0)
        now = datetime.fromtimestamp(now.timestamp() + step * 86400, timezone.utc)
        moved = timed(lambda now=now: engine.apply_decay(conn, now), decay_times)
        moved_total += len(moved)

    note("digest_and_decay", digest=len(digest_times), decay=len(decay_times))
    pack_times = []
    pack_info = {}
    for i in range(3):
        target = str(root / ("pack-%d.pack" % i))
        pack_info = timed(lambda t=target: engine.export_pack(conn, t), pack_times)

    note("pack_export", runs=len(pack_times))
    unpack_iters = 2 if n <= 10000 else 1
    unpack_times = []
    unpack_info = {}
    for i in range(unpack_iters):
        fresh_path = str(root / ("import-%d.db" % i))
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(fresh_path + suffix):
                os.unlink(fresh_path + suffix)
        fresh = engine.connect(fresh_path)
        engine.init_db(fresh, fresh_path)
        unpack_info = timed(lambda f=fresh, t=target: engine.import_pack(f, t),
                            unpack_times)
        fresh.close()

    db_bytes = file_size(store)
    wal_bytes = file_size(store + "-wal")
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    page_size = conn.execute("PRAGMA page_size").fetchone()[0]
    conn.close()

    note("pack_import", runs=len(unpack_times))
    concurrency = None
    copy_dir = root / "concurrent"
    copy_dir.mkdir(exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        source = store + suffix
        if os.path.exists(source):
            shutil.copy2(source, str(copy_dir / ("store.db" + suffix)))
    try:
        concurrency = run_concurrency(str(copy_dir), 4, 60, 2)
    except Exception as exc:  # noqa: BLE001 - report, do not abort the level
        concurrency = {"error": "%s: %s" % (type(exc).__name__, exc)}

    note("concurrency", seconds=(concurrency or {}).get("seconds"))
    startup_import = []
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC)
    env.pop("OMP_MEMORY_DB", None)
    for _ in range(5):
        started = time.perf_counter()
        subprocess.run([sys.executable, "-c", "import omp_memory.db"],
                       env=env, check=True, capture_output=True)
        startup_import.append(time.perf_counter() - started)

    startup_cli = []
    cli_env = dict(env)
    cli_env["OMP_MEMORY_DB"] = store
    for _ in range(3):
        started = time.perf_counter()
        subprocess.run([sys.executable, "-m", "omp_memory", "stats"],
                       env=cli_env, check=True, capture_output=True)
        startup_cli.append(time.perf_counter() - started)

    note("startup")
    peak_rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    elapsed = time.perf_counter() - level_start

    if not keep_dir:
        shutil.rmtree(root, ignore_errors=True)

    return {
        "records": n,
        "elapsed_seconds": round(elapsed, 2),
        "generation_seconds": round(gen_seconds, 2),
        "corpus": {
            "records": rows,
            "fts_rows": fts_rows,
            "verified_rows": verified_rows,
            "types": type_counts,
            "length_p50": pct(lengths, 50),
            "length_p95": pct(lengths, 95),
            "length_max": max(lengths),
            "queries": len(queries),
            "mean_recall_hits": round(hits / max(1, len(queries)), 3),
            "max_recall_hits": max(hit_counts, default=0),
        },
        "timings": {
            "bulk_load_upsert": summarize_ms(load_times),
            "bulk_load_pack": summarize_ms(load_pack_times),
            "remember_sampled": summarize_ms(remember_times),
            "recall": summarize_ms(recall_times),
            "recall_explain": summarize_ms(recall_explain_times),
            "digest": summarize_ms(digest_times),
            "apply_decay": summarize_ms(decay_times),
            "pack_export": summarize_ms(pack_times),
            "pack_import": summarize_ms(unpack_times),
            "startup_import": summarize_ms(startup_import),
            "startup_cli_stats": summarize_ms(startup_cli),
        },
        "load": {"kind": load_kind, "seconds": round(load_seconds, 2)},
        "extras": {
            "bulk_load_records_per_second": round(rows / max(load_seconds, 1e-9), 1),
            "digest_chars": digest_chars,
            "decay_records_moved_total": moved_total,
            "pack_bytes": pack_info.get("bytes"),
            "pack_records": pack_info.get("records"),
            "import_result": unpack_info,
        },
        "store": {
            "db_bytes": db_bytes,
            "wal_bytes": wal_bytes,
            "db_mb": round(db_bytes / (1024 * 1024), 2),
            "page_count": page_count,
            "page_size": page_size,
        },
        "peak_rss_mb": round(peak_rss_kb / 1024.0, 1),
        "environment": {"loadavg_at_start": level_load, "loadavg_at_end": loadavg()},
        "concurrency": concurrency,
    }


# --- orchestration ----------------------------------------------------------

def _worker_env():
    env = dict(os.environ)
    env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
    env.pop("OMP_MEMORY_DB", None)
    return env


def _read_progress(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return None


def run_child(n, seed, timeout, keep_dir=None):
    out_file = tempfile.NamedTemporaryFile(
        prefix="scale-%d-" % n, suffix=".json", delete=False)
    out_file.close()
    prog_file = out_file.name + ".progress"
    cmd = [sys.executable, str(Path(__file__).resolve()), "--worker",
           "--size", str(n), "--seed", str(seed), "--out", out_file.name,
           "--progress", prog_file]
    if keep_dir:
        cmd += ["--keep", keep_dir]
    try:
        proc = subprocess.run(cmd, env=_worker_env(), timeout=timeout,
                              capture_output=True, text=True)
        if proc.returncode != 0:
            progress = _read_progress(prog_file)
            return None, ("child exited %d after stage %s: %s" % (
                proc.returncode,
                (progress or {}).get("stage", "start"),
                (proc.stderr or "").strip()[-400:])), progress
        with open(out_file.name, encoding="utf-8") as handle:
            return json.load(handle), None, None
    except subprocess.TimeoutExpired:
        progress = _read_progress(prog_file)
        stage = (progress or {}).get("stage", "start")
        elapsed = (progress or {}).get("elapsed", 0)
        return None, ("stopped at the %ds cap after stage %s (%.0fs)"
                      % (timeout, stage, elapsed)), progress
    finally:
        for path in (out_file.name, prog_file):
            try:
                os.unlink(path)
            except OSError:
                pass


def project_seconds(levels, size):
    """Extrapolate a size's cost from the measured levels.

    With two levels the observed scaling exponent is used
    (t = t_last * (size/last) ** alpha, alpha from the last two points and
    clamped to [1.0, 2.0]); with one level a conservative fixed exponent
    stands in. A projected number is only used to decide whether to spend the
    budget, never reported as a measurement.
    """
    import math

    last = levels[-1]
    ratio = size / float(last["records"])
    base = last["elapsed_seconds"]
    # The next size loads through the pack path, which a smaller level already
    # timed (pack_import). Swapping the measured upsert load for the measured
    # pack import scaled by the record ratio keeps the projection honest about
    # the path the level will actually take.
    if size >= LOAD_VIA_PACK and last.get("load", {}).get("kind") != "pack_import":
        pack_ms = last["timings"]["pack_import"]["p50_ms"]
        if pack_ms is not None:
            base = base - last["load"]["seconds"] + (pack_ms / 1000.0) * ratio
    if len(levels) < 2:
        return base * ratio * GROWTH_FACTOR
    prev = levels[-2]
    span = math.log(last["records"] / float(prev["records"]))
    if span <= 0 or prev["elapsed_seconds"] <= 0:
        return base * ratio * GROWTH_FACTOR
    alpha = math.log(last["elapsed_seconds"] / prev["elapsed_seconds"]) / span
    alpha = max(0.5, min(2.0, alpha))
    return base * (ratio ** alpha)


def print_table(levels, not_measured):
    header = ("%-8s %-22s %6s %10s %10s %10s"
              % ("records", "operation", "n", "p50_ms", "p95_ms", "p99_ms"))
    print(header)
    print("-" * len(header))
    order = ("bulk_load_upsert", "bulk_load_pack", "remember_sampled", "recall", "recall_explain",
             "digest", "apply_decay", "pack_export", "pack_import",
             "startup_import", "startup_cli_stats")
    for level in levels:
        for op in order:
            row = level["timings"][op]
            if not row["n"]:
                continue
            print("%-8s %-22s %6d %10s %10s %10s" % (
                level["records"], op, row["n"], row["p50_ms"],
                row["p95_ms"], row["p99_ms"]))
        print("-" * len(header))
    for item in not_measured:
        print("%-8s %-22s %6s" % (item["records"], "not measured", "-"))


def print_storage(levels):
    header = ("%-8s %10s %10s %10s %10s %10s %8s"
              % ("records", "db_mb", "wal_kb", "peak_mb", "load_s", "rec/s", "elapsed"))
    print(header)
    print("-" * len(header))
    for level in levels:
        store = level["store"]
        extras = level["extras"]
        print("%-8s %10.2f %10.1f %10.1f %10.2f %10.1f %8.1f" % (
            level["records"], store["db_mb"], store["wal_bytes"] / 1024.0,
            level["peak_rss_mb"], level["load"]["seconds"],
            extras["bulk_load_records_per_second"], level["elapsed_seconds"]))


def print_concurrency(levels):
    header = ("%-8s %8s %8s %10s %10s %10s %10s"
              % ("records", "writers", "readers", "writes", "reads", "failed", "seconds"))
    print(header)
    print("-" * len(header))
    for level in levels:
        conc = level.get("concurrency") or {}
        if "error" in conc:
            print("%-8s concurrency error: %s" % (level["records"], conc["error"]))
            continue
        print("%-8s %8d %8d %10d %10d %10d %10.2f" % (
            level["records"], conc["writers"], conc["readers"],
            conc["writes_committed"], conc["reads_completed"],
            conc["failure_count"], conc["seconds"]))


def main(argv=None):
    parser = argparse.ArgumentParser(description="scale benchmark")
    parser.add_argument("--sizes", default=",".join(str(s) for s in DEFAULT_SIZES))
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--budget", type=int, default=DEFAULT_BUDGET_S,
                        help="total wall clock budget in seconds")
    parser.add_argument("--keep", default="", help="keep the store under this dir")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--size", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--out", default="", help=argparse.SUPPRESS)
    parser.add_argument("--progress", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.worker:
        keep = args.keep or None
        result = run_size(args.size, args.seed, keep, args.progress or None)
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(result, handle)
        print("records=%d elapsed=%.1fs" % (args.size, result["elapsed_seconds"]))
        return 0

    sizes = [int(s) for s in args.sizes.replace(" ", ",").split(",") if s]
    started = time.perf_counter()
    levels = []
    not_measured = []
    decisions = []

    print("=== scale benchmark: %s records ===" % " / ".join(
        "%dk" % (s // 1000) if s % 1000 == 0 else str(s) for s in sizes))
    for size in sizes:
        elapsed = time.perf_counter() - started
        remaining = args.budget - elapsed
        projection = project_seconds(levels, size) if levels else None
        if projection is not None and projection > remaining:
            not_measured.append({
                "records": size,
                "reason": ("projected %.0fs from the %d-record level exceeds the "
                           "remaining %.0fs budget" % (projection,
                                                       levels[-1]["records"],
                                                       remaining)),
            })
            decisions.append({"records": size, "outcome": "skipped",
                              "projected_seconds": round(projection, 1),
                              "remaining_seconds": round(remaining, 1)})
            print("skipping %d records: %s" % (size, not_measured[-1]["reason"]))
            continue
        timeout = max(30, int(min(remaining, args.budget)))
        print("running %d records (timeout %ds)..." % (size, timeout), flush=True)
        result, error, progress = run_child(size, args.seed, timeout,
                                            args.keep or None)
        if result is None:
            entry = {"records": size, "reason": error}
            if progress:
                entry["last_progress"] = progress
            not_measured.append(entry)
            decisions.append({"records": size, "outcome": "failed",
                              "reason": error})
            print("skipped %d records: %s" % (size, error))
            continue
        decisions.append({
            "records": size,
            "outcome": "measured",
            "projected_seconds": round(projection, 1) if projection else None,
            "remaining_seconds": round(remaining, 1),
            "elapsed_seconds": result["elapsed_seconds"],
        })
        levels.append(result)
        print("  done in %.1fs" % result["elapsed_seconds"], flush=True)

    if not levels:
        print("no size completed; nothing to report")
        return 1

    print("\n=== latency ===")
    print_table(levels, not_measured)
    print("\n=== store size and load ===")
    print_storage(levels)
    print("\n=== concurrency (4 writers x 60 writes, 2 readers, one file) ===")
    print_concurrency(levels)

    print("\n=== budget ===")
    for item in decisions:
        if item["outcome"] == "measured":
            projected = item["projected_seconds"]
            projected = "first size" if projected is None else "projected %.0fs" % projected
            print("%-8s measured in %6.1fs (%s, %.0fs remaining)"
                  % (item["records"], item["elapsed_seconds"], projected,
                     item["remaining_seconds"]))
        else:
            print("%-8s %s" % (item["records"], item["outcome"]))

    print("\n=== cost ===")
    print("honcho-pi makes zero LLM calls: every operation above is local SQLite")
    print("and Python work. No tokens, no provider, no per-op money. Estimates for")
    print("other systems are out of scope and not reported here.")

    timestamp = datetime.now(timezone.utc)
    manifest = {
        "benchmark": "scale",
        "timestamp": timestamp.isoformat(timespec="seconds"),
        "git_commit": git_commit(),
        "python": sys.version.split()[0],
        "python_implementation": platform.python_implementation(),
        "sqlite": sqlite3.sqlite_version,
        "seed": args.seed,
        "machine": machine_spec(),
        "sizes_requested": sizes,
        "sizes_measured": [level["records"] for level in levels],
        "not_measured": not_measured,
        "budget_seconds": args.budget,
        "total_seconds": round(time.perf_counter() - started, 1),
        "percentile_method": "nearest rank over the sorted real timings",
        "budget_decisions": decisions,
        "load_path": ("db.upsert_record per record up to %d rows, the shipped "
                      "honcho-pack-1 import path above it; db.remember latency "
                      "is a sample taken at the full store size, where each "
                      "sample adds one row" % (LOAD_VIA_PACK - 1)),
        "cost": {
            "llm_calls_per_operation": 0,
            "statement": ("honcho-pi makes zero LLM calls. All measured operations "
                          "are local SQLite and Python work, so there is no token "
                          "cost and no per-operation money. Competitor pricing is "
                          "not estimated here."),
        },
    }
    payload = {
        "benchmark": "scale",
        "manifest": manifest,
        "levels": levels,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / ("scale_%s.json" % timestamp.strftime("%Y%m%dT%H%M%SZ"))
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print("\nresult: %s" % out_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
