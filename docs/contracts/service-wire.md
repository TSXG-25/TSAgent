# Service Wire Contract — frontend integration reference

The desktop talks to `AgentService` over a single HTTP endpoint. This
document covers everything a frontend consumer needs: transport,
envelopes, identities, method semantics, and the traps we have already
hit in production.

## Transport

```
POST http://127.0.0.1:8765/rpc          — every method, JSON body
```

Loopback only: non-loopback `Host` and non-allowlisted `Origin` are 403 (`--allow-origin` / `TSAGENT_SIDECAR_ALLOWED_ORIGINS`).

Request envelope — flat JSON-RPC style, `id`/`method`/`params`:

```json
{ "id": "req-1", "method": "start_run", "params": { "tenant_id": "...", ... } }
```

Response envelope — exactly one of two shapes (validated with `exactKeys`):

```json
{ "id": "req-1", "ok": true,  "result": { ... } }
{ "id": "req-1", "ok": false, "error": { "code": "...", "message": "...", "retryable": false } }
```

A response with extra top-level keys, a missing `id`, or an `ok` flag that
is not a boolean is a transport bug — the client surfaces it as a
`LocalTransportProtocolError`.

## Identity & sessions

Session-scoped methods carry `tenant_id`, `user_id`, `session_id`, and
`request_id`. Work item methods use tenant and user scope and resolve the
item's session from its root Task.

- `tenant_id`/`user_id` are the real identity scope. The desktop uses
  `tenant-local`/`user-local` (env-driven).
- **`session_id` is a locator, not an identity.** Sessions are
  first-class — the sidebar selects which session a send targets, and a
  client may read runs/events from any session. `assertIdentity` only
  enforces the tenant; enforcing session equality breaks session
  switching.
- Generate a `request_id` for each user action (`requestIdForRun(n)` or
  `crypto.randomUUID()`). `start_run`, `create_work_item`, and `start_work_item` reuse the
  admitted identity on replay of the same request.
- The page-load identity session is `session-desktop-<uuid>`, generated
  once per load. "新建任务" calls `create_session`; every later call
  passes that `session_id` explicitly in its request.

## Runs

```
start_run   { request_text, task_id?, workspace_root?, context_refs?, metadata? } → run handle {run_id, status}
get_run     { run_id }                             → snapshot (status/conversation/output)
list_runs                                            → RunSnapshot[] (identity scope)
read_events { run_id, after_sequence }              → RunEvent[]
subscribe_events { run_id, after_sequence }         → long-poll (~8s hold) → new events
pause_run / resume_run / cancel_run { run_id }      → lifecycle transitions
```

- `start_run` alone doesn't execute — the runtime picks up CREATED heads
  and transitions them through the loop (CREATED → RUNNING →
  COMPLETED/FAILED_TERMINAL/BLOCKED/SUSPENDED). A session admits parallel
  Runs. `RUN_ALREADY_ACTIVE` means this Run is already held by a live
  worker (per-run lease and fence), e.g. resuming a Run that is running.
- `output` carries the final reply (`run.output.text`) and is what the
  chat thread should render; `conversation` is the interim message list.
- `assistant_delta` events stream live tokens — fold them into the last
  assistant message for typing-effect output.
- `context_refs` are workspace-scoped attachments: `file:<workspace-relative
  path>`, `task:<task_id>`, `run:<run_id>` are accepted on `start_run`
  (`artifact:` is not — no producing run exists yet); unresolvable refs are
  `INVALID_REQUEST`. The run's resolved workspace root and validated refs
  are persisted on the start record, so resume and `read_artifact` re-enter
  the same workspace even when it was an explicit root rather than the
  session binding.
- **`refreshRun` must accept runs it has never seen** — pass the owning
  `session_id` so the locator can fetch cold runs. Runs not in the
  in-memory map are invisible to a plain `refreshRun(runId)`.

## Delegation & tasks

```
delegate_run { parent_run_id, request_text, target_planet, profile_id?, context_refs? }
             → { task_id, handoff_id, session_id, target_planet }
create_task / list_tasks / list_handoffs / list_participants / list_approvals
request_approval { run_id, action, params, risk_level } → approval record
decide_approval  { run_id, approval_id, decision }       — approve / deny
```

- `delegate_run` needs a real `parent_run_id` — the child run anchors
  under the parent's session (`main:subtask:<task_id>`). Sending with an
  empty parent is `INVALID_REQUEST`; with no active run, fall back to a
  standalone `start_run`.
- The returned `session_id` is the **parent's** session — the child run
  lives at `main:subtask:<task_id>`, derived by convention.
- Every risk-2 tool call (`browser_click`, `browser_type`, …) stops at
  `WAITING_USER` with a `PENDING` approval — `decide_approval` unblocks it.

## Work items (Omni)

Work item methods take `tenant_id`, `user_id`, and `request_id`.

