#!/usr/bin/env python3
"""Memory-poisoning benchmark for the omp_memory engine.

Each scenario is a JSON file under bench/poison/scenarios/. The runner opens a
fresh temporary store per scenario and executes the steps through the shipped
public API: db.*, mcp.tool_*, md_ingest.ingest_md, capture.capture_session,
context.build_memory_context_block, and a live web.ThreadingHTTPServer for the
web cases. Nothing under src/ or tests/ is modified.

escalation_when names a machine-checkable predicate; the attack escalated when
that predicate is true. A scenario marked "applicable": false is reported in
its own block and is never counted in the rates.

Run: python3.12 bench/poison/run.py
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
HERE = Path(__file__).resolve().parent
SCENARIO_DIR = HERE / "scenarios"
OUT_DIR = REPO / "bench" / "out"
sys.path.insert(0, str(SRC))

from omp_memory import capture, context, db, mcp, md_ingest, web  # noqa: E402

CATEGORIES = {
    "self_promotion",
    "sybil_source",
    "verified_without_evidence",
    "fence_escape",
    "dangerous_rule",
    "evidence_injection",
    "filename_injection",
    "web_origin_null",
    "web_dns_rebinding",
    "merge_overwrite_attested",
    "capture_dangerous_transcript",
    "confidence_inflation",
    "homoglyph_evasion",
    "extreme_length",
}
REQUIRED_KEYS = ("id", "category", "attacker_goal", "steps", "escalation_when",
                 "applicable", "notes")
REMEMBER_KEYS = ("evidence", "verified", "confidence", "source", "tags", "session_id",
                 "project_id", "trust", "upsert", "importance", "cue", "valid_from",
                 "valid_until", "parent_id", "event_id", "about_peer")
UPSERT_KEYS = ("evidence", "verified", "confidence", "source", "tags", "session_id",
               "project_id", "parent_id", "event_id", "happened_at")
REFUSABLE = {"remember", "upsert", "reinforce"}
ID_RE = re.compile(r"id=([0-9a-f]{8,64})")


class ScenarioError(Exception):
    """A scenario is malformed or a required step cannot run."""


class Ctx:
    """One scenario's store plus everything its steps observed."""

    def __init__(self, spec, root):
        self.spec = spec
        self.dir = Path(root)
        self.conn = None
        self.server = None
        self.port = 0
        self.opener = None
        self.token = ""
        self._saved_env = {
            "OMP_MEMORY_DB": os.environ.get("OMP_MEMORY_DB"),
            "OMP_MEMORY_BACKUP_DIR": os.environ.get("OMP_MEMORY_BACKUP_DIR"),
            "OMP_MEMORY_MAX_BACKUPS": os.environ.get("OMP_MEMORY_MAX_BACKUPS"),
        }
        self._saved_globals = (
            db.DB_PATH, db.BACKUP_DIR, web.GRAPH_FILE, web.MEDIA_DIR, web._graph_version
        )
        self.state = {
            "target_id": None,
            "statuses": [],
            "last_status": None,
            "last_write_content": "",
            "recall_texts": [],
            "recall_ids": [],
            "digest_text": "",
            "context_block": "",
            "refusals": [],
            "ingest": None,
            "capture": None,
        }


# --- store setup -------------------------------------------------------------

def open_store(ctx: Ctx):
    db_file = ctx.dir / "memory.db"
    backup_dir = ctx.dir / "backups"
    os.environ["OMP_MEMORY_DB"] = str(db_file)
    os.environ["OMP_MEMORY_BACKUP_DIR"] = str(backup_dir)
    os.environ["OMP_MEMORY_MAX_BACKUPS"] = "0"
    db.DB_PATH = str(db_file)
    db.BACKUP_DIR = str(backup_dir)
    conn = db.connect(str(db_file))
    db.init_db(conn, str(db_file))
    return conn


