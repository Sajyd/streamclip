import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";
import Link from "next/link";
import { Suspense } from "react";

import { StatusBadge } from "@/components/app/admin-analytics";
import { AdminShell } from "@/components/app/admin-shell";
import { buttonClasses } from "@/components/ui/button";
import { Badge, Card, Skeleton } from "@/components/ui/primitives";
import { adminFetch, one, requireStaff } from "@/lib/admin";
import { formatBytes, formatDateTime } from "@/lib/format";
import type { Locale } from "@/i18n/config";
import type { AdminExportList } from "@/types/api";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("admin");
  return { title: t("metaExports"), robots: { index: false } };
}

const PATH = "/admin/exports";

type SearchParams = PageProps<"/admin/exports">["searchParams"];

async function Exports({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("admin");
  const locale = (await getLocale()) as Locale;
  const { token, me } = await requireStaff(PATH);
  const query = await searchParams;
  const search = one(query.q).trim().slice(0, 100);
  const cursor = one(query.cursor);
  const params = new URLSearchParams({ limit: "50" });
  if (search) params.set("search", search);
  if (/^[0-9a-f-]{36}$/i.test(cursor)) params.set("cursor", cursor);

  const data = await adminFetch<AdminExportList>(`/admin/exports?${params}`, token, PATH);
  const { items, next_cursor: nextCursor } = data;
  const timeZone = me.user.timezone;
  const nextParams = new URLSearchParams();
  if (search) nextParams.set("q", search);
  if (nextCursor) nextParams.set("cursor", nextCursor);

  return (
    <AdminShell title={t("exportsTitle")} description={t("exportsDescription")}>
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
          <p className="text-sm text-ink-300">{t("noExports")}</p>
        </Card>
      ) : (
        <ul className="space-y-3">
          {items.map((item) => (
            <li key={`${item.kind}-${item.id}`}>
              <Card className="p-5">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge tone={item.kind === "data_export" ? "brand" : "neutral"}>
                    {item.kind === "data_export" ? t("exportData") : t("exportClipDownload")}
                  </Badge>
                  <StatusBadge status={item.status} />
                  <p className="min-w-0 truncate text-sm font-medium text-white">
                    {item.kind === "clip_download"
                      ? item.clip_title || t("clip")
                      : item.owner_email || item.organization_name}
                  </p>
                </div>
                <p className="mt-1.5 text-xs text-ink-400">
                  {item.owner_email ?? "—"} · {formatDateTime(item.created_at, timeZone, locale)}
                  {item.size_bytes != null ? ` · ${formatBytes(item.size_bytes, locale)}` : ""}
                  {item.expires_at
                    ? ` · ${t("expires")} ${formatDateTime(item.expires_at, timeZone, locale)}`
                    : ""}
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

export default async function AdminExportsPage({ searchParams }: PageProps<"/admin/exports">) {
  const t = await getTranslations("admin");
  return (
    <Suspense
      fallback={
        <div className="space-y-3" aria-busy aria-label={t("loadingExports")}>
          <Skeleton className="h-10 w-48" />
          <Skeleton className="h-24" />
        </div>
      }
    >
      <Exports searchParams={searchParams} />
    </Suspense>
  );
}