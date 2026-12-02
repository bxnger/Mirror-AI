"use client";

import { ApiErrorNotice } from "@/components/layout/profile-gate";
import { TaskStatusControl } from "@/components/plan/task-status";
import { ButtonLink } from "@/components/ui/button";
import { ArrowRight, Check, IconBranch } from "@/components/ui/icons";
import { Meter, PageHeader, Tag } from "@/components/ui/surface";
import { doneMinutesOf, isFinished, plannedMinutesOf, todayView, type TodayView } from "@/domain/today";
import type { PlanTask, Profile } from "@/domain/types";
import { formatDate, formatMinutes, t } from "@/i18n";
import { cn } from "@/lib/cn";
import { commands } from "@/lib/store/commands";
import { useCommand } from "@/lib/store/use-command";
import type { MirrorState } from "@/lib/store/use-mirror";

const PRIORITY_TONE = { high: "risk", medium: "warn", low: "neutral" } as const;

/** Prominent, always-available way out when the plan no longer fits real life. */
function RecoveryEntry() {
  const T = t.today;
  return (
    <section aria-labelledby="today-recovery" className="flex flex-col gap-3 rounded-panel border border-dashed border-path-b/50 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <h2 id="today-recovery" className="text-[15px] font-semibold text-ink">
          {T.recoveryTitle}
        </h2>
        <p className="mt-0.5 text-[13.5px] text-ink-2">{T.recoveryText}</p>
      </div>
      <ButtonLink href="/recover" variant="secondary" iconRight={<ArrowRight />} className="shrink-0">
        {T.recoveryCta}
      </ButtonLink>
    </section>
  );
}

function StateCard({ title, text, children }: { title: string; text: string; children?: React.ReactNode }) {
  return (
    <section className="rounded-panel border border-line-strong bg-surface-2 px-5 py-5 md:px-6">
      <h2 className="font-serif text-[22px] leading-snug text-ink">{title}</h2>
      <p className="mt-1.5 text-[14px] text-ink-2">{text}</p>
      {children && <div className="mt-4 flex flex-wrap gap-2">{children}</div>}
    </section>
  );
}

function TaskRow({ task, remote, onToggle, busy }: { task: PlanTask; remote: boolean; onToggle: (id: string) => void; busy: boolean }) {
  const title = task.source === "system" ? t.plan.review : task.title;
  const planned = plannedMinutesOf(task);
  return (
    <li className="grid gap-2 px-4 py-3 md:px-5">
      <div className="flex items-start gap-3">
        {!remote && (
          <label className="mt-0.5 cursor-pointer">
            <input type="checkbox" className="peer sr-only" checked={task.done} disabled={busy} onChange={() => onToggle(task.id)} aria-label={title} />
            <span
              aria-hidden="true"
              className={cn(
                "grid size-[18px] place-items-center rounded-[5px] border peer-focus-visible:ring-2 peer-focus-visible:ring-path-a/60",
                task.done ? "border-done bg-done text-bg" : "border-line-strong",
              )}
            >
              {task.done && <Check size={12} strokeWidth={2.4} />}
            </span>
          </label>
        )}
        <div className="min-w-0 flex-1">
          <p className={cn("text-[14.5px] leading-snug break-words", isFinished(task) ? "text-ink-3 line-through" : "text-ink")}>{title}</p>
          <p className="mt-1 flex flex-wrap items-center gap-1.5">
            <Tag tone={PRIORITY_TONE[task.priority]}>{t.labels.priority[task.priority]}</Tag>
            <span className="tabular font-mono text-[11.5px] text-ink-3">{formatMinutes(planned)}</span>
          </p>
        </div>
      </div>
      {remote && <TaskStatusControl task={task} title={title} />}
    </li>
  );
}

function Summary({ view }: { view: TodayView }) {
  const T = t.today;
  const items = [
    { k: T.planned, v: view.plannedMinutes },
    { k: T.done, v: view.doneMinutes },
    { k: T.remaining, v: view.remainingMinutes },
  ];
  return (
    <section aria-label={T.tasks} className="rounded-panel border border-line bg-surface/70 px-5 py-4">
      <dl className="grid grid-cols-3 gap-3">
        {items.map((x) => (
          <div key={x.k} className="min-w-0">
            <dt className="eyebrow">{x.k}</dt>
            <dd className="tabular mt-1 font-serif text-[17px] leading-tight text-ink sm:text-[22px] md:text-[26px]">{formatMinutes(x.v)}</dd>
          </div>
        ))}
      </dl>
      <Meter
        className="mt-3"
        value={view.doneMinutes}
        max={Math.max(view.plannedMinutes, 1)}
        label={`${formatMinutes(view.doneMinutes)} / ${formatMinutes(view.plannedMinutes)}`}
        tone="done"
        overflowTone="warn"
      />
    </section>
  );
}

