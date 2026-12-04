import { getLocale, getTranslations } from "next-intl/server";
import Link from "next/link";

import { Badge, Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { deltaLabel } from "@/lib/admin";
import { cx, formatDateTime, formatPrice } from "@/lib/format";
import type { Locale } from "@/i18n/config";
import type { AdminAnalytics, AdminAnalyticsPeriod } from "@/types/api";

const PERIOD_VALUES: AdminAnalyticsPeriod[] = ["day", "week", "month", "year"];

/** Chart plot area height in pixels (must match the CSS height class). */
const CHART_HEIGHT_PX = 144;

async function Delta({ current, previous }: { current: number; previous: number }) {
  const t = await getTranslations("admin");
  const delta = deltaLabel(current, previous, {
    same: t("deltaSame"),
    vsPrevious: (diff) => t("deltaVsPrevious", { diff }),
    withPct: (diff, pct) => t("deltaWithPct", { diff, pct }),
  });
  return (
    <p
      className={cx(
        "mt-2 text-xs",
        delta.tone === "ok" && "text-ok-400",
        delta.tone === "danger" && "text-danger-400",
        delta.tone === "neutral" && "text-ink-400",
      )}
    >
      {delta.text}
    </p>
  );
}

async function SeriesChart({
  series,
  field,
  label,
  timeZone,
  locale,
}: {
  series: AdminAnalytics["series"];
  field: "users_new" | "clips_created" | "lives_started" | "exports_created" | "clip_downloads";
  label: string;
  timeZone: string;
  locale: Locale;
}) {
  const t = await getTranslations("admin");
  const values = series.map((bucket) => Number(bucket[field]) || 0);
  const max = Math.max(0, ...values);
  const scale = max > 0 ? max : 1;

  return (
    <Card className="p-5">
      <CardTitle>{label}</CardTitle>
      <CardDescription className="mt-1">{t("chartPoints", { count: series.length, max })}</CardDescription>
      {series.length === 0 ? (
        <p className="mt-6 text-sm text-ink-400">{t("analyticsNoData")}</p>
      ) : (
        <div
          className="mt-4 flex items-end gap-px sm:gap-1"
          style={{ height: CHART_HEIGHT_PX }}
          role="img"
          aria-label={t("chartAria", { label, max })}
        >
          {series.map((bucket, index) => {
            const value = values[index] ?? 0;
            const barHeight =
              max === 0
                ? 2
                : Math.max(value > 0 ? 6 : 2, Math.round((value / scale) * CHART_HEIGHT_PX));
            const tip = `${formatDateTime(bucket.bucket_start, timeZone, locale)} : ${value}`;
            return (
              <div
                key={`${field}-${bucket.bucket_start}`}
                className="group relative flex h-full min-w-0 flex-1 flex-col justify-end"
                title={tip}
              >
                <div
                  className={cx(
                    "w-full rounded-t-sm transition-colors",
                    value > 0
                      ? "bg-brand-500/80 group-hover:bg-brand-400"
                      : "bg-ink-700 group-hover:bg-ink-600",
                  )}
                  style={{ height: barHeight }}
                />
              </div>
            );
          })}
        </div>
      )}
    </Card>
  );
}

export async function AdminPeriodSwitcher({
  period,
  basePath = "/admin",
}: {
  period: AdminAnalyticsPeriod;
  basePath?: string;
}) {
  const t = await getTranslations("admin");
  const periods = PERIOD_VALUES.map((value) => ({
    value,
    label:
      value === "day"
        ? t("periodDay")
        : value === "week"
          ? t("periodWeek")
          : value === "month"
            ? t("periodMonth")
            : t("periodYear"),
  }));
  return (
    <div className="flex flex-wrap gap-1 rounded-xl border border-ink-700 bg-ink-900/60 p-1">
      {periods.map((item) => {
        const active = item.value === period;
        return (
          <Link
            key={item.value}
            href={`${basePath}?period=${item.value}`}
            aria-current={active ? "page" : undefined}
            className={cx(
              "rounded-lg px-3 py-1.5 text-sm transition-colors",
              active ? "bg-white/10 text-white" : "text-ink-300 hover:text-white",
            )}
          >
            {item.label}
          </Link>
        );
      })}
    </div>
  );
}

export async function AdminAnalyticsPanel({
  data,
  timeZone,
}: {
  data: AdminAnalytics;
  timeZone: string;
}) {
  const t = await getTranslations("admin");
  const locale = (await getLocale()) as Locale;
  const { totals, plans, series, currency } = data;
  return (
    <div className="space-y-6">
      <p className="text-xs text-ink-400">
        {t("analyticsPeriodRange", {
          start: formatDateTime(data.range_start, timeZone, locale),
          end: formatDateTime(data.range_end, timeZone, locale),
        })}
      </p>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">{t("mrr")}</p>
          <p className="mt-2 text-2xl font-semibold tracking-tight text-white">
            {formatPrice(totals.mrr_cents, currency, locale)}
          </p>
          <p className="mt-1 text-xs text-ink-400">
            {t("analyticsPayingSubscribers", { count: totals.paying_subscribers })}
          </p>
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("analyticsUsers")}
          </p>
          <p className="mt-2 text-2xl font-semibold tracking-tight text-white">
            {totals.users_total}
          </p>
          <p className="mt-1 text-xs text-ink-400">
            {t("analyticsUsersNew", { count: totals.users_new })}
          </p>
          <Delta current={totals.users_new} previous={totals.users_new_previous} />
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("analyticsLivesActive")}
          </p>
          <p className="mt-2 text-2xl font-semibold tracking-tight text-white">
            {totals.lives_active}
          </p>
          <p className="mt-1 text-xs text-ink-400">
            {t("analyticsLivesStarted", { count: totals.lives_started })}
          </p>
          <Delta current={totals.lives_started} previous={totals.lives_started_previous} />
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("analyticsClips")}
          </p>
          <p className="mt-2 text-2xl font-semibold tracking-tight text-white">
            {totals.clips_total}
          </p>
          <p className="mt-1 text-xs text-ink-400">
            {t("analyticsClipsNew", { count: totals.clips_created })}
          </p>
          <Delta current={totals.clips_created} previous={totals.clips_created_previous} />
        </Card>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("analyticsSubscriptionsNew")}
          </p>
          <p className="mt-2 text-2xl font-semibold tracking-tight text-white">
            {totals.subscriptions_new}
          </p>
          <Delta
            current={totals.subscriptions_new}
            previous={totals.subscriptions_new_previous}
          />
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("analyticsExports")}
          </p>
          <p className="mt-2 text-2xl font-semibold tracking-tight text-white">
            {totals.exports_created}
          </p>
          <Delta current={totals.exports_created} previous={totals.exports_created_previous} />
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("analyticsDownloads")}
          </p>
          <p className="mt-2 text-2xl font-semibold tracking-tight text-white">
            {totals.clip_downloads}
          </p>
          <Delta current={totals.clip_downloads} previous={totals.clip_downloads_previous} />
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("analyticsMrrSplit")}
          </p>
          <ul className="mt-3 space-y-2">
            {plans.length === 0 ? (
              <li className="text-sm text-ink-400">{t("analyticsNoPaid")}</li>
            ) : (
              plans.map((plan) => (
                <li key={plan.plan_code} className="flex items-center justify-between gap-2 text-sm">
                  <span className="text-ink-200">
                    {plan.plan_name}{" "}
                    <span className="text-ink-500">×{plan.subscribers}</span>
                  </span>
                  <span className="text-white">{formatPrice(plan.mrr_cents, plan.currency, locale)}</span>
                </li>
              ))
            )}
          </ul>
        </Card>
      </div>

      <div className="grid gap-4 lg:grid-cols-2">
        <SeriesChart
          series={series}
          field="users_new"
          label={t("chartSignups")}
          timeZone={timeZone}
          locale={locale}
        />
        <SeriesChart
          series={series}
          field="clips_created"
          label={t("chartClipsCreated")}
          timeZone={timeZone}
          locale={locale}
        />
        <SeriesChart
          series={series}
          field="lives_started"
          label={t("chartLivesStarted")}
          timeZone={timeZone}
          locale={locale}
        />
        <SeriesChart
          series={series}
          field="clip_downloads"
          label={t("chartDownloads")}
          timeZone={timeZone}
          locale={locale}
        />
      </div>
    </div>
  );
}

export function StatusBadge({ status }: { status: string }) {
  const tone =
    status === "active" || status === "live" || status === "ready" || status === "available"
      ? ("ok" as const)
      : status === "suspended" ||
          status === "failed" ||
          status === "past_due" ||
          status === "lost" ||
          status === "offline"
        ? ("danger" as const)
        : status === "trialing" ||
            status === "pending" ||
            status === "rendering" ||
            status === "starting" ||
            status === "draining" ||
            status === "interrupted"
          ? ("warn" as const)
          : ("neutral" as const);
  return <Badge tone={tone}>{status}</Badge>;
}