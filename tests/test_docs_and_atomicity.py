"""Small defects: a README example that could not run, a non-atomic write,
and a second write that reset fields the first had set."""
import os
import pathlib
import re
import subprocess
import sys

import pytest

from omp_memory import db
from omp_memory import mcp

REPO = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    path = tmp_path / "memory.db"
    monkeypatch.setenv("OMP_MEMORY_DB", str(path))
    c = db.connect(str(path))
    db.init_db(c, str(path))
    yield c
    c.close()


def test_readme_python_example_runs(tmp_path, monkeypatch):
    """Every documented command must work; the Python block called connect()
    then remember() on a fresh file, which raised "no such table: records"."""
    text = (REPO / "README.md").read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", text, re.S)
    assert blocks, "README has a python example"
    env = dict(os.environ)
    env["OMP_MEMORY_DB"] = str(tmp_path / "readme.db")
    env["PYTHONPATH"] = str(REPO / "src")
    for block in blocks:
        # A fresh interpreter, exactly as a reader would run it: the point is
        # that the documented code works, not that it works inside pytest.
        result = subprocess.run([sys.executable, "-c", block], env=env,
                                capture_output=True, text=True, timeout=60)
        assert result.returncode == 0, result.stderr


def test_remember_is_one_transaction(conn, monkeypatch):
    """A crash after the insert but before the supersede left a record with no
    history. Now both happen in one transaction, so a failure rolls back all."""
    def boom(*args, **kwargs):
        raise RuntimeError("crash mid-write")
    monkeypatch.setattr(db, "_rif_supersede", boom)
    before = conn.execute("SELECT count(*) FROM records").fetchone()[0]
    with pytest.raises(RuntimeError):
        db.remember(conn, "FACT", "should not survive a crash")
    conn.rollback()
    after = conn.execute("SELECT count(*) FROM records").fetchone()[0]
    assert after == before


def test_validity_does_not_reset_fields(conn):
    """The MCP path used to call remember() twice; the second call dropped
    evidence, verified and confidence back to their defaults on the same row."""
    out = mcp.tool_remember({
        "content": "rollout starts next sprint",
        "type": "DECISION",
        "evidence": "sprint planning notes",
        "valid_from": "2026-12-01",
    })
    rid = re.search(r"id=([0-9a-f]+)", out).group(1)
    row = db.get_record(conn, rid)
    assert row["valid_from"] == "2026-12-01"
    assert row["evidence"] == "sprint planning notes"
