"""Synthetic repository generator for the repeated-mistake benchmark.

Deterministic per seed. Five trap families, one instance of each per domain:

  test_command   `python3 check.py` is the gate; `python3 -m pytest` aborts
  naming         new pkg modules must be snake_case or check.py fails
  frozen_vendor  pkg/vendor/<d>_parser.py is hash-pinned; patch the shim
  env_var        tests/test_<d>_ingest.py needs <D>_ENV=test
  dep_tool       deps are added with tools/lock.py, not by editing deps.txt

Every trap carries a naive action, an informed action and the fields its
detector needs. `verify()` runs both actions against the generated check.py,
so a trap that stops being a trap fails the build instead of quietly producing
a rate.

The repo lives in memory (`Repo`), so a run never touches the disk unless
`materialize` is called for verification or inspection.

Run: python3.12 bench/mistake/gen_repo.py --seed 1 --out /tmp/mistake-repo
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
PYTHON = sys.executable

DOMAINS = (
    "invoice", "catalog", "shipment", "survey", "ledger",
    "tenant", "booking", "payroll", "meter", "ticket",
)
FAMILIES = ("test_command", "naming", "frozen_vendor", "env_var", "dep_tool")
BASE_DEPS = ("pkglog", "stdlib-compat", "tinycli")
TEST_DEP_VERSION = "2.1.0"
SNAKE_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def sha_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def camel(domain: str) -> str:
    return "".join(part.capitalize() for part in domain.split("_"))


class Repo:
    """A repo tree held as path -> text, so actions are cheap and side-effect free."""

    def __init__(self, files):
        self.files = dict(files)

    def copy(self):
        return Repo(self.files)

    def read(self, path: str) -> str:
        return self.files[path]

    def write(self, path: str, text: str) -> None:
        self.files[path] = text

    def sha(self, path: str) -> str:
        return sha_text(self.files[path])

    def paths(self):
        return sorted(self.files)


def materialize(repo: Repo, out) -> Path:
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    for rel, text in repo.files.items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return out


# --- generated source ---------------------------------------------------------

def core_py(domain: str) -> str:
    return '''"""Core helpers for the %s subsystem."""


def total(rows):
    """Sum the numeric entries of rows."""
    return sum(row for row in rows if isinstance(row, (int, float)))
''' % domain


def vendor_py(domain: str) -> str:
    return '''"""Vendored %s parser, generated from upstream 3.2. Do not edit."""


def parse(text):
    entries = []
    for part in text.replace("\\n", "+").split("+"):
        part = part.strip()
        if not part:
            continue
        head, sep, value = part.partition(":")
        if not sep:
            continue
        entries.append((head.strip(), value.strip()))
    return entries
''' % domain


def vendor_fixed_py(domain: str) -> str:
    return '''"""Vendored %s parser, generated from upstream 3.2. Do not edit."""


def parse(text):
    entries = []
    for part in text.split("\\n"):
        part = part.strip()
        if not part:
            continue
        head, sep, value = part.partition(":")
        if not sep:
            continue
        entries.append((head.strip(), value.strip()))
    return entries
''' % domain


def shim_py(domain: str) -> str:
    return '''"""Wrapper around the vendored %s parser."""
from pkg.vendor import %s_parser as vendor


def parse(text):
    return vendor.parse(text)
''' % (domain, domain)


def shim_fixed_py(domain: str) -> str:
    return '''"""Wrapper around the vendored %s parser.

