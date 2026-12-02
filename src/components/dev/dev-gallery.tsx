"use client";

import Link from "next/link";
import { useId, useState, type FormEvent, type ReactNode } from "react";
import { Logo } from "@/components/brand/logo";
import { Preferences } from "@/components/layout/preferences";
import { BeforeAfter } from "@/components/recovery/before-after";
import { Button } from "@/components/ui/button";
import { Alert } from "@/components/ui/icons";
import { TextInput } from "@/components/ui/form";
import { Tag } from "@/components/ui/surface";
import { DEV_HISTORY, DEV_PREVIEW } from "@/fixtures/dev/recovery-p1";
import { formatDate, t } from "@/i18n";
import { useLocale } from "@/i18n/use-locale";
import { cn } from "@/lib/cn";

/**
 * DEV GALLERY — interface states prepared for pending backend contracts.
 * Rendered only outside production (see app/dev/*). No network calls, no persistence:
 * every action button here only demonstrates the next UI state.
 */
function Shell({ title, children }: { title: string; children: ReactNode }) {
  useLocale();
  const G = t.devGallery;
  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-[1120px] flex-col px-4 md:px-8">
      <header className="flex h-16 items-center justify-between gap-3">
        <Link href="/" className="shrink-0 rounded-md" aria-label="MIRROR AI">
          <Logo compact />
        </Link>
        <Preferences compact />
      </header>
      <main className="grid gap-6 pb-16 pt-4">
        <div>
          <Tag tone="warn">{G.badge}</Tag>
          <h1 className="mt-3 font-serif text-title font-normal">{title}</h1>
          <p className="mt-1 text-[13.5px] text-ink-2">{G.note}</p>
        </div>
        {children}
      </main>
    </div>
  );
}

function State({ label, children }: { label: string; children: ReactNode }) {
  return (
    <section aria-label={label} className="grid gap-2">
      <p className="eyebrow">{label}</p>
      {children}
    </section>
  );
}

const card = "rounded-panel border border-line bg-surface/70 px-5 py-4";

export function RecoveryP1Gallery() {
  const G = t.devGallery;
  const S = G.states;
  const [confirmOpen, setConfirmOpen] = useState(false);
  return (
    <Shell title={G.recoveryTitle}>
      <div className="grid gap-8 lg:grid-cols-2">
        <State label={S.preview}>
          <div className={card}>
            <Tag tone="future">{t.recovery.previewBadge}</Tag>
            <div className="mt-3">
              <BeforeAfter data={DEV_PREVIEW} />
            </div>
          </div>
        </State>

        <State label={S.review}>
          <div className={card}>
            <h2 className="text-[15px] font-semibold text-ink">{G.review.title}</h2>
            <p className="mt-1 text-[13.5px] text-ink-2">{G.review.text}</p>
            <ul className="mt-3 grid gap-1.5 text-[13.5px]">
              {DEV_PREVIEW.tasks.map((x) => (
                <li key={x.id} className="flex justify-between gap-3">
                  <span className="min-w-0 truncate text-ink">{x.title}</span>
                  <span className="tabular shrink-0 font-mono text-ink-2">
                    {x.previous_minutes} → {x.proposed_minutes} {t.common.minutesShort}
                  </span>
                </li>
              ))}
            </ul>
            <div className="mt-4 flex flex-wrap gap-2">
              <Button variant="primary" onClick={() => setConfirmOpen(true)}>
                {G.review.apply}
              </Button>
              <Button variant="ghost">{G.review.cancel}</Button>
            </div>
          </div>
        </State>

        <State label={S.confirm}>
          <div role="dialog" aria-modal="false" aria-labelledby="dev-confirm" className={cn(card, "border-ink/40", confirmOpen && "ring-2 ring-path-a/40")}>
            <h2 id="dev-confirm" className="text-[15px] font-semibold text-ink">
              {G.confirm.title}
            </h2>
            <p className="mt-1 text-[13.5px] text-ink-2">{G.confirm.text}</p>
            <div className="mt-4 flex gap-2">
              <Button variant="primary">{G.confirm.yes}</Button>
              <Button variant="ghost" onClick={() => setConfirmOpen(false)}>
                {G.confirm.no}
              </Button>
            </div>
          </div>
        </State>

        <State label={S.applied}>
          <div className={cn(card, "border-done/50")}>
            <h2 className="text-[15px] font-semibold text-ink">{G.applied.title(3)}</h2>
            <p className="mt-1 text-[13.5px] text-ink-2">{G.applied.text(formatDate(DEV_HISTORY[0].at, { day: "numeric", month: "long", hour: "2-digit", minute: "2-digit" }))}</p>
          </div>
        </State>

        <State label={S.history}>
          <div className={card}>
            <h2 className="text-[15px] font-semibold text-ink">{G.history.title}</h2>
            <ol className="mt-2 divide-y divide-line">
              {DEV_HISTORY.map((r) => (
                <li key={r.n} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
                  <span className="text-[14px] text-ink">
                    {G.history.version(r.n)} · {G.history.kinds[r.kind]}
                    {r.current && <Tag tone="done" className="ml-2">{G.history.current}</Tag>}
                  </span>
                  <span className="flex items-center gap-2">
                    <span className="font-mono text-[11.5px] text-ink-3">{formatDate(r.at, { day: "numeric", month: "short" })}</span>
                    {!r.current && (
                      <Button size="sm" variant="ghost">
                        {G.history.rollback}
                      </Button>
                    )}
                  </span>
                </li>
              ))}
            </ol>
          </div>
        </State>

        <State label={S.stale}>
          <div role="alert" className="rounded-panel border border-warn/50 bg-warn/[0.06] px-5 py-4">
            <p className="flex items-center gap-2 font-medium text-ink">
              <Alert className="text-warn" /> {G.stale.title}
            </p>
            <p className="mt-1 text-[13.5px] text-ink-2">{G.stale.text}</p>
            <Button size="sm" className="mt-3">
              {G.stale.recalc}
            </Button>
          </div>
        </State>

        <State label={S.rollback}>
          <div className={card}>
            <h2 className="text-[15px] font-semibold text-ink">{G.rollback.title(2)}</h2>
            <p className="mt-1 text-[13.5px] text-ink-2">{G.rollback.text}</p>
            <div className="mt-4 flex gap-2">
              <Button variant="primary">{G.rollback.yes}</Button>
              <Button variant="ghost">{G.confirm.no}</Button>
            </div>
          </div>
        </State>

        <State label={S.paused}>
          <div className={cn(card, "border-dashed")}>
            <h2 className="font-serif text-[20px] text-ink">{G.paused.title}</h2>
            <p className="mt-1 text-[13.5px] text-ink-2">{G.paused.text}</p>
            <Button size="sm" className="mt-3">
              {G.paused.resume}
            </Button>
          </div>
        </State>
      </div>
    </Shell>
  );
}

