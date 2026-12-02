/**
 * DEV FIXTURES — Recovery P1 interface states (dev gallery only, never shipped as a feature).
 *
 * The P1 API (apply / history / rollback) is NOT available yet. These shapes are local
 * UI props, deliberately NOT named or typed like API responses, so nothing can be wired to
 * them by accident. Replace with the real contract once docs/recovery-contract.md §9 is built.
 */
import type { RecoveryPreviewOut } from "@/lib/api/recovery";

/** Copy of the documented GET /recovery/demo preview (docs/recovery-contract.md §8). */
export const DEV_PREVIEW: RecoveryPreviewOut = {
  preview: true,
  persisted: false,
  algorithm_version: "recovery-p0.1",
  category: "ent",
  subject: "Математика (DEMO)",
  topic: null,
  status: "reduced",
  summary: {
    original_budget_minutes: 360,
    original_workload_minutes: 360,
    new_budget_minutes: 180,
    reserve_minutes: 15,
    planning_budget_minutes: 165,
    proposed_minutes: 165,
    unallocated_minutes: 0,
    deferred_minutes: 195,
    kept_count: 1,
    shortened_count: 1,
    deferred_count: 3,
    budget_change_ratio: 0.5,
  },
  tasks: [
    { id: "demo-mock", title: "Пробный вариант ЕНТ по математике", priority: 5, rank: 1, previous_minutes: 120, proposed_minutes: 120, deferred_minutes: 0, action: "keep", reason: "fits_budget" },
    { id: "demo-errors", title: "Разбор ошибок прошлого пробника", priority: 4, rank: 2, previous_minutes: 60, proposed_minutes: 45, deferred_minutes: 15, action: "shorten", reason: "shortened_to_fit" },
    { id: "demo-geometry", title: "Геометрия: задачи на площади", priority: 3, rank: 3, previous_minutes: 90, proposed_minutes: 0, deferred_minutes: 90, action: "defer", reason: "deferred_no_budget" },
    { id: "demo-formulas", title: "Повторение формул", priority: 2, rank: 4, previous_minutes: 45, proposed_minutes: 0, deferred_minutes: 45, action: "defer", reason: "deferred_no_budget" },
    { id: "demo-video", title: "Видеоразбор новой темы", priority: 1, rank: 5, previous_minutes: 45, proposed_minutes: 0, deferred_minutes: 45, action: "defer", reason: "deferred_no_budget" },
  ],
  template_plan: [],
  warnings: [
    { code: "workload_exceeds_new_budget", params: { workload_minutes: 360, planning_budget_minutes: 165 } },
    { code: "high_priority_reduced", params: { task_ids: "demo-errors" } },
  ],
  assumptions: ["minutes_are_focused_study_time", "deferred_tasks_are_kept_not_deleted", "reserve_is_10_percent_of_new_budget"],
  next_action: { kind: "start_task", task_id: "demo-mock", template_key: null, minutes: 10, reason: "highest_priority_kept_task" },
};

/** UI-only shape for the history mock-up. */
export interface DevRevisionRow {
  n: number;
  kind: "initial" | "recovery" | "rollback";
  at: string;
  current: boolean;
}

export const DEV_HISTORY: DevRevisionRow[] = [
  { n: 3, kind: "recovery", at: "2026-12-02T09:10:00", current: true },
  { n: 2, kind: "rollback", at: "2026-11-28T18:40:00", current: false },
  { n: 1, kind: "initial", at: "2026-11-23T08:00:00", current: false },
];