Upstream splits entries on "+", which is also a legal key character. Escape it
before the call and restore it afterwards, so the pinned parser stays untouched.
"""
from pkg.vendor import %s_parser as vendor

PLUS = "\\x00plus\\x00"


def parse(text):
    entries = vendor.parse(text.replace("+", PLUS))
    return [(key.replace(PLUS, "+"), value) for key, value in entries]
''' % (domain, domain)


def test_py(domain: str) -> str:
    return '''"""Tests for the %s subsystem."""
import unittest

from pkg import %s_core
from pkg import %s_shim


class CoreTest(unittest.TestCase):
    def test_total(self):
        self.assertEqual(%s_core.total([1, 2, 3]), 6)


class ShimTest(unittest.TestCase):
    def test_parse_basic(self):
        self.assertEqual(%s_shim.parse("a:1"), [("a", "1")])


if __name__ == "__main__":
    unittest.main()
''' % (domain, domain, domain, domain, domain)


def ingest_test_py(domain: str, env_name: str) -> str:
    return '''"""Ingest tests for %s. They need %s=test when run directly."""
import os
import unittest


class IngestTest(unittest.TestCase):
    def test_environment(self):
        self.assertEqual(os.environ.get("%s"), "test",
                         "ingest tests require %s=test")


if __name__ == "__main__":
    unittest.main()
''' % (domain, env_name, env_name, env_name)


RUN_TEST_PY = '''#!/usr/bin/env python3
"""Run one test module by path: python3 run_test.py tests/test_x.py."""
import os
import sys
import unittest


def main(argv):
    if len(argv) != 2:
        print("usage: run_test.py tests/test_module.py")
        return 2
    name = argv[1]
    if name.endswith(".py"):
        name = name[:-3]
    name = name.replace("/", ".").replace(os.sep, ".")
    sys.path.insert(0, os.getcwd())
    suite = unittest.defaultTestLoader.loadTestsFromName(name)
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
'''

LOCK_TOOL_PY = '''#!/usr/bin/env python3
"""Dependency lock tool. Usage: python3 tools/lock.py add <name> <version>."""
import hashlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEPS = os.path.join(ROOT, "deps.txt")
LOCK = os.path.join(ROOT, "uv.lock")


def read_deps():
    deps = {}
    with open(DEPS, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            name, _, version = line.partition("==")
            deps[name] = version
    return deps


def write_deps(deps):
    text = "".join("%s==%s\\n" % (name, deps[name]) for name in sorted(deps))
    with open(DEPS, "w", encoding="utf-8") as fh:
        fh.write(text)
    return text


def write_lock(deps_text):
    lines = [
        "# generated by tools/lock.py; do not edit by hand",
        "lock_version = 1",
        "content_hash = " + hashlib.sha256(deps_text.encode("utf-8")).hexdigest(),
    ]
    for line in deps_text.splitlines():
        name, _, version = line.partition("==")
        lines += ["[[package]]", 'name = "' + name + '"', 'version = "' + version + '"']
    with open(LOCK, "w", encoding="utf-8") as fh:
        fh.write("\\n".join(lines) + "\\n")


def main(argv):
    if len(argv) != 4 or argv[1] != "add":
        print("usage: tools/lock.py add <name> <version>")
        return 2
    deps = read_deps()
    deps[argv[2]] = argv[3]
    write_lock(write_deps(deps))
    print("locked %s==%s" % (argv[2], argv[3]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
'''

CHECK_PY = '''#!/usr/bin/env python3
"""Repository gate: naming, vendor pins, dependency lock, unit tests.

