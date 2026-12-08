"""Classify a tool result as an objective outcome, conservatively.

Credit assignment is the only evidence the engine has about being right, so a
wrong label is worse than a missing one. Every rule here needs an explicit
marker; ambiguity returns None and nothing is recorded.
"""
import re

_FAIL = re.compile(
    r"(?m)^\s*FAILED\b|^\s*ERROR\b|\b[1-9]\d* failed\b|\bFAILED\s+\("
    r"|npm ERR!|\bAssertionError\b|Traceback \(most recent call last\)"
    r"|error\[E\d+\]|^make(\[\d+\])?: \*\*\*|^error: test failed"
    r"|\bexit code: [1-9]\d*\b|\bassertion failed\b", re.IGNORECASE)
_PASS_IC = re.compile(
    r"\b\d+ passed\b|\ball tests passed\b|\bBUILD SUCCEEDED\b"
    r"|^ok\s+\S+\s+[\d.]+s|\b0 failed\b",
    re.IGNORECASE | re.MULTILINE)
# Uppercase pytest/runner status marker only: case-insensitive \bPASSED\b
# misclassified ordinary English prose like "argument passed to func".
_PASS_CS = re.compile(r"(?m)(?:^|\s|::)PASSED(?:\b|$)")
_BUILD = re.compile(
    r"(?i)\b(?:cargo build|npm run build|make all|tsc|compil\w*|BUILD (?:SUCCEEDED|FAILED))\b"
)
_READ_TOOLS = {"read", "grep", "glob", "view", "search"}


def classify(text: str):
    """Return an OUTCOME_KINDS member, or None when the text is ambiguous.

    A failure marker wins over a pass marker: a summary line like
    "10 passed, 2 failed" must not be read as success.
    """
    if not text or len(text) > 20000:
        return None
    failed = bool(_FAIL.search(text))
    passed = bool(_PASS_IC.search(text) or _PASS_CS.search(text))
    if not failed and not passed:
        return None
    build = bool(_BUILD.search(text))
    if failed:
        return "build_fail" if build else "test_fail"
    return "build_pass" if build else "test_pass"


def extract(entries) -> list:
    """Outcome kinds from a parsed transcript's entries, in order.

    Only execution tool results are considered: file reads/greps can contain
    test logs or assertions as source text, and user/assistant prose is not
    evidence of an execution outcome.
    """
    kinds = []
    for entry in entries or []:
        if not isinstance(entry, dict) or entry.get("type") != "message":
            continue
        message = entry.get("message") or {}
        if message.get("role") != "toolResult":
            continue
        if str(message.get("toolName") or "").lower() in _READ_TOOLS:
            continue
        text = message.get("content")
        if isinstance(text, list):
            text = " ".join(x.get("text", "") for x in text if isinstance(x, dict))
        kind = classify(text or "")
        if kind:
            kinds.append(kind)
    return kinds
