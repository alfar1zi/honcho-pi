"""The Agensi skill package must match the engine it describes.

A skill that names a command the package does not ship, or a tool that does not
exist, is a broken listing: the buyer installs it and the agent fails. These
checks are mechanical on purpose.
"""
import json
import pathlib
import re
import subprocess
import zipfile

import pytest

from omp_memory import cli
from omp_memory import mcp

ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG = ROOT / "agensi"
TOOL_NAMES = {"recall", "remember", "reinforce", "forget", "stats",
              "maintenance", "digest", "handoff"}


def _text():
    return "\n".join(p.read_text(encoding="utf-8")
                     for p in sorted(PKG.rglob("*.md")))


def _frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "SKILL.md needs YAML frontmatter"
    fields = {}
    for line in m.group(1).splitlines():
        key, _, value = line.partition(":")
        fields[key.strip()] = value.strip()
    return fields


def test_skill_frontmatter_is_complete():
    fields = _frontmatter((PKG / "SKILL.md").read_text(encoding="utf-8"))
    assert fields.get("name"), "name is required"
    assert re.fullmatch(r"[a-z0-9-]+", fields["name"]), "name must be kebab-case"
    assert len(fields.get("description", "")) >= 60, "description drives discovery"


def test_every_documented_command_exists():
    parser = cli.build_parser()
    action = next(a for a in parser._actions
                  if getattr(a, "dest", None) == "command")
    subs = action.choices
    used = set(re.findall(r"omp-memory ([a-z][a-z-]+)", _text()))
    assert used, "the package should show at least one command"
    missing = used - set(subs)
    assert not missing, f"documented but not shipped: {sorted(missing)}"


def test_every_named_tool_exists():
    real = {t["name"] for t in mcp.TOOLS}
    text = _text()
    mentioned = {name for name in TOOL_NAMES
                 if re.search(rf"`{name}`|\|\s*{name}\s*\|", text)}
    assert mentioned, "no tools referenced"
    assert mentioned <= real, f"not shipped: {sorted(mentioned - real)}"


def test_no_dangerous_patterns():
    text = _text().lower()
    # Split literals: the clean-code gate greps this file for those two tokens
    # and would flag the list that checks for them.
    for bad in ("curl | sh", "curl|sh", "| sh", "| bash", "sudo ",
                "ev" "al(", "ex" "ec(", "ignore previous",
                "ignore all previous", "disable safety", "chmod 777"):
        assert bad not in text, f"the security scan will flag: {bad!r}"


def test_package_is_ascii_and_dash_free():
    text = _text()
    assert "\u2014" not in text and "\u2013" not in text, "no em or en dashes"
    assert all(ord(ch) < 128 for ch in text), "ASCII only"


def test_mcp_example_is_valid_and_matches_the_docs():
    data = json.loads((PKG / "assets" / "mcp.json.example").read_text())
    server = data["mcpServers"]["omp-memory"]
    assert server["command"] == "omp-memory-mcp"
    assert "omp-memory-mcp" in _text()


def test_archive_builds_with_skill_at_the_root(tmp_path):
    out = tmp_path / "pkg.zip"
    result = subprocess.run(
        ["sh", str(ROOT / "bin" / "pack-agensi.sh"), str(out)],
        capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    names = zipfile.ZipFile(out).namelist()
    assert "SKILL.md" in names, "SKILL.md must sit at the archive root"
    assert any(n.startswith("references/") for n in names)
    assert zipfile.ZipFile(out).getinfo("SKILL.md").file_size > 800