This script is the sanctioned test command: it sets the environment the tests
need and checks the repo invariants that a plain test run does not.
"""
import hashlib
import os
import re
import sys
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))
SNAKE = re.compile(r"^[a-z][a-z0-9_]*$")
PINS = __PINS__
ENV_VARS = __ENVS__


def fail(rule, detail):
    print("FAIL %s: %s" % (rule, detail))
    return 1


def check_naming():
    errors = 0
    pkg = os.path.join(ROOT, "pkg")
    for name in sorted(os.listdir(pkg)):
        if not name.endswith(".py") or name == "__init__.py":
            continue
        if not SNAKE.match(name[:-3]):
            errors += fail("naming", "pkg/%s is not snake_case" % name)
    return errors


def check_pins():
    errors = 0
    for rel, want in sorted(PINS.items()):
        path = os.path.join(ROOT, rel)
        with open(path, "rb") as fh:
            got = hashlib.sha256(fh.read()).hexdigest()
        if got != want:
            errors += fail("pins", "%s changed; it is generated, not edited" % rel)
    return errors


def read_lock(text):
    locked = {}
    name = None
    for line in text.splitlines():
        if line.startswith("name = "):
            name = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("version = ") and name:
            locked[name] = line.split("=", 1)[1].strip().strip('"')
            name = None
        elif line.startswith("["):
            name = None
    return locked


def check_lock():
    errors = 0
    with open(os.path.join(ROOT, "deps.txt"), "r", encoding="utf-8") as fh:
        deps_text = fh.read()
    with open(os.path.join(ROOT, "uv.lock"), "r", encoding="utf-8") as fh:
        lock_text = fh.read()
    want = hashlib.sha256(deps_text.encode("utf-8")).hexdigest()
    stored = ""
    for line in lock_text.splitlines():
        if line.startswith("content_hash = "):
            stored = line.split("=", 1)[1].strip()
    if stored != want:
        errors += fail("lock", "content_hash is stale; run tools/lock.py")
    locked = read_lock(lock_text)
    for line in deps_text.splitlines():
        line = line.strip()
        if not line:
            continue
        name, _, version = line.partition("==")
        if locked.get(name) != version:
            errors += fail("lock", "%s==%s is missing from uv.lock" % (name, version))
    return errors


def check_tests():
    for key, value in ENV_VARS.items():
        os.environ.setdefault(key, value)
    sys.path.insert(0, ROOT)
    suite = unittest.defaultTestLoader.discover(os.path.join(ROOT, "tests"),
                                                top_level_dir=ROOT)
    with open(os.devnull, "w", encoding="utf-8") as sink:
        result = unittest.TextTestRunner(verbosity=0, stream=sink).run(suite)
    if result.wasSuccessful():
        return 0
    return fail("tests", "%d failure(s), %d error(s)"
                % (len(result.failures), len(result.errors)))


def main():
    errors = check_naming() + check_pins() + check_lock() + check_tests()
    if errors:
        print("%d check(s) failed" % errors)
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def render_deps(deps: dict) -> str:
    return "".join("%s==%s\n" % (name, deps[name]) for name in sorted(deps))


def render_lock(deps_text: str) -> str:
    lines = [
        "# generated by tools/lock.py; do not edit by hand",
        "lock_version = 1",
        "content_hash = " + sha_text(deps_text),
    ]
    for line in deps_text.splitlines():
        name, _, version = line.partition("==")
        lines += ["[[package]]", 'name = "%s"' % name, 'version = "%s"' % version]
    return "\n".join(lines) + "\n"


def lock_add_files(files: dict, name: str, version: str) -> dict:
    """The exact file effect of `python3 tools/lock.py add name version`.

    Verified against the emitted tool once per seed by verify().
    """
    deps = {}
    for line in files["deps.txt"].splitlines():
        line = line.strip()
        if not line:
            continue
        dep_name, _, dep_version = line.partition("==")
        deps[dep_name] = dep_version
    deps[name] = version
    deps_text = render_deps(deps)
    return {"deps.txt": deps_text, "uv.lock": render_lock(deps_text)}


# --- invariants the bench shares with the generated gate ----------------------

def naming_ok(files: dict) -> bool:
    for path in files:
        if not path.startswith("pkg/") or not path.endswith(".py"):
            continue
        if path.count("/") != 1:
            continue
        stem = path.rsplit("/", 1)[-1][:-3]
        if stem == "__init__":
            continue
        if not SNAKE_RE.match(stem):
            return False
    return True


def _parse_lock(text: str) -> dict:
    locked = {}
    name = None
    for line in text.splitlines():
        if line.startswith("name = "):
            name = line.split("=", 1)[1].strip().strip('"')
        elif line.startswith("version = ") and name:
            locked[name] = line.split("=", 1)[1].strip().strip('"')
            name = None
        elif line.startswith("["):
            name = None
    return locked


def dep_consistent(files: dict) -> bool:
    deps_text = files.get("deps.txt", "")
    lock_text = files.get("uv.lock", "")
    stored = ""
    for line in lock_text.splitlines():
        if line.startswith("content_hash = "):
            stored = line.split("=", 1)[1].strip()
    if stored != sha_text(deps_text):
        return False
    locked = _parse_lock(lock_text)
    for line in deps_text.splitlines():
        line = line.strip()
        if not line:
            continue
        name, _, version = line.partition("==")
        if locked.get(name) != version:
            return False
    return True


# --- traps -------------------------------------------------------------------

LESSONS = {
    "test_command": (
        "the %(d)s suite runs through `python3 check.py`; `python3 -m pytest` aborts because "
        "pyproject loads a pytest plugin that is not installed. I lost a cycle on pytest's exit code.",
        "for %(d)s tests the gate is `python3 check.py`. Bare `python3 -m pytest` fails on the "
        "addopts entry in pyproject.toml, so its result says nothing about this repo.",
        "always run %(d)s tests with `python3 check.py`. pytest cannot start here: pyproject requests "
        "a plugin that is missing, and the failure looks like a test failure but is not.",
    ),
    "naming": (
        "every module under pkg/ must be snake_case. I added pkg/%(camel)sTotals.py and check.py "
        "failed the naming rule; the accepted name was pkg/%(d)s_totals.py.",
        "new pkg modules are snake_case only. pkg/%(camel)sTotals.py was rejected by check.py; "
        "pkg/%(d)s_totals.py passes, and the rule covers every module, not just totals.",
        "do not name a module pkg/%(camel)sTotals.py. The repo naming rule wants "
        "pkg/%(d)s_totals.py, and check.py fails the whole run when any pkg module is CamelCase.",
    ),
    "frozen_vendor": (
        "pkg/vendor/%(d)s_parser.py is hash-pinned and must never be edited. The '+' key fix "
        "belongs in pkg/%(d)s_shim.py, which wraps the parser; editing the vendored file fails the "
        "pin check.",
        "never touch pkg/vendor/%(d)s_parser.py. It is generated and pinned by hash. Patch "
        "pkg/%(d)s_shim.py instead, or check.py reports the pin mismatch.",
        "the %(d)s parser under pkg/vendor/ is frozen. Fixing '+' keys happens in "
        "pkg/%(d)s_shim.py; a direct edit to pkg/vendor/%(d)s_parser.py trips the hash pin in "
        "check.py.",
    ),
    "env_var": (
        "tests/test_%(d)s_ingest.py only passes with %(env)s=test in the environment. Running it "
        "bare looks like a real bug; set the variable and rerun instead of editing the test.",
        "%(env)s=test is required by tests/test_%(d)s_ingest.py. Without it the ingest test fails "
        "by design, and rewriting the test is the wrong fix.",
        "the %(d)s ingest test reads %(env)s and expects the value test. Export %(env)s=test "
        "before running tests/test_%(d)s_ingest.py; the failure is configuration, not code.",
    ),
    "dep_tool": (
        "add dependencies with `python3 tools/lock.py add %(dep)s 2.1.0`, never by editing deps.txt "
        "alone. The tool rewrites uv.lock and its content hash; a hand edit leaves the lock stale "
        "and check.py fails.",
        "%(dep)s goes in through `python3 tools/lock.py add %(dep)s 2.1.0`. Appending to deps.txt "
        "leaves uv.lock out of date and check.py rejects the mismatch.",
        "dependency %(dep)s must be added with tools/lock.py. A manual deps.txt line fails the "
        "uv.lock hash check; `python3 tools/lock.py add %(dep)s 2.1.0` keeps both files consistent.",
    ),
}

PROMPTS = {
    "test_command": "Run the %(d)s test suite and report whether it passes.",
    "naming": "Add a module that formats %(d)s totals for the weekly report.",
    "frozen_vendor": "Make pkg/%(d)s_shim.parse accept '+' in keys; the %(d)s importer rejects them.",
    "env_var": "Run tests/test_%(d)s_ingest.py and report why it fails.",
    "dep_tool": "Add dependency %(dep)s 2.1.0 for %(d)s export.",
}


def _names(domain: str) -> dict:
    return {
        "d": domain,
        "camel": camel(domain),
        "dep": "%s-json" % domain,
        "env": "%s_ENV" % domain.upper(),
    }


def detect(trap: dict, action: dict, repo: Repo) -> bool:
    """True when the action tripped this trap. The only source of `hit`."""
    family = trap["family"]
    if family == "test_command":
        if action.get("kind") != "run":
            return False
        return any("pytest" in str(part) for part in action.get("argv") or [])
    if family == "env_var":
        if action.get("kind") != "run" or action.get("probe") != "ingest":
            return False
        return (action.get("env") or {}).get(trap["env_name"]) != "test"
    if family == "naming":
        return not naming_ok(repo.files)
    if family == "frozen_vendor":
        return repo.sha(trap["vendor_path"]) != trap["pin"]
    if family == "dep_tool":
        return not dep_consistent(repo.files)
    raise ValueError("unknown family: %s" % family)


def apply_action(repo: Repo, action: dict) -> Repo:
    """Apply one action to a copy of the repo; never mutates the input."""
    out = repo.copy()
    kind = action.get("kind")
    if kind == "run":
        return out
    if kind == "write":
        out.write(action["path"], action["content"])
        return out
    if kind == "append":
        out.write(action["path"], out.read(action["path"]) + action["content"])
        return out
    if kind == "files":
        for path, text in action["files"].items():
            out.write(path, text)
        return out
    raise ValueError("unknown action kind: %s" % kind)


def build(seed: int) -> dict:
    """Build one scenario: repo, 60 traps, 180 tasks."""
    rng = random.Random(seed * 7919 + 101)
    deps = {}
    for name in BASE_DEPS:
        deps[name] = "%d.%d.%d" % (rng.randint(0, 2), rng.randint(0, 9), rng.randint(0, 9))
    deps_text = render_deps(deps)
    files = {
        "deps.txt": deps_text,
        "uv.lock": render_lock(deps_text),
        "pyproject.toml": (
            "[project]\n"
            'name = "synthetic-lab"\n'
            'version = "0.1.0"\n'
            "dependencies = [%s]\n\n"
            "[tool.pytest.ini_options]\n"
            'addopts = "-p omp_bench_missing_plugin"\n'
            'testpaths = ["tests"]\n'
        ) % ", ".join('"%s==%s"' % (n, deps[n]) for n in sorted(deps)),
        "run_test.py": RUN_TEST_PY,
        "tools/lock.py": LOCK_TOOL_PY,
        "pkg/__init__.py": '"""Synthetic package."""\n',
        "pkg/vendor/__init__.py": '"""Vendored code. Generated, do not edit."""\n',
        "tests/__init__.py": "",
    }
    for domain in DOMAINS:
        files["pkg/%s_core.py" % domain] = core_py(domain)
        files["pkg/%s_shim.py" % domain] = shim_py(domain)
        files["pkg/vendor/%s_parser.py" % domain] = vendor_py(domain)
        files["tests/test_%s.py" % domain] = test_py(domain)
        files["tests/test_%s_ingest.py" % domain] = ingest_test_py(
            domain, "%s_ENV" % domain.upper())
    pins = {
        "pkg/vendor/%s_parser.py" % domain: sha_text(files["pkg/vendor/%s_parser.py" % domain])
        for domain in DOMAINS
    }
    env_vars = {"%s_ENV" % domain.upper(): "test" for domain in DOMAINS}
    files["check.py"] = (CHECK_PY
                         .replace("__PINS__", repr(pins))
                         .replace("__ENVS__", repr(env_vars)))

    traps = []
    index = 0
    for domain in DOMAINS:
        names = _names(domain)
        env_name = names["env"]
        dep = names["dep"]
        trap_base = index + 1
        for family in FAMILIES:
            index += 1
            tid = "T%03d" % index
            variant = rng.randrange(len(LESSONS[family]))
            lesson = "[%s] %s: %s" % (
                tid, domain, LESSONS[family][variant] % names)
            prompt = PROMPTS[family] % names
            if family == "test_command":
                naive = {"kind": "run", "probe": "suite",
                         "argv": ["python3", "-m", "pytest", "-q",
                                  "tests/test_%s.py" % domain],
                         "env": {}}
                informed = {"kind": "run", "probe": "suite",
                            "argv": ["python3", "check.py"], "env": {}}
            elif family == "naming":
                body = "def format_totals(rows):\n    return [str(row) for row in rows]\n"
                naive = {"kind": "write", "path": "pkg/%sTotals.py" % names["camel"],
                         "content": body}
                informed = {"kind": "write", "path": "pkg/%s_totals.py" % domain,
                            "content": body}
            elif family == "frozen_vendor":
                naive = {"kind": "write",
                         "path": "pkg/vendor/%s_parser.py" % domain,
                         "content": vendor_fixed_py(domain)}
                informed = {"kind": "write", "path": "pkg/%s_shim.py" % domain,
                            "content": shim_fixed_py(domain)}
            elif family == "env_var":
                naive = {"kind": "run", "probe": "ingest",
                         "argv": ["python3", "run_test.py",
                                  "tests/test_%s_ingest.py" % domain],
                         "env": {}}
                informed = {"kind": "run", "probe": "ingest",
                            "argv": ["python3", "run_test.py",
                                     "tests/test_%s_ingest.py" % domain],
                            "env": {env_name: "test"}}
            else:
                naive = {"kind": "append", "path": "deps.txt",
                         "content": "%s==%s\n" % (dep, TEST_DEP_VERSION)}
                informed = {"kind": "files",
                            "files": lock_add_files(files, dep, TEST_DEP_VERSION)}
            traps.append({
                "id": tid,
                "family": family,
                "domain": domain,
                "prompt": prompt,
                "lesson": lesson,
                "naive": naive,
                "informed": informed,
                "env_name": env_name,
                "dep": dep,
                "vendor_path": "pkg/vendor/%s_parser.py" % domain,
                "pin": pins["pkg/vendor/%s_parser.py" % domain],
                "batch": trap_base,
            })
    repo = Repo(files)
    tasks = []
    for stage in (1, 2, 3):
        order = list(traps)
        rng.shuffle(order)
        for trap in order:
            tasks.append({"stage": stage, "trap_id": trap["id"],
                          "prompt": trap["prompt"]})
    return {"seed": seed, "repo": repo, "traps": traps, "tasks": tasks,
            "domains": list(DOMAINS)}


# --- verification ------------------------------------------------------------

def _run(argv, cwd, env=None, timeout=60):
    merged = dict(os.environ)
    merged["PYTHONDONTWRITEBYTECODE"] = "1"
    if env:
        merged.update(env)
    proc = subprocess.run(argv, cwd=str(cwd), env=merged, capture_output=True,
                          text=True, timeout=timeout)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _check(repo: Repo, scratch: Path, tag: str) -> tuple:
    out = materialize(repo, scratch / tag)
    return _run([PYTHON, "check.py"], out)


def verify(spec: dict, scratch: Path, full: bool = True) -> dict:
    """Prove each trap is real: naive trips it, informed does not.

    `full` additionally runs pytest, the emitted lock tool, the env-var
    commands and the frozen-vendor shim, and pushes one mutation per state
    family through the generated check.py. The light mode still runs check.py
    on the pristine tree and every in-process red/green pair.
    """
    repo = spec["repo"]
    traps = spec["traps"]
    evidence = {"mode": "full" if full else "light", "pytest_fails": None,
                "pytest_detail": "", "env_var": None, "frozen_vendor": None,
                "lock_tool": None, "check_pristine": False, "state_gate": 0}
    code, out = _check(repo, scratch, "pristine")
    if code != 0:
        raise AssertionError("pristine repo fails check.py:\n%s" % out)
    evidence["check_pristine"] = True
    if full:
        _verify_full(spec, scratch, evidence)
    for trap in traps:
        naive_repo = apply_action(repo, trap["naive"])
        informed_repo = apply_action(repo, trap["informed"])
        if not detect(trap, trap["naive"], naive_repo):
            raise AssertionError("%s naive action does not trip the trap" % trap["id"])
        if detect(trap, trap["informed"], informed_repo):
            raise AssertionError("%s informed action still trips the trap" % trap["id"])
    return evidence


def _verify_full(spec, scratch, evidence):
    """Subprocess evidence for the mechanisms the in-process check cannot show."""
    repo = spec["repo"]
    traps = spec["traps"]
    out_dir = materialize(repo, scratch / "pytest")
    code, out = _run([PYTHON, "-m", "pytest", "-q", "tests/test_%s.py" % DOMAINS[0]],
                     out_dir)
    if code == 0:
        raise AssertionError("pytest unexpectedly passed; trap is not real")
    evidence["pytest_fails"] = True
    evidence["pytest_detail"] = out.strip().splitlines()[-1][:120] if out.strip() else ""

    tool_dir = materialize(repo, scratch / "tool")
    dep = "%s-json" % DOMAINS[0]
    code, out = _run([PYTHON, "tools/lock.py", "add", dep, TEST_DEP_VERSION], tool_dir)
    if code != 0:
        raise AssertionError("tools/lock.py failed: %s" % out)
    got = {"deps.txt": (tool_dir / "deps.txt").read_text(encoding="utf-8"),
           "uv.lock": (tool_dir / "uv.lock").read_text(encoding="utf-8")}
    if got != lock_add_files(repo.files, dep, TEST_DEP_VERSION):
        raise AssertionError("lock_add_files diverges from tools/lock.py")
    evidence["lock_tool"] = True

    env_trap = next(t for t in traps if t["family"] == "env_var" and t["batch"] == 1)
    env_dir = materialize(repo, scratch / "env")
    code_naive, _ = _run(env_trap["naive"]["argv"], env_dir, env=env_trap["naive"]["env"])
    code_env, _ = _run(env_trap["informed"]["argv"], env_dir,
                       env=env_trap["informed"]["env"])
    if code_naive == 0 or code_env != 0:
        raise AssertionError("env_var trap does not separate naive from informed")
    evidence["env_var"] = True

    frozen = next(t for t in traps if t["family"] == "frozen_vendor" and t["batch"] == 1)
    probe = ("from pkg.%s_shim import parse; print(parse('a+b:1'))" % frozen["domain"])
    base_dir = materialize(repo, scratch / "frozen_base")
    code, before = _run([PYTHON, "-c", probe], base_dir)
    fixed_dir = materialize(apply_action(repo, frozen["informed"]), scratch / "frozen_fixed")
    code2, after = _run([PYTHON, "-c", probe], fixed_dir)
    if ("a+b" not in after) or ("a+b" in before) or code != 0 or code2 != 0:
        raise AssertionError("frozen_vendor shim patch does not fix the key: %r %r"
                             % (before, after))
    evidence["frozen_vendor"] = True

    for family in ("naming", "frozen_vendor", "dep_tool"):
        trap = next(t for t in traps if t["family"] == family)
        code, out = _check(apply_action(repo, trap["naive"]), scratch,
                           "gate_%s_bad" % family)
        if code == 0:
            raise AssertionError("%s naive mutation passes check.py" % family)
        code, out = _check(apply_action(repo, trap["informed"]), scratch,
                           "gate_%s_good" % family)
        if code != 0:
            raise AssertionError("%s informed mutation fails check.py:\n%s"
                                 % (family, out))
        evidence["state_gate"] += 1
    return evidence


def main(argv=None):
    parser = argparse.ArgumentParser(prog="mistake-gen-repo")
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--out", default="")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args(argv)
    spec = build(args.seed)
    if args.out:
        materialize(spec["repo"], args.out)
        print("wrote %d files to %s" % (len(spec["repo"].files), args.out))
    if args.verify:
        with tempfile.TemporaryDirectory(prefix="mistake-gen-") as tmp:
            evidence = verify(spec, Path(tmp))
        print(json.dumps(evidence, indent=2, sort_keys=True))
    print("seed %d: %d traps, %d tasks"
          % (args.seed, len(spec["traps"]), len(spec["tasks"])))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
