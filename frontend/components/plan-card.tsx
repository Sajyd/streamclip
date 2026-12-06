"use client";

import { useLocale, useTranslations } from "next-intl";
import type { ReactNode } from "react";

import { Badge } from "@/components/ui/primitives";
import type { Locale } from "@/i18n/config";
import { cx, formatHours, formatPrice } from "@/lib/format";
import type { Plan } from "@/types/api";

type PlanCardProps = {
  plan: Plan;
  highlighted?: boolean;
  current?: boolean;
  /** Call to action rendered at the bottom of the card. */
  action?: ReactNode;
};

export function PlanCard({
  plan,
  highlighted = false,
  current = false,
  action,
}: PlanCardProps) {
  const t = useTranslations("plans");
  const locale = useLocale() as Locale;

  function concurrentLivesLabel(count: number): string {
    if (count >= 5) return t("upToLives", { count });
    if (count > 1) return t("nLives", { count });
    return t("oneLive");
  }

  const features = [
    t("hoursPerMonth", { hours: formatHours(plan.included_seconds, locale) }),
    plan.max_clips_per_session === null
      ? t("unlimitedClips")
      : t("maxClips", { count: plan.max_clips_per_session }),
    ...(plan.clip_retention_days !== null
      ? [t("retention", { days: plan.clip_retention_days })]
      : []),
    plan.price_cents === 0 ? t("watermark") : t("noWatermark"),
    plan.price_cents === 0 ? t("manualPublish") : t("autoPublish"),
    ...plan.features,
  ];

  return (
    <article
      className={cx(
        "relative flex flex-col rounded-3xl border p-6 transition-all",
        highlighted
          ? "border-brand-400/50 bg-gradient-to-b from-brand-500/25 via-ink-900/85 to-ink-950 shadow-[0_24px_50px_-24px_rgba(0,19,222,0.6),inset_0_1px_0_rgba(255,255,255,0.1)]"
          : "border-white/10 bg-ink-950/55 shadow-[0_18px_40px_-28px_rgba(0,0,0,0.9),inset_0_1px_0_rgba(255,255,255,0.05)] hover:border-white/18 hover:bg-ink-900/70",
      )}
    >
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-lg font-semibold tracking-tight text-white">{plan.name}</h3>
        {current ? <Badge tone="ok">{t("current")}</Badge> : null}
        {!current && highlighted ? <Badge tone="brand">{t("mostChosen")}</Badge> : null}
      </div>
      <p className="mt-2 min-h-10 text-sm leading-relaxed text-ink-300">{plan.description}</p>
      <p className="mt-5 flex items-baseline gap-1.5">
        <span className="text-4xl font-semibold tracking-tight text-white">
          {formatPrice(plan.price_cents, plan.currency, locale)}
        </span>
        <span className="text-sm text-ink-400">
          {plan.price_cents === 0 ? t("forever") : t("perMonth")}
        </span>
      </p>
      <p
        className={cx(
          "mt-4 text-sm font-medium",
          plan.max_concurrent_streams > 1 ? "text-brand-300" : "text-ink-300",
        )}
      >
        {concurrentLivesLabel(plan.max_concurrent_streams)}
      </p>
      <ul className="mt-4 flex-1 space-y-2.5 text-sm text-ink-200">
        {features.map((feature) => (
          <li key={feature} className="flex gap-2.5">
            <svg viewBox="0 0 20 20" aria-hidden className="mt-0.5 size-4 shrink-0 text-brand-400">
              <path
                fill="currentColor"
                d="M8.1 13.3 4.9 10l-1.2 1.2 4.4 4.4 8.4-8.4-1.2-1.2z"
              />
            </svg>
            <span>{feature}</span>
          </li>
        ))}
      </ul>
      {action ? <div className="mt-6">{action}</div> : null}
    </article>
  );
}

export function PlanGrid({ children }: { children: ReactNode }) {
  return <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-5">{children}</div>;
}
