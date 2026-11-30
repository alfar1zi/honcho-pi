#!/usr/bin/env python3
"""External memory benchmarks: LongMemEval-S, LongMemEval oracle, golden draft.

Three sections, stdlib only. The only network use is a one-time fetch of a
pinned dataset file when it is absent from --s-data:

1. LongMemEval-S (full haystack, 500 questions, SHA256-pinned). Every user
   turn of a question's haystack is ingested; recall is scoped to that
   question's haystack, exactly like the canonical evaluator. Scored on the
   labelled questions only; excluded questions are reported with the reason.
   Four arms share one table: random (analytic expected value from the
   candidate pool), plain BM25, default FTS5, and the shipped recall().
2. LongMemEval oracle (ICLR 2025), the earlier probe, kept for continuity.
3. Bilingual Indonesian/English golden set under bench/data/. Every entry is
   marked draft: it is a harness smoke test, not evidence of Indonesian
   support, and needs human review before it supports any claim.

This is an EXTERNAL retrieval probe, not comparable to published QA numbers:
LongMemEval reports LLM-judged answer accuracy; here we measure retrieval of
the labelled evidence turn. No LLM, no writes to the live DB.

Run: PYTHONPATH= python3.12 bench/external.py [--only all|s|golden|oracle]
"""
import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

BENCH_DIR = Path(__file__).resolve().parent
REPO_DIR = BENCH_DIR.parent
DATA_DIR = BENCH_DIR / "data"
OUT_DIR = BENCH_DIR / "out"
sys.path.insert(0, str(REPO_DIR / "src"))
os.environ.setdefault("OMP_MEMORY_DB", str(BENCH_DIR / "db" / "external.db"))
os.environ.setdefault("OMP_MEMORY_BACKUP_DIR", str(BENCH_DIR / "db" / "backups"))
from omp_memory import db  # noqa: E402

EXPECTED_SHA256 = "821a2034d219ab45846873dd14c14f12cfe7776e73527a483f9dac095d38620c"
ORACLE_URL = ("https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned"
              "/resolve/main/longmemeval_oracle.json")
S_SHA256 = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
S_URL = ("https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned"
         "/resolve/main/longmemeval_s_cleaned.json")
S_BYTES = 277383467
GOLDEN_PATH = DATA_DIR / "golden_id_en.jsonl"
GOLDEN_KINDS = ("morphology", "paraphrase", "code_mixing", "abbreviation")
DEFAULT_S_DATA = "/tmp/lme_s_cleaned.json"
DEFAULT_SEED = 7
MAX_RECORD_CHARS = 1900
TOPK = 10
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class DatasetBlocked(Exception):
    """The pinned dataset is absent and cannot be fetched or verified."""

    def __init__(self, url, path, reason):
        super().__init__(f"{url} ({path}): {reason}")
        self.url = url
        self.path = str(path)
        self.reason = reason


_DATE_RE = re.compile(r"^(\d{4})/(\d{2})/(\d{2})")


def parse_date(value: str) -> str:
    """LongMemEval dates look like "2023/04/10 (Mon) 17:50", not ISO.

    Returning "" when unparseable is deliberate: upsert_record treats an empty
    happened_at as "now", so a malformed date degrades to the old behaviour
    instead of raising mid-ingest.
    """
    match = _DATE_RE.match((value or "").strip())
    if not match:
        return ""
    year, month, day = match.groups()
    return f"{year}-{month}-{day}T00:00:00+00:00"


