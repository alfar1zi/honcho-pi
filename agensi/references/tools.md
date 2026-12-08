# Tool reference

Eight tools. Arguments are the ones the server actually accepts.

## recall

Search memory. Call this before answering any question about past work.

| Argument | Type | Meaning |
|---|---|---|
| `query` | string, required | What to look for. Use the user's own words. |
| `limit` | integer | How many records. 3 to 8 is the useful range. |
| `type` | string | One of FACT, RULE, DECISION, CORRECTION, INFERENCE, WORKFLOW, PROCEDURAL, REFLECTIVE, INTENT, ASSUMPTION. |
| `project` | string | Restrict to one project id. |
| `session` | string | Restrict to one capture session. |
| `verified_only` | boolean | Only records with an operator attestation. |
| `min_confidence` | number | Floor, 0 to 1. |
| `brief` | boolean | Index only: id, type, first line, token estimate. |
| `as_of` | string | ISO timestamp. What was true at that moment. |
| `explain` | boolean | Attach the score decomposition per hit. |
| `expand` | integer | Also return records adjacent in time to each hit. |

## remember

Store one durable fact, decision, rule or correction.

| Argument | Type | Meaning |
|---|---|---|
| `content` | string, required | The statement. One fact per record, under 2000 characters. |
| `type` | string | Defaults to FACT. |
| `evidence` | string | What was checked. Required when `verified` is true. |
| `verified` | boolean | Ignored through this server; the operator attests instead. |
| `confidence` | number | Capped at 0.65 for agent writes. |
| `tags`, `project`, `session` | string | Grouping. |
| `about_peer` | string | Peer or person this record is about. |
| `parent` | string | Parent record id this one derives from (subagent lineage). |
| `importance` | number | 0 to 1, affects INTENT cue ranking. |
| `cue` | string | Trigger phrase that surfaces an INTENT record on recall. |
| `anchor_path` | string | File the record describes; its hash is recorded for later stale detection. |
| `valid_from`, `valid_until` | string | ISO timestamps for a time-bounded fact. |

## reinforce

Record what happened after using a record.

| Argument | Type | Meaning |
|---|---|---|
| `signal` | string, required | `success`, `failure`, `correction`, `reinforce`, `decay`. |
| `id` | string | Defaults to the single record from the last recall. |
| `content` | string | Replacement text, `correction` only (max 2000 chars over MCP). |
| `evidence` | string | Why the correction is true. |

## forget

`id`, required. Deletes the row and scrubs the index.

## stats

No arguments. Counts by type and verification, plus usage counters:
recall events, sessions that called recall, and outcomes recorded.

## maintenance

| `op` | Does |
|---|---|
| `decay` | Ages confidence toward the floor, then consolidates. |
| `sleep` | Full pass: decay, consolidation, anchor check, eviction guards. |
| `forget_cold` | Reports cold records; deletes with `apply: true`. |
| `promote` | Promotes records that clear every guard. |
| `reflect` | Abstracts patterns across sessions. |
| `capture` | Extracts lessons from a session transcript. |
| `ingest_md` | Imports omp `memories/**/*.md`. |
| `review` | Returns candidate lessons and the rules to judge them by. |
| `pending`, `approve`, `reject` | Staged writes waiting for a decision (`pending_id`; dangerous/quarantined rules require CLI approval). |
| `not_conflict` | Marks two records (`a`, `b`) as not contradicting. |

Additional optional arguments: `apply` (boolean, for `sleep`, `reflect`, `forget_cold`, `capture`, `ingest_md`), `reflect` (boolean, for `capture`), `staging` (boolean, for `capture`), `session` (string, for `capture`), `pending_id` (integer), `a` / `b` (record ids).

## digest

`budget` (characters, default 2000) and `project`. Returns the always-injected
block: top rules and decisions, stable between calls so prompt caches hold.

## handoff

`session` (transcript path, optional) and `chars` (budget). Returns the working
brief built from that session's transcript: the operator's verbatim requests,
recorded decisions, observed failures and files touched. Call it after a model
switch or when resuming unknown work.
