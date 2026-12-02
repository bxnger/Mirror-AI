/**
 * "What should I realistically study today?" — pure view over the saved plan.
 * Only real plan/task data is used; nothing is estimated about the user.
 *
 *  - Backend plans have a weekday per task → today's tasks ("day" mode).
 *  - Local (demo) plans have no weekdays → the current week's tasks ("week" mode).
 */
import { currentWeek } from "./plan";
import type { Plan, PlanTask, Priority } from "./types";

export type TodayMode = "day" | "week";

export interface TodayView {
  mode: TodayMode;
  week: number;
  /** 0 = Monday … 6 = Sunday */
  weekday: number;
  tasks: PlanTask[];
  plannedMinutes: number;
  doneMinutes: number;
  remainingMinutes: number;
  /** Highest-priority open task, or null when nothing is left. */
  next: PlanTask | null;
  /** Open tasks in the rest of the week (day mode only), for "nothing today" states. */
  weekOpenCount: number;
}

const PRIORITY_RANK: Record<Priority, number> = { high: 0, medium: 1, low: 2 };

export const weekdayOf = (d: Date) => (d.getDay() + 6) % 7;

export const plannedMinutesOf = (t: PlanTask) => t.plannedMinutes ?? Math.round(t.estimateHours * 60);

/** Actual minutes: backend value when present, else full minutes for a done task. */
export function doneMinutesOf(t: PlanTask) {
  if (t.actualMinutes !== undefined) return t.actualMinutes;
  return t.done ? plannedMinutesOf(t) : 0;
}

/** Fully finished = done (or locally checked). Partial still has minutes left, so it stays open. */
export const isFinished = (t: PlanTask) => (t.status ? t.status === "done" : t.done);

export const isOpen = (t: PlanTask) => !t.locked && t.status !== "skipped" && !isFinished(t);

export function todayView(plan: Plan, now = new Date()): TodayView {
  const week = currentWeek(plan, now);
  const weekday = weekdayOf(now);
  const weekTasks = plan.tasks.filter((t) => t.week === week);
  const hasDays = weekTasks.some((t) => t.dayOfWeek !== undefined);
  const tasks = hasDays ? weekTasks.filter((t) => t.dayOfWeek === weekday) : weekTasks;

  const plannedMinutes = tasks.reduce((s, t) => s + plannedMinutesOf(t), 0);
  const doneMinutes = tasks.reduce((s, t) => s + doneMinutesOf(t), 0);
  const next =
    tasks
      .map((t, i) => ({ t, i }))
      .filter(({ t }) => isOpen(t))
      .sort((a, b) => PRIORITY_RANK[a.t.priority] - PRIORITY_RANK[b.t.priority] || a.i - b.i)[0]?.t ?? null;

  return {
    mode: hasDays ? "day" : "week",
    week,
    weekday,
    tasks,
    plannedMinutes,
    doneMinutes,
    remainingMinutes: Math.max(0, tasks.filter(isOpen).reduce((s, t) => s + plannedMinutesOf(t) - doneMinutesOf(t), 0)),
    next,
    weekOpenCount: hasDays ? weekTasks.filter(isOpen).length : 0,
  };
}