def sha256(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load(path, verify=True):
    got = sha256(path)
    if verify and got != EXPECTED_SHA256:
        raise ValueError(f"dataset sha256 mismatch: {got} != {EXPECTED_SHA256}")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def build_corpus(records, limit=500):
    """Yield (qa_meta, evidence_turns) for questions with labeled answers.

    `has_answer` marks the exact turns containing the answer; we store those
    as FACT records with the session id as provenance and the question date
    as evidence, so recall has both content and a time anchor to work with.
    """
    out = []
    for qa in records[:limit]:
        targets = set(qa.get("answer_session_ids") or [])
        turns = []
        dates = dict(zip(qa.get("haystack_session_ids") or [],
                         qa.get("haystack_dates") or []))
        for sid, session in zip(qa.get("haystack_session_ids") or [],
                                qa.get("haystack_sessions") or []):
            for t in session:
                # Canonical LongMemEval (`process_item_flat_index`,
                # src/retrieval/run_retrieval.py:217-228): every USER turn
                # is indexed, including non-answer decoys. Gold turns are
                # those whose doc_id contains "answer" -- i.e. has_answer
                # inside an answer session. We carry the flag in evidence
                # so gold selection below matches the canonical rule.
                if t.get("role") != "user":
                    continue
                txt = (t.get("content") or "").strip()
                if txt:
                    turns.append((sid, txt, bool(t.get("has_answer")),
                                  parse_date(dates.get(sid, ""))))
        if turns:
            out.append((qa, turns))
    return out


# --- dataset fetch and pinning ----------------------------------------------

def ensure_dataset(path, url, pinned_sha, download=True, timeout=900):
    """Return provenance for a pinned dataset, fetching it when absent.

    Raises DatasetBlocked with the URL and the reason instead of running on
    a file that cannot be verified: a substituted corpus must never change
    the numbers silently.
    """
    path = Path(path)
    if path.exists():
        got = sha256(path)
        if pinned_sha and got != pinned_sha:
            raise DatasetBlocked(
                url, path, f"local sha256 {got} != pinned {pinned_sha}")
        return {"path": str(path), "sha256": got,
                "bytes": path.stat().st_size, "source": "local",
                "url": url, "pinned_sha256": pinned_sha}
    if not download:
        raise DatasetBlocked(url, path, "file absent and --no-download given")
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    started = time.time()
    try:
        with urllib.request.urlopen(url, timeout=120) as resp, open(part, "wb") as f:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
    except (OSError, urllib.error.URLError, urllib.error.HTTPError) as exc:
        if part.exists():
            part.unlink()
        raise DatasetBlocked(url, path, f"{type(exc).__name__}: {exc}") from exc
    got = sha256(part)
    if pinned_sha and got != pinned_sha:
        part.unlink()
        raise DatasetBlocked(url, path, f"downloaded sha256 {got} != pinned {pinned_sha}")
    path.parent.mkdir(parents=True, exist_ok=True)
    part.replace(path)
    return {"path": str(path), "sha256": got, "bytes": path.stat().st_size,
            "source": "downloaded", "url": url, "pinned_sha256": pinned_sha,
            "download_seconds": round(time.time() - started, 1)}


# --- shared text and metric helpers -----------------------------------------

def chunk_text(text, limit=MAX_RECORD_CHARS):
    """Split at a word boundary; never truncate. The store refuses >2000."""
    text = " ".join((text or "").split())
    if not text:
        return []
    if len(text) <= limit:
        return [text]
    chunks = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        head = rest[:cut].strip()
        if head:
            chunks.append(head)
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)
    return chunks


def tokens(text):
    return _TOKEN_RE.findall((text or "").casefold())


def metric_row(got, gold, ks=(5, 10)):
    got = list(got)
    hit1 = bool(got and got[0] in gold)
    r5 = bool(gold.intersection(got[:ks[0]]))
    r10 = bool(gold.intersection(got[:ks[1]]))
    return {"r5": int(r5), "r10": int(r10), "hit1": int(hit1)}


def summarize(rows):
    n = len(rows)
    if not n:
        return {"R@5": 0.0, "R@10": 0.0, "hit@1": 0.0, "n": 0}
    return {"R@5": round(sum(r["r5"] for r in rows) / n, 4),
            "R@10": round(sum(r["r10"] for r in rows) / n, 4),
            "hit@1": round(sum(r["hit1"] for r in rows) / n, 4),
            "n": n}


def analytic_random(n_docs, n_gold, k):
    """Exact expected value for one random draw of k docs without replacement."""
    if n_docs <= 0 or n_gold <= 0:
        return 0.0
    if n_docs - n_gold < k:
        return 1.0
    return 1.0 - math.comb(n_docs - n_gold, k) / math.comb(n_docs, k)


# --- baselines ---------------------------------------------------------------

