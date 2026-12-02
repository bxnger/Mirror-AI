"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useId, useState, type FormEvent } from "react";
import { Logo } from "@/components/brand/logo";
import { ApiErrorNotice } from "@/components/layout/profile-gate";
import { Preferences } from "@/components/layout/preferences";
import { Button, ButtonLink } from "@/components/ui/button";
import { ArrowRight } from "@/components/ui/icons";
import { TextInput } from "@/components/ui/form";
import { LoadingBlock } from "@/components/ui/surface";
import type { Profile, Stage } from "@/domain/types";
import { t } from "@/i18n";
import { useLocale } from "@/i18n/use-locale";
import { API_MODE } from "@/lib/api";
import { RECOVERY_CATEGORIES, type RecoveryCategory } from "@/lib/api/recovery";
import { cn } from "@/lib/cn";
import { createId } from "@/lib/id";
import { horizonFromDate } from "@/lib/remote/mapping";
import { ensureSynced, useSyncStatus } from "@/lib/remote/session";
import { commands } from "@/lib/store/commands";
import { useMirror } from "@/lib/store/use-mirror";

/** School exams vs everything else — only used to prefill the stage, editable in the full setup. */
const STAGE_BY_CATEGORY: Record<RecoveryCategory, Stage> = { ent: "school", sat: "school", ielts: "university", other: "university" };

type Errors = Partial<Record<"subject" | "date" | "hours" | "topic", string>>;

/**
 * Short exam-preparation setup: only the fields that immediately feed Today and Recovery.
 * The full five-step onboarding stays available as "detailed setup".
 */
