"""Trust boundary: an agent cannot raise trust in its own records.

Three escalation paths were reproducible before this contract:
  1. Two `reinforce` calls with different agent-supplied `source` strings
     looked like corroboration and promoted the agent's inference to FACT.
  2. `remember` with verified=True stored a verified record with no evidence.
  3. `remember` with confidence=1.0 bypassed any trust ceiling.

The boundary is: MCP writes are claims (capped confidence, never verified),
only an operator `db.attest()` / `omp-memory attest` produces ATTESTED trust,
and promotion to FACT requires it.
"""
import sqlite3

import pytest

from omp_memory import db
from omp_memory import mcp


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    path = tmp_path / "memory.db"
    monkeypatch.setenv("OMP_MEMORY_DB", str(path))
    c = db.connect(str(path))
    db.init_db(c, str(path))
    yield c
    c.close()


def test_agent_cannot_self_promote_with_fabricated_sources(conn):
    """The defect: source was a free string, so one agent became two sources."""
    mcp.tool_remember({"content": "queues drain at 70 percent", "type": "INFERENCE",
                       "confidence": 0.9})
    rid = conn.execute("SELECT id FROM records").fetchone()[0]
    mcp.tool_reinforce({"id": rid, "signal": "success", "source": "sessA"})
    mcp.tool_reinforce({"id": rid, "signal": "success", "source": "sessB"})
    assert db.get_record(conn, rid)["type"] == "INFERENCE"


def test_agent_source_is_the_server_not_the_argument(conn):
    mcp.tool_remember({"content": "a fact through mcp", "type": "FACT"})
    row = conn.execute("SELECT source FROM records").fetchone()
    assert row["source"].startswith("mcp:")
    assert row["source"] != "agent"


def test_agent_cannot_set_verified(conn):
    out = mcp.tool_remember({"content": "agent verified itself", "type": "RULE",
                             "verified": True, "confidence": 1.0,
                             "evidence": "because I said so"})
    row = conn.execute("SELECT verified, confidence, trust FROM records").fetchone()
    assert row["verified"] == 0
    assert row["confidence"] <= db.CLAIMED_CONFIDENCE_CAP
    assert row["trust"] == "claimed"
    assert "ignored" in out


def test_verified_requires_evidence_at_the_store(conn):
    with pytest.raises(ValueError, match="requires non-empty evidence"):
        db.remember(conn, "FACT", "no evidence here", verified=1)


def test_verified_implies_attested(conn):
    rid = db.remember(conn, "FACT", "operator checked this", verified=1,
                      evidence="confirmed against the runbook")["id"]
    row = db.get_record(conn, rid)
    assert row["trust"] == "attested"
    assert row["verified"] == 1


def test_claimed_write_is_capped_and_attested_is_not(conn):
    claimed = db.remember(conn, "FACT", "agent claim", confidence=1.0,
                          trust=db.TRUST_CLAIMED)["id"]
    assert db.get_record(conn, claimed)["confidence"] == db.CLAIMED_CONFIDENCE_CAP
    attested = db.remember(conn, "FACT", "operator claim", confidence=1.0,
                           trust=db.TRUST_ATTESTED, evidence="operator checked")["id"]
    assert db.get_record(conn, attested)["confidence"] == 1.0


def test_attest_requires_evidence(conn):
    rid = db.remember(conn, "FACT", "needs attestation")["id"]
    with pytest.raises(ValueError, match="requires evidence"):
        db.attest(conn, rid, "")


def test_attest_missing_record_is_not_found(conn):
    with pytest.raises(db.NotFound):
        db.attest(conn, "does-not-exist", "checked")


def test_no_mcp_tool_can_attest():
    """Attestation must need the operator's own shell, not an agent turn."""
    assert "attest" not in {t["name"] for t in mcp.TOOLS}


def test_promotion_is_blocked_and_logged_for_claimed(conn, monkeypatch):
    # Lower the heat gate so the block branch is reached deterministically: a
    # claimed record is capped at 0.65 confidence and rarely heats to 0.80.
    monkeypatch.setattr(db, "PROMOTE_HEAT", 0.10)
    rid = db.remember(conn, "INFERENCE", "unverified guess")["id"]
    db.reinforce(conn, rid, "success", delta=0.1, source="a")
    # Space the repeats: massed success is scaled to near zero and would never
    # reach the promotion heat, so the block path would not run.
    conn.execute("UPDATE reinforcement SET ts=? WHERE record_id=?",
                 ("2020-01-01T00:00:00+00:00", rid))
    conn.commit()
    db.reinforce(conn, rid, "success", delta=0.1, source="b")
    assert db.get_record(conn, rid)["type"] == "INFERENCE"
    n = conn.execute("SELECT count(*) FROM promotion_blocked WHERE record_id=?",
                     (rid,)).fetchone()[0]
    assert n >= 1


def test_migration_v18_to_v19_reconstructs_trust(tmp_path):
    """A verified row with evidence migrates to attested; without, to claimed."""
    path = tmp_path / "old.db"
    conn = db.connect(str(path))
    db.init_db(conn, str(path))
    try:
        conn.execute("ALTER TABLE records DROP COLUMN trust")
    except sqlite3.OperationalError:
        conn.close()
        pytest.skip("SQLite without DROP COLUMN support")
    conn.execute("DELETE FROM schema_version")
    conn.execute("INSERT INTO schema_version(version) VALUES (18)")
    conn.commit()
    # upsert_record does not name the trust column, so it still works while
    # the column is absent, which is exactly the v18 shape being simulated.
    with_evidence = db.upsert_record(conn, "FACT", "verified with evidence")
    no_evidence = db.upsert_record(conn, "FACT", "verified without evidence")
    conn.execute("UPDATE records SET verified=1, evidence='checked' WHERE id=?",
                 (with_evidence,))
    conn.execute("UPDATE records SET verified=1, evidence='' WHERE id=?",
                 (no_evidence,))
    conn.commit()

    db.init_db(conn, str(path))
    assert conn.execute("SELECT version FROM schema_version").fetchone()[0] == db.SCHEMA_VERSION
    assert db.get_record(conn, with_evidence)["trust"] == "attested"
    assert db.get_record(conn, no_evidence)["trust"] == "claimed"
    conn.close()