def bm25_order(doc_tokens, query_tokens, k1=1.2, b=0.75):
    """Plain BM25: no stemming, no synonyms, no lifecycle. Returns top indices."""
    n = len(doc_tokens)
    if not n:
        return []
    avg = sum(len(d) for d in doc_tokens) / n or 1.0
    df = Counter()
    for toks in doc_tokens:
        df.update(set(toks))
    q_terms = list(dict.fromkeys(query_tokens))
    scores = []
    for toks in doc_tokens:
        tf = Counter(toks)
        dl = len(toks)
        score = 0.0
        for term in q_terms:
            freq = tf.get(term, 0)
            if not freq:
                continue
            idf = math.log(1.0 + (n - df[term] + 0.5) / (df[term] + 0.5))
            denom = freq + k1 * (1.0 - b + b * dl / avg)
            score += idf * freq * (k1 + 1.0) / denom
        scores.append(score)
    order = sorted(range(n), key=lambda i: (-scores[i], i))
    return order[:TOPK]


def fts5_order(conn, texts, query_tokens):
    """Stock SQLite FTS5: default tokenizer, bm25() ranking, per-question table."""
    terms = list(dict.fromkeys(t for t in query_tokens if t))
    if not terms:
        return []
    conn.execute("CREATE VIRTUAL TABLE temp.q USING fts5(body)")
    try:
        conn.executemany("INSERT INTO temp.q(rowid, body) VALUES (?, ?)",
                         [(i + 1, text) for i, text in enumerate(texts)])
        expr = " OR ".join('"%s"' % term for term in terms)
        rows = conn.execute(
            "SELECT rowid FROM q WHERE q MATCH ? "
            "ORDER BY bm25(q) LIMIT ?", (expr, TOPK)).fetchall()
        return [row[0] - 1 for row in rows]
    finally:
        conn.execute("DROP TABLE temp.q")


def random_rows(questions):
    rows = []
    for q in questions:
        n = len(q["docs"])
        g = len(q["gold"])
        rows.append({"r5": analytic_random(n, g, 5),
                     "r10": analytic_random(n, g, 10),
                     "hit1": (g / n) if n else 0.0})
    return rows


def bm25_rows(questions):
    rows = []
    for q in questions:
        texts = [doc[1] for doc in q["docs"]]
        toks = [tokens(text) for text in texts]
        order = bm25_order(toks, tokens(q["query"]))
        got = [q["docs"][i][0] for i in order]
        rows.append(metric_row(got, q["gold"]))
    return rows


def fts5_rows(questions):
    conn = sqlite3.connect(":memory:")
    rows = []
    try:
        for q in questions:
            texts = [doc[1] for doc in q["docs"]]
            order = fts5_order(conn, texts, tokens(q["query"]))
            got = [q["docs"][i][0] for i in order]
            rows.append(metric_row(got, q["gold"]))
    finally:
        conn.close()
    return rows


# --- LongMemEval-S -----------------------------------------------------------

def build_s_corpus(records, limit=500):
    """Return (corpus, exclusions) using the canonical gold rule.

    Corpus items: {"qs": qa, "qid": str, "docs": [(sid, text, gold, date)]}.
    Excluded questions carry a machine-readable reason instead of silently
    disappearing from the denominator.
    """
    corpus = []
    exclusions = []
    for qa in records[:limit]:
        qid = str(qa.get("question_id") or "")
        question = (qa.get("question") or "").strip()
        if not qid:
            exclusions.append({"question_id": "", "reason": "missing_question_id"})
            continue
        if not question:
            exclusions.append({"question_id": qid, "reason": "empty_question"})
            continue
        sessions = qa.get("haystack_sessions") or []
        if not sessions:
            exclusions.append({"question_id": qid, "reason": "empty_haystack"})
            continue
        answer_sids = set(qa.get("answer_session_ids") or [])
        dates = dict(zip(qa.get("haystack_session_ids") or [],
                         qa.get("haystack_dates") or []))
        merged = {}
        order = []
        for sid, session in zip(qa.get("haystack_session_ids") or [], sessions):
            for turn in session:
                if turn.get("role") != "user":
                    continue
                text = (turn.get("content") or "").strip()
                if not text:
                    continue
                is_gold = bool(turn.get("has_answer")) and sid in answer_sids
                slot = merged.get(text)
                if slot is None:
                    merged[text] = [sid, is_gold, parse_date(dates.get(sid, ""))]
                    order.append(text)
                elif is_gold:
                    slot[1] = True
        if not order:
            exclusions.append({"question_id": qid, "reason": "no_user_turns"})
            continue
        docs = [(merged[text][0], text, merged[text][1], merged[text][2])
                for text in order]
        if not any(doc[2] for doc in docs):
            exclusions.append({"question_id": qid,
                               "reason": "no_user_turn_with_has_answer"})
            continue
        corpus.append({"qs": qa, "qid": qid, "docs": docs})
    return corpus, exclusions


