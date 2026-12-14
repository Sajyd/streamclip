import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";
import Link from "next/link";
import { Suspense } from "react";
import type { useTranslations } from "next-intl";

import { AdminShell } from "@/components/app/admin-shell";
import { buttonClasses } from "@/components/ui/button";
import { Card, Skeleton } from "@/components/ui/primitives";
import { intlLocale, type Locale } from "@/i18n/config";
import { adminFetch, one, requireStaff } from "@/lib/admin";
import { cx, formatDateTime, formatPrice } from "@/lib/format";
import type { AdminAccountCost, AdminAccountCostList, AdminCostCategory } from "@/types/api";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("admin");
  return { title: t("metaCosts"), robots: { index: false } };
}

const PATH = "/admin/costs";

type SearchParams = PageProps<"/admin/costs">["searchParams"];

type AdminCopy = ReturnType<typeof useTranslations<"admin">>;

function categoryLabel(category: string, t: AdminCopy): string {
  switch (category) {
    case "ingest_compute":
      return t("costsCategoryIngest");
    case "transcription":
      return t("costsCategorySpeech");
    case "llm":
      return t("costsCategoryLlm");
    case "storage":
      return t("costsCategoryStorage");
    case "storage_requests":
      return t("costsCategoryRequests");
    case "worker_compute":
      return t("costsCategoryRender");
    case "other":
      return t("costsCategoryEdge");
    default:
      return category;
  }
}

function ratioLabel(item: AdminAccountCost, t: AdminCopy, locale: Locale): string {
  if (item.cost_to_mrr_bps === null) {
    return item.cost_eur_cents > 0 ? t("costsNoMrr") : t("costsNoUsage");
  }
  const pct = new Intl.NumberFormat(intlLocale(locale), { maximumFractionDigits: 1 }).format(
    item.cost_to_mrr_bps / 100,
  );
  return t("costsRatio", { pct });
}

function CategoryList({
  categories,
  currency,
  locale,
  t,
}: {
  categories: AdminCostCategory[];
  currency: string;
  locale: Locale;
  t: AdminCopy;
}) {
  if (categories.length === 0) return null;
  return (
    <ul className="mt-3 flex flex-wrap gap-2">
      {categories.map((category) => (
        <li
          key={category.category}
          className="rounded-full border border-ink-700 px-2.5 py-1 text-xs text-ink-200"
        >
          {categoryLabel(category.category, t)} ·{" "}
          {formatPrice(category.cost_eur_cents, currency, locale)}
        </li>
      ))}
    </ul>
  );
}

