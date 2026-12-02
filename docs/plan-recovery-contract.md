# Persistent Recovery & Today — contract (P1)

Status: **implemented and tested** on `feat/recovery-p1` (stacked on `feat/accounts-auth`):
`backend/app/services/plan_recovery.py`, `backend/app/services/today.py`,
`backend/tests/test_plan_recovery.py`, `backend/tests/test_today.py`.
All routes below are private: ownership rules from `docs/auth-contract.md` §3 apply.
The public stateless `POST /api/recovery/preview` (P0) is unchanged; this API reuses its algorithm
(`app/services/recovery.py`, version `recovery-p0.1`) and never duplicates it. No LLM is involved.

---

## Part A — Persistent Recovery

### A1. Workflow

1. The user has an **active** weekly plan (not yet through Reality Check).
2. The user reports changed availability → `POST …/recovery/preview`.
3. The server reads the **current saved tasks** (authoritative, not client data) and runs the P0 algorithm on the
   **remaining work only**.
4. The server returns the proposed revision + a `fingerprint` of the exact state it was computed from.
5. The user confirms → `POST …/recovery/apply` with that fingerprint.
6. The server recomputes, checks the fingerprint, applies **in one transaction**.
7. The previous state stays in the **revision history**; rollback is possible.
8. The user continues with the updated plan (task ticks, Reality Check, next week — unchanged endpoints).

### A2. What counts as remaining work

