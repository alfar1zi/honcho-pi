"""Agent hooks: install/merge/uninstall, push digest, capture on session end."""
import io
import json
import pathlib

import pytest

from omp_memory import capture
from omp_memory import db
from omp_memory import hooks


@pytest.fixture()
def env(tmp_path, monkeypatch):
    cfg = tmp_path / "claude"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("OMP_MEMORY_DB", str(tmp_path / "memory.db"))
    monkeypatch.setenv("OMP_MEMORY_SESSIONS", str(tmp_path / "sessions"))
    return tmp_path


def test_install_is_idempotent_and_uninstall_is_byte_identical(env):
    path = hooks.settings_path()
    path.parent.mkdir(parents=True)
    original = '{\n  "theme": "dark",\n  "hooks": {"Stop": []}\n}\n'
    path.write_text(original)

    first = hooks.install_claude_code()
    assert first["changed"] is True
    second = hooks.install_claude_code()
    assert second["changed"] is False, "second install must be a no-op"

    settings = json.loads(path.read_text())
    assert settings["theme"] == "dark"
    assert set(settings["hooks"]) == {"Stop", "SessionStart", "SessionEnd"}

    hooks.install_claude_code(uninstall=True)
    assert path.read_text() == original, "uninstall restores the exact bytes"


def test_dry_run_writes_nothing(env):
    path = hooks.settings_path()
    report = hooks.install_claude_code(dry_run=True)
    assert report["changed"] is True
    assert "SessionStart" in report["after"]
    assert not path.exists()


def test_session_start_prints_the_digest(env):
    conn = db.connect()
    db.init_db(conn)
    db.remember(conn, "RULE", "always run the test suite before committing",
                verified=1, evidence="team convention", confidence=0.95)
    conn.close()
    out = hooks.session_start({})
    assert "test suite" in out
    assert out.startswith("[memory digest")


def test_session_end_captures_from_a_claude_transcript(env):
    transcript = env / "abc-123.jsonl"
    transcript.write_text("\n".join(json.dumps(e) for e in [
        {"type": "user", "message": {"role": "user",
                                     "content": "we decided to use uv not pip"}},
        {"type": "assistant", "message": {"role": "assistant", "content": [
            {"type": "text", "text": "Understood."}]}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "content": "42 passed in 1.20s"}]}},
    ]) + "\n")
    report = hooks.session_end({"transcript_path": str(transcript),
                                "session_id": "abc-123"})
    assert report.get("written", 0) >= 1
    conn = db.connect()
    try:
        n = conn.execute("SELECT count(*) FROM records").fetchone()[0]
        kinds = [r[0] for r in conn.execute("SELECT kind FROM outcome_events")]
    finally:
        conn.close()
    assert n >= 1
    assert "test_pass" in kinds


def test_session_end_without_a_transcript_is_skipped(env):
    assert hooks.session_end({}).get("skipped")
    assert hooks.session_end({"transcript_path": "/nope/none.jsonl"}).get("skipped")


def test_tolerant_reader_maps_foreign_entries(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_text("\n".join(json.dumps(e) for e in [
        {"type": "user", "message": {"role": "user", "content": "hello"}},
        {"type": "user", "message": {"role": "user", "content": [
            {"type": "tool_result", "content": "FAILED test_x"}]}},
        {"type": "summary", "summary": "ignored"},
    ]))
    entries = capture._read_entries(path)
    assert entries[0]["type"] == "message"
    assert entries[0]["message"]["role"] == "user"
    assert entries[1]["message"]["role"] == "toolResult"
    # An unknown line is left alone, which means the parser ignores it.
    assert entries[2]["type"] == "summary"


def test_read_payload_tolerates_garbage():
    assert hooks.read_payload(io.StringIO("")) == {}
    assert hooks.read_payload(io.StringIO("not json")) == {}
    assert hooks.read_payload(io.StringIO('{"a": 1}')) == {"a": 1}


# --- extension linker -------------------------------------------------------
# omp loads extensions from <profile>/agent/extensions and follows symlinks
# (verified against the host: it loaded the target and reported the repo path).
# The real files live in this repo, so the profile holds links.

def _run_linker(dest, *args):
    import subprocess
    root = pathlib.Path(__file__).resolve().parent.parent
    env = {"OMP_EXT_DIR": str(dest), "PATH": "/usr/bin:/bin"}
    return subprocess.run(
        ["sh", str(root / "bin" / "link-extensions.sh"), *args],
        capture_output=True, text=True, env=env)


def test_linker_creates_links_into_the_profile(tmp_path):
    dest = tmp_path / "extensions"
    result = _run_linker(dest)
    assert result.returncode == 0, result.stderr
    links = sorted(p.name for p in dest.iterdir())
    assert "omp-handoff.ts" in links and "omp-auto-recall.ts" in links
    for name in links:
        target = dest / name
        assert target.is_symlink(), f"{name} must be a symlink"
        assert target.resolve().is_file(), f"{name} must resolve to a real file"
        assert "honcho-pi" in str(target.resolve()), "must point into the repo"


def test_linker_is_idempotent(tmp_path):
    dest = tmp_path / "extensions"
    assert _run_linker(dest).returncode == 0
    second = _run_linker(dest)
    assert second.returncode == 0
    assert second.stdout.count("ok") >= 2


def test_linker_refuses_to_clobber_a_real_file(tmp_path):
    dest = tmp_path / "extensions"
    dest.mkdir(parents=True)
    real = dest / "omp-handoff.ts"
    real.write_text("// local edit, not a symlink\n")
    result = _run_linker(dest)
    assert result.returncode == 1
    assert "REFUSED" in result.stderr
    assert not real.is_symlink()
    assert real.read_text() == "// local edit, not a symlink\n"


def test_linker_force_replaces_and_backs_up(tmp_path):
    dest = tmp_path / "extensions"
    dest.mkdir(parents=True)
    real = dest / "omp-handoff.ts"
    real.write_text("// local edit\n")
    result = _run_linker(dest, "--force")
    assert result.returncode == 0
    assert real.is_symlink()
    backups = list(dest.glob("omp-handoff.ts.bak.*"))
    assert backups, "the replaced file must be kept"
    assert backups[0].read_text() == "// local edit\n"