async function Costs({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("admin");
  const locale = (await getLocale()) as Locale;
  const { token, me } = await requireStaff(PATH);
  const query = await searchParams;
  const search = one(query.q).trim().slice(0, 100);
  const cursor = one(query.cursor);
  const params = new URLSearchParams({ limit: "50" });
  if (search) params.set("search", search);
  if (/^[0-9a-f-]{36}$/i.test(cursor)) params.set("cursor", cursor);

  const data = await adminFetch<AdminAccountCostList>(`/admin/costs?${params}`, token, PATH);
  const { items, next_cursor: nextCursor, summary } = data;
  const timeZone = me.user.timezone;
  const nextParams = new URLSearchParams();
  if (search) nextParams.set("q", search);
  if (nextCursor) nextParams.set("cursor", nextCursor);
  const currency = data.currency;
  const vat = new Intl.NumberFormat(intlLocale(locale), { maximumFractionDigits: 2 }).format(
    data.vat_rate_percent,
  );

  return (
    <AdminShell title={t("costsTitle")} description={t("costsDescription")}>
      <p className="text-xs leading-relaxed text-ink-400">
        {t("costsWindow", {
          start: formatDateTime(data.range_start, timeZone, locale),
          end: formatDateTime(data.range_end, timeZone, locale),
        })}
        {" · "}
        {t("costsMethod", { version: data.pricing_version, fx: data.usd_per_eur, vat })}
      </p>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("costsActualMrr")}
          </p>
          <p className="mt-2 text-2xl font-semibold text-white">
            {formatPrice(summary.mrr_cents, currency, locale)}
          </p>
          <p className="mt-1 text-xs text-ink-400">
            {t("costsMrrExVat")} {formatPrice(summary.mrr_ex_vat_cents, currency, locale)}
          </p>
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("costsInfra")}
          </p>
          <p className="mt-2 text-2xl font-semibold text-white">
            {formatPrice(summary.total_cost_eur_cents, currency, locale)}
          </p>
          <p className="mt-1 text-xs text-ink-400">
            {t("costsAttributed")} {formatPrice(summary.attributed_cost_eur_cents, currency, locale)}
          </p>
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("costsUnallocated")}
          </p>
          <p className="mt-2 text-2xl font-semibold text-white">
            {formatPrice(summary.unallocated_cost_eur_cents, currency, locale)}
          </p>
          <CategoryList
            categories={summary.unallocated}
            currency={currency}
            locale={locale}
            t={t}
          />
        </Card>
        <Card className="p-5">
          <p className="text-xs font-medium tracking-[0.14em] text-ink-400 uppercase">
            {t("costsPlatformMargin")}
          </p>
          <p
            className={cx(
              "mt-2 text-2xl font-semibold",
              summary.margin_eur_cents < 0 ? "text-danger-400" : "text-white",
            )}
          >
            {formatPrice(summary.margin_eur_cents, currency, locale)}
          </p>
          <p className="mt-1 text-xs text-ink-400">
            {summary.accounts_over_mrr > 0
              ? t("costsOver", { count: summary.accounts_over_mrr })
              : t("costsNoneOver")}
          </p>
        </Card>
      </div>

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
          <p className="text-sm text-ink-300">{t("costsNoAccounts")}</p>
        </Card>
      ) : (
        <ul className="space-y-3">
          {items.map((item) => (
            <li key={item.organization_id}>
              <Card className="p-5">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="truncate text-sm font-medium text-white">
                      {item.owner_email ?? item.organization_name}
                    </p>
                    <p className="mt-1 text-xs text-ink-400">
                      {item.plan_name ?? t("free")}
                      {item.organization_name ? ` · ${item.organization_name}` : ""}
                    </p>
                  </div>
                  <p
                    className={cx(
                      "text-sm font-medium",
                      item.margin_eur_cents < 0 ? "text-danger-400" : "text-ok-400",
                    )}
                  >
                    {t("costsMargin")} {formatPrice(item.margin_eur_cents, currency, locale)}
                  </p>
                </div>
                <dl className="mt-3 grid gap-2 text-sm sm:grid-cols-3">
                  <div>
                    <dt className="text-xs text-ink-400">{t("costsActualMrr")}</dt>
                    <dd className="text-white">{formatPrice(item.mrr_cents, currency, locale)}</dd>
                  </div>
                  <div>
                    <dt className="text-xs text-ink-400">{t("costsMrrExVat")}</dt>
                    <dd className="text-white">
                      {formatPrice(item.mrr_ex_vat_cents, currency, locale)}
                    </dd>
                  </div>
                  <div>
                    <dt className="text-xs text-ink-400">{t("costsInfra")}</dt>
                    <dd className="text-white">
                      {formatPrice(item.cost_eur_cents, currency, locale)}
                      <span className="ml-2 text-xs text-ink-400">
                        {ratioLabel(item, t, locale)}
                      </span>
                    </dd>
                  </div>
                </dl>
                <CategoryList
                  categories={item.categories}
                  currency={currency}
                  locale={locale}
                  t={t}
                />
              </Card>
            </li>
          ))}
        </ul>
      )}

      {nextCursor ? (
        <Link
          href={`${PATH}?${nextParams}`}
          className={buttonClasses({ variant: "secondary", size: "sm" })}
        >
          {t("nextPage")}
        </Link>
      ) : null}
    </AdminShell>
  );
}

export default async function AdminCostsPage({ searchParams }: PageProps<"/admin/costs">) {
  const t = await getTranslations("admin");
  return (
    <Suspense
      fallback={
        <div className="space-y-3" aria-busy aria-label={t("loadingCosts")}>
          <Skeleton className="h-10 w-48" />
          <Skeleton className="h-24" />
        </div>
      }
    >
      <Costs searchParams={searchParams} />
    </Suspense>
  );
}