def prepare_questions(corpus):
    """Chunk every turn once; give every candidate a stable key.

    All arms see the identical candidate list. Keys are synthetic
    (qid:index) so baselines do not depend on the store's content-addressed
    ids; the engine arm maps its record ids back onto these keys. Chunk
    texts repeat almost never (5 of 105,841 on the pinned file), but the
    store merges identical text within one project, so duplicates are
    merged here too and their gold flags OR-ed. Otherwise the engine would
    see a smaller pool than the baselines on those questions.
    """
    questions = []
    for item in corpus:
        docs = []
        by_text = {}
        gold = set()
        index = 0
        for sid, text, is_gold, when in item["docs"]:
            for chunk in chunk_text(text):
                pos = by_text.get(chunk)
                if pos is not None:
                    if is_gold:
                        docs[pos][2] = True
                        gold.add(docs[pos][0])
                    continue
                by_text[chunk] = len(docs)
                key = f"{item['qid']}:{index}"
                index += 1
                docs.append([key, chunk, is_gold, sid, when])
                if is_gold:
                    gold.add(key)
        questions.append({"qid": item["qid"], "query": item["qs"]["question"],
                          "docs": [tuple(doc) for doc in docs], "gold": gold,
                          "type": item["qs"].get("question_type", "?")})
    return questions


def engine_rows(questions, work_dir=None):
    """Score the shipped recall() on each question's own full haystack.

    One store per question, then deleted. The canonical evaluator also
    scores a question against its own haystack only; a single store holding
    every question (the oracle probe's shape) would keep 122k records of
    unrelated text in the FTS vocabulary and make typo repair, which runs
    over that whole vocabulary, dominate the run time without changing the
    candidate pool that project scoping already isolates.
    """
    base = Path(work_dir or (BENCH_DIR / "db" / "external_s_parts"))
    base.mkdir(parents=True, exist_ok=True)
    rows = []
    for index, q in enumerate(questions):
        path = base / f"q{index}.db"
        for suffix in ("", "-wal", "-shm"):
            part = Path(str(path) + suffix)
            if part.exists():
                part.unlink()
        conn = db.connect(str(path))
        db.init_db(conn, str(path))
        rid_key = {}
        try:
            for key, text, is_gold, sid, when in q["docs"]:
                rid = db.upsert_record(
                    conn, rtype="FACT", content=text,
                    evidence=f"sid={sid} g={int(is_gold)}",
                    source="longeval-s", project_id=f"q:{q['qid']}",
                    happened_at=when)
                rid_key[rid] = key
            conn.commit()
            hits = db.recall(conn, q["query"], limit=TOPK,
                             project_id=f"q:{q['qid']}")
            got = [rid_key.get(hit["id"]) for hit in hits]
            rows.append(metric_row([g for g in got if g], q["gold"]))
            if (index + 1) % 100 == 0:
                print(f"  recall(): {index + 1}/{len(questions)} questions",
                      file=sys.stderr)
        finally:
            conn.close()
            for suffix in ("", "-wal", "-shm"):
                part = Path(str(path) + suffix)
                if part.exists():
                    part.unlink()
    return rows


def by_type(questions, rows):
    buckets = {}
    for q, row in zip(questions, rows):
        slot = buckets.setdefault(q["type"], [])
        slot.append(row)
    return {name: summarize(slot) for name, slot in sorted(buckets.items())}