export function QuickStart() {
  useLocale();
  const S = t.start;
  const router = useRouter();
  const state = useMirror();
  const sync$ = useSyncStatus();
  const ids = { subject: useId(), date: useId(), hours: useId(), topic: useId() };
  const [category, setCategory] = useState<RecoveryCategory>("ent");
  const [subject, setSubject] = useState("");
  const [date, setDate] = useState("");
  const [hours, setHours] = useState("");
  const [topic, setTopic] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<unknown>(null);

  useEffect(() => {
    if (API_MODE === "remote") ensureSynced();
  }, []);

  const waiting = state === null || (API_MODE === "remote" && !state.isDemo && sync$.kind !== "ready" && sync$.kind !== "error");

  async function submit(e: FormEvent) {
    e.preventDefault();
    const err: Errors = {};
    if (!subject.trim() || subject.trim().length > 120) err.subject = S.errors.subject;
    const d = date ? new Date(`${date}T12:00:00`) : null;
    if (!d || Number.isNaN(d.getTime()) || d.getTime() <= Date.now()) err.date = S.errors.date;
    const h = /^\d{1,2}$/.test(hours.trim()) ? Number(hours.trim()) : Number.NaN;
    if (!Number.isInteger(h) || h < 0 || h > 80) err.hours = S.errors.hours;
    if (topic.trim().length > 80) err.topic = S.errors.topic;
    setErrors(err);
    if (Object.keys(err).length) return;

    const now = new Date().toISOString();
    const title = S.goalTitle(t.recovery.form.categories[category], subject.trim()) + (topic.trim() ? ` — ${topic.trim()}` : "");
    const profile: Profile = {
      name: "",
      stage: STAGE_BY_CATEGORY[category],
      goals: [{ id: createId(), title: title.slice(0, 160), priority: "high", horizonMonths: horizonFromDate(d!.toISOString()) }],
      skills: [],
      hoursPerWeek: h,
      constraints: [],
      constraintNote: "",
      createdAt: now,
      updatedAt: now,
    };
    setSaving(true);
    setSaveError(null);
    try {
      await commands.saveProfile(profile);
      router.push("/today");
    } catch (x) {
      setSaveError(x);
      setSaving(false);
    }
  }

  const field = (id: string, label: string, key: keyof Errors, input: React.ReactNode, hint?: string) => (
    <div>
      <label htmlFor={id} className="text-[13px] font-medium text-ink-2">
        {label}
      </label>
      <div className="mt-1.5">{input}</div>
      {errors[key] ? (
        <p id={`${id}-err`} className="mt-1 text-[12.5px] text-risk">
          {errors[key]}
        </p>
      ) : (
        hint && <p className="mt-1 text-[12px] text-ink-3">{hint}</p>
      )}
    </div>
  );

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-[720px] flex-col px-4 md:px-8">
      <header className="flex h-16 items-center justify-between gap-3">
        <Link href="/" className="shrink-0 rounded-md" aria-label="MIRROR AI">
          <Logo compact />
        </Link>
        <Preferences compact />
      </header>
      <main id="main" className="grid gap-6 pb-16 pt-4 md:pt-8">
        <div>
          <p className="eyebrow">{S.eyebrow}</p>
          <h1 className="mt-2 font-serif text-title font-normal tracking-[-0.015em] text-balance">{S.title}</h1>
          <p className="mt-2 text-ink-2">{S.lead}</p>
        </div>

        {waiting ? (
          <LoadingBlock label={t.common.loading} />
        ) : state?.profile ? (
          <div className="flex flex-col items-start gap-3 rounded-panel border border-line-strong bg-surface-2 px-5 py-5">
            <p className="text-ink">{S.exists}</p>
            <ButtonLink href="/today" variant="primary" iconRight={<ArrowRight />}>
              {S.existsCta}
            </ButtonLink>
          </div>
        ) : (
          <form onSubmit={submit} noValidate className="grid gap-5 rounded-panel border border-line bg-surface/70 px-5 py-5 md:px-6">
            <fieldset>
              <legend className="mb-1.5 text-[13px] font-medium text-ink-2">{S.category}</legend>
              <div className="grid grid-cols-4 gap-1 rounded-control border border-line bg-surface p-1">
                {RECOVERY_CATEGORIES.map((c) => (
                  <label
                    key={c}
                    className={cn(
                      "cursor-pointer rounded-[7px] py-1.5 text-center text-[13px] has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-path-a/50",
                      category === c ? "bg-surface-3 text-ink" : "text-ink-3 hover:text-ink-2",
                    )}
                  >
                    <input type="radio" name="category" className="sr-only" checked={category === c} onChange={() => setCategory(c)} />
                    {t.recovery.form.categories[c]}
                  </label>
                ))}
              </div>
            </fieldset>
            {field(
              ids.subject,
              S.subject,
              "subject",
              <TextInput id={ids.subject} value={subject} maxLength={120} placeholder={S.subjectPlaceholder} invalid={Boolean(errors.subject)} aria-describedby={errors.subject ? `${ids.subject}-err` : undefined} onChange={(e) => setSubject(e.target.value)} />,
            )}
            <div className="grid gap-5 sm:grid-cols-2">
              {field(
                ids.date,
                S.date,
                "date",
                <TextInput id={ids.date} type="date" value={date} invalid={Boolean(errors.date)} aria-describedby={errors.date ? `${ids.date}-err` : undefined} onChange={(e) => setDate(e.target.value)} />,
                S.dateHint,
              )}
              {field(
                ids.hours,
                S.hours,
                "hours",
                <TextInput id={ids.hours} inputMode="numeric" value={hours} placeholder="10" className="tabular font-mono" invalid={Boolean(errors.hours)} aria-describedby={errors.hours ? `${ids.hours}-err` : undefined} onChange={(e) => setHours(e.target.value)} />,
              )}
            </div>
            {field(
              ids.topic,
              `${S.topic} · ${t.common.optional}`,
              "topic",
              <TextInput id={ids.topic} value={topic} maxLength={80} placeholder={S.topicPlaceholder} invalid={Boolean(errors.topic)} aria-describedby={errors.topic ? `${ids.topic}-err` : undefined} onChange={(e) => setTopic(e.target.value)} />,
            )}
            {saveError !== null && <ApiErrorNotice error={saveError} />}
            <div className="flex flex-wrap items-center gap-3">
              <Button type="submit" variant="primary" disabled={saving} iconRight={<ArrowRight />}>
                {saving ? S.saving : S.submit}
              </Button>
              <Link href="/onboarding" className="text-[13.5px] text-ink-2 underline decoration-line-strong underline-offset-4 hover:text-ink">
                {S.advanced}
              </Link>
            </div>
          </form>
        )}
        <Link href="/recover" className="text-[13.5px] text-ink underline decoration-line-strong underline-offset-4 hover:decoration-ink">
          {S.tryRecovery}
        </Link>
      </main>
    </div>
  );
}