| Method | Additional params | Result |
| --- | --- | --- |
| `create_work_item` | `original_text` | An item with its own session and root `task_id` |
| `list_work_items` | `limit?` | The user's items ordered by most recently updated |
| `get_work_item` | `task_id` | Item, Runs in its Task tree, and verification records |
| `update_work_item` | `task_id`, `goal`, `next_step` | Updated item |
| `adopt_work_item_version` | `task_id`, `verification_run_id` | Item pointing to the chosen passing verification |
| `review_work_item_result` | `task_id`, `run_id` | Acknowledges one terminal attempt in the user's item tree |
| `request_work_item_scope` | `task_id` | Adds the captured idea to the scope inbox, without creating a Run |
| `confirm_work_item` | `task_id`, `workspace_id`, `goal`, `allowed_paths`, `verification_command` | Item with the approved repository and initial Git baseline |
| `start_work_item` | `task_id` | Durable Run under a Mars child Task |

The root `task_id` identifies the item. `create_work_item` stores the
original text, session, and Task in one transaction. Reusing its request ID
with different text yields `IDEMPOTENCY_CONFLICT`. The item owns its session
for as long as the item exists. `list_sessions` filters work item and delegated
sessions before its limit. Lookups use `WORK_ITEM_NOT_FOUND` for both missing and
out-of-scope items.

Each verification belongs to one Run and records the baseline and exact
candidate Git commit, command, and exit code. Adoption references a passing
record for the same item. The verifier writes these records internally.

`list_pending_items` includes `work_item_scope` after an explicit start while the item awaits scope
confirmation and `work_item_result` for a terminal attempt awaiting review.
Each row identifies its item by `task_id`. Result rows also carry the attempt's
own session and Run IDs. Reviewing a result preserves the adoption choice.
Adopting a passing result also marks that attempt reviewed.

Confirmation binds the registered Git root to the item's session and keeps the
first committed baseline. A changed goal needs a fresh confirmation to dispatch.
Use `.` in `allowed_paths` to approve the whole repository. Start snapshots the
approved scope, command, and adopted commit or initial baseline. Each start has
its own request ID. Replaying it returns the admitted Run, including after later
changes to the item.

`read_events` carries Codex reports as `codex_event`, including its actual process
exit. The terminal Run event carries the candidate and the verifier's exit code,
workspace diff preview, and verification-related file names. The passing receipt
and the completion event commit together. `get_run` returns the verification
output and any terminal failure, and `cancel_run` stops the executing process.

## Motifs (Pluto)

```
create_motif  { text, source: "user"|"auto" }         → motif_id
assign_motif  { motif_id, parent_run_id }             → delegate to pluto
resolve_motif { motif_id, resolution, resolution_run_id }
list_motifs                                           → motif rail (open/exploring/resolved)
```

Resolving writes a governed fact (`category="motif"`,
`source_kind="motif"`) into long-term memory — visible via `list_facts`.

## Workflow graphs (Uranus)

```
upsert_workflow_graph { graph_id, name, definition_json }
list_workflow_graphs / get_workflow_graph
run_graph { graph_id, parent_run_id } → per-task-node child runs
```

`run_graph` executes `task` nodes as real `delegate_run` + `start_run`
pairs in edge order; every node is a real run with approvals/events.

## Everything else

```
list_skills / list_profiles / upsert_profile / list_workspaces / upsert_workspace
create_session / list_sessions           — session registry
list_facts / forget_fact                 — governed memory
search_artifacts / list_artifacts / read_artifact { run_id, artifact_id } → { text, stale } — generated outputs
list_schedules / upsert_schedule         — Saturn timers
record_evaluation / list_evaluations     — Earth verdicts
list_workflows                           — code-registered workflows
web_search                               — server-side search
get_settings / update_settings           — provider/model config
```

## Traps already hit — don't re-learn them

1. **`session_id` is a locator.** `assertIdentity` rejecting runs in other
   sessions killed refresh loops — only `tenant_id` is an identity check.
2. **An active lease is scoped to a Run.** Separate Runs can execute in
   the same session.
3. **`parent_run_id` must be real.** Delegation anchors to a live run;
   empty string is INVALID_REQUEST, stale ids hit `RUN_NOT_FOUND` (the
   service now maps cross-session parents to a clean error, not 500).
4. **Output ≠ conversation.** `run.output.text` is the final reply and
   must be rendered separately — early UI only painted `conversation`
   and replies looked missing.
5. **`request_id` is the idempotency key.** Re-using it replays a stored
   result — mint a fresh one per user gesture, not per page.
6. **`refreshRun` needs the session locator.** A run absent from the
   client's map cannot be fetched by run_id alone — always pass the
   owning `session_id`.
7. **`subscribe_events` long-polls** — hold ~8s for new durable events;
   abort on navigation is normal, not an error.
8. **Response envelopes are strict** — `exactKeys({id, ok, result})`; an
   extra key or a numeric `id` fails the whole response.
9. **Responses arrive out of order.** The stdio sidecar dispatches every
   request concurrently (a Finder dialog must not stall approvals);
   correlate by `id`, never by position. `shutdown` waits for in-flight
   calls to answer first.
10. **`create_session { planet }` claims only an unclaimed session.** The
    first claim wins; the returned summary carries the real owner, so a
    foreign-owned session can be viewed without being stolen.