def run_section_s(data_path, limit, download, verify, db_path, seed):
    provenance = ensure_dataset(data_path, S_URL, S_SHA256 if verify else None,
                                download=download)
    if verify and provenance["sha256"] != S_SHA256:
        raise DatasetBlocked(S_URL, data_path, "sha256 mismatch")
    started = time.time()
    with open(data_path, encoding="utf-8") as f:
        records = json.load(f)
    total_questions = len(records[:limit])
    corpus, exclusions = build_s_corpus(records, limit=limit)
    del records
    questions = prepare_questions(corpus)
    del corpus
    arm_rows = {
        "random (analytic)": random_rows(questions),
        "bm25 (plain)": bm25_rows(questions),
        "fts5 (default)": fts5_rows(questions),
        "recall() full": engine_rows(questions, work_dir=db_path),
    }
    reasons = Counter(item["reason"] for item in exclusions)
    return {
        "dataset": "xiaowu0162/longmemeval-cleaned longmemeval_s_cleaned.json",
        "variant": "S (full haystack)",
        "sha256": provenance["sha256"],
        "sha256_verified": provenance["sha256"] == S_SHA256,
        "bytes": provenance["bytes"],
        "source": provenance["source"],
        "seed": seed,
        "questions_total": total_questions,
        "questions_scored": len(questions),
        "questions_excluded": len(exclusions),
        "excluded_by_reason": dict(sorted(reasons.items())),
        "excluded_questions": exclusions,
        "scope": "one store per question haystack (canonical LongMemEval scope)",
        "records_ingested": sum(len(q["docs"]) for q in questions),
        "candidate_pool": {
            "min": min(len(q["docs"]) for q in questions) if questions else 0,
            "max": max(len(q["docs"]) for q in questions) if questions else 0,
            "mean": round(sum(len(q["docs"]) for q in questions)
                          / len(questions), 1) if questions else 0.0,
        },
        "arms": {name: summarize(rows) for name, rows in arm_rows.items()},
        "by_type_recall": by_type(questions, arm_rows["recall() full"]),
        "elapsed_seconds": round(time.time() - started, 1),
    }


# --- oracle (legacy probe, unchanged) ---------------------------------------

def evaluate(data_path, limit=500, verify=True, db_path=None, expand=0):
    qas = load(data_path, verify=verify)
    corpus = build_corpus(qas, limit=limit)
    path = db_path or os.environ["OMP_MEMORY_DB"]
    for suffix in ("", "-wal", "-shm"):
        p = Path(path + suffix)
        if p.exists():
            p.unlink()
    conn = db.connect(path)
    db.init_db(conn)
    # SHARED corpus: all questions compete against all evidence turns.
    # A per-question DB would make every query trivially hit its own 1-2
    # records (R@5=1.0 by construction), reproducing the self-referential
    # flaw this external probe is meant to fix.
    turn_ids = {}
    for qa, turns in corpus:
        qid = qa["question_id"]
        for sid, text, is_gold, when in turns:
            # project_id isolates per-question gold sets: the same session
            # text can occur in two questions with different gold labels.
            # A content-addressed id with project_id=sid would merge them
            # and silently drop 72 questions (500 -> 428).
            # The old `text[:4000]` both truncated and broke: the store
            # refuses a record over MAX_RECORD_CHARS, so one 3268-char turn
            # aborted the whole run. Split at a word boundary instead, and
            # every chunk of a gold turn counts as that turn.
            for piece in chunk_text(text):
                rid = db.upsert_record(conn, rtype="FACT", content=piece,
                                       evidence=f"session={sid} gold={int(is_gold)}",
                                       source="longeval-oracle",
                                       project_id=f"q:{qid}",
                                       happened_at=when)
                turn_ids.setdefault(qid, set()).add(rid)
    conn.commit()

    r5 = hit1 = total = 0
    by_type_stats = {}
    for qa, _turns in corpus:
        q = qa.get("question") or ""
        if not q:
            continue
        # Gold = every indexed turn whose session is an answer session.
        # Stored project_id is the session id, so we select by provenance.
        gold = set()
        for rid in turn_ids.get(qa["question_id"], set()):
            row = conn.execute("SELECT project_id, evidence FROM records WHERE id=?",
                               (rid,)).fetchone()
            if row and "answer" in (row[1] or "") and "gold=1" in (row[1] or ""):
                gold.add(rid)
        if not gold:
            continue
        # Canonical LongMemEval evaluates each question against ITS OWN
        # haystack (run_retrieval.py:243). Scoping by project_id reproduces
        # that: the question's decoys stay in the candidate pool, but turns
        # from 499 other people cannot crowd the top-5. Queries are human
        # authored, so this is not self-referential.
        hits = db.recall(conn, q, limit=5, project_id=f"q:{qa['question_id']}",
                         expand=expand)
        got = [h["id"] for h in hits]
        typ = qa.get("question_type", "?")
        slot = by_type_stats.setdefault(typ, {"r5": 0, "hit1": 0, "n": 0})
        slot["n"] += 1
        total += 1
        window_ids = set()
        for h in hits:
            window_ids |= {w["id"] for w in (h.get("window") or [])}
        covered = gold.intersection(set(got) | window_ids)
        if covered:
            r5 += 1
            slot["r5"] += 1
        if got and got[0] in gold:
            hit1 += 1
            slot["hit1"] += 1
    conn.close()
    return {
        "dataset": "xiaowu0162/longmemeval-cleaned (oracle)",
        "sha256_verified": verify,
        "questions": total,
        "records_ingested": sum(len(t) for _, t in corpus),
        "scope": "per-question haystack (canonical LongMemEval)",
        "expand": expand,
        "R@5": round(r5 / total, 4) if total else 0.0,
        "hit@1": round(hit1 / total, 4) if total else 0.0,
        "by_type": {k: {"R@5": round(v["r5"] / v["n"], 4),
                        "hit@1": round(v["hit1"] / v["n"], 4), "n": v["n"]}
                    for k, v in sorted(by_type_stats.items())},
    }