export function TodayDashboard({ state }: { state: MirrorState & { profile: Profile } }) {
  const T = t.today;
  const cmd = useCommand();
  const now = new Date();
  const header = (lead?: string) => (
    <PageHeader eyebrow={T.eyebrow} title={T.title(formatDate(now, { day: "numeric", month: "long", weekday: "long" }))} lead={lead} />
  );

  // Intentional pause: the profile says there is no study time.
  if (state.profile.hoursPerWeek === 0) {
    return (
      <div className="grid gap-6">
        {header()}
        <StateCard title={T.pausedTitle} text={T.pausedText} />
        <RecoveryEntry />
      </div>
    );
  }

  if (!state.plan) {
    return (
      <div className="grid gap-6">
        {header()}
        <StateCard title={T.noPlanTitle} text={T.noPlanText}>
          <ButtonLink href="/recover" variant="primary" iconRight={<ArrowRight />}>
            {T.recoveryCta}
          </ButtonLink>
          <ButtonLink href="/lab" variant="secondary" icon={<IconBranch />}>
            {T.openLab}
          </ButtonLink>
        </StateCard>
      </div>
    );
  }

  const view = todayView(state.plan, now);
  const remote = Boolean(state.remote);
  const toggle = (id: string) => void cmd.run(() => commands.toggleTask(id));

  return (
    <div className="grid gap-5 md:gap-6">
      {header(view.mode === "day" ? T.leadDay : T.leadWeek)}
      <p className="-mt-3 font-mono text-[11.5px] text-ink-3">{T.week(view.week)}</p>

      {view.next ? (
        <section aria-labelledby="today-next" className="rounded-panel border border-ink/40 bg-surface-2 px-5 py-5 md:px-6">
          <p className="eyebrow">{T.nextEyebrow}</p>
          <h2 id="today-next" className="mt-2 flex items-start gap-2 font-serif text-[22px] leading-snug text-ink md:text-[26px]">
            <ArrowRight size={20} className="mt-1.5 shrink-0" />
            <span className="min-w-0 break-words">
              {T.next(view.next.source === "system" ? t.plan.review : view.next.title, formatMinutes(plannedMinutesOf(view.next) - doneMinutesOf(view.next)))}
            </span>
          </h2>
          <p className="mt-2 text-[14px] text-ink-2">{T.nextWhy}</p>
          <p className="mt-1 text-[12.5px] text-ink-3">{T.noCompletion}</p>
        </section>
      ) : view.tasks.length === 0 ? (
        <StateCard title={T.restTitle} text={T.restText(view.weekOpenCount)}>
          <ButtonLink href="/plan" variant="secondary">
            {T.openPlan}
          </ButtonLink>
        </StateCard>
      ) : (
        <StateCard title={T.allDoneTitle} text={T.allDoneText}>
          <ButtonLink href="/plan" variant="secondary">
            {T.openPlan}
          </ButtonLink>
        </StateCard>
      )}

      {view.tasks.length > 0 && (
        <>
          <Summary view={view} />
          <section aria-labelledby="today-tasks" className="rounded-panel border border-line bg-surface/70">
            <div className="flex items-baseline justify-between px-4 pt-4 md:px-5">
              <h2 id="today-tasks" className="text-[15px] font-semibold text-ink">
                {T.tasks}
              </h2>
              <ButtonLink href="/plan" variant="ghost" size="sm">
                {T.openPlan}
              </ButtonLink>
            </div>
            <ul className="mt-1 divide-y divide-line">
              {view.tasks.map((task) => (
                <TaskRow key={task.id} task={task} remote={remote} onToggle={toggle} busy={cmd.pending} />
              ))}
            </ul>
            {cmd.error !== null && (
              <div className="px-4 pb-4 md:px-5">
                <ApiErrorNotice error={cmd.error} />
              </div>
            )}
          </section>
        </>
      )}

      <RecoveryEntry />
    </div>
  );
}
