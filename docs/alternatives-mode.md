# What-If `alternatives` mode, goal archiving, structured risks — contract (P1)

Status: **implemented and tested** on `feat/alternatives-mode` (`backend/app/services/whatif.py`,
`backend/tests/test_alternatives.py`). Branched from `feat/accounts-auth` so that the new goal route is
protected by the ownership check; independent of the Recovery branch.
Fixes the issues in `docs/architecture-review-paths.md`. Fully backward compatible: without the new fields the
API behaves exactly as today.

## 1. Comparison mode

`POST /api/users/{uid}/whatif/compare`

```json
{"scenario_ids": [21, 22], "mode": "alternatives"}
```

| `mode` | Meaning | Default |
|---|---|---|
| `allocation` | scenarios split one budget across goals pursued **at the same time** (current behaviour) | yes |
| `alternatives` | scenarios are **mutually exclusive options** (Lab paths A/B) | — |

In `alternatives` mode each scenario is evaluated only against the goals it funds:

| Metric / risk | `allocation` | `alternatives` |
|---|---|---|
| `unfunded_goal` for a goal funded only by another scenario | yes | **no** |
| `unfunded_goal` for a goal in this scenario with 0 h | yes | **yes** (real risk, no longer hidden) |
| `concentration` | yes | no (one option = one focus by design) |
| `priority_alignment` | number | `null` |
| `over_capacity`, `no_slack`, `thin_allocation`, `above_observed_*` | yes | yes |

The response gains `"mode"` in `metrics` and in each scenario's metrics. The explanation (LLM or template) is told
the mode and does not describe the other option as an unfunded goal.

## 2. Structured risks

Every risk already has `code`, `severity`, `message` and optional `goal_id`. It gains `params` (numbers for i18n):

| `code` | `params` |
|---|---|
| `unfunded_goal` | `goal_title` |
| `thin_allocation` | `goal_title`, `hours` |
| `above_observed_goal_pace` | `goal_title`, `observed_hours`, `planned_hours` |
| `over_capacity` | `total_hours`, `available_hours` |
| `no_slack` | — |
| `above_observed_capacity` | `observed_hours`, `total_hours` |
| `concentration` | `goal_title`, `share_percent` |

The frontend should filter and translate by `code` + `params` only (never by `message` text).

## 3. Goal archiving

`PATCH /api/users/{uid}/goals/{gid}` with `{"status": "archived"}` or `{"status": "active"}` → `200` goal object.

- Archived goals disappear from the twin, Gap Analysis, What-If and new plans (all of them already read
  only `active` goals); history (plans, Reality Checks, memory) is kept.
- A memory event `goal_changed` (`action: "archived" | "restored"`) is written.
- Archiving a goal funded by the current chosen scenario is allowed; the next plan simply skips it.

## 4. Frontend migration (no breaking change)

1. Send `"mode": "alternatives"` when comparing Lab paths.
2. Remove the `unfunded_goal` / `concentration` code filter and the text regex in `src/lib/remote/mapping.ts`.
3. Archive the old track goal when a path is replaced (`PATCH …/goals/{gid}`).
4. Translate risks by `code` + `params`.