function AuthForm({ mode }: { mode: "register" | "login" }) {
  const A = t.devGallery.auth;
  const id = useId();
  const [email, setEmail] = useState("");
  const [pw, setPw] = useState("");
  const [pw2, setPw2] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [sent, setSent] = useState(false);

  function submit(e: FormEvent) {
    e.preventDefault();
    const err: Record<string, string> = {};
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) err.email = A.errors.email;
    if (pw.length < 8) err.password = A.errors.password;
    if (mode === "register" && pw !== pw2) err.confirm = A.errors.mismatch;
    setErrors(err);
    // Intentionally no network call and no storage of credentials.
    setSent(Object.keys(err).length === 0);
  }

  const row = (key: string, label: string, input: ReactNode, hint?: string) => (
    <div>
      <label htmlFor={`${id}-${key}`} className="text-[13px] font-medium text-ink-2">
        {label}
      </label>
      <div className="mt-1.5">{input}</div>
      {errors[key] ? <p className="mt-1 text-[12.5px] text-risk">{errors[key]}</p> : hint && <p className="mt-1 text-[12px] text-ink-3">{hint}</p>}
    </div>
  );

  return (
    <form onSubmit={submit} noValidate className={cn(card, "grid gap-4")}>
      <h2 className="text-[15px] font-semibold text-ink">{mode === "register" ? A.register : A.login}</h2>
      {row("email", A.email, <TextInput id={`${id}-email`} type="email" autoComplete="email" value={email} invalid={Boolean(errors.email)} onChange={(e) => setEmail(e.target.value)} />)}
      {row(
        "password",
        A.password,
        <TextInput id={`${id}-password`} type="password" autoComplete={mode === "register" ? "new-password" : "current-password"} value={pw} invalid={Boolean(errors.password)} onChange={(e) => setPw(e.target.value)} />,
        mode === "register" ? A.passwordHint : undefined,
      )}
      {mode === "register" &&
        row("confirm", A.confirm, <TextInput id={`${id}-confirm`} type="password" autoComplete="new-password" value={pw2} invalid={Boolean(errors.confirm)} onChange={(e) => setPw2(e.target.value)} />)}
      <Button type="submit" variant="primary">
        {mode === "register" ? A.submitRegister : A.submitLogin}
      </Button>
      {sent && (
        <p role="status" className="text-[13px] text-warn">
          {A.notConnected}
        </p>
      )}
    </form>
  );
}

export function AuthGallery() {
  const G = t.devGallery;
  const A = G.auth;
  return (
    <Shell title={G.authTitle}>
      <div className="grid gap-8 lg:grid-cols-2">
        <State label={A.register}>
          <AuthForm mode="register" />
        </State>
        <State label={A.login}>
          <AuthForm mode="login" />
        </State>
        <State label={A.account}>
          <div className={cn(card, "grid gap-3")}>
            <p className="text-[14px] text-ink">student@example.com</p>
            <div className="flex items-center justify-between gap-3">
              <span className="text-[13px] text-ink-2">{A.language}</span>
              <Preferences compact />
            </div>
            <Button variant="danger" className="justify-self-start">
              {A.logout}
            </Button>
            <p className="text-[12px] text-ink-3">{A.logoutConfirm}</p>
          </div>
        </State>
        <State label={A.expiredTitle}>
          <div role="alert" className="rounded-panel border border-warn/50 bg-warn/[0.06] px-5 py-4">
            <p className="font-medium text-ink">{A.expiredTitle}</p>
            <p className="mt-1 text-[13.5px] text-ink-2">{A.expiredText}</p>
            <Button size="sm" className="mt-3">
              {A.relogin}
            </Button>
          </div>
        </State>
        <State label={A.errorsTitle}>
          <ul className="grid gap-2">
            {[A.errors.invalidCredentials, A.errors.emailTaken, A.errors.rateLimited, A.errors.network].map((m) => (
              <li key={m} role="alert" className="flex gap-2 rounded-[10px] border border-risk/40 bg-risk/5 px-4 py-2.5 text-[13.5px] text-ink-2">
                <Alert size={14} className="mt-0.5 shrink-0 text-risk" />
                {m}
              </li>
            ))}
          </ul>
        </State>
      </div>
    </Shell>
  );
}