| Task status | In the recalculation | Kept as is |
|---|---|---|
| `done` | no | status, `actual_minutes` |
| `skipped` | no | status (the user's own decision) |
| `pending` | yes: `planned_minutes` | — |
| `partial` | yes: `planned_minutes − actual_minutes` | status, `actual_minutes` |
| fully deferred | no | already in the deferred list |

Task priority = the goal's Future Self priority (1–5), overridable per request.

### A3. How a revision changes tasks

| Preview action | Effect on the task |
|---|---|
| `keep` | unchanged |
| `shorten` | `planned_minutes = actual_minutes + proposed`; the cut part is added to `deferred_minutes` |
| `defer` | `planned_minutes = actual_minutes`; the remaining part is added to `deferred_minutes`. A pending task becomes **fully deferred**: it leaves `tasks` and appears in `deferred_tasks` |

- Nothing is deleted or marked done; `status` and `actual_minutes` never change.
- **No hidden debt:** Reality Check and next-week carry-over use the reduced `planned_minutes`, so deferred work is
  never counted as missed and is never silently pushed into the next week. It stays visible in `deferred_tasks`.
- Zero time or `"pause": true` → every remaining task is deferred (`status: "paused"` in the preview).

### A4. Endpoints

| Method | Path | Body | Success |
|---|---|---|---|
| `POST` | `/api/users/{uid}/plans/{pid}/recovery/preview` | `PlanRecoveryIn` | `200` `PlanRecoveryPreviewOut` |
| `POST` | `/api/users/{uid}/plans/{pid}/recovery/apply` | `PlanRecoveryApplyIn` | `200` `PlanRecoveryAppliedOut` |
| `GET` | `/api/users/{uid}/plans/{pid}/revisions` | — | `200` `PlanRevisionOut[]` |
| `POST` | `/api/users/{uid}/plans/{pid}/revisions/{n}/rollback` | `{"expected_revision": int}` | `200` `PlanRecoveryAppliedOut` |

`PlanRecoveryIn` (integer minutes, unknown fields rejected):
```json
{"available_minutes_rest_of_week": 180, "available_today_minutes": 30, "pause": false,
 "priorities": {"41": 5, "44": 2}}
```
`priorities` is optional (`task_id` → 1–5).

`PlanRecoveryPreviewOut`:
```json
{
  "plan_id": 7, "base_revision": 1, "fingerprint": "9f2c…(64 hex)",
  "persisted": false,
  "preview": { "…": "exactly the P0 RecoveryPreviewOut, task ids are backend task ids as strings" },
  "changes": [
    {"task_id": 41, "title": "SAT: …", "day_of_week": 0, "status": "pending", "actual_minutes": 0,
     "planned_minutes_before": 90, "planned_minutes_after": 90, "deferred_minutes_added": 0,
     "action": "keep", "reason": "fits_budget"}
  ],
  "preserved": [{"task_id": 40, "status": "done", "actual_minutes": 90}]
}
```

`PlanRecoveryApplyIn`: `{"fingerprint": "<from preview>", "request": PlanRecoveryIn}`
(the same request that produced the preview).

`PlanRecoveryAppliedOut`: `{"plan": <plan object>, "revision": PlanRevisionOut}`.

`PlanRevisionOut`:
```json
{"number": 2, "reason": "recovery", "created_at": "…", "fingerprint": "…", "from_revision": 1,
 "summary": {"planned_minutes": 165, "deferred_minutes": 195, "kept": 1, "shortened": 1, "deferred": 3},
 "tasks": [{"task_id": 41, "planned_minutes": 90, "deferred_minutes": 0}]}
```
Revision `1` (`reason: "initial"`) is the original plan, recorded at the first change. `reason` is
`initial | recovery | rollback`.

Plan objects (`GET/POST …/plans`) gain: `revision` (int), `deferred_tasks` (list of task objects with
`deferred_minutes`), `deferred_minutes_total`. `tasks` no longer lists fully deferred tasks; every task object
gains `deferred_minutes`.

### A5. Safety rules

- **Stale preview:** the fingerprint covers plan id, revision, every task's status / planned / actual / deferred
  minutes, the request and the algorithm version. If anything changed since the preview (a task was ticked, another
  device applied a revision) → `409 stale_preview`; the client must preview again.
- **Duplicate apply:** applying the same fingerprint twice → `409 already_applied` (no second change).
- **Rollback** restores only planning fields (`planned_minutes`, `deferred_minutes`) from revision *n*; task
  statuses and `actual_minutes` recorded later are kept. It creates a new revision (`reason: "rollback"`).
  `expected_revision` must equal the current one, else `409 stale_revision`.
- Reviewed plans (after Reality Check) are read-only: `409 plan_reviewed`.
- A fully deferred task cannot be ticked: `PATCH …/tasks/{id}` → `409 task_deferred` (roll back first).
- Every apply and rollback writes a memory event: `recovery_applied` / `recovery_rolled_back`.

### A6. Errors

| Status | `code` | When |
|---|---|---|
| 404 | `not_found` | plan / revision not found or not the user's |
| 409 | `plan_reviewed` | plan already through Reality Check |
| 409 | `nothing_to_recover` | no pending or partial work left |
| 409 | `stale_preview` | state changed since the preview |
| 409 | `already_applied` | this fingerprint was already applied |
| 409 | `stale_revision` | rollback with an outdated `expected_revision` |
| 409 | `already_current` | rollback to the revision that is already current |
| 422 | `unknown_task_priority` | `priorities` names a task that is not open work of this plan |
| 422 | `too_many_tasks` | more than 50 open tasks (P0 limit) |
| 409 | `task_deferred` | ticking a fully deferred task |
| 422 | — | invalid body (FastAPI list) |

Error body: `{"detail": "…", "code": "…"}`.

---

## Part B — Today Dashboard

`GET /api/users/{uid}/today` — private. `GET /api/me/today` — the same for the logged-in account (Bearer, no id). Optional `?date=YYYY-MM-DD` (for testing and "view another day");
default = today **in the account's timezone** (`timezone` from `/api/auth/me`, `UTC` for legacy users).

```json
{
  "date": "2026-12-02", "timezone": "Asia/Almaty", "weekday": 2,
  "status": "active",
  "plan": {"id": 7, "week_index": 1, "week_start": "2026-11-30", "week_end": "2026-12-06",
           "status": "active", "revision": 2},
  "today": {"planned_minutes": 135, "completed_minutes": 45, "remaining_minutes": 90,
            "tasks": [{"id": 43, "title": "…", "goal_title": "SAT", "status": "partial",
                       "planned_minutes": 90, "actual_minutes": 45, "remaining_minutes": 45}]},
  "week": {"planned_minutes": 630, "completed_minutes": 270, "remaining_minutes": 360,
           "deferred_minutes": 90, "remaining_tasks": 6},
  "next_action": {"kind": "continue_task", "task_id": 43, "minutes": 45, "reason": "partial_task_today"},
  "warnings": [{"code": "earlier_tasks_open", "params": {"tasks": 2, "minutes": 120}}]
}
```

`status`: `no_plan` · `week_not_started` · `active` · `week_over` (Reality Check due) · `reviewed` · `paused`
(all remaining work deferred).

`next_action.kind` → `reason`:
- `continue_task` → `partial_task_today` · `start_task` → `pending_task_today`
- `start_task` → `earlier_task_open` (nothing left today, an earlier day still open)
- `rest` → `today_done` (next task is on a later day; `task_id` of that task, `minutes` = its remaining)
- `rest` → `week_not_started` (`task_id` / `minutes` of the first task of the week)
- `reality_check` → `week_over` or `all_tasks_closed`
- `generate_plan` → `plan_reviewed` · `choose_scenario` → `no_decision` · `generate_plan` → `no_plan`
- `resume` → `paused`

`warnings[].code`: `earlier_tasks_open` (`tasks`, `minutes`) · `deferred_backlog` (`minutes`) ·
`today_over_session_limit` (`minutes`, `limit` = 240) · `week_over_reality_check_due` · `legacy_timezone_utc`.

`next_action` has `task_id` and `minutes` only for task-related kinds. Skipped tasks are closed (the user's
decision) and never reported as open. Minutes are integers. Completed minutes come only from saved `actual_minutes`; nothing is estimated and no
academic performance is shown.
