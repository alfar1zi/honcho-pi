"""Scripted agent policies for the repeated-mistake benchmark.

No LLM, no network. The policy is one lookup: if the task's trap has a lesson
in the arm's memory slice, take the informed action; otherwise take the naive
one. The benchmark therefore measures the memory mechanism only. Every output
carries "mechanism-only, not evidence of benefit".
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone

import gen_repo

# One fixed clock for the whole run: heat and decay in the engine read the
# current time, and a live clock would make tie order drift between runs.
FIXED_NOW = datetime(2026, 11, 29, 12, 0, 0, tzinfo=timezone.utc)
RECALL_LIMIT = 8


@dataclass
class Slice:
    """What one arm offers the policy before a task, and what it cost."""

    text: str
    chars: int
    reads: int


class NoMemory:
    arm = "A"
    label = "no_memory"

    def __init__(self, budget: int = 0):
        self.budget = budget

    def start(self, seed: int) -> None:
        pass

    def slice_for(self, query: str) -> Slice:
        return Slice("", 0, 0)

    def learn(self, trap: dict) -> None:
        pass

    def close(self) -> None:
        pass


class NotesMemory:
    """Append-only notebook. A hit appends the lesson again (no dedup)."""

    def __init__(self, budget, label="notes_budget", arm="B"):
        self.arm = arm
        self.label = label
        self.budget = budget
        self.text = ""

    def start(self, seed: int) -> None:
        self.text = ""

    def slice_for(self, query: str) -> Slice:
        if self.budget is None:
            text = self.text
        elif self.budget <= 0:
            text = ""
        else:
            text = self.text[-self.budget:]
        return Slice(text, len(text), 1)

    def learn(self, trap: dict) -> None:
        self.text += trap["lesson"] + "\n"

    def close(self) -> None:
        pass


class HonchoMemory:
    """db.remember on a hit, db.recall before a task: the shipped session path."""

    arm = "C"
    label = "honcho_pi"

    def __init__(self, budget: int, db_path: str):
        self.budget = budget
        self.db_path = db_path
        self.db = None
        self.conn = None
        self.writes = 0

    def start(self, seed: int) -> None:
        from omp_memory import db as engine
        self.db = engine
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass
        self.conn = engine.connect(self.db_path)
        engine.init_db(self.conn, self.db_path)
        self.writes = 0

    def slice_for(self, query: str) -> Slice:
        hits = self.db.recall(self.conn, query, limit=RECALL_LIMIT, full=True,
                              now=FIXED_NOW)
        parts = []
        used = 0
        for hit in hits:
            content = hit["content"]
            if parts and used + len(content) > self.budget:
                break
            parts.append(content)
            used += len(content)
        return Slice("\n".join(parts), used, 1)

    def learn(self, trap: dict) -> None:
        self.db.remember(self.conn, "RULE", trap["lesson"],
                         source="mistake-bench", confidence=0.6)
        self.writes += 1

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None


def run_sequence(memory, spec: dict, seed: int) -> dict:
    """Run one generated task sequence for one arm on one seed."""
    traps = {trap["id"]: trap for trap in spec["traps"]}
    repo0 = spec["repo"]
    rows = []
    started = time.perf_counter()
    memory.start(seed)
    for task in spec["tasks"]:
        trap = traps[task["trap_id"]]
        offered = memory.slice_for(task["prompt"])
        available = ("[%s]" % trap["id"]) in offered.text
        action = trap["informed"] if available else trap["naive"]
        repo = gen_repo.apply_action(repo0, action)
        hit = gen_repo.detect(trap, action, repo)
        if available and hit:
            raise AssertionError("%s: informed action tripped its own trap (%s, stage %d)"
                                 % (trap["id"], memory.label, task["stage"]))
        if hit:
            memory.learn(trap)
        rows.append({
            "stage": task["stage"],
            "trap_id": trap["id"],
            "family": trap["family"],
            "available": available,
            "hit": hit,
            "chars": offered.chars,
            "reads": offered.reads,
        })
    wall = time.perf_counter() - started
    memory.close()
    return summarize(rows, wall)


def summarize(rows: list, wall_s: float) -> dict:
    opportunities = [row for row in rows if row["stage"] > 1]
    available = [row for row in opportunities if row["available"]]
    hits = sum(1 for row in rows if row["hit"])
    repeat_hits = sum(1 for row in opportunities if row["hit"])
    available_hits = sum(1 for row in available if row["hit"])
    chars = sum(row["chars"] for row in rows)
    by_family = {}
    for family in sorted({row["family"] for row in rows}):
        fam = [row for row in opportunities if row["family"] == family]
        fam_hits = sum(1 for row in fam if row["hit"])
        by_family[family] = {
            "opportunities": len(fam),
            "repeat_hits": fam_hits,
            "repeat_rate": round(fam_hits / len(fam), 6) if fam else None,
        }
    return {
        "tasks": len(rows),
        "hits": hits,
        "pass_at_1": round(1.0 - hits / len(rows), 6),
        "opportunities": len(opportunities),
        "repeat_hits": repeat_hits,
        "repeat_rate": round(repeat_hits / len(opportunities), 6),
        "lesson_available": len(available),
        "lesson_available_rate": round(len(available) / len(opportunities), 6),
        "hit_when_available": available_hits,
        "hit_when_available_rate": (round(available_hits / len(available), 6)
                                    if available else None),
        "memory_chars": chars,
        "memory_chars_per_task": round(chars / len(rows), 1),
        "memory_reads": sum(row["reads"] for row in rows),
        "wall_s": round(wall_s, 3),
        "by_family": by_family,
        "repeat_miss_traps": sorted({row["trap_id"] for row in opportunities
                                     if row["hit"]}),
    }
