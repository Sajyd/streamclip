"use client";

import { useLocale, useTranslations } from "next-intl";

import { Badge, Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import type { Locale } from "@/i18n/config";
import { cx, formatDate, formatDuration, formatHours, formatPrice } from "@/lib/format";
import type { BillingOverview } from "@/types/api";

type StatusTone = "ok" | "warn" | "danger" | "neutral";

const PAID_STATUS_TONES = {
  active: "ok",
  trialing: "ok",
  past_due: "warn",
  unpaid: "danger",
  canceled: "neutral",
  incomplete: "warn",
  incomplete_expired: "neutral",
  paused: "neutral",
} as const satisfies Record<string, StatusTone>;

function subscriptionStatus(
  overview: BillingOverview,
  t: ReturnType<typeof useTranslations<"billing">>,
): { label: string; tone: StatusTone } {
  if (!overview.is_paid) {
    return { label: t("status.free"), tone: "neutral" };
  }
  const key = overview.status;
  if (key in PAID_STATUS_TONES) {
    const statusKey = key as keyof typeof PAID_STATUS_TONES;
    return { label: t(`status.${statusKey}`), tone: PAID_STATUS_TONES[statusKey] };
  }
  return { label: overview.status, tone: "neutral" };
}

export function PlanSummary({ overview, timeZone }: { overview: BillingOverview; timeZone: string }) {
  const locale = useLocale() as Locale;
  const t = useTranslations("billing");
  const tp = useTranslations("billing.planSummary");
  const status = subscriptionStatus(overview, t);
  return (
    <Card className="h-full">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">{tp("eyebrow")}</p>
          <CardTitle className="mt-2 text-lg">{overview.plan.name}</CardTitle>
          <CardDescription>{overview.plan.description}</CardDescription>
        </div>
        <Badge tone={status.tone}>{status.label}</Badge>
      </div>
      <p className="mt-6 text-3xl font-semibold tracking-tight text-white">
        {formatPrice(overview.plan.price_cents, overview.plan.currency, locale)}
        <span className="ml-1.5 text-sm font-normal text-ink-400">
          {overview.is_paid ? tp("perMonth") : tp("noCommitment")}
        </span>
      </p>
      <p className="mt-3 text-sm leading-relaxed text-ink-300">
        {overview.is_paid
          ? overview.cancel_at_period_end
            ? tp("cancelScheduled", {
                date: formatDate(overview.current_period_end, timeZone, locale),
              })
            : tp("renewal", {
                date: formatDate(overview.current_period_end, timeZone, locale),
              })
          : tp("quotaRenewal", {
              date: formatDate(overview.current_period_end, timeZone, locale),
            })}
      </p>
    </Card>
  );
}

export function QuotaSummary({ overview, timeZone }: { overview: BillingOverview; timeZone: string }) {
  const locale = useLocale() as Locale;
  const tq = useTranslations("billing.quotaSummary");
  const { quota } = overview;
  const percent = Math.min(100, Math.round(quota.used_ratio * 100));
  const tone = quota.exhausted ? "bg-danger-500" : quota.warning ? "bg-warn-400" : "bg-brand-500";
  return (
    <Card className="h-full">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">{tq("eyebrow")}</p>
          <CardTitle className="mt-2 text-lg">{tq("title")}</CardTitle>
          <CardDescription>
            {tq("periodEnd", { date: formatDate(overview.current_period_end, timeZone, locale) })}
          </CardDescription>
        </div>
        {quota.exhausted ? (
          <Badge tone="danger">{tq("exhaustedBadge")}</Badge>
        ) : quota.warning ? (
          <Badge tone="warn">{tq("warningBadge")}</Badge>
        ) : null}
      </div>
      <p className="mt-6 text-3xl font-semibold tracking-tight text-white">
        {formatDuration(quota.consumed_seconds)}
        <span className="ml-1.5 text-sm font-normal text-ink-400">
          {tq("of")} {formatHours(quota.included_seconds, locale)}
        </span>
      </p>
      <div
        role="progressbar"
        aria-label={tq("progressAria")}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        className="mt-5 h-2 overflow-hidden rounded-full bg-ink-800"
      >
        <div
          className={cx("h-full rounded-full transition-all duration-500", tone)}
          style={{ width: `${percent}%` }}
        />
      </div>
      <p className="mt-3 text-sm leading-relaxed text-ink-300">
        {quota.exhausted
          ? tq("exhaustedBody")
          : tq("remaining", { duration: formatDuration(quota.remaining_seconds) })}
      </p>
    </Card>
  );
}