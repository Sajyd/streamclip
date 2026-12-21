import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { AutoRefresh } from "@/components/app/auto-refresh";
import { CancelPublicationButton } from "@/components/app/cancel-publication-button";
import { PublicationError } from "@/components/app/publication-error";
import { TikTokCalendarPost } from "@/components/app/tiktok-post-form";
import { ButtonLink } from "@/components/ui/button";
import { Badge, Card, CardDescription, CardTitle, Skeleton } from "@/components/ui/primitives";
import type { Locale } from "@/i18n/config";
import { getClips, getSocialAccounts, getSocialPublications, requireSession } from "@/lib/dal";
import { formatDateTime } from "@/lib/format";
import { canSubmitPublication, isPublishing } from "@/lib/publications";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("calendar");
  return { title: t("metaTitle") };
}

const PATH = "/calendar";

const PLATFORM_LABELS: Record<string, string> = {
  youtube: "YouTube",
  tiktok: "TikTok",
  instagram: "Instagram",
};

const STATUS_TONE: Record<string, "ok" | "warn" | "danger" | "neutral"> = {
  scheduled: "ok",
  queued: "neutral",
  uploading: "neutral",
  processing: "neutral",
  published: "ok",
  failed: "danger",
  canceled: "neutral",
  manual_required: "warn",
  draft: "neutral",
};

async function Calendar() {
  const locale = (await getLocale()) as Locale;
  const t = await getTranslations("calendar");
  const tn = await getTranslations("nav");
  const { token, me } = await requireSession(PATH);
  const [publications, clips, social] = await Promise.all([
    getSocialPublications(token, PATH, { limit: 50 }),
    getClips(token, PATH),
    getSocialAccounts(token, PATH),
  ]);
  const tiktokConnected = social.items.some(
    (account) => account.platform === "tiktok" && account.status === "connected",
  );
  const timeZone = me.user.timezone || "Europe/Paris";

  return (
    <div className="space-y-8">
      {publications.items.some(isPublishing) ? <AutoRefresh intervalMs={8000} attempts={45} /> : null}
      <div>
        <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">{t("eyebrow")}</p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">{t("title")}</h1>
        <p className="mt-1.5 max-w-2xl text-sm text-ink-300">{t("subtitle")}</p>
      </div>

      {tiktokConnected ? (
        <TikTokCalendarPost
          clips={clips.items.filter((clip) =>
            canSubmitPublication(clip.publications?.find((item) => item.platform === "tiktok")),
          ).map((clip) => ({
            id: clip.id,
            title: clip.title,
            download_available: clip.download_available,
          }))}
        />
      ) : null}

      {publications.items.length === 0 ? (
        <Card>
          <CardTitle>{t("emptyTitle")}</CardTitle>
          <CardDescription className="mt-2 max-w-xl leading-relaxed">{t("emptyBody")}</CardDescription>
          <div className="mt-6 flex flex-wrap gap-2">
            <ButtonLink href="/clips" size="sm">
              {t("viewClips")}
            </ButtonLink>
            <ButtonLink href="/settings#social" variant="secondary" size="sm">
              {t("socialSettings")}
            </ButtonLink>
          </div>
        </Card>
      ) : (
        <ul className="space-y-3">
          {publications.items.map((item) => {
            const when = item.scheduled_at || item.published_at || item.created_at;
            const canCancel = !item.has_remote_post && !item.external_url &&
              ["draft", "scheduled", "queued", "failed", "manual_required"].includes(item.status);
            const statusKey = `status.${item.status}` as
              | "status.draft"
              | "status.scheduled"
              | "status.queued"
              | "status.uploading"
              | "status.processing"
              | "status.published"
              | "status.failed"
              | "status.canceled"
              | "status.manual_required";
            const statusLabel =
              item.status in STATUS_TONE ? t(statusKey) : item.status;
            return (
              <li key={item.id} className="surface p-5 sm:p-6">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="truncate font-semibold text-white">
                        {item.title || t("untitledClip")}
                      </h2>
                      <Badge tone={STATUS_TONE[item.status] ?? "neutral"}>{statusLabel}</Badge>
                      <Badge tone="neutral">
                        {PLATFORM_LABELS[item.platform] ?? item.platform}
                      </Badge>
                    </div>
                    <p className="text-sm text-ink-400">{formatDateTime(when, timeZone, locale)}</p>
                    {item.last_error && item.status !== "canceled" ? (
                      <PublicationError platform={item.platform} message={item.last_error} />
                    ) : null}
                    {item.external_url ? (
                      <a
                        href={item.external_url}
                        target="_blank"
                        rel="noreferrer"
                        className="text-sm text-brand-300 hover:underline"
                      >
                        {item.status === "published" ? t("openPublication") : t("openOnPlatform")}
                      </a>
                    ) : null}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {item.clip_id ? (
                      <ButtonLink href={`/clips?clip=${item.clip_id}`} variant="secondary" size="sm">
                        {tn("clips")}
                      </ButtonLink>
                    ) : null}
                    {canCancel ? <CancelPublicationButton publicationId={item.id} /> : null}
                  </div>
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}

export default function CalendarPage() {
  return (
    <Suspense fallback={<Skeleton className="h-64 w-full" />}>
      <Calendar />
    </Suspense>
  );
}