# --- bilingual golden set (draft) -------------------------------------------

def load_golden(path):
    """Load and validate the golden JSONL. Raises ValueError on schema drift."""
    entries = []
    errors = []
    path = Path(path)
    if not path.exists():
        raise ValueError(f"golden set missing: {path}")
    seen = set()
    with open(path, encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"line {lineno}: {exc}")
                continue
            keys = {"id", "corpus_entry", "query", "relevant_ids", "kind", "draft"}
            if set(entry) != keys:
                errors.append(f"line {lineno}: keys {sorted(entry)}")
                continue
            if entry["id"] in seen:
                errors.append(f"line {lineno}: duplicate id {entry['id']}")
                continue
            if entry["draft"] is not True:
                errors.append(f"line {lineno}: draft must be true")
                continue
            doc = entry["corpus_entry"]
            if not isinstance(doc, dict) or set(doc) != {"id", "text"}:
                errors.append(f"line {lineno}: bad corpus_entry")
                continue
            if not doc["id"] or not doc["text"]:
                errors.append(f"line {lineno}: empty corpus_entry field")
                continue
            if entry["id"] != doc["id"]:
                errors.append(f"line {lineno}: id != corpus_entry.id")
                continue
            if entry["kind"] not in GOLDEN_KINDS:
                errors.append(f"line {lineno}: unknown kind {entry['kind']}")
                continue
            if (not isinstance(entry["relevant_ids"], list)
                    or not entry["relevant_ids"]):
                errors.append(f"line {lineno}: relevant_ids must be non-empty")
                continue
            seen.add(entry["id"])
            entries.append(entry)
    if errors:
        raise ValueError("golden set invalid: " + "; ".join(errors[:10]))
    if len(entries) < 200:
        raise ValueError(f"golden set has {len(entries)} entries, need >= 200")
    ids = {entry["corpus_entry"]["id"] for entry in entries}
    for entry in entries:
        missing = [rid for rid in entry["relevant_ids"] if rid not in ids]
        if missing:
            raise ValueError(f"{entry['id']}: relevant_ids not in corpus {missing}")
    return entries


def run_golden(path, seed, db_path=None):
    entries = load_golden(path)
    docs = {}
    order = []
    for entry in entries:
        doc = entry["corpus_entry"]
        if doc["id"] not in docs:
            docs[doc["id"]] = doc["text"]
            order.append(doc["id"])
    if len(set(docs.values())) != len(docs):
        raise ValueError("golden corpus entries must have unique text")
    path_db = db_path or str(BENCH_DIR / "db" / "golden.db")
    for suffix in ("", "-wal", "-shm"):
        p = Path(path_db + suffix)
        if p.exists():
            p.unlink()
    conn = db.connect(path_db)
    db.init_db(conn, path_db)
    rid_to_doc = {}
    try:
        for doc_id in order:
            rid = db.upsert_record(conn, rtype="FACT", content=docs[doc_id],
                                   source="golden-draft", project_id="golden",
                                   evidence="draft")
            rid_to_doc[rid] = doc_id
        conn.commit()
        engine = []
        for entry in entries:
            hits = db.recall(conn, entry["query"], limit=TOPK,
                             project_id="golden")
            got = [rid_to_doc.get(h["id"]) for h in hits]
            engine.append(metric_row([g for g in got if g], set(entry["relevant_ids"])))
    finally:
        conn.close()
    # Baselines need the full pool as candidates, not the entry's own doc.
    pool = [{"qid": entry["id"], "query": entry["query"],
             "docs": [(doc_id, docs[doc_id]) for doc_id in order],
             "gold": set(entry["relevant_ids"]), "type": entry["kind"]}
            for entry in entries]
    arm_rows = {
        "random (analytic)": random_rows(pool),
        "bm25 (plain)": bm25_rows(pool),
        "fts5 (default)": fts5_rows(pool),
        "recall() full": engine,
    }
    kinds = {}
    for kind in GOLDEN_KINDS:
        idx = [i for i, entry in enumerate(entries) if entry["kind"] == kind]
        kinds[kind] = {name: summarize([rows[i] for i in idx])
                       for name, rows in arm_rows.items()}
    return {
        "status": "draft",
        "note": "draft set, needs human review before it supports any claim",
        "seed": seed,
        "path": str(path),
        "sha256": sha256(path),
        "entries": len(entries),
        "docs": len(order),
        "arms": {name: summarize(rows) for name, rows in arm_rows.items()},
        "by_kind": kinds,
    }


