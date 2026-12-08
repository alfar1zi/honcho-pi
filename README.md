<div align="center">

<img
  src="assets/logo.png"
  alt="honcho-pi logo"
  width="240"
/>

# honcho-pi

### Your coding agent forgets everything. This fixes that.

One SQLite file that remembers what worked, what failed, and why.
Local-first. No server, no API key, no embeddings. Nothing leaves your machine.

[Quick start](#quick-start) | [Memory universe](#the-memory-universe)
[How it works](#how-it-works) | [MCP](#connect-your-agent)

<p>
  <a href="LICENSE.md"><img alt="License: MIT" height="20"
    src="https://img.shields.io/badge/license-MIT-9b7bff.svg?style=flat-square&labelColor=0d0d10"></a>
  <img alt="Python 3.10+" height="20"
    src="https://img.shields.io/badge/python-3.10+-3a3a45.svg?style=flat-square&labelColor=0d0d10">
  <img alt="stdlib only" height="20"
    src="https://img.shields.io/badge/dependencies-stdlib_only-3a3a45.svg?style=flat-square&labelColor=0d0d10">
  <img alt="local first" height="20"
    src="https://img.shields.io/badge/data-local--first-3a3a45.svg?style=flat-square&labelColor=0d0d10">
</p>

</div>

---

<div align="center">
<img
  src="assets/screenshots/universe-hero.webp"
  alt="The memory universe: typed records orbit a core of project knowledge,
  skill families form satellite systems, threads connect related lessons"
  width="100%"
/>
</div>

<p align="center"><i>The memory universe: every lesson, decision, and skill your agent has learned, connected.</i></p>

## The problem

Every session, your agent starts from zero. It re-learns the same build command, repeats the same wrong
assumption, and rediscovers the same fix it found last week. You end up being the memory.

honcho-pi gives the agent a memory that behaves like memory: lessons that hold get stronger, lessons that
fail fade, and everything carries the evidence behind it.

## Quick start

```bash
npx honcho-pi@latest setup
```

That is the whole install. Python 3.10+ and Node 18+ are the only prerequisites. Then connect your agent:

```json
{
  "mcpServers": {
    "memory": { "command": "omp-memory-mcp" }
  }
}
```

Works with Claude Code, Codex, Cursor, and any MCP client. The agent gets eight tools: `recall`,
`remember`, `reinforce`, `forget`, `stats`, `maintenance`, `digest`, `handoff`. It uses them on its
own; you never file anything.

### Extensions live here

The omp extensions (`extensions/omp-handoff.ts`, `extensions/omp-auto-recall.ts`)
are versioned in this repo. The profile directory holds symlinks to them, and
omp follows those symlinks -- verified by loading the host and reading the
resolved `import.meta.url`, which points back into the repo:

```bash
bin/link-extensions.sh            # create/refresh the links (idempotent)
bin/link-extensions.sh --force    # replace a real file, keeping a .bak copy
```

A rebuilt profile only needs that script run once. Setting `OMP_EXT_TRACE` to a
file makes each extension append a line when it loads, which is the only
reliable way to tell "loaded" from "silently skipped".

### Agent support

| Agent | Push (memory reaches the model) | Capture (lessons leave the session) | Status |
|---|---|---|---|
| omp | auto-recall extension injects 3 records per prompt | watch timer + `learn` ingest | automatic |
| Claude Code | `SessionStart` hook prints the digest into context | `SessionEnd` hook captures from `transcript_path` | `omp-memory install-hooks` |
| Codex | pull-only: the agent must call `recall` itself | not implemented | no claim |

```bash
omp-memory install-hooks --dry-run    # show the settings diff, write nothing
omp-memory install-hooks              # merge both hooks into ~/.claude/settings.json
omp-memory install-hooks --uninstall  # restore the file byte-for-byte
```

Claude Code documents its transcript JSONL as internal and version-dependent,
so the reader recognises only the two shapes that have stayed stable and
ignores anything else. The supported contract is the hook payload, not the file
format.

### Who may set what

An agent writes **claims**; only you can **attest**. That split is the trust boundary.

| Field | Agent (MCP, capture, web editor) | You (CLI) |
|---|---|---|
| `content`, `evidence`, `tags` | yes | yes |
| `confidence` | capped at 0.65 | any value |
| `verified` | forced to 0 | via `attest` only |
| `trust` | always `claimed` | `attested` via `attest` |
| `source` | the server's own id | any |
| promotion to FACT | blocked, reason logged | allowed once attested |

`verified=True` needs evidence on every write path, because a flag with nothing
behind it is an assertion rather than a check. A RULE or PROCEDURAL record whose
content runs commands or disables a guard is quarantined as a pending write
instead of stored, and any such record is kept out of the always-injected digest.

```bash
omp-memory attest <id> --evidence "checked against the runbook"   # claim -> attested
omp-memory verify                # re-check structured evidence, demote what changed
omp-memory outcome test_pass --session sess-1   # objective result, credits what recall showed
omp-memory calibrate             # Brier and ECE: does 0.8 mean 80%?
omp-memory doctor                # versions, DB mode, FTS sync, hook state
omp-memory maintenance pending                                    # what is quarantined
```

## The memory universe

```bash
omp-memory overview
```

<div align="center">
<img
  src="assets/screenshots/universe-hover.webp"
  alt="Hovering a node lights up its threads and dims everything unrelated"
  width="100%"
/>
</div>

Everything the agent remembers, on one canvas. Each color is a record type, each thread is a relationship.
Hover a node and its connections light up. Double-click to zoom into its neighborhood. Drag nodes to
arrange your own map; the layout is saved.

**Click any node to open it:**

<div align="center">
<img
  src="assets/screenshots/detail-image.webp"
  alt="Record detail: full content, evidence, provenance, connected nodes,
  and an attached image rendered as the node thumbnail"
  width="100%"
/>
</div>

- **Read the full record**: content, evidence, confidence, where it came from.
- **Edit it**: fix a wrong lesson right there. The edit writes to the store as a logged correction,
  with evidence required. The agent sees the corrected version on its next recall.
- **Attach images**: screenshots, diagrams, terminal output. The node becomes a thumbnail.
  Agents can attach images too, through the same API.

**And a dashboard that answers one question: is the memory healthy?**

<div align="center">
<img
  src="assets/screenshots/dashboard.webp"
  alt="Dashboard: records by type, confidence buckets, capture activity per day, unlinked count, most connected nodes"
  width="100%"
/>
</div>

Cold records decay toward forgetting; hot ones survive. If the cold bucket dominates, the store needs
reinforcement, not more capture. The most-connected list shows the hubs your agent actually leans on.

The screenshots above use generated demo data (`python3 web/scripts/demo-universe.py`), not anyone's
real memory.

## How it works

```mermaid
flowchart LR
    A[Agent works] -->|lesson| B[remember]
    B --> C[(SQLite + FTS5)]
    A -->|next session| D[recall]
    C -->|ranked hits| D
    D --> A
    A -->|it worked / it failed| E[reinforce]
    E -->|confidence up / down| C
    C -->|stale, unverified| F[decay]
    F -->|cold + old| G[forget]
```

Three rules make it more than a notes file:

1. **Every record carries evidence.** A type (FACT, RULE, DECISION, CORRECTION, ...), a confidence score,
   a verified flag, and the proof behind it. A note written once never gets to masquerade as truth.
2. **Reality adjusts confidence.** When a lesson works, the agent reinforces it and it ranks higher.
   When it fails, it loses ground. Unused confidence decays with a 30-day half-life. Verified lessons
   and rules are exempt.
3. **The same lesson merges.** Content-addressed identity means "use uv, not pip" written by two sessions
   is one record with two sources, not duplicates fighting in search.

Recall is lexical (SQLite FTS5), reranked by confidence, recency, and past success. No embedding model,
no vector database, no network call. The whole store is one file you can `cp`, inspect with `sqlite3`,
and back up on your own schedule.

## CLI

The agent uses MCP; you can use the CLI:

```bash
omp-memory search "wal corruption"          # ranked search
omp-memory search "what broke" --explain    # why each hit ranked where it did
omp-memory search "what broke" --expand 5   # each hit plus its temporal neighbours
omp-memory search "old fact" --as-of 2025-06-01   # what was true then
omp-memory search "wal corruption" --session sess-20261126   # one capture session
omp-memory search "wal corruption" --brief      # id + first line + token estimate
omp-memory digest                           # always-in-context block for session start
omp-memory capture --task "fix WAL" --outcome "set busy_timeout" --verified
omp-memory pack team.pack                   # sync the store via a git-committable file
omp-memory unpack team.pack                 # merge on another machine (no server)
omp-memory skill-export <id> ./skills       # procedural memory -> installable SKILL.md
omp-memory stats                            # counts by type
omp-memory health                           # integrity + backup status
omp-memory overview                         # the universe, in your browser
```

Maintenance and recovery:

```bash
omp-memory maintenance decay                # age confidence toward the floor
omp-memory maintenance sleep --apply        # full consolidation pass
omp-memory maintenance forget_cold --apply  # delete cold records (report first)
omp-memory maintenance promote              # hot inferences -> FACT
omp-memory maintenance reflect --apply      # abstract patterns across sessions
omp-memory maintenance capture --apply      # extract lessons from the session log
omp-memory maintenance ingest_md --apply    # import omp's builtin memories/**/*.md
omp-memory maintenance review               # candidates + the rules to judge them by
omp-memory maintenance pending              # staged writes awaiting review
omp-memory maintenance approve --pending-id 3   # accept one staged write
omp-memory maintenance reject --pending-id 3    # refuse it
omp-memory maintenance not_conflict --a <id> --b <id>  # these two do not contradict
omp-memory backup                           # consistent snapshot (VACUUM INTO)
omp-memory repair                           # restore the newest usable snapshot
omp-memory disk                             # free space + store size
omp-memory checkpoint --session <id>        # snapshot evidence before compaction
omp-memory restore <checkpoint-id>          # rebuild from a checkpoint
```

Inspection and export:

```bash
omp-memory recap                            # summarise a session or project
omp-memory context "wal corruption"         # fenced memory block for a prompt
omp-memory scan "text"                      # secret scan, same rules as capture
omp-memory mirror ~/memory-mirror --init    # export records to a git repo
omp-memory reinforce <id> success           # record an outcome
omp-memory promote --threshold 0.85         # verified records -> RULE
omp-memory analyze                          # derive INFERENCE rows from logs
```

## What the bench shows

Measured, not claimed. Two tiers, kept separate because their metrics are not comparable:

**External, labeled** (`bench/EXTERNAL.md`, two datasets, SHA-pinned). LongMemEval
oracle, 428 scored questions: evidence retrieval R@5 **0.9533**, hit@1 **0.6425**,
every category >= 0.93 R@5 (lowest 0.9306). `--expand 5` lifts R@5 to **0.9743**
(hit@1 unchanged, cost unchanged) because the gold turn is often adjacent to a hit
rather than the hit itself. LoCoMo (1,977 QA, per-turn gold), measured through
`recall()` which is what the MCP server serves: hit@1 **0.2934**, R@10
**0.5695**; the same probe run through `search()` (lexical only) gives **0.3647**
and 0.6576. Both R@10 figures are the 1,977-question mean of the five category
R@10 values; the earlier 0.5878 was carried over from a run whose hit@1 was
0.2630 and never recomputed. The gap is real and open: `search()` orders by bm25
while `recall()` scores a matched-term fraction, so they disagree about which
single row is best.
Forcing `recall()` to lead with the bm25 row was measured at 0.3060 and then
rejected, because it returned `limit+1` rows and put a superseded, stale,
unverified record above its attested replacement. This measures **evidence
retrieval**, not QA accuracy or F1; no vendor comparison is implied.

The oracle numbers moved from R@5 0.9556 / hit@1 0.6285 because the adapter used
to write `text[:4000]`, which both truncated a turn and, once the store began
refusing records over 2000 chars, aborted the run outright. Turns are now split at
a word boundary, so a long turn contributes several rows and no text is dropped.
The 428-question count is unchanged.

**Internal, self-referential** (`bench/RESULTS.md`, pinned synthetic corpus):
update-correctness 4/4, freshness ~9ms, R@5=1.0 saturated -- useful for
regression and latency, NOT a quality claim. Five ranking arms raced on
partial-evidence probes; incumbent wins, PPR earns +0.01 hit@1 over no-PPR.
No weight changes without a run that beats the incumbent.

The arms quote the shipped `RECALL_WEIGHTS` instead of a copied literal. They had
drifted to 0.70/0.25 while the engine shipped 0.88/0.07, so every arm was racing a
ranker nobody runs; a test now fails if that link is cut.

Published numbers (Zep freshness 162.7s / 8-of-24 updates; mem0 v3 ADD-only)
come from vendor reports and are **not** directly comparable to our metrics.
Mem0's current code does implement update and delete with history events;
the "never invalidates" phrasing described an older published snapshot.

## Surviving a model switch

The MCP `handoff` tool is pull-only: a fresh model has to *know* to call it,
and after a real switch it does not. omp emits no `model_change` event to
extensions, so the working mechanism is the `context`/`before_agent_start`
extension API, not a hook on the switch itself.

Two things make it automatic:

1. **A brief built from evidence** (`handoff.py`): the operator's verbatim
   requests, decisions and corrections from memory, observed failures, files
   touched. No model paraphrase. Role-filtered so retry-fallback hops
   (`role != "default"`) are not counted as switches - omp's own
   `lastModelChangeRole(skipEphemeral)` skips the same rows.
2. **An extension that delivers it** (`extensions/omp-handoff.ts` in this
   repo, symlinked into the profile) on `before_agent_start`, by comparing
   `ctx.model` with the last model that session wrote to a state file.
   Verified API shape: `BeforeAgentStartEventResult` has exactly `message`
   and `systemPrompt`; `additionalContext` is **not** a field and is silently
   ignored.

Guards learned from the real transcript: a 20 s debounce (one observed
flip-flop was 0.3 minutes apart), one brief per switch key and session, and
a 400-char minimum so an almost-empty session does not inject noise. The injected text
is wrapped in `BEGIN/END HANDOFF EVIDENCE` markers and labelled data, because
a model given an unmarked block will happily invent its contents.

## Memory across subagents

A delegated worker shares the parent's memory by construction: omp hands a
subagent the parent's MCP manager rather than spawning a second server
(`sdk.ts`, `mcpToolScope`), so every `recall` a child runs sees exactly what
the parent wrote, and nothing from another session. Verified on the live
store: `recall(session_id=X)` narrows 10 hits to 0, no session spans two
projects, and the median session holds 5 records.

What a child cannot do is say which record it derived from, because the
transcript is shared and the request carries no identity. So `remember`
takes `parent`:

```json
{"content": "the EU queue broker needs a 3-node quorum",
 "type": "FACT", "parent": "<record id from the parent's recall>"}
```

The child's row then points at its root, `parent_id` is indexed, and the
association graph already weights those edges, so a child's fact ranks with
the record it came from instead of beside it. Omitting `parent` writes a
root, which is what every non-delegated call does.

Isolation is per session and stays intact: a child writes into the parent's
session, never into a sibling's, and `project` still filters.

## Connect your agent

**MCP client** (Claude Code, Codex, Cursor, ...): the JSON block from [Quick start](#quick-start).

**Any agent with a shell**: paste this into its instructions:

```text
Set up the honcho-pi memory: run `npx honcho-pi@latest setup`, then follow its README.
```

**Python**:

```python
import omp_memory as m

conn = m.connect()   # honours OMP_MEMORY_DB, else ~/.omp/memory
m.init_db(conn)   # creates or migrates the schema; connect() alone does not
m.remember(conn, "FACT", "Install dependencies with uv, not pip",
           verified=1, evidence="agreed in the 2026-10 review", source="s1")
hits = m.recall(conn, "install dependencies", limit=3)
```

## Evidence you can check

Free-text evidence is a note. Structured evidence is a claim a machine can
re-check, and only re-checkable evidence keeps an attestation alive:

```json
{"file": "src/app.py", "sha256": "<hex>"}
{"commit": "<sha>"}
{"test_result": 12}
```

`omp-memory verify` re-reads the file (or asks git, with an argument list and
no shell), and on a mismatch demotes the record to `claimed`, lowers its
confidence and, if the target is gone, flags it stale. An attestation also
ages: after 90 days recall reports `trust=claimed` again.

Calibration is the honest scoreboard for confidence. `omp-memory calibrate`
bins the confidence the engine claimed at recall time against what actually
happened afterwards, and prints Brier and ECE plus the sample count per bin;
below 30 labelled samples it says "insufficient data" instead of a number.

## Reliability

| Concern | Behavior |
| --- | --- |
| Concurrent writers | WAL mode, 30 s lock wait |
| Backup | `VACUUM INTO` snapshot, rotated |
| Corrupt database | raises and keeps the file; `repair` restores from the newest usable backup |
| Secret leakage | capture, MCP writes, and the web editor scan for secrets before storing |
| Disk exhaustion | CLI capture refuses below 100 MB free |
| Unreviewed writes | `capture --staging` parks candidates in `pending_writes` with a content hash; `approve` is the only path that writes them, and a payload changed after staging raises instead of approving |
| Stale evidence | an anchor file whose checksum changed marks the record `stale`, and `recall` scores it 0.20 lower |
| Pruning safety | `sleep` only merges records that clear the same three guards a write does: score >= 0.85, identical numbers, no rare-token veto |

`omp-memory health` also reports what is decaying, not just whether the file is
sound: `never_retrieved` (share of records recall has never returned),
`duplicate_groups`, `stale_anchors`, `superseded`, `low_confidence`.

## Why a hit ranked where it did

`recall(explain=True)` (or `search --explain`) attaches the score
decomposition per hit:

```json
{"terms": {"lexical": 0.44, "heat": 0.04585, "type_prior": 0.05, "ppr": 0.05,
           "cue": 0.0, "boost": 0.0, "penalty": -0.0},
 "total": 0.58585,
 "heat_parts": {"confidence": 0.9, "recency": 1.0, "reinforcement": 0.0,
                "successes": 0, "age_days": 0.0}}
```

The terms are the weighted values the ranker summed, so they add up to the
score exactly. There is no approximation to disagree with the ranking.

## Feature inventory

Measured from the running code, not from this file.

**MCP tools (8):** `recall` (query, limit, type, project, session,
verified_only, min_confidence, brief, as_of, expand, explain), `remember`
(content, type, evidence, confidence, tags, project, session, about_peer,
parent, importance, cue, anchor_path, valid_from, valid_until),
`reinforce`, `forget`, `stats`, `maintenance` (12 ops), `digest`, `handoff`.

**CLI (29 commands):** capture, search, recap, context, reinforce, verify,
calibrate, outcome, attest, promote, analyze, health, doctor, install-hooks,
hook, stats, digest, maintenance, backup, repair, mirror, skill-export, pack,
unpack, disk, scan, overview, checkpoint, restore.

**Engine:** FTS5 bm25 with per-type divisor and column weights; synonym
concept groups; vocabulary gate; typo repair; PPR association graph with hub
penalty and weakest-link bonus; MMR; bi-temporal `as_of`; `not_conflict`
adjudication; power-law decay (30-day half-life); reinforcement signals;
consolidation; spacing effect; retrieval-induced forgetting; reconsolidation
gate; staging with hash pinning; checksum anchors; provenance penalty; budgeted
digest; markdown / SKILL.md / sync-pack export; web graph UI; session capture;
builtin-markdown ingestion; handoff brief + omp extension.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `OMP_MEMORY_DB` | `~/.omp/memory/memory.db` | database file |
| `OMP_MEMORY_BACKUP_DIR` | `~/.omp/memory/backups` | snapshot directory |
| `OMP_MEMORY_MAX_BACKUPS` | `10` | snapshots kept (newest win) |
| `OMP_MEMORY_BUSY_TIMEOUT_MS` | `30000` | SQLite lock wait |
| `OMP_MEMORY_WEB_DIR` | bundled assets | UI root for `overview` |
| `OMP_MEMORY_IDLE_SECONDS` | `600` | watch: idle before a sleep pass |
| `OMP_MEMORY_POLL_SECONDS` | `60` | watch: poll interval |
| `OMP_MEMORY_SLEEP_INTERVAL` | `3600` | watch: seconds between sleep passes |
| `OMP_MEMORY_SESSIONS` | agent sessions dir | where `capture` reads logs from |
| `OMP_PROFILE` | `default` | profile name under `~/.omp/profiles` |
| `HONCHO_HOME` | `~/.omp/profiles/<p>/agent/honcho` | MCP data root |
| `HONCHO_MAX_RECALL` | `8` | default recall limit |
| `HONCHO_TRANSPORT` | `stdio` | `stdio` or `http` |
| `HONCHO_PORT` | `8765` | HTTP port when `HONCHO_TRANSPORT=http` |
| `HONCHO_TOKENS` | unset | comma list of bearer tokens for HTTP mode |
| `HONCHO_EXTRA_TOOLS` | unset | `os.pathsep` list of extra tool directories |

Every value is parsed tolerantly: a malformed number falls back to its default
instead of stopping the server from starting.

Updates: `npx honcho-pi@latest update` (keeps the database). Status: `npx honcho-pi@latest status`.

## Development

```bash
python3 -m pytest             # full suite, no network
bash bin/clean-code.sh        # quality gate
bash bin/web-deploy.sh        # build + deploy the web UI
```

## License

MIT. See [LICENSE.md](LICENSE.md).