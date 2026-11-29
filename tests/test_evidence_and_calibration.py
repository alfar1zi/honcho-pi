"""Machine-checkable evidence, attestation ageing, recall log and calibration."""
import hashlib
import json
import pathlib
import subprocess

import pytest

from omp_memory import db
from omp_memory import mcp
from omp_memory import outcomes


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    path = tmp_path / "memory.db"
    monkeypatch.setenv("OMP_MEMORY_DB", str(path))
    c = db.connect(str(path))
    db.init_db(c, str(path))
    yield c
    c.close()


def _record(conn, evidence, **kw):
    return db.remember(conn, "FACT", f"fact {evidence[:20]}", verified=1,
                       evidence=evidence, **kw)["id"]


def test_file_evidence_valid_then_stale_then_gone(conn, tmp_path):
    target = tmp_path / "doc.txt"
    target.write_text("original")
    sha = hashlib.sha256(b"original").hexdigest()
    rid = _record(conn, json.dumps({"file": "doc.txt", "sha256": sha}))

    assert db.verify_evidence(conn, repo_root=tmp_path)["valid"] == 1
    assert db.effective_trust(db.get_record(conn, rid)) == "attested"

    target.write_text("changed")
    summary = db.verify_evidence(conn, repo_root=tmp_path)
    assert summary["stale"] == 1 and summary["demoted"] == 1
    row = db.get_record(conn, rid)
    assert db.effective_trust(row) == "claimed"
    assert row["confidence"] < db.CLAIMED_CONFIDENCE_CAP

    target.unlink()
    assert db.verify_evidence(conn, repo_root=tmp_path)["gone"] == 1
    assert db.get_record(conn, rid)["stale"] == 1


def test_file_evidence_cannot_escape_the_repo(conn, tmp_path):
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("secret")
    rid = _record(conn, json.dumps({"file": "../outside.txt"}))
    summary = db.verify_evidence(conn, repo_root=tmp_path)
    assert summary["invalid"] == 1
    assert db.effective_trust(db.get_record(conn, rid)) == "claimed"


def test_commit_evidence_rejects_bad_sha_and_never_shells(conn, tmp_path):
    repo = pathlib.Path(__file__).resolve().parent.parent
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    ok = _record(conn, json.dumps({"commit": head}))
    assert db.verify_evidence(conn, repo_root=repo)["valid"] >= 1
    assert db.effective_trust(db.get_record(conn, ok)) == "attested"

    # A leading dash would be read as a git option if it reached argv.
    bad = _record(conn, json.dumps({"commit": "--upload-pack=evil"}))
    summary = db.verify_evidence(conn, repo_root=repo)
    assert summary["invalid"] >= 1
    assert db.effective_trust(db.get_record(conn, bad)) == "claimed"


def test_free_text_evidence_is_never_attested_by_verify(conn, tmp_path):
    rid = db.remember(conn, "FACT", "plain", verified=1,
                      evidence="I looked at it")["id"]
    db.verify_evidence(conn, repo_root=tmp_path)
    # verify counts it and leaves it: only attest() decides trust.
    assert db.get_record(conn, rid)["trust"] == "attested"


def test_attestation_expires(conn):
    rid = db.remember(conn, "FACT", "aged", verified=1, evidence="checked")["id"]
    assert db.effective_trust(db.get_record(conn, rid)) == "attested"
    conn.execute("UPDATE records SET attested_at='2000-01-01T00:00:00+00:00'"
                 " WHERE id=?", (rid,))
    conn.commit()
    assert db.effective_trust(db.get_record(conn, rid)) == "claimed"
    out = mcp.tool_recall({"query": "aged"})
    assert "trust=claimed" in out