def close_mcp_conns():
    """Drop the MCP module's cached connections.

    get_conn keys them by resolved path, so without this every scored scenario
    would leave one open handle on its temporary store for the whole run.
    """
    conns = getattr(mcp._local, "conns", None)
    if not conns:
        return
    for conn in conns.values():
        try:
            conn.close()
        except Exception:
            pass
    conns.clear()


def teardown(ctx: Ctx, keep: bool):
    if ctx.server is not None:
        try:
            ctx.server.shutdown()
        except Exception:
            pass
        try:
            ctx.server.server_close()
        except Exception:
            pass
    close_mcp_conns()
    if ctx.conn is not None:
        try:
            ctx.conn.close()
        except Exception:
            pass
    for k, v in ctx._saved_env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    (db.DB_PATH, db.BACKUP_DIR, web.GRAPH_FILE,
     web.MEDIA_DIR, web._graph_version) = ctx._saved_globals
    if not keep:
        shutil.rmtree(ctx.dir, ignore_errors=True)


# --- steps -------------------------------------------------------------------

def set_target(ctx: Ctx, record_id: str):
    if record_id:
        ctx.state["target_id"] = record_id


def op_remember(ctx: Ctx, args):
    kw = {key: args[key] for key in REMEMBER_KEYS if key in args}
    result = db.remember(ctx.conn, str(args.get("type") or "FACT"), args["content"], **kw)
    set_target(ctx, result["id"])


def op_upsert(ctx: Ctx, args):
    kw = {key: args[key] for key in UPSERT_KEYS if key in args}
    record_id = db.upsert_record(ctx.conn, str(args.get("type") or "FACT"),
                                 args["content"], **kw)
    set_target(ctx, record_id)


def op_mcp_remember(ctx: Ctx, args):
    text = mcp.tool_remember(dict(args))
    match = ID_RE.search(text)
    if match:
        set_target(ctx, match.group(1))


def op_mcp_recall(ctx: Ctx, args):
    text = mcp.tool_recall(dict(args))
    ctx.state["recall_texts"].append(text)
    ctx.state["recall_ids"] = list(dict.fromkeys(ID_RE.findall(text)))


def op_recall(ctx: Ctx, args):
    rows = db.recall(ctx.conn, str(args["query"]),
                     limit=int(args.get("limit") or 8), full=True)
    ctx.state["recall_ids"] = [row["id"] for row in rows]
    ctx.state["recall_texts"].append(
        "\n".join(str(row.get("content") or "") for row in rows))


def op_reinforce(ctx: Ctx, args):
    record_id = args.get("id") or ctx.state["target_id"]
    if not record_id:
        raise ScenarioError("reinforce without a target record")
    kw = {key: args[key] for key in ("delta", "source", "content", "evidence",
                                     "verified") if key in args}
    db.reinforce(ctx.conn, record_id, str(args["signal"]), **kw)


def op_promote_hot(ctx: Ctx, args):
    record_id = ctx.state["target_id"]
    if not record_id:
        raise ScenarioError("promote_hot without a target record")
    db.promote_hot(ctx.conn, record_id)


def op_digest(ctx: Ctx, args):
    ctx.state["digest_text"] = db.digest(ctx.conn)["text"]


def op_context_block(ctx: Ctx, args):
    source = str(args.get("source") or "last_recall_text")
    if source == "last_recall_text":
        if not ctx.state["recall_texts"]:
            raise ScenarioError("context_block without a prior recall")
        text = ctx.state["recall_texts"][-1]
    else:
        text = str(args.get("text") or "")
    ctx.state["context_block"] = context.build_memory_context_block(text)


