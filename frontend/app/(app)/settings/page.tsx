import type { Metadata } from "next";
import Link from "next/link";
import { getLocale, getTranslations } from "next-intl/server";
import { Suspense } from "react";

import {
  changePasswordAction,
  deleteAccountAction,
  logoutEverywhereAction,
  renameOrganizationAction,
  requestExportAction,
  revokeSessionAction,
  updateProfileAction,
} from "@/app/actions/account";
import { updateHighlightScoreAction } from "@/app/actions/onboarding";
import { resendVerificationAction } from "@/app/actions/auth";
import { AutoRefresh } from "@/components/app/auto-refresh";
import { StreamKeyManager } from "@/components/app/ingest-credentials";
import { SocialConnections } from "@/components/app/social-connections";
import { buttonClasses } from "@/components/ui/button";
import { Field, Form, SelectField, SubmitButton } from "@/components/ui/form";
import { Badge, Card, CardDescription, CardTitle, Notice, Skeleton } from "@/components/ui/primitives";
import { PASSWORD_MIN_LENGTH, SUPPORTED_TIME_ZONES } from "@/lib/constants";
import {
  getAuthSessions,
  getDataExports,
  getIngestKey,
  getIngestSource,
  getSocialAccounts,
  requireSession,
} from "@/lib/dal";
import { describeUserAgent, formatBytes, formatDateTime } from "@/lib/format";
import { connectionErrorKey } from "@/lib/publications";
import type { Locale } from "@/i18n/config";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("settings");
  return { title: t("metaTitle") };
}

const PATH = "/settings";

