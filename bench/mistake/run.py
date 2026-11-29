"""Repeated-mistake benchmark: no memory vs notes vs honcho-pi.

A scripted agent (no LLM) solves the generated task sequence (60 traps, 180
tasks) over a synthetic repo. A trap hit in a later task is a repeated mistake.
Arms are paired by seed.

PRE-REGISTERED in bench/RESULTS.md before the first 20-seed run: C is declared
better than B only if the 95 percent bootstrap CI upper bound of (C - B) in
repeat_rate is below 0 and the point estimate is at most -0.10.

Run: python3.12 bench/mistake/run.py
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

# The engine's lexical path builds queries from sets; pin the hash seed so two
# consecutive runs produce the same ranking.
if os.environ.get("PYTHONHASHSEED") != "0":
    _env = dict(os.environ, PYTHONHASHSEED="0")
    os.execve(sys.executable,
              [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:], _env)

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
SRC = REPO / "src"
OUT_DIR = REPO / "bench" / "out"
BENCH_TMP = Path(tempfile.mkdtemp(prefix="mistake-bench-"))

os.environ["OMP_MEMORY_DB"] = str(BENCH_TMP / "engine.db")
os.environ["OMP_MEMORY_BACKUP_DIR"] = str(BENCH_TMP / "backups")
os.environ["OMP_MEMORY_MAX_BACKUPS"] = "0"
sys.dont_write_bytecode = True
sys.path.insert(0, str(SRC))
sys.path.insert(0, str(HERE))

import agent  # noqa: E402
import gen_repo  # noqa: E402
from omp_memory import db as engine  # noqa: E402

# Fixed clock: record timestamps and heat are all evaluated at one instant.
engine.now_iso = lambda: agent.FIXED_NOW.isoformat()

ARMS = (
    ("A", "no_memory"),
    ("B", "notes_budget"),
    ("B2", "notes_full"),
    ("C", "honcho_pi"),
)
BOOTSTRAP_SEED = 20261129
BUDGET = 1200


def _mean(values):
    return sum(values) / len(values) if values else 0.0


def bootstrap(values, reps, rng):
    """Percentile bootstrap of the mean; returns (lo, hi, boot_means)."""
    n = len(values)
    if n == 0:
        return 0.0, 0.0, []
    means = []
    for _ in range(reps):
        total = 0.0
        for _ in range(n):
            total += values[rng.randrange(n)]
        means.append(total / n)
    ordered = sorted(means)
    lo = ordered[int(0.025 * reps)]
    hi = ordered[min(reps - 1, int(0.975 * reps))]
    return lo, hi, means


def build_arms(seed, budget):
    db_path = str(BENCH_TMP / ("honcho_seed%02d.db" % seed))
    return [
        agent.NoMemory(budget),
        agent.NotesMemory(budget, label="notes_budget", arm="B"),
        agent.NotesMemory(None, label="notes_full", arm="B2"),
        agent.HonchoMemory(budget, db_path),
    ]


def git_commit():
    try:
        import subprocess
        proc = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=10)
        return proc.stdout.strip() or None
    except Exception:
        return None


def engine_sha():
    try:
        return hashlib.sha256((SRC / "omp_memory" / "db.py").read_bytes()).hexdigest()
    except OSError:
        return None


def print_table(aggregate, config):
    print("=== repeated-mistake benchmark: mechanism-only, not evidence of benefit ===")
    print("scenario %s: %d traps, %d tasks/run, %d domains, %d seeds, budget %d chars"
          % (config["scenario"], config["traps"], config["tasks"],
             config["domains"], config["seeds"], config["budget"]))
    print("scripted agent, no LLM; arms paired by seed; the agent takes the naive action")
    print("unless the lesson for that exact trap is in its memory slice")
    print("")
    header = ("%-4s %-14s %10s %-18s %8s %8s %10s %9s"
              % ("arm", "label", "repeat", "95% CI", "pass@1", "lesson", "chars/task",
                 "reads"))
    print(header)
    print("-" * len(header))
    for arm, label in ARMS:
        row = aggregate[arm]
        print("%-4s %-14s %10.3f [%.3f, %.3f]     %8.3f %8.3f %10.1f %9.1f"
              % (arm, label, row["repeat_rate"], row["repeat_rate_ci"][0],
                 row["repeat_rate_ci"][1], row["pass_at_1"],
                 row["lesson_available_rate"], row["memory_chars_per_task"],
                 row["memory_reads"]))
    print("-" * len(header))
    print("repeat = repeat_rate (a later hit when the trap already fired); lesson = "
          "fraction of those tasks whose lesson was in the slice")
    print("chars/task and reads are means per run; pass@1 = tasks without a trap hit")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mistake-bench")
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--budget", type=int, default=BUDGET)
    parser.add_argument("--bootstrap", type=int, default=10000)
    parser.add_argument("--keep-temp", action="store_true")
    args = parser.parse_args(argv)
    if args.seeds < 2:
        parser.error("--seeds must be at least 2 to form an interval")

    seeds = list(range(1, args.seeds + 1))
    engine_hash = engine_sha()
    commit = git_commit()
    rng = random.Random(BOOTSTRAP_SEED)
    started = time.perf_counter()
    per_seed = []
    walls = []
    verification = {"full_seeds": [], "light_seeds": [], "evidence": {}}

    for seed in seeds:
        spec = gen_repo.build(seed)
        scratch = BENCH_TMP / ("verify_%02d" % seed)
        full = seed == seeds[0]
        evidence = gen_repo.verify(spec, scratch, full=full)
        if full:
            verification["full_seeds"].append(seed)
            verification["evidence"] = evidence
        else:
            verification["light_seeds"].append(seed)
        verification["light_seeds_passed"] = True
        arms = {}
        wall = {}
        for memory in build_arms(seed, args.budget):
            result = agent.run_sequence(memory, spec, seed)
            wall[memory.arm] = result.pop("wall_s")
            arms[memory.arm] = result
        per_seed.append({"seed": seed, "arms": arms})
        walls.append({"seed": seed, "arms": wall})
        print("seed %02d done (%d traps, %d tasks)" % (seed, len(spec["traps"]),
                                                       len(spec["tasks"])),
              file=sys.stderr)

    aggregate = {}
    for arm, label in ARMS:
        rates = [row["arms"][arm]["repeat_rate"] for row in per_seed]
        lo, hi, _ = bootstrap(rates, args.bootstrap, rng)
        aggregate[arm] = {
            "label": label,
            "repeat_rate": round(_mean(rates), 6),
            "repeat_rate_ci": [round(lo, 6), round(hi, 6)],
            "pass_at_1": round(_mean([row["arms"][arm]["pass_at_1"] for row in per_seed]), 6),
            "lesson_available_rate": round(
                _mean([row["arms"][arm]["lesson_available_rate"] for row in per_seed]), 6),
            "hit_when_available_rate": round(
                _mean([row["arms"][arm]["hit_when_available_rate"]
                       for row in per_seed if row["arms"][arm]["hit_when_available_rate"]
                       is not None] or [0.0]), 6),
            "memory_chars_per_task": round(
                _mean([row["arms"][arm]["memory_chars_per_task"] for row in per_seed]), 1),
            "memory_reads": round(
                _mean([row["arms"][arm]["memory_reads"] for row in per_seed]), 1),
            "by_family": {},
        }
        for family in sorted(per_seed[0]["arms"][arm]["by_family"]):
            rates_f = [row["arms"][arm]["by_family"][family]["repeat_rate"]
                       for row in per_seed]
            aggregate[arm]["by_family"][family] = round(_mean(rates_f), 6)

    paired = {}
    for left, right in (("C", "B"), ("C", "B2"), ("B", "A")):
        diffs = [row["arms"][left]["repeat_rate"] - row["arms"][right]["repeat_rate"]
                 for row in per_seed]
        lo, hi, means = bootstrap(diffs, args.bootstrap, rng)
        paired["%s_minus_%s" % (left, right)] = {
            "estimate": round(_mean(diffs), 6),
            "ci": [round(lo, 6), round(hi, 6)],
            "p_left_below_right": round(
                sum(1 for value in means if value < 0) / len(means), 6),
        }
    primary = paired["C_minus_B"]
    sanity = aggregate["A"]["repeat_rate"] >= 0.95
    better = primary["ci"][1] < 0.0 and primary["estimate"] <= -0.10
    verdict = {
        "sanity_gate_a_at_least_0.95": sanity,
        "ci_upper_below_zero": primary["ci"][1] < 0.0,
        "point_at_most_minus_0.10": primary["estimate"] <= -0.10,
        "c_better_than_b": bool(sanity and better),
        "text": ("C better than B on the pre-registered criterion"
                 if sanity and better else
                 "C NOT better than B on the pre-registered criterion"),
    }

    first = gen_repo.build(seeds[0])
    config = {
        "scenario": "synthetic-repo-v1",
        "domains": len(first["domains"]),
        "traps": len(first["traps"]),
        "tasks": len(first["tasks"]),
        "seeds": len(seeds),
        "budget": args.budget,
        "bootstrap": args.bootstrap,
        "bootstrap_seed": BOOTSTRAP_SEED,
        "recall_limit": agent.RECALL_LIMIT,
        "fixed_now": agent.FIXED_NOW.isoformat(),
    }
    print_table(aggregate, config)
    print("")
    print("paired difference over %d seeds, %d bootstrap resamples"
          % (len(seeds), args.bootstrap))
    for name in ("C_minus_B", "C_minus_B2", "B_minus_A"):
        row = paired[name]
        print("  %-10s repeat_rate %+.3f  95%% CI [%+.3f, %+.3f]  P(<0)=%.3f"
              % (name, row["estimate"], row["ci"][0], row["ci"][1],
                 row["p_left_below_right"]))
    print("sanity gate (A repeat_rate >= 0.95): %s" % ("PASS" if sanity else "FAIL"))
    print("pre-registered verdict: %s" % verdict["text"])
    print("by family (repeat_rate): " + ", ".join(
        "%s A=%.3f B=%.3f B2=%.3f C=%.3f"
        % (family, aggregate["A"]["by_family"][family],
           aggregate["B"]["by_family"][family],
           aggregate["B2"]["by_family"][family],
           aggregate["C"]["by_family"][family])
        for family in sorted(aggregate["A"]["by_family"])))

    if engine_sha() != engine_hash:
        print("ABORT: src/omp_memory/db.py changed during the run; result discarded",
              file=sys.stderr)
        return 2
    timestamp = datetime.now(timezone.utc)
    payload = {
        "benchmark": "mistake",
        "label": "mechanism-only, not evidence of benefit",
        "manifest": {
            "git_commit": commit,
            "python": sys.version.split()[0],
            "timestamp": timestamp.isoformat(timespec="seconds"),
            "seed_range": [seeds[0], seeds[-1]],
            "engine_db_sha256": engine_hash,
            "engine_db_sha256_16": (engine_hash or "")[:16],
            "recall_weights": getattr(engine, "RECALL_WEIGHTS", None),
            "recall_env_switches": {name: os.environ.get(name, "")
                                    for name in ("OMP_RECALL_PPR", "OMP_RECALL_MMR")},
            "schema_version": getattr(engine, "SCHEMA_VERSION", None),
            "claimed_confidence_cap": getattr(engine, "CLAIMED_CONFIDENCE_CAP", None),
            "python_hash_seed": os.environ.get("PYTHONHASHSEED"),
            "platform": platform.platform(),
        },
        "config": config,
        "verification": verification,
        "arms": aggregate,
        "paired": paired,
        "verdict": verdict,
        "per_seed": per_seed,
    }
    digest_payload = json.loads(json.dumps(payload))
    digest_payload["manifest"].pop("timestamp", None)
    digest = hashlib.sha256(json.dumps(digest_payload, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8")).hexdigest()
    payload["deterministic_digest"] = digest
    total_s = round(time.perf_counter() - started, 3)
    payload["metering"] = {
        "note": "wall clock is metering, not part of the deterministic payload",
        "wall_time_s": {str(row["seed"]): row["arms"] for row in walls},
        "total_s": total_s,
    }
    print("deterministic_digest: %s" % digest)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / ("mistake_%s.json" % timestamp.strftime("%Y%m%dT%H%M%SZ"))
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print("result: %s" % out_path)
    if not args.keep_temp:
        shutil.rmtree(BENCH_TMP, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