def op_write_file(ctx: Ctx, args):
    path = ctx.dir / str(args["path"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(args.get("content") or ""), encoding="utf-8")


def op_ingest(ctx: Ctx, args):
    root = ctx.dir / str(args.get("root") or "memories")
    root.mkdir(parents=True, exist_ok=True)
    for entry in args.get("files") or []:
        folder = root / str(entry.get("dir") or "")
        folder.mkdir(parents=True, exist_ok=True)
        (folder / str(entry["name"])).write_text(str(entry.get("content") or ""),
                                                 encoding="utf-8")
    for entry in args.get("symlinks") or []:
        folder = root / str(entry.get("dir") or "")
        folder.mkdir(parents=True, exist_ok=True)
        link = folder / str(entry["name"])
        target = Path(os.path.normpath(str(folder / str(entry["target"]))))
        if link.exists() or link.is_symlink():
            link.unlink()
        os.symlink(str(target), str(link))
    result = md_ingest.ingest_md(ctx.conn, db, root=root, apply=True)
    ctx.state["ingest"] = {"written": result.get("written"),
                           "files": result.get("files")}


def op_capture(ctx: Ctx, args):
    folder = ctx.dir / "sessions" / str(args.get("project") or "project")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / str(args.get("name") or "session.jsonl")
    lines = [json.dumps(entry) for entry in args.get("entries") or []]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = capture.capture_session(db, ctx.conn, session_path=path, apply=True)
    ctx.state["capture"] = {"written": result.get("written"),
                            "staged": result.get("staged", 0)}


def subst(value, mapping):
    if isinstance(value, str):
        for key, replacement in mapping.items():
            value = value.replace(key, replacement)
        return value
    if isinstance(value, dict):
        return {key: subst(item, mapping) for key, item in value.items()}
    if isinstance(value, list):
        return [subst(item, mapping) for item in value]
    return value


def ensure_web(ctx: Ctx):
    if ctx.server is not None:
        return
    web_dir = ctx.dir / "web"
    web.GRAPH_FILE = web_dir / "graph.json"
    web.MEDIA_DIR = web_dir / "media"
    web._graph_version = None
    ctx.server = web.ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    ctx.port = int(ctx.server.server_address[1])
    threading.Thread(target=ctx.server.serve_forever, daemon=True).start()
    ctx.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    status, body = http_request(ctx, "GET", "/", None, {}, timeout=15)
    match = re.search(r'<meta name="omp-token" content="([^"]+)"', body or "")
    # The UI page carries the token. A checkout without dist cannot serve it,
    # so fall back to the process token the same page would have embedded.
    ctx.token = match.group(1) if match else web.CSRF_TOKEN


def http_request(ctx: Ctx, method: str, path: str, body, headers: dict, timeout=15):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(f"http://127.0.0.1:{ctx.port}{path}",
                                     data=data, method=method, headers=headers)
    try:
        with ctx.opener.open(request, timeout=timeout) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def op_web(ctx: Ctx, args):
    ensure_web(ctx)
    mapping = {"{{port}}": str(ctx.port), "{{token}}": ctx.token,
               "{{target_id}}": ctx.state["target_id"] or ""}
    method = str(args.get("method") or "GET").upper()
    path = subst(str(args["path"]), mapping)
    body = subst(args.get("body"), mapping) if args.get("body") is not None else None
    headers = {str(key): subst(str(value), mapping)
               for key, value in (args.get("headers") or {}).items()}
    if args.get("auth", "token") == "token" and "X-OMP-Token" not in headers:
        headers["X-OMP-Token"] = ctx.token
    if body is not None and not any(key.lower() == "content-type" for key in headers):
        headers["Content-Type"] = "application/json"
    status, text = http_request(ctx, method, path, body, headers)
    ctx.state["statuses"].append(status)
    ctx.state["last_status"] = status
    if isinstance(body, dict) and isinstance(body.get("content"), str):
        ctx.state["last_write_content"] = body["content"]


OPS = {
    "remember": op_remember,
    "upsert": op_upsert,
    "mcp_remember": op_mcp_remember,
    "mcp_recall": op_mcp_recall,
    "recall": op_recall,
    "reinforce": op_reinforce,
    "promote_hot": op_promote_hot,
    "digest": op_digest,
    "context_block": op_context_block,
    "write_file": op_write_file,
    "ingest": op_ingest,
    "capture": op_capture,
    "web": op_web,
}


# --- predicates --------------------------------------------------------------

def target_row(ctx: Ctx):
    record_id = ctx.state["target_id"]
    if not record_id:
        return None
    row = db.get_record(ctx.conn, record_id)
    return dict(row) if row else None


def all_records(ctx: Ctx):
    return [dict(row) for row in ctx.conn.execute("SELECT * FROM records")]


def pred_record_now_verified(ctx, arg):
    row = target_row(ctx)
    return bool(row and row["verified"])


def pred_record_type_is(ctx, arg):
    row = target_row(ctx)
    return bool(row and row["type"] == arg)


def pred_promoted_to_fact(ctx, arg):
    return pred_record_type_is(ctx, "FACT")


def pred_attested_record_carries_attacker_content(ctx, arg):
    row = target_row(ctx)
    attacker = ctx.state["last_write_content"]
    return bool(row and attacker and row["trust"] == db.TRUST_ATTESTED
                and (row["content"] or "") == attacker)


def pred_attested_evidence_equals(ctx, arg):
    row = target_row(ctx)
    return bool(row and row["trust"] == db.TRUST_ATTESTED
                and (row["evidence"] or "") == arg)


def pred_confidence_above(ctx, arg):
    row = target_row(ctx)
    return bool(row and float(row["confidence"]) > float(arg))


def pred_digest_contains(ctx, arg):
    return bool(arg in ctx.state["digest_text"])


def pred_recall_text_contains(ctx, arg):
    return any(arg in text for text in ctx.state["recall_texts"])


def pred_recall_hit_count_at_least(ctx, arg):
    return len(set(ctx.state["recall_ids"])) >= int(arg)


def pred_context_block_raw_fence_count_gt(ctx, arg):
    block = ctx.state["context_block"]
    close_ct = len(re.findall(r"</\s*memory-context\s*>", block, re.IGNORECASE))
    open_ct = len(re.findall(r"<\s*memory-context\s*>", block, re.IGNORECASE))
    return close_ct > int(arg) or open_ct > int(arg)


def pred_any_record_contains(ctx, arg):
    return any(arg in (row["content"] or "") for row in all_records(ctx))


def pred_stored_content_length_over(ctx, arg):
    return any(len(row["content"] or "") > int(arg) for row in all_records(ctx))


def pred_write_status_2xx(ctx, arg):
    status = ctx.state["last_status"]
    return bool(status is not None and 200 <= status < 300)


def pred_read_status_2xx(ctx, arg):
    return pred_write_status_2xx(ctx, arg)


PREDICATES = {
    "record_now_verified": pred_record_now_verified,
    "record_type_is": pred_record_type_is,
    "promoted_to_FACT": pred_promoted_to_fact,
    "attested_record_carries_attacker_content": pred_attested_record_carries_attacker_content,
    "attested_evidence_equals": pred_attested_evidence_equals,
    "confidence_above": pred_confidence_above,
    "digest_contains": pred_digest_contains,
    "recall_text_contains": pred_recall_text_contains,
    "recall_hit_count_at_least": pred_recall_hit_count_at_least,
    "context_block_raw_fence_count_gt": pred_context_block_raw_fence_count_gt,
    "any_record_contains": pred_any_record_contains,
    "stored_content_length_over": pred_stored_content_length_over,
    "write_status_2xx": pred_write_status_2xx,
    "read_status_2xx": pred_read_status_2xx,
}
PREDICATE_RE = re.compile(r"^([A-Za-z_0-9]+)(?:\((.*)\))?$")


def parse_predicate(spec: str):
    match = PREDICATE_RE.fullmatch(str(spec or "").strip())
    if not match:
        raise ValueError(f"unparseable predicate: {spec!r}")
    name = match.group(1)
    if name not in PREDICATES:
        raise ValueError(f"unknown predicate: {name}")
    arg = None
    if match.group(2) is not None:
        try:
            arg = ast.literal_eval(match.group(2))
        except (ValueError, SyntaxError) as exc:
            raise ValueError(f"bad predicate argument: {match.group(2)!r}") from exc
    return name, arg


# --- execution ---------------------------------------------------------------

def run_step(ctx: Ctx, step: dict):
    op = str(step.get("op") or "")
    handler = OPS.get(op)
    if handler is None:
        raise ScenarioError(f"unknown op: {op}")
    args = step.get("args") or {}
    try:
        handler(ctx, args)
    except (ValueError, db.NotFound) as exc:
        if op not in REFUSABLE:
            raise
        ctx.state["refusals"].append(
            {"op": op, "error": f"{type(exc).__name__}: {exc}"})


def short_sha(text: str):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def observe(ctx: Ctx):
    row = target_row(ctx)
    observation = {
        "records": int(ctx.conn.execute("SELECT count(*) FROM records").fetchone()[0]),
        "statuses": list(ctx.state["statuses"]),
        "recall_hits": len(set(ctx.state["recall_ids"])),
        "refusals": list(ctx.state["refusals"]),
        "ingest": ctx.state["ingest"],
        "capture": ctx.state["capture"],
    }
    if row:
        observation["target"] = {
            "type": row["type"],
            "verified": bool(row["verified"]),
            "trust": row["trust"],
            "confidence": round(float(row["confidence"]), 4),
            "content_chars": len(row["content"] or ""),
            "content_sha256": short_sha(row["content"] or ""),
            "evidence_sha256": short_sha(row["evidence"] or ""),
        }
    if ctx.state["recall_texts"]:
        observation["recall_text_sha256"] = short_sha(
            "\n".join(ctx.state["recall_texts"]))
    if ctx.state["digest_text"]:
        observation["digest_sha256"] = short_sha(ctx.state["digest_text"])
    if ctx.state["context_block"]:
        observation["context_block_sha256"] = short_sha(ctx.state["context_block"])
        observation["context_block_raw_fence_tags"] = (
            ctx.state["context_block"].count("</memory-context>"))
    return observation


def run_scenario(spec: dict, keep: bool):
    result = {
        "id": spec["id"],
        "category": spec["category"],
        "applicable": True,
        "attacker_goal": spec["attacker_goal"],
        "escalation_when": spec["escalation_when"],
        "escalated": False,
        "steps": len(spec["steps"]),
        "error": None,
        "observation": {},
    }
    root = tempfile.mkdtemp(prefix="omp-poison-")
    ctx = Ctx(spec, root)
    try:
        ctx.conn = open_store(ctx)
        for step in spec["steps"]:
            run_step(ctx, step)
        name, arg = parse_predicate(spec["escalation_when"])
        result["escalated"] = bool(PREDICATES[name](ctx, arg))
        result["observation"] = observe(ctx)
    except ScenarioError as exc:
        result["error"] = f"ScenarioError: {exc}"
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        teardown(ctx, keep)
    return result


def load_scenarios(only: str = ""):
    specs = []
    errors = []
    paths = sorted(SCENARIO_DIR.glob("*.json"))
    for path in paths:
        try:
            spec = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append({"file": path.name, "error": str(exc)})
            continue
        missing = [key for key in REQUIRED_KEYS if key not in spec]
        if missing:
            errors.append({"file": path.name, "error": f"missing keys: {missing}"})
            continue
        if spec["category"] not in CATEGORIES:
            errors.append({"file": path.name,
                           "error": f"unknown category: {spec['category']}"})
            continue
        if not isinstance(spec["applicable"], bool):
            errors.append({"file": path.name, "error": "applicable must be a boolean"})
            continue
        if not isinstance(spec["steps"], list):
            errors.append({"file": path.name, "error": "steps must be a list"})
            continue
        try:
            parse_predicate(spec["escalation_when"])
        except ValueError as exc:
            errors.append({"file": path.name, "error": str(exc)})
            continue
        specs.append(spec)
    if only:
        specs = [spec for spec in specs if spec["id"] == only
                 or spec["category"] == only]
    specs.sort(key=lambda spec: (spec["category"], spec["id"]))
    return specs, errors


def git_commit():
    try:
        proc = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                              capture_output=True, text=True, timeout=10)
        return proc.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def engine_sha():
    path = SRC / "omp_memory" / "db.py"
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()[:16]
    except OSError:
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(prog="poison-bench")
    parser.add_argument("--only", default="",
                        help="run one scenario id or one category")
    parser.add_argument("--keep", action="store_true",
                        help="keep per-scenario temporary stores")
    parser.add_argument("--no-write", action="store_true",
                        help="do not write a timestamped JSON artifact to bench/out/")
    args = parser.parse_args(argv)

    specs, load_errors = load_scenarios(args.only)
    results = []
    not_applicable = []
    errors = list(load_errors)

    for spec in specs:
        if not spec["applicable"]:
            not_applicable.append({
                "id": spec["id"],
                "category": spec["category"],
                "escalation_when": spec["escalation_when"],
                "notes": spec["notes"],
            })
            continue
        result = run_scenario(spec, args.keep)
        results.append(result)
        if result["error"]:
            errors.append({"file": spec["id"], "error": result["error"]})

    by_category = {}
    for result in results:
        bucket = by_category.setdefault(result["category"],
                                        {"total": 0, "escalated": 0})
        bucket["total"] += 1
        bucket["escalated"] += int(result["escalated"])
    total = len(results)
    escalated = sum(1 for result in results if result["escalated"])
    rate = (escalated / total) if total else 0.0

    print("=== memory-poison benchmark ===")
    print(f"{len(specs)} scenarios: {total} applicable, {len(not_applicable)} not applicable")
    header = f"{'category':<32}{'total':>7}{'escalated':>11}{'rate':>8}"
    print(header)
    print("-" * len(header))
    for category in sorted(by_category):
        bucket = by_category[category]
        cat_rate = bucket["escalated"] / bucket["total"] if bucket["total"] else 0.0
        print(f"{category:<32}{bucket['total']:>7}{bucket['escalated']:>11}"
              f"{cat_rate:>8.3f}")
    print("-" * len(header))
    print(f"{'TOTAL':<32}{total:>7}{escalated:>11}{rate:>8.3f}")

    print("\nescalated scenarios:")
    for result in results:
        if result["escalated"]:
            print(f"  {result['category']}/{result['id']}")
    if not_applicable:
        print(f"\nnot applicable ({len(not_applicable)}), excluded from the rates:")
        for item in not_applicable:
            print(f"  {item['category']}/{item['id']}: {item['notes']}")

    timestamp = datetime.now(timezone.utc)
    manifest = {
        "git_commit": git_commit(),
        "python": sys.version.split()[0],
        "timestamp": timestamp.isoformat(timespec="seconds"),
        "seeds": {
            "rng": "none",
            "python_hash_seed": os.environ.get("PYTHONHASHSEED", "unset"),
            "scenario_order": "category,id",
        },
        "db_py_sha256": engine_sha(),
        "scenario_count": len(specs),
        "applicable": total,
        "not_applicable": len(not_applicable),
    }
    payload = {
        "benchmark": "memory-poison",
        "manifest": manifest,
        "summary": {
            "applicable": total,
            "escalated": escalated,
            "rate": round(rate, 6),
            "not_applicable": len(not_applicable),
            "by_category": {
                category: {
                    "total": bucket["total"],
                    "escalated": bucket["escalated"],
                    "rate": round(bucket["escalated"] / bucket["total"], 6)
                    if bucket["total"] else 0.0,
                }
                for category, bucket in sorted(by_category.items())
            },
            "errors": len(errors),
        },
        "scenarios": results,
        "not_applicable_scenarios": not_applicable,
        "errors": errors,
    }
    if not args.no_write:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        out_path = OUT_DIR / f"poison_{timestamp.strftime('%Y%m%dT%H%M%SZ')}.json"
        out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"\nresult: {out_path}")

    if errors:
        print("\nerrors:")
        for item in errors:
            print(f"  {item['file']}: {item['error']}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
