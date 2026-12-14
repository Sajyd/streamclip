import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { resendVerificationAction } from "@/app/actions/auth";
import { highlightMediaUrlAction } from "@/app/actions/highlights";
import { PlanSummary } from "@/components/app/billing-widgets";
import { DashboardLives } from "@/components/app/dashboard-lives";
import { LiveNotifications } from "@/components/app/live-notifications";
import { LiveQuota } from "@/components/app/live-quota";
import { RecentHighlights } from "@/components/app/recent-highlights";
import { ButtonLink } from "@/components/ui/button";
import { Form, SubmitButton } from "@/components/ui/form";
import { ToastOnMount } from "@/components/ui/toast";
import { Notice, Skeleton } from "@/components/ui/primitives";
import {
  getBillingOverview,
  getHighlights,
  getIngestSessions,
  getIngestSource,
  getLivePlayback,
  getNotifications,
  getSocialAccounts,
  requireSession,
} from "@/lib/dal";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("dashboard");
  return { title: t("metaTitle") };
}

const PATH = "/dashboard";

async function Dashboard() {
  const t = await getTranslations("dashboard");
  const tn = await getTranslations("nav");
  const { token, me } = await requireSession(PATH);
  const { user, organization, capabilities } = me;
  const canManage = organization.role === "owner" || organization.role === "admin";
  const [overview, notifications, ingestSessions, highlightsPage, playback, ingestSource, social] =
    await Promise.all([
      getBillingOverview(token, PATH),
      getNotifications(token, PATH),
      capabilities.ingest_keys ? getIngestSessions(token, PATH) : Promise.resolve([]),
      getHighlights(token, PATH, { sort: "date", order: "desc", limit: 6, summary: true }),
      capabilities.ingest_keys
        ? getLivePlayback(token, PATH)
        : Promise.resolve({
            status: "offline" as const,
            session_id: null,
            public_id: null,
            title: null,
            rtmp_url: null,
            preview_available: false,
            message: "",
            stream_key_hint: null,
            preview_token: null,
          }),
      capabilities.ingest_keys && canManage
        ? getIngestSource(token, PATH)
        : Promise.resolve(null),
      capabilities.social_oauth && canManage
        ? getSocialAccounts(token, PATH)
        : Promise.resolve(null),
    ]);
  const highlights = highlightsPage.items;
  const timeZone = user.timezone;

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">{t("eyebrow")}</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">
            {user.display_name ? t("greetingWithName", { name: user.display_name }) : t("greeting")}
          </h1>
          <p className="mt-1.5 text-sm text-ink-300">{t("intro")}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <ButtonLink href="/live" variant="secondary" size="sm">
            {tn("live")}
          </ButtonLink>
          <ButtonLink href="/guide" variant="secondary" size="sm">
            {tn("guide")}
          </ButtonLink>
          <ButtonLink href="/highlights" variant="secondary" size="sm">
            {tn("highlights")}
          </ButtonLink>
          <ButtonLink href="/billing" variant="secondary" size="sm">
            {overview.is_paid ? tn("billing") : t("offers")}
          </ButtonLink>
        </div>
      </div>

      {overview.payment_failed ? (
        <ToastOnMount tone="error" message={t("paymentFailedToast")} />
      ) : null}

      {!user.email_verified && capabilities.email_delivery ? (
        <Notice tone="warn" title={t("verifyEmailTitle")}>
          <p>{t("verifyEmailBody", { email: user.email })}</p>
          <Form action={resendVerificationAction} className="mt-3 space-y-2">
            <SubmitButton variant="secondary" size="sm" pendingLabel={t("resendPending")}>
              {t("resendEmail")}
            </SubmitButton>
          </Form>
        </Notice>
      ) : null}

      {capabilities.ingest_keys ? (
        <DashboardLives
          source={ingestSource}
          sessions={ingestSessions}
          playback={playback}
          autoPublish={
            social
              ? {
                  available: Boolean(social.auto_publish_available),
                  connected: social.items
                    .filter((account) => account.status === "connected")
                    .map((account) => account.platform),
                }
              : null
          }
        >
          <LiveQuota overview={overview} timeZone={timeZone} />
          <LiveNotifications notifications={notifications} timeZone={timeZone} />
          <PlanSummary overview={overview} timeZone={timeZone} />
        </DashboardLives>
      ) : (
        <div className="grid items-stretch gap-5 lg:grid-cols-2">
          <div className="flex min-h-[22rem] items-center justify-center rounded-2xl border border-white/10 bg-ink-950 px-6 text-center text-sm text-ink-400">
            {t("livePreviewUnavailable")}
          </div>
          <LiveQuota overview={overview} timeZone={timeZone} />
          <LiveNotifications notifications={notifications} timeZone={timeZone} />
          <PlanSummary overview={overview} timeZone={timeZone} />
        </div>
      )}

      <RecentHighlights
        highlights={highlights}
        mediaUrlAction={highlightMediaUrlAction}
        showWatermark={!overview.is_paid}
      />
    </div>
  );
}

async function DashboardSkeleton() {
  const t = await getTranslations("dashboard");
  return (
    <div className="space-y-8" aria-busy aria-label={t("loadingAria")}>
      <Skeleton className="h-14 w-72" />
      <div className="grid gap-5 lg:grid-cols-2">
        <Skeleton className="h-52 rounded-3xl" />
        <Skeleton className="h-52 rounded-3xl" />
        <Skeleton className="h-52 rounded-3xl" />
        <Skeleton className="h-52 rounded-3xl" />
      </div>
    </div>
  );
}

export default function DashboardPage() {
  return (
    <Suspense fallback={<DashboardSkeleton />}>
      <Dashboard />
    </Suspense>
  );
}