import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { AdminAnalyticsPanel, AdminPeriodSwitcher } from "@/components/app/admin-analytics";
import { AdminInfraStatus } from "@/components/app/admin-infra-status";
import { AdminShell } from "@/components/app/admin-shell";
import { Skeleton } from "@/components/ui/primitives";
import { adminFetch, one, requireStaff } from "@/lib/admin";
import type { AdminAnalytics, AdminAnalyticsPeriod, AdminInfra } from "@/types/api";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("admin");
  return { title: t("metaOverview"), robots: { index: false } };
}

const PATH = "/admin";
const PERIODS = new Set<AdminAnalyticsPeriod>(["day", "week", "month", "year"]);

type SearchParams = PageProps<"/admin">["searchParams"];

async function Overview({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("admin");
  const { token, me } = await requireStaff(PATH);
  const query = await searchParams;
  const raw = one(query.period);
  const period: AdminAnalyticsPeriod = PERIODS.has(raw as AdminAnalyticsPeriod)
    ? (raw as AdminAnalyticsPeriod)
    : "week";
  const [data, infra] = await Promise.all([
    adminFetch<AdminAnalytics>(`/admin/analytics?period=${period}`, token, PATH),
    adminFetch<AdminInfra>("/admin/infra", token, PATH),
  ]);

  return (
    <AdminShell
      title={t("overviewTitle")}
      description={t("overviewDescription")}
      actions={<AdminPeriodSwitcher period={period} />}
    >
      <AdminInfraStatus infra={infra} />
      <AdminAnalyticsPanel data={data} timeZone={me.user.timezone} />
    </AdminShell>
  );
}

export default async function AdminOverviewPage({ searchParams }: PageProps<"/admin">) {
  const t = await getTranslations("admin");
  return (
    <Suspense
      fallback={
        <div className="space-y-3" aria-busy aria-label={t("loadingOverview")}>
          <Skeleton className="h-10 w-56" />
          <Skeleton className="h-32" />
          <Skeleton className="h-48" />
        </div>
      }
    >
      <Overview searchParams={searchParams} />
    </Suspense>
  );
}