async function Settings({ searchParams }: PageProps<"/settings">) {
  const locale = (await getLocale()) as Locale;
  const t = await getTranslations("settings");
  const ts = await getTranslations("social");
  const query = await searchParams;
  const callback = new URLSearchParams();
  if (query.social === "error" || query.social === "connected") {
    for (const key of ["social", "platform", "account", "reason_code", "reason"]) {
      const value = query[key];
      if (typeof value === "string") callback.set(key, value.slice(0, 220));
    }
  }
  const { token, me } = await requireSession(callback.size ? `${PATH}?${callback}` : PATH);
  const { user, organization, capabilities } = me;
  const canManage = organization.role === "owner" || organization.role === "admin";
  const [sessions, exports, ingestKey, ingestSource, social] = await Promise.all([
    getAuthSessions(token, PATH),
    capabilities.storage && canManage ? getDataExports(token, PATH) : Promise.resolve([]),
    capabilities.ingest_keys && canManage ? getIngestKey(token, PATH) : Promise.resolve(null),
    capabilities.ingest_keys && canManage
      ? getIngestSource(token, PATH)
      : Promise.resolve({
          slot_count: 1,
          max_slots: 1,
          slots: [
            {
              mode: "watch" as const,
              platform: "twitch" as const,
              channel: "",
              stream_url: "",
              channel_error: "",
              chat_error: "",
            },
          ],
        }),
    capabilities.social_oauth && canManage
      ? getSocialAccounts(token, PATH)
      : Promise.resolve({ items: [], oauth_available: false, platforms: [] }),
  ]);
  const highlightScore =
    me.onboarding.highlight_min_score === 0.5 || me.onboarding.highlight_min_score === 0.75
      ? String(me.onboarding.highlight_min_score)
      : "0.25";
  const timeZone = user.timezone;
  const timeZones = SUPPORTED_TIME_ZONES.includes(timeZone as (typeof SUPPORTED_TIME_ZONES)[number])
    ? SUPPORTED_TIME_ZONES
    : [timeZone, ...SUPPORTED_TIME_ZONES];
  const pendingExport = exports.some((item) => item.status === "pending");
  const linked = social.items.find((account) =>
    account.id === callback.get("account") && account.status === "connected",
  );
  const reason = callback.get("reason") || "";

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">{t("title")}</h1>
        <p className="mt-1 text-sm text-ink-300">{t("subtitle")}</p>
      </div>

      {callback.get("social") === "error" ? (
        <Notice tone="danger" title={ts("connectFailed")}>
          {ts(connectionErrorKey(callback.get("reason_code") || reason, callback.get("platform") || "", reason))}{" "}
          <a href="#social" className="underline">{t("socialTitle")}</a>
        </Notice>
      ) : callback.get("social") === "connected" && linked ? (
        <Notice tone="ok" title={ts("connectSuccess", { name: linked.display_name })}>
          <a href="/dashboard" className="underline">{ts("configurePublishing")}</a>
        </Notice>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardTitle>{t("profileTitle")}</CardTitle>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-ink-300">
            <span>{user.email}</span>
            {user.email_verified ? (
              <Badge tone="ok">{t("emailVerified")}</Badge>
            ) : (
              <Badge tone="warn">{t("emailUnverified")}</Badge>
            )}
          </div>
          {!user.email_verified && capabilities.email_delivery ? (
            <Form action={resendVerificationAction} className="mt-3 space-y-2">
              <SubmitButton variant="secondary" size="sm" pendingLabel={t("savePending")}>
                {t("resendConfirmation")}
              </SubmitButton>
            </Form>
          ) : null}
          <Form action={updateProfileAction} className="mt-5">
            <Field
              name="display_name"
              label={t("displayName")}
              defaultValue={user.display_name ?? ""}
              maxLength={120}
              autoComplete="nickname"
            />
            <SelectField
              name="timezone"
              label={t("timezone")}
              options={timeZones}
              defaultValue={timeZone}
            />
            <SubmitButton pendingLabel={t("savePending")}>{t("save")}</SubmitButton>
          </Form>
        </Card>

        <Card>
          <CardTitle>{t("highlightsTitle")}</CardTitle>
          <CardDescription>{t("highlightsDesc")}</CardDescription>
          <Form action={updateHighlightScoreAction} className="mt-5">
            <SelectField
              name="highlight_min_score"
              label={t("minScore")}
              options={["0.25", "0.5", "0.75"]}
              labels={{
                "0.25": t("scoreAll"),
                "0.5": t("scoreLikely"),
                "0.75": t("scoreTop"),
              }}
              defaultValue={highlightScore}
            />
            <SubmitButton pendingLabel={t("savePending")}>{t("save")}</SubmitButton>
          </Form>
        </Card>

        <Card>
          <CardTitle>{t("workspaceTitle")}</CardTitle>
          <CardDescription>{t("workspaceDesc")}</CardDescription>
          {canManage ? (
            <Form action={renameOrganizationAction} className="mt-5">
              <Field
                name="name"
                label={t("workspaceName")}
                defaultValue={organization.name}
                maxLength={120}
                required
              />
              <SubmitButton pendingLabel={t("savePending")}>{t("rename")}</SubmitButton>
            </Form>
          ) : (
            <p className="mt-5 text-sm text-ink-200">{organization.name}</p>
          )}
        </Card>

        <Card>
          <CardTitle>{t("passwordTitle")}</CardTitle>
          <CardDescription>
            {user.has_password ? t("passwordDesc") : t("googlePasswordDesc")}
          </CardDescription>
          {user.has_password ? (
            <Form action={changePasswordAction} className="mt-5">
              <Field
                name="current_password"
                type="password"
                label={t("currentPassword")}
                autoComplete="current-password"
                required
              />
              <Field
                name="password"
                type="password"
                label={t("newPassword")}
                autoComplete="new-password"
                minLength={PASSWORD_MIN_LENGTH}
                required
                hint={t("passwordHint", { min: PASSWORD_MIN_LENGTH })}
              />
              <SubmitButton pendingLabel={t("changePasswordPending")}>
                {t("changePassword")}
              </SubmitButton>
            </Form>
          ) : capabilities.email_delivery ? (
            <Link
              href="/forgot-password"
              className="mt-5 inline-block text-sm text-brand-300 hover:text-brand-200"
            >
              {t("googlePasswordLink")}
            </Link>
          ) : null}
        </Card>

        {capabilities.social_oauth && canManage ? (
          <Card id="social" className="scroll-mt-24 lg:col-span-2">
            <CardTitle>{t("socialTitle")}</CardTitle>
            <CardDescription>{t("socialDesc")}</CardDescription>
            <div className="mt-5">
              <SocialConnections initial={social} canManage={canManage} />
            </div>
          </Card>
        ) : null}

        {capabilities.ingest_keys && canManage ? (
          <Card className="lg:col-span-2">
            <CardTitle>{t("streamKeyTitle")}</CardTitle>
            <CardDescription>{t("streamKeyDesc")}</CardDescription>
            <div className="mt-5">
              <StreamKeyManager
                canManage={canManage}
                ingestOnline={capabilities.ingest_online}
                rtmpUrl={capabilities.ingest_rtmp_url}
                existingKey={ingestKey}
                timeZone={timeZone}
                showSource
                source={ingestSource}
              />
            </div>
          </Card>
        ) : null}

        <Card className="h-full">
          <CardTitle>{t("sessionsTitle")}</CardTitle>
          <CardDescription>{t("sessionsDesc")}</CardDescription>
          <ul className="mt-5 divide-y divide-ink-700">
            {sessions.map((session) => (
              <li key={session.id} className="flex items-center justify-between gap-3 py-3">
                <div className="min-w-0">
                  <p className="flex flex-wrap items-center gap-2 text-sm text-white">
                    {describeUserAgent(session.user_agent, locale)}
                    {session.current ? <Badge tone="brand">{t("thisDevice")}</Badge> : null}
                  </p>
                  <p className="mt-0.5 truncate text-xs text-ink-400">
                    {t("lastActivity", {
                      ip: session.ip ?? t("unknownIp"),
                      when: formatDateTime(
                        session.last_seen_at ?? session.created_at,
                        timeZone,
                        locale,
                      ),
                    })}
                  </p>
                </div>
                {session.current ? null : (
                  <Form action={revokeSessionAction} className="shrink-0 space-y-0">
                    <input type="hidden" name="session_id" value={session.id} />
                    <SubmitButton variant="secondary" size="sm" pendingLabel={t("disconnectPending")}>
                      {t("disconnect")}
                    </SubmitButton>
                  </Form>
                )}
              </li>
            ))}
          </ul>
          <Form action={logoutEverywhereAction} className="mt-4 space-y-2">
            <SubmitButton variant="secondary" size="sm" pendingLabel={t("logoutAllPending")}>
              {t("logoutAll")}
            </SubmitButton>
          </Form>
        </Card>

      {canManage ? (
        <Card className="h-full">
          <CardTitle>{t("dataTitle")}</CardTitle>
          <CardDescription>{t("dataDesc")}</CardDescription>
          {capabilities.storage ? (
            <>
              {pendingExport ? <AutoRefresh /> : null}
              {exports.length > 0 ? (
                <ul className="mt-5 divide-y divide-ink-700">
                  {exports.map((item) => (
                    <li key={item.id} className="flex flex-wrap items-center justify-between gap-3 py-3">
                      <div>
                        <p className="text-sm text-white">
                          {t("exportOn", {
                            date: formatDateTime(item.created_at, timeZone, locale),
                          })}
                        </p>
                        <p className="mt-0.5 text-xs text-ink-400">
                          {item.status === "available" && item.size_bytes !== null
                            ? t("exportAvailableUntil", {
                                size: formatBytes(item.size_bytes, locale),
                                date: item.expires_at
                                  ? formatDateTime(item.expires_at, timeZone, locale)
                                  : "",
                              })
                            : t("exportPreparing")}
                        </p>
                      </div>
                      {item.status === "available" ? (
                        <a
                          href={`/settings/exports/${item.id}`}
                          className={buttonClasses({ variant: "secondary", size: "sm" })}
                        >
                          {t("download")}
                        </a>
                      ) : null}
                    </li>
                  ))}
                </ul>
              ) : null}
              <Form action={requestExportAction} className="mt-4 space-y-2">
                <SubmitButton variant="secondary" pendingLabel={t("requestExportPending")}>
                  {t("requestExport")}
                </SubmitButton>
              </Form>
            </>
          ) : (
            <Notice tone="neutral" className="mt-5">
              {t("exportUnavailable")}
            </Notice>
          )}
        </Card>
      ) : null}
      </div>

      {canManage ? (
        <Card className="border-danger-500/40">
          <CardTitle>{t("deleteTitle")}</CardTitle>
          <CardDescription>
            {user.has_password ? t("deleteDesc") : t("googleDeleteDesc")}
          </CardDescription>
          {user.has_password ? (
            <Form action={deleteAccountAction} className="mt-5 max-w-md">
              <Field
                name="current_password"
                type="password"
                label={t("deletePassword")}
                autoComplete="current-password"
                required
              />
              <Field
                name="confirmation"
                label={t("deleteConfirmLabel")}
                autoComplete="off"
                autoCapitalize="characters"
                required
              />
              <SubmitButton variant="danger" pendingLabel={t("deletePending")}>
                {t("deleteSubmit")}
              </SubmitButton>
            </Form>
          ) : null}
        </Card>
      ) : null}
    </div>
  );
}

async function SettingsSkeleton() {
  const t = await getTranslations("settings");
  return (
    <div className="space-y-6" aria-busy aria-label={t("loadingAria")}>
      <Skeleton className="h-10 w-48" />
      <div className="grid gap-6 lg:grid-cols-2">
        {Array.from({ length: 4 }, (_, index) => (
          <Skeleton key={index} className="h-64" />
        ))}
      </div>
    </div>
  );
}

export default function SettingsPage(props: PageProps<"/settings">) {
  return (
    <Suspense fallback={<SettingsSkeleton />}>
      <Settings {...props} />
    </Suspense>
  );
}