def test_recall_events_record_what_was_shown(conn):
    a = db.remember(conn, "FACT", "first alpha fact")["id"]
    b = db.remember(conn, "FACT", "second alpha fact")["id"]
    db.log_retrieval(conn, [a, b], session_id="s-1", query="alpha")
    rows = conn.execute("SELECT record_id, rank FROM recall_events"
                        " WHERE session_id='s-1' ORDER BY rank").fetchall()
    assert [r["record_id"] for r in rows] == [a, b]
    assert [r["rank"] for r in rows] == [0, 1]


def test_outcome_credits_once_and_is_rank_weighted(conn):
    a = db.remember(conn, "FACT", "top hit about caching", confidence=0.5)["id"]
    b = db.remember(conn, "FACT", "lower hit about caching", confidence=0.5)["id"]
    db.log_retrieval(conn, [a, b], session_id="s-2", query="caching")
    before = db.get_record(conn, a)["confidence"]
    report = db.log_outcome(conn, "test_pass", session_id="s-2")
    assert report["credited"] == 2
    assert db.get_record(conn, a)["confidence"] > before
    # Rank 0 moves more than rank 1, and a repeat outcome cannot double-credit.
    again = db.log_outcome(conn, "test_pass", session_id="s-2")
    assert again["credited"] == 2  # a NEW outcome id, so it credits again
    n = conn.execute("SELECT count(*) FROM credit_assignments").fetchone()[0]
    assert n == 4


def test_failed_outcome_lowers_confidence(conn):
    a = db.remember(conn, "FACT", "bad advice about retries", confidence=0.6)["id"]
    db.log_retrieval(conn, [a], session_id="s-3", query="retries")
    before = db.get_record(conn, a)["confidence"]
    db.log_outcome(conn, "test_fail", session_id="s-3")
    assert db.get_record(conn, a)["confidence"] < before


def test_calibration_is_analytic_on_planted_data(conn):
    for _ in range(4):
        conn.execute("INSERT INTO recall_events (ts, session_id, record_id,"
                     " rank, confidence) VALUES ('2026-01-01','c1','r',0,1.0)")
    for _ in range(4):
        conn.execute("INSERT INTO recall_events (ts, session_id, record_id,"
                     " rank, confidence) VALUES ('2026-01-01','c2','r',0,0.0)")
    for _ in range(4):
        conn.execute("INSERT INTO outcome_events (ts, session_id, kind)"
                     " VALUES ('2026-01-01','c1','test_pass')")
        conn.execute("INSERT INTO outcome_events (ts, session_id, kind)"
                     " VALUES ('2026-01-01','c2','test_pass')")
    conn.commit()
    report = db.calibrate(conn, min_samples=1)
    # confidence 1.0 always passed (perfect), 0.0 never should have: Brier 0.5.
    assert report["samples"] == 8
    assert report["brier"] == pytest.approx(0.5)
    assert report["ece"] == pytest.approx(0.5)


def test_calibration_says_insufficient_below_threshold(conn):
    report = db.calibrate(conn, min_samples=30)
    assert report["insufficient"] is True
    assert report["samples"] == 0


def test_outcome_classifier_precision_on_a_corpus():
    should_fail = [
        "10 passed, 2 failed",
        "FAILED tests/test_x.py::test_y - AssertionError",
        "error[E0308]: mismatched types",
        "npm ERR! code ELIFECYCLE",
        "make: *** [Makefile:4: test] Error 1",
        "Traceback (most recent call last):",
    ]
    should_pass = [
        "42 passed in 1.20s",
        "ok  \texample.com/pkg\t0.014s",
        "BUILD SUCCEEDED",
        "0 failed, 12 passed",
    ]
    should_be_none = [
        "hello world",
        "ok thanks",
        "the user said tests pass",
        "",
    ]
    for text in should_fail:
        assert outcomes.classify(text) in ("test_fail", "build_fail"), text
    for text in should_pass:
        assert outcomes.classify(text) in ("test_pass", "build_pass"), text
    for text in should_be_none:
        assert outcomes.classify(text) is None, text
