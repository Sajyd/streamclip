import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";
import Link from "next/link";
import { Suspense } from "react";

import { reactivateUserAction, suspendUserAction } from "@/app/actions/admin";
import { AdminShell } from "@/components/app/admin-shell";
import { buttonClasses } from "@/components/ui/button";
import { Field, Form, SubmitButton } from "@/components/ui/form";
import { Badge, Card, Skeleton } from "@/components/ui/primitives";
import { adminFetch, one, requireStaff } from "@/lib/admin";
import { formatDateTime } from "@/lib/format";
import type { Locale } from "@/i18n/config";
import type { AdminUser, AdminUserList } from "@/types/api";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("admin");
  return { title: t("metaUsers"), robots: { index: false } };
}

const PATH = "/admin/users";

type SearchParams = PageProps<"/admin/users">["searchParams"];

async function Users({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("admin");
  const locale = (await getLocale()) as Locale;
  const { token, me } = await requireStaff(PATH);
  const query = await searchParams;
  const search = one(query.q).trim().slice(0, 100);
  const cursor = one(query.cursor);
  const params = new URLSearchParams({ limit: "50" });
  if (search) params.set("search", search);
  if (/^[0-9a-f-]{36}$/i.test(cursor)) params.set("cursor", cursor);

  const result = await adminFetch<AdminUserList>(`/admin/users?${params}`, token, PATH);
  const { items, next_cursor: nextCursor } = result;
  const isAdmin = me.user.platform_role === "admin";
  const timeZone = me.user.timezone;
  const nextParams = new URLSearchParams();
  if (search) nextParams.set("q", search);
  if (nextCursor) nextParams.set("cursor", nextCursor);

  const statusLabels: Record<
    AdminUser["status"],
    { label: string; tone: "ok" | "warn" | "danger" | "neutral" }
  > = {
    active: { label: t("statusActive"), tone: "ok" },
    suspended: { label: t("statusSuspended"), tone: "danger" },
    pending_deletion: { label: t("statusPendingDeletion"), tone: "warn" },
    deleted: { label: t("statusDeleted"), tone: "neutral" },
  };

  return (
    <AdminShell title={t("usersTitle")} description={t("usersDescription")}>
      <form action={PATH} className="flex max-w-md gap-2">
        <label htmlFor="q" className="sr-only">
          {t("searchEmail")}
        </label>
        <input
          id="q"
          name="q"
          type="search"
          defaultValue={search}
          maxLength={100}
          placeholder={t("searchEmail")}
          className="block w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2 text-sm text-ink-100 placeholder:text-ink-500"
        />
        <button type="submit" className={buttonClasses({ variant: "secondary", size: "sm" })}>
          {t("search")}
        </button>
      </form>

      {items.length === 0 ? (
        <Card>
          <p className="text-sm text-ink-300">{t("noUsers")}</p>
        </Card>
      ) : (
        <ul className="space-y-3">
          {items.map((user) => {
            const status = statusLabels[user.status] ?? {
              label: user.status,
              tone: "neutral" as const,
            };
            return (
              <li key={user.id}>
                <Card className="p-5">
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="min-w-0 truncate text-sm font-medium text-white">{user.email}</p>
                    <Badge tone={status.tone}>{status.label}</Badge>
                    {user.platform_role !== "user" ? (
                      <Badge tone="brand">{user.platform_role}</Badge>
                    ) : null}
                    {user.email_verified ? null : (
                      <Badge tone="warn">{t("emailUnverified")}</Badge>
                    )}
                  </div>
                  <p className="mt-1.5 text-xs text-ink-400">
                    {user.display_name ? `${user.display_name} · ` : ""}
                    {t("planPrefix")} {user.plan_code ?? "—"} · {t("registered")}{" "}
                    {formatDateTime(user.created_at, timeZone, locale)} ·{" "}
                    {user.last_login_at
                      ? `${t("lastLogin")} ${formatDateTime(user.last_login_at, timeZone, locale)}`
                      : t("neverLoggedIn")}
                  </p>
                  {isAdmin && user.id !== me.user.id && user.status === "active" ? (
                    <Form action={suspendUserAction} className="mt-4 flex flex-wrap items-end gap-3 space-y-0">
                      <input type="hidden" name="user_id" value={user.id} />
                      <Field
                        name="reason"
                        label={t("suspendReasonLabel")}
                        maxLength={500}
                        required
                        className="min-w-56 flex-1"
                      />
                      <SubmitButton variant="danger" size="sm" pendingLabel={t("suspendPending")}>
                        {t("suspend")}
                      </SubmitButton>
                    </Form>
                  ) : null}
                  {isAdmin && user.status === "suspended" ? (
                    <Form action={reactivateUserAction} className="mt-4 space-y-2">
                      <input type="hidden" name="user_id" value={user.id} />
                      <SubmitButton variant="secondary" size="sm" pendingLabel={t("reactivatePending")}>
                        {t("reactivate")}
                      </SubmitButton>
                    </Form>
                  ) : null}
                </Card>
              </li>
            );
          })}
        </ul>
      )}

      {nextCursor ? (
        <Link href={`${PATH}?${nextParams}`} className={buttonClasses({ variant: "secondary", size: "sm" })}>
          {t("nextUsers")}
        </Link>
      ) : null}
    </AdminShell>
  );
}

export default async function AdminUsersPage({ searchParams }: PageProps<"/admin/users">) {
  const t = await getTranslations("admin");
  return (
    <Suspense
      fallback={
        <div className="space-y-3" aria-busy aria-label={t("loadingUsers")}>
          <Skeleton className="h-10 w-48" />
          <Skeleton className="h-24" />
          <Skeleton className="h-24" />
        </div>
      }
    >
      <Users searchParams={searchParams} />
    </Suspense>
  );
}