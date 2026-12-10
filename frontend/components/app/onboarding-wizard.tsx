"use client";

import { useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { useMemo, useState, useTransition } from "react";

import { checkoutAction } from "@/app/actions/billing";
import { saveIngestSourceAction } from "@/app/actions/ingest";
import {
  completeOnboardingAction,
  saveOnboardingAction,
  type OnboardingPatch,
} from "@/app/actions/onboarding";
import { LiveDetector } from "@/components/app/live-detector";
import { LiveSlotTabs } from "@/components/app/live-slot-tabs";
import { PlanCard } from "@/components/plan-card";
import { buttonClasses } from "@/components/ui/button";
import { Form, SubmitButton } from "@/components/ui/form";
import { Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { toast } from "@/components/ui/toast";
import { idleState } from "@/lib/form-state";
import { cx } from "@/lib/format";
import {
  detectPlatformFromInput,
  PLATFORM_LABELS,
  PLATFORM_PLACEHOLDERS,
} from "@/lib/stream-source";
import type {
  BillingOverview,
  IngestPlatform,
  Onboarding,
  Plan,
  StreamKey,
  StreamSession,
} from "@/types/api";

type StepId =
  | "welcome"
  | "referral"
  | "usage"
  | "virality"
  | "channel"
  | "social"
  | "premium"
  | "live";

const STEPS: StepId[] = [
  "welcome",
  "referral",
  "usage",
  "virality",
  "channel",
  "social",
  "premium",
  "live",
];

const LEGACY_STEPS = new Set([
  "software",
  "ingest-key",
  "plugin-ask",
  "plugin-download",
  "plugin-install",
  "plugin-verify",
  "plugin-connect",
  "streamlabs-setup",
  "obs-guide",
  "obs-setup",
]);

function resolveStep(raw: string): StepId {
  if (LEGACY_STEPS.has(raw)) return "channel";
  if (STEPS.includes(raw as StepId)) return raw as StepId;
  return "welcome";
}

const PLATFORMS: ReadonlyArray<{ id: IngestPlatform; label: string }> = [
  { id: "twitch", label: "Twitch" },
  { id: "youtube", label: "YouTube" },
  { id: "kick", label: "Kick" },
  { id: "tiktok", label: "TikTok" },
];

const REFERRAL_IDS = [
  "youtube",
  "twitch",
  "tiktok",
  "instagram",
  "x",
  "discord",
  "friend",
  "search",
  "other",
] as const;

const USAGE_IDS = [
  "gaming",
  "vlog",
  "podcast",
  "concert",
  "interview",
  "just_chatting",
  "irl",
  "conference",
  "other",
] as const;

const VIRALITY_OPTIONS = [
  { id: "0.25", score: 0.25 as const, titleKey: "lowTitle", bodyKey: "lowBody", icon: "stack" as const },
  { id: "0.5", score: 0.5 as const, titleKey: "midTitle", bodyKey: "midBody", icon: "trend" as const },
  { id: "0.75", score: 0.75 as const, titleKey: "highTitle", bodyKey: "highBody", icon: "bolt" as const },
] as const;

function ViralityIcon({ kind }: { kind: "stack" | "trend" | "bolt" }) {
  const common = "size-6";
  if (kind === "stack") {
    return (
      <svg viewBox="0 0 24 24" fill="none" aria-hidden className={common}>
        <path
          d="M4 7.5 12 4l8 3.5L12 11 4 7.5Z"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinejoin="round"
        />
        <path
          d="M4 12.5 12 16l8-3.5M4 16.5 12 20l8-3.5"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  if (kind === "trend") {
    return (
      <svg viewBox="0 0 24 24" fill="none" aria-hidden className={common}>
        <path
          d="M4 16.5 9.5 11l3 3L20 6.5"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="M14 6.5h6v6"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden className={common}>
      <path
        d="M13 3 5.5 13.5H12l-1 7.5 7.5-10.5H12L13 3Z"
        stroke="currentColor"
        strokeWidth="1.75"
        strokeLinejoin="round"
      />
    </svg>
  );
}

const SOCIALS = [
  { id: "youtube" as const, label: "YouTube" },
  { id: "tiktok" as const, label: "TikTok" },
  { id: "instagram" as const, label: "Instagram" },
];

function Progress({ step }: { step: StepId }) {
  const t = useTranslations("onboarding");
  const index = Math.max(0, STEPS.indexOf(step));
  return (
    <div className="mb-8">
      <div className="flex items-center justify-between text-xs text-ink-400">
        <span>{t("progress", { current: index + 1, total: STEPS.length })}</span>
        <span>{Math.round(((index + 1) / STEPS.length) * 100)} %</span>
      </div>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-ink-800">
        <div
          className="h-full rounded-full bg-gradient-to-r from-brand-500 to-flare-400 transition-all duration-500"
          style={{ width: `${((index + 1) / STEPS.length) * 100}%` }}
        />
      </div>
    </div>
  );
}

function ChoiceGrid({
  options,
  value,
  onChange,
  columns = 3,
}: {
  options: ReadonlyArray<{ id: string; label: string }>;
  value: string | null;
  onChange: (id: string) => void;
  columns?: 2 | 3;
}) {
  return (
    <div
      className={cx(
        "grid gap-2.5",
        columns === 2 ? "sm:grid-cols-2" : "sm:grid-cols-2 lg:grid-cols-3",
      )}
    >
      {options.map((option) => {
        const selected = value === option.id;
        return (
          <button
            key={option.id}
            type="button"
            onClick={() => onChange(option.id)}
            className={cx(
              "rounded-2xl border px-4 py-3.5 text-left text-sm font-medium transition-all",
              selected
                ? "border-brand-400/60 bg-brand-500/15 text-white shadow-lg shadow-brand-500/10"
                : "border-white/10 bg-ink-950/60 text-ink-200 hover:border-white/20 hover:text-white",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}

function StepHeader({
  eyebrow,
  title,
  hint,
}: {
  eyebrow: string;
  title: string;
  hint?: string;
}) {
  return (
    <div>
      <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">{eyebrow}</p>
      <CardTitle className="mt-2 text-xl sm:text-2xl">{title}</CardTitle>
      {hint ? <CardDescription className="mt-2 max-w-xl">{hint}</CardDescription> : null}
    </div>
  );
}

function WelcomeIcon({ kind }: { kind: "channel" | "watch" | "live" }) {
  const common = "size-7 text-brand-200";
  if (kind === "channel") {
    return (
      <svg viewBox="0 0 24 24" fill="none" aria-hidden className={common}>
        <circle cx="12" cy="8" r="3.25" stroke="currentColor" strokeWidth="1.75" />
        <path
          d="M5.5 18.5c1.6-3 4-4.5 6.5-4.5s4.9 1.5 6.5 4.5"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinecap="round"
        />
      </svg>
    );
  }
  if (kind === "watch") {
    return (
      <svg viewBox="0 0 24 24" fill="none" aria-hidden className={common}>
        <path
          d="M4 7.5h16v9H4z"
          stroke="currentColor"
          strokeWidth="1.75"
          strokeLinejoin="round"
        />
        <path d="m10 10.5 5 2-5 2v-4Z" fill="currentColor" />
      </svg>
    );
  }
  return (
    <svg viewBox="0 0 24 24" fill="none" aria-hidden className={common}>
      <circle cx="12" cy="12" r="8.25" stroke="currentColor" strokeWidth="1.75" />
      <path d="m10 9.5 6 2.5-6 2.5V9.5Z" fill="currentColor" />
    </svg>
  );
}

function WelcomeRoadmap() {
  const t = useTranslations("onboarding");
  const steps = [
    {
      kind: "channel" as const,
      title: t("welcome.stepChannelTitle"),
      body: t("welcome.stepChannelBody"),
    },
    {
      kind: "watch" as const,
      title: t("welcome.stepWatchTitle"),
      body: t("welcome.stepWatchBody"),
    },
    {
      kind: "live" as const,
      title: t("welcome.stepLiveTitle"),
      body: t("welcome.stepLiveBody"),
    },
  ];
  return (
    <ol className="relative mt-8 grid gap-3 sm:grid-cols-3 sm:gap-0">
      <div
        aria-hidden
        className="pointer-events-none absolute top-10 right-[16%] left-[16%] hidden h-px bg-gradient-to-r from-brand-500/0 via-brand-400/50 to-brand-500/0 sm:block"
      />
      {steps.map((item, index) => (
        <li key={item.kind} className="relative flex flex-col items-center text-center sm:px-3">
          <div className="relative z-10 flex size-20 items-center justify-center rounded-2xl border border-brand-400/30 bg-gradient-to-b from-brand-500/25 to-ink-950 shadow-lg shadow-brand-500/10">
            <WelcomeIcon kind={item.kind} />
            <span className="absolute -top-2 -right-2 flex size-6 items-center justify-center rounded-full bg-brand-500 text-xs font-bold text-white">
              {index + 1}
            </span>
          </div>
          <p className="mt-4 text-sm font-semibold text-white">{item.title}</p>
          <p className="mt-1.5 text-xs leading-relaxed text-ink-400">{item.body}</p>
          {index < steps.length - 1 ? (
            <span
              aria-hidden
              className="mt-3 flex items-center justify-center text-brand-400/60 sm:hidden"
            >
              ↓
            </span>
          ) : null}
        </li>
      ))}
    </ol>
  );
}

export function OnboardingWizard({
  initial,
  displayName,
  sessions,
  plans,
  overview,
}: {
  initial: Onboarding;
  displayName: string | null;
  canManage: boolean;
  ingestOnline: boolean;
  ingestRtmpUrl: string | null;
  ingestKey: StreamKey | null;
  sessions: StreamSession[];
  plans: Plan[];
  overview: BillingOverview;
  socialOauth?: boolean;
}) {
  const t = useTranslations("onboarding");
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const referrals = useMemo(
    () => REFERRAL_IDS.map((id) => ({ id, label: t(`referrals.${id}`) })),
    [t],
  );
  const usages = useMemo(
    () => USAGE_IDS.map((id) => ({ id, label: t(`usages.${id}`) })),
    [t],
  );
  const virality = useMemo(
    () =>
      VIRALITY_OPTIONS.map((option) => ({
        ...option,
        title: t(`virality.${option.titleKey}`),
        body: t(`virality.${option.bodyKey}`),
      })),
    [t],
  );
  const [referral, setReferral] = useState<string | null>(initial.referral_source);
  const [usage, setUsage] = useState<string | null>(initial.usage);
  const [highlightScore, setHighlightScore] = useState(
    initial.highlight_min_score === 0.5 || initial.highlight_min_score === 0.75
      ? String(initial.highlight_min_score)
      : "0.25",
  );
  const [socials, setSocials] = useState<Array<"youtube" | "tiktok" | "instagram">>(
    initial.social_platforms,
  );
  const [liveDetected, setLiveDetected] = useState(initial.live_detected);
  const [startingWatch, setStartingWatch] = useState(false);
  const maxSlots = Math.max(1, Math.min(5, overview.plan.max_concurrent_streams || 1));
  const [channels, setChannels] = useState<string[]>(() => [""]);
  const [platforms, setPlatforms] = useState<IngestPlatform[]>(() => ["twitch"]);
  const [activeSlot, setActiveSlot] = useState(0);
  const slotCount = channels.length;
  const [step, setStep] = useState<StepId>(() =>
    initial.completed ? "live" : resolveStep(initial.step),
  );

  function persist(patch: OnboardingPatch, next?: StepId) {
    startTransition(async () => {
      const result = await saveOnboardingAction(patch);
      if (result.status === "error") {
        toast(result.message ?? t("toastSaveFailed"), "error");
        return;
      }
      if (next) setStep(next);
      router.refresh();
    });
  }

  function goNext() {
    const index = STEPS.indexOf(step);
    const next = STEPS[Math.min(index + 1, STEPS.length - 1)] ?? "live";

    if (step === "welcome") {
      persist({ step: next }, next);
      return;
    }
    if (step === "referral") {
      if (!referral) {
        toast(t("toastPickOption"), "error");
        return;
      }
      persist({ step: next, referral_source: referral }, next);
      return;
    }
    if (step === "usage") {
      if (!usage) {
        toast(t("toastPickContentType"), "error");
        return;
      }
      persist({ step: next, usage }, next);
      return;
    }
    if (step === "virality") {
      const chosen = virality.find((option) => option.id === highlightScore);
      if (!chosen) {
        toast(t("toastPickThreshold"), "error");
        return;
      }
      persist({ step: next, highlight_min_score: chosen.score }, next);
      return;
    }
    if (step === "channel") {
      if (channels.some((name) => name.trim().replace(/^[@#]/, "").length < 2)) {
        toast(t("toastChannelRequired"), "error");
        return;
      }
      const data = new FormData();
      data.set("slot_count", String(slotCount));
      channels.forEach((name, index) => {
        data.set(`mode_${index}`, "watch");
        data.set(`platform_${index}`, platforms[index] ?? "twitch");
        data.set(`channel_${index}`, name);
      });
      startTransition(async () => {
        const result = await saveIngestSourceAction(idleState, data);
        if (result.status === "error") {
          toast(result.message ?? t("toastLiveNotFound"), "error");
          return;
        }
        const saved = await saveOnboardingAction({ step: next, ingest_ready: true });
        if (saved.status === "error") {
          toast(saved.message ?? t("toastSaveFailed"), "error");
          return;
        }
        setStep(next);
        router.refresh();
      });
      return;
    }
    if (step === "social") {
      persist({ step: next, social_platforms: socials }, next);
      return;
    }
    if (step === "premium") {
      persist({ step: next, premium_choice: "free" }, next);
    }
  }

  function goBack() {
    const index = STEPS.indexOf(step);
    if (index <= 0) return;
    const previous = STEPS[index - 1];
    if (!previous) return;
    setStep(previous);
  }

  function finish(detected = false) {
    startTransition(async () => {
      const result = await completeOnboardingAction({
        live_detected: detected || initial.live_detected,
        premium_choice: initial.premium_choice ?? "free",
        social_platforms: socials,
        usage: usage ?? undefined,
        referral_source: referral ?? undefined,
        ingest_ready: true,
      });
      if (result.status === "error") {
        toast(result.message ?? t("toastFinishFailed"), "error");
        return;
      }
      router.replace("/dashboard");
      router.refresh();
    });
  }

  function startWatching() {
    setStartingWatch(true);
    startTransition(async () => {
      try {
        const response = await fetch("/api/live/watch-sync", {
          method: "POST",
          cache: "no-store",
          credentials: "same-origin",
        });
        const payload = (await response.json().catch(() => null)) as {
          live?: boolean | null;
          message?: string;
        } | null;
        if (!response.ok) {
          toast(payload?.message ?? t("toastWatchStartFailed"), "error");
        } else if (payload?.live === true) {
          toast(payload.message || t("toastWatchLiveDetected"), "success");
        } else {
          toast(payload?.message || t("toastWatchUrlSaved"), "success");
        }
      } catch {
        toast(t("toastWatchStartFailed"), "error");
      } finally {
        setStartingWatch(false);
        router.refresh();
      }
    });
  }

  const highlighted =
    plans.find((plan) => plan.code === "creator") ?? plans.find((p) => p.price_cents > 0);
  const freePlan = plans.find((plan) => plan.price_cents === 0);

  return (
    <div className="animate-fade-up">
      <Progress step={step} />

      {step === "welcome" ? (
        <Card className="relative overflow-hidden">
          <div className="pointer-events-none absolute inset-x-0 top-0 h-36 bg-gradient-to-b from-brand-500/25 via-brand-500/5 to-transparent" />
          <div className="pointer-events-none absolute -right-16 -top-10 size-48 rounded-full bg-flare-500/10 blur-3xl" />
          <StepHeader
            eyebrow={t("welcome.eyebrow")}
            title={
              displayName ? t("welcome.titleNamed", { name: displayName }) : t("welcome.title")
            }
            hint={t("welcome.hint")}
          />
          <WelcomeRoadmap />
        </Card>
      ) : null}

      {step === "referral" ? (
        <Card>
          <StepHeader eyebrow={t("referralEyebrow")} title={t("referralTitle")} />
          <div className="mt-6">
            <ChoiceGrid options={referrals} value={referral} onChange={setReferral} columns={2} />
          </div>
        </Card>
      ) : null}

      {step === "usage" ? (
        <Card>
          <StepHeader eyebrow={t("usageEyebrow")} title={t("usageTitle")} />
          <div className="mt-6">
            <ChoiceGrid options={usages} value={usage} onChange={setUsage} />
          </div>
        </Card>
      ) : null}

      {step === "virality" ? (
        <Card>
          <StepHeader
            eyebrow={t("highlightsEyebrow")}
            title={t("highlightsTitle")}
            hint={t("highlightsHint")}
          />
          <div className="mt-6 grid gap-3" role="radiogroup" aria-label={t("virality.radiogroupAria")}>
            {virality.map((option) => {
              const selected = highlightScore === option.id;
              return (
                <button
                  key={option.id}
                  type="button"
                  role="radio"
                  aria-checked={selected}
                  onClick={() => setHighlightScore(option.id)}
                  className={cx(
                    "flex items-start gap-4 rounded-2xl border px-4 py-4 text-left transition-all",
                    selected
                      ? "border-brand-400/60 bg-brand-500/15 text-white shadow-lg shadow-brand-500/10"
                      : "border-white/10 bg-ink-950/60 text-ink-200 hover:border-white/20 hover:text-white",
                  )}
                >
                  <span
                    className={cx(
                      "flex size-11 shrink-0 items-center justify-center rounded-xl",
                      selected ? "bg-brand-500/25 text-brand-100" : "bg-white/5 text-ink-200",
                    )}
                  >
                    <ViralityIcon kind={option.icon} />
                  </span>
                  <span>
                    <span className="block text-sm font-medium">{option.title}</span>
                    <span className={cx("mt-1 block text-xs", selected ? "text-ink-100" : "text-ink-400")}>
                      {option.body}
                    </span>
                  </span>
                </button>
              );
            })}
          </div>
        </Card>
      ) : null}

      {step === "channel" ? (
        <Card>
          <StepHeader
            eyebrow={t("channelEyebrow")}
            title={maxSlots > 1 ? t("channelTitleMany") : t("channelTitleOne")}
            hint={
              maxSlots > 1
                ? t("channelHintMany", { maxSlots })
                : t("channelHintOne")
            }
          />
          <div className="mt-6 space-y-4">
            <LiveSlotTabs
              count={slotCount}
              maxSlots={maxSlots}
              active={Math.min(activeSlot, slotCount - 1)}
              onSelect={setActiveSlot}
              onAdd={
                maxSlots > 1
                  ? () => {
                      if (channels.length >= maxSlots) return;
                      setChannels((current) => [...current, ""]);
                      setPlatforms((current) => [...current, "twitch"]);
                      setActiveSlot(channels.length);
                    }
                  : undefined
              }
              onRemove={
                maxSlots > 1
                  ? (index) => {
                      if (channels.length <= 1) return;
                      setChannels((current) => current.filter((_, i) => i !== index));
                      setPlatforms((current) => current.filter((_, i) => i !== index));
                      setActiveSlot((current) => Math.min(current, channels.length - 2));
                    }
                  : undefined
              }
            />
            {(() => {
              const index = Math.min(activeSlot, Math.max(0, channels.length - 1));
              const name = channels[index] ?? "";
              const platform = platforms[index] ?? "twitch";
              const fromUrl = Boolean(detectPlatformFromInput(name));
              return (
                <fieldset className="space-y-3 rounded-2xl border border-white/10 p-4">
                  <legend className="px-1 text-sm font-medium text-white">
                    {maxSlots > 1
                      ? t("channelLegendMany", { index: index + 1 })
                      : t("channelLegendOne")}
                  </legend>
                  <label className="block text-sm font-medium text-ink-200">
                    {t("channelUrlLabel")}
                    <input
                      value={name}
                      onChange={(event) => {
                        const value = event.target.value;
                        setChannels((current) =>
                          current.map((item, i) => (i === index ? value : item)),
                        );
                        const detected = detectPlatformFromInput(value);
                        if (detected) {
                          setPlatforms((current) =>
                            current.map((item, i) => (i === index ? detected : item)),
                          );
                        }
                      }}
                      placeholder={PLATFORM_PLACEHOLDERS[platform]}
                      autoComplete="off"
                      spellCheck={false}
                      className="mt-1.5 block w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100 placeholder:text-ink-500"
                    />
                  </label>
                  <label className="block text-sm font-medium text-ink-200">
                    {t("channelPlatformLabel")}
                    <select
                      value={platform}
                      onChange={(event) => {
                        const value = event.target.value as IngestPlatform;
                        setPlatforms((current) =>
                          current.map((item, i) => (i === index ? value : item)),
                        );
                      }}
                      disabled={fromUrl}
                      className={cx(
                        "mt-1.5 block w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100",
                        fromUrl && "opacity-80",
                      )}
                    >
                      {PLATFORMS.map((option) => (
                        <option key={option.id} value={option.id}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                    {fromUrl ? (
                      <span className="mt-1.5 block text-xs text-ink-400">
                        {t("channelDetectedUrl", { platform: PLATFORM_LABELS[platform] })}
                      </span>
                    ) : (
                      <span className="mt-1.5 block text-xs text-ink-400">
                        {t("channelChoosePlatform")}
                      </span>
                    )}
                  </label>
                </fieldset>
              );
            })()}
          </div>
        </Card>
      ) : null}

      {step === "social" ? (
        <Card>
          <StepHeader
            eyebrow={t("socialEyebrow")}
            title={t("socialTitle")}
            hint={t("socialHint")}
          />
          <div className="mt-6 grid gap-3 sm:grid-cols-3">
            {SOCIALS.map((platform) => {
              const selected = socials.includes(platform.id);
              return (
                <button
                  key={platform.id}
                  type="button"
                  onClick={() =>
                    setSocials((current) =>
                      selected
                        ? current.filter((id) => id !== platform.id)
                        : [...current, platform.id],
                    )
                  }
                  className={cx(
                    "rounded-2xl border px-4 py-4 text-center text-sm font-medium transition-all",
                    selected
                      ? "border-brand-400/60 bg-brand-500/15 text-white"
                      : "border-white/10 text-ink-200 hover:border-white/20",
                  )}
                >
                  {platform.label}
                </button>
              );
            })}
          </div>
          <button
            type="button"
            className="mt-4 text-sm text-ink-400 underline-offset-2 hover:text-ink-200 hover:underline"
            disabled={pending}
            onClick={() => {
              setSocials([]);
              persist({ step: "premium", social_platforms: [] }, "premium");
            }}
          >
            {t("socialManualPublish")}
          </button>
        </Card>
      ) : null}

      {step === "premium" ? (
        <div className="space-y-5">
          <Card>
            <StepHeader
              eyebrow={t("premiumEyebrow")}
              title={t("premiumTitle")}
              hint={t("premiumHint")}
            />
          </Card>
          <div className="grid gap-4 sm:grid-cols-2">
            {freePlan ? (
              <PlanCard
                plan={freePlan}
                current={overview.plan.code === freePlan.code}
                action={
                  <button
                    type="button"
                    className={buttonClasses({ variant: "secondary", className: "w-full" })}
                    disabled={pending}
                    onClick={() => persist({ premium_choice: "free", step: "live" }, "live")}
                  >
                    {t("premiumStayFree")}
                  </button>
                }
              />
            ) : null}
            {highlighted ? (
              <PlanCard
                plan={highlighted}
                highlighted
                current={overview.plan.code === highlighted.code}
                action={
                  overview.is_paid || !highlighted.purchasable || !overview.billing_available ? (
                    <button
                      type="button"
                      className={buttonClasses({ variant: "secondary", className: "w-full" })}
                      disabled={pending}
                      onClick={() => persist({ premium_choice: "free", step: "live" }, "live")}
                    >
                      {t("premiumContinue")}
                    </button>
                  ) : (
                    <Form
                      action={checkoutAction}
                      className="space-y-2"
                      onSubmit={() => {
                        void saveOnboardingAction({ premium_choice: "premium", step: "premium" });
                      }}
                    >
                      <input type="hidden" name="plan_code" value={highlighted.code} />
                      <SubmitButton className="w-full" pendingLabel={t("premiumCheckoutPending")}>
                        {t("premiumUpgradeTo", { name: highlighted.name })}
                      </SubmitButton>
                    </Form>
                  )
                }
              />
            ) : null}
          </div>
          <button
            type="button"
            className="text-sm text-ink-400 underline-offset-2 hover:text-ink-200 hover:underline"
            onClick={() => persist({ premium_choice: "free", step: "live" }, "live")}
          >
            {t("premiumContinueFree")}
          </button>
        </div>
      ) : null}

      {step === "live" ? (
        <Card>
          <StepHeader
            eyebrow={t("liveEyebrow")}
            title={t("liveTitle")}
            hint={t("liveHint")}
          />
          <div className="mt-6 space-y-3">
            <button
              type="button"
              disabled={pending || startingWatch}
              className={buttonClasses({ variant: "secondary" })}
              onClick={startWatching}
            >
              {startingWatch || pending ? t("liveStartPending") : t("liveStart")}
            </button>
            <LiveDetector sessions={sessions} onDetected={() => setLiveDetected(true)} />
          </div>
          <div className="mt-6 flex flex-wrap gap-3">
            <button
              type="button"
              disabled={pending}
              className={buttonClasses({ variant: "primary" })}
              onClick={() => finish(liveDetected)}
            >
              {pending ? t("liveOpenPending") : t("liveOpenDashboard")}
            </button>
            <button
              type="button"
              disabled={pending}
              className={buttonClasses({ variant: "ghost" })}
              onClick={() => finish(false)}
            >
              {t("liveLater")}
            </button>
          </div>
        </Card>
      ) : null}

      {step !== "live" && step !== "premium" ? (
        <div className="mt-8 flex flex-wrap items-center justify-between gap-3">
          <button
            type="button"
            className={buttonClasses({ variant: "ghost" })}
            onClick={goBack}
            disabled={step === "welcome" || pending}
          >
            {t("navBack")}
          </button>
          <button
            type="button"
            className={buttonClasses({ variant: "primary" })}
            onClick={goNext}
            disabled={pending}
          >
            {pending
              ? t("navPending")
              : step === "welcome"
                ? t("navLetsGo")
                : step === "channel"
                  ? t("navSaveLive")
                  : t("navContinue")}
          </button>
        </div>
      ) : null}

      {step === "premium" ? (
        <div className="mt-6">
          <button
            type="button"
            className={buttonClasses({ variant: "ghost" })}
            onClick={goBack}
            disabled={pending}
          >
            {t("navBack")}
          </button>
        </div>
      ) : null}
    </div>
  );
}
