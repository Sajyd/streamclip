import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";
import Link from "next/link";
import { Suspense } from "react";

import { StatusBadge } from "@/components/app/admin-analytics";
import { AdminShell } from "@/components/app/admin-shell";
import { buttonClasses } from "@/components/ui/button";
import { Card, Skeleton } from "@/components/ui/primitives";
import { adminFetch, one, requireStaff } from "@/lib/admin";
import { formatDateTime, formatPrice } from "@/lib/format";
import type { Locale } from "@/i18n/config";
import type { AdminSubscriptionList } from "@/types/api";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("admin");
  return { title: t("metaSubscriptions"), robots: { index: false } };
}

const PATH = "/admin/subscriptions";

type SearchParams = PageProps<"/admin/subscriptions">["searchParams"];

async function Subscriptions({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("admin");
  const locale = (await getLocale()) as Locale;
  const { token, me } = await requireStaff(PATH);
  const query = await searchParams;
  const search = one(query.q).trim().slice(0, 100);
  const cursor = one(query.cursor);
  const params = new URLSearchParams({ limit: "50" });
  if (search) params.set("search", search);
  if (/^[0-9a-f-]{36}$/i.test(cursor)) params.set("cursor", cursor);

  const data = await adminFetch<AdminSubscriptionList>(
    `/admin/subscriptions?${params}`,
    token,
    PATH,
  );
  const { items, next_cursor: nextCursor, summary } = data;
  const timeZone = me.user.timezone;
  const nextParams = new URLSearchParams();
  if (search) nextParams.set("q", search);
  if (nextCursor) nextParams.set("cursor", nextCursor);

  return (
    <AdminShell title={t("subscriptionsTitle")} description={t("subscriptionsDescription")}>
      <div className="grid gap-4 sm:grid-cols-3">
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">{t("mrr")}</p>
          <p className="mt-2 text-2xl font-semibold text-white">
            {formatPrice(summary.mrr_cents, summary.currency, locale)}
          </p>
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">{t("paying")}</p>
          <p className="mt-2 text-2xl font-semibold text-white">{summary.paying_subscribers}</p>
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">{t("free")}</p>
          <p className="mt-2 text-2xl font-semibold text-white">{summary.free_subscribers}</p>
        </Card>
      </div>

      {summary.plans.length > 0 ? (
        <Card className="p-5">
          <p className="text-sm font-medium text-white">{t("planBreakdown")}</p>
          <ul className="mt-3 divide-y divide-ink-700">
            {summary.plans.map((plan) => (
              <li
                key={plan.plan_code}
                className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm"
              >
                <span className="text-ink-200">
                  {plan.plan_name} · {formatPrice(plan.price_cents, plan.currency, locale)}
                  {t("perMonth")} · {plan.subscribers}{" "}
                  {plan.subscribers > 1 ? t("subscribers") : t("subscriber")}
                </span>
                <span className="text-white">{formatPrice(plan.mrr_cents, plan.currency, locale)}</span>
              </li>
            ))}
          </ul>
        </Card>
      ) : null}

      <form action={PATH} className="flex max-w-md gap-2">
        <label htmlFor="q" className="sr-only">
          {t("searchOwnerEmail")}
        </label>
        <input
          id="q"
          name="q"
          type="search"
          defaultValue={search}
          maxLength={100}
          placeholder={t("searchOwnerEmail")}
          className="block w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2 text-sm text-ink-100 placeholder:text-ink-500"
        />
        <button type="submit" className={buttonClasses({ variant: "secondary", size: "sm" })}>
          {t("search")}
        </button>
      </form>

      {items.length === 0 ? (
        <Card>
          <p className="text-sm text-ink-300">{t("noSubscriptions")}</p>
        </Card>
      ) : (
        <ul className="space-y-3">
          {items.map((item) => (
            <li key={item.id}>
              <Card className="p-5">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="min-w-0 truncate text-sm font-medium text-white">
                    {item.owner_email ?? item.organization_name}
                  </p>
                  <StatusBadge status={item.status} />
                  {item.is_paid ? (
                    <StatusBadge status="active" />
                  ) : (
                    <span className="text-xs text-ink-400">{t("free")}</span>
                  )}
                  {item.payment_failed ? <StatusBadge status="failed" /> : null}
                  {item.cancel_at_period_end ? (
                    <span className="text-xs text-warn-400">{t("cancelAtPeriodEnd")}</span>
                  ) : null}
                </div>
                <p className="mt-1.5 text-xs text-ink-400">
                  {item.plan_name} · {formatPrice(item.price_cents, item.currency, locale)}
                  {t("perMonth")} · {t("period")}{" "}
                  {formatDateTime(item.current_period_start, timeZone, locale)} →{" "}
                  {formatDateTime(item.current_period_end, timeZone, locale)} · {t("workspace")}{" "}
                  {item.organization_name}
                </p>
              </Card>
            </li>
          ))}
        </ul>
      )}

      {nextCursor ? (
        <Link href={`${PATH}?${nextParams}`} className={buttonClasses({ variant: "secondary", size: "sm" })}>
          {t("nextPage")}
        </Link>
      ) : null}
    </AdminShell>
  );
}

export default async function AdminSubscriptionsPage({
  searchParams,
}: PageProps<"/admin/subscriptions">) {
  const t = await getTranslations("admin");
  return (
    <Suspense
      fallback={
        <div className="space-y-3" aria-busy aria-label={t("loadingSubscriptions")}>
          <Skeleton className="h-10 w-48" />
          <Skeleton className="h-24" />
        </div>
      }
    >
      <Subscriptions searchParams={searchParams} />
    </Suspense>
  );
}