# --- reporting ---------------------------------------------------------------

def print_table(title, header, arm_stats, order=None):
    print(f"\n=== {title} ===")
    for key, value in header:
        print(f"{key}={value}  ", end="")
    print()
    names = order or list(arm_stats)
    print(f"{'arm':<22}{'R@5':>8}{'R@10':>8}{'hit@1':>8}{'n':>7}")
    print("-" * 53)
    for name in names:
        stat = arm_stats[name]
        print(f"{name:<22}{stat['R@5']:>8.4f}{stat['R@10']:>8.4f}"
              f"{stat['hit@1']:>8.4f}{stat['n']:>7}")


def git_commit():
    try:
        proc = subprocess.run(["git", "-C", str(REPO_DIR), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=10)
        return proc.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def engine_sha():
    path = REPO_DIR / "src" / "omp_memory" / "db.py"
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", default="all",
                    choices=["all", "s", "golden", "oracle"],
                    help="which section(s) to run")
    ap.add_argument("--s-data", default=DEFAULT_S_DATA,
                    help="LongMemEval-S file (downloaded when absent)")
    ap.add_argument("--data", default="/tmp/lme_oracle.json",
                    help="LongMemEval oracle file")
    ap.add_argument("--golden", default=str(GOLDEN_PATH))
    ap.add_argument("--limit", type=int, default=500)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--no-verify", action="store_true")
    ap.add_argument("--no-download", action="store_true")
    ap.add_argument("--db", default=None,
                    help="directory for the per-question S stores")
    ap.add_argument("--expand", type=int, default=0,
                    help="window size for the oracle probe")
    args = ap.parse_args()

    timestamp = datetime.now(timezone.utc)
    commands = {
        "longmemeval_s": (f"python3.12 bench/external.py --only s --seed {args.seed} "
                          f"--s-data {args.s_data} --limit {args.limit}"),
        "golden_id_en": (f"python3.12 bench/external.py --only golden "
                         f"--golden {args.golden} --seed {args.seed}"),
        "oracle": (f"python3.12 bench/external.py --only oracle "
                   f"--data {args.data} --limit {args.limit}"),
    }
    results = {}
    errors = {}
    exit_code = 0
    want_s = args.only in ("all", "s")
    want_golden = args.only in ("all", "golden")
    want_oracle = args.only == "oracle"

    if want_golden:
        try:
            golden = run_golden(args.golden, args.seed)
            results["golden_id_en"] = golden
            print_table(
                "golden_id_en (bilingual, DRAFT)",
                [("seed", args.seed), ("sha256", golden["sha256"]),
                 ("entries", golden["entries"]), ("docs", golden["docs"])],
                golden["arms"],
                order=["random (analytic)", "bm25 (plain)", "fts5 (default)",
                       "recall() full"])
            print(f"note: {golden['note']}")
            for kind in GOLDEN_KINDS:
                stat = golden["by_kind"][kind]["recall() full"]
                print(f"  {kind:<14} recall() R@5={stat['R@5']:.4f} "
                      f"R@10={stat['R@10']:.4f} hit@1={stat['hit@1']:.4f} "
                      f"n={stat['n']}")
        except (OSError, ValueError) as exc:
            errors["golden_id_en"] = {"error": f"{type(exc).__name__}: {exc}",
                                      "command": commands["golden_id_en"]}
            exit_code = exit_code or 3

    if want_s:
        try:
            s_result = run_section_s(args.s_data, args.limit,
                                     download=not args.no_download,
                                     verify=not args.no_verify,
                                     db_path=args.db, seed=args.seed)
            results["longmemeval_s"] = s_result
            reasons = ", ".join(f"{k}={v}" for k, v in
                                s_result["excluded_by_reason"].items()) or "none"
            print_table(
                "LongMemEval-S (full haystack)",
                [("seed", args.seed), ("dataset_sha256", s_result["sha256"]),
                 ("questions", s_result["questions_total"]),
                 ("scored", s_result["questions_scored"]),
                 ("excluded", s_result["questions_excluded"])],
                s_result["arms"],
                order=["random (analytic)", "bm25 (plain)", "fts5 (default)",
                       "recall() full"])
            print(f"excluded reasons: {reasons}")
            print(f"candidate pool per question: min={s_result['candidate_pool']['min']} "
                  f"mean={s_result['candidate_pool']['mean']} "
                  f"max={s_result['candidate_pool']['max']}")
        except DatasetBlocked as exc:
            errors["longmemeval_s"] = {"blocked_url": exc.url,
                                       "path": exc.path, "reason": exc.reason,
                                       "command": commands["longmemeval_s"]}
            print(f"\nBLOCKED: LongMemEval-S not available at {exc.url}")
            print(f"reason: {exc.reason}")
            exit_code = exit_code or 2
        except (OSError, ValueError) as exc:
            errors["longmemeval_s"] = {"error": f"{type(exc).__name__}: {exc}",
                                       "command": commands["longmemeval_s"]}
            print(f"\nERROR: LongMemEval-S failed: {type(exc).__name__}: {exc}")
            exit_code = exit_code or 2

    if want_oracle:
        try:
            oracle = evaluate(args.data, args.limit, not args.no_verify,
                              None, expand=args.expand)
            results["longmemeval_oracle"] = oracle
            print("\n=== LongMemEval oracle (legacy probe) ===")
            print(f"seed={args.seed} questions={oracle['questions']} "
                  f"R@5={oracle['R@5']:.4f} hit@1={oracle['hit@1']:.4f}")
        except (OSError, ValueError) as exc:
            errors["longmemeval_oracle"] = {"error": f"{type(exc).__name__}: {exc}",
                                            "command": commands["oracle"]}
            exit_code = exit_code or 4

    manifest = {
        "git_commit": git_commit(),
        "python": sys.version.split()[0],
        "timestamp": timestamp.isoformat(timespec="seconds"),
        "seed": args.seed,
        "python_hash_seed": os.environ.get("PYTHONHASHSEED", "unset"),
        "engine": {"db_py_sha256": engine_sha()},
        "datasets": {
            "longmemeval_s": {
                "url": S_URL,
                "pinned_sha256": S_SHA256,
                "pinned_bytes": S_BYTES,
                "path": str(args.s_data),
                "sha256": results.get("longmemeval_s", {}).get("sha256"),
                "source": results.get("longmemeval_s", {}).get("source"),
                "license": "MIT",
            },
            "golden_id_en": {
                "path": str(args.golden),
                "sha256": results.get("golden_id_en", {}).get("sha256"),
                "entries": results.get("golden_id_en", {}).get("entries"),
                "status": "draft",
                "review_note": ("draft set, needs human review before it "
                                "supports any claim"),
            },
        },
        "baselines": {
            "random (analytic)": (
                "exact expectation over the candidate pool without replacement: "
                "R@k = 1 - C(N-G,k)/C(N,k), hit@1 = G/N; no sampling"),
            "bm25 (plain)": (
                "hand BM25, k1=1.2 b=0.75, [a-z0-9]+ tokens lowercased; "
                "no stemming, no synonyms, no lifecycle"),
            "fts5 (default)": (
                "SQLite FTS5 default unicode61 tokenizer, bm25() ranking, "
                "one temporary table per question"),
            "recall() full": (
                "shipped db.recall(limit=10, project_id=q:<qid>) including "
                "porter FTS, synonyms, PPR, heat and type prior"),
        },
        "commands": commands,
    }
    payload = {"benchmark": "external-memory", "manifest": manifest,
               "results": results, "errors": errors}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / f"external_{timestamp.strftime('%Y%m%dT%H%M%SZ')}.json"
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    print(f"\nresult: {out_path}")
    if errors:
        print("errors: " + json.dumps(errors, sort_keys=True))
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
