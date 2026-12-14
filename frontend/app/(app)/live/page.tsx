import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { LiveStudio } from "@/components/app/live-studio";
import { ButtonLink } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/primitives";
import { getHighlights, getIngestSessions, getIngestSource, getLivePlayback, requireSession } from "@/lib/dal";
import { preferredSession } from "@/lib/live-poll";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("live");
  return { title: t("metaTitle") };
}

const PATH = "/live";

async function LiveContent() {
  const t = await getTranslations("live");
  const { token, me } = await requireSession(PATH);
  if (!me.capabilities.ingest_keys) {
    return <p className="text-sm text-ink-300">{t("unavailable")}</p>;
  }
  const canManage = me.organization.role === "owner" || me.organization.role === "admin";
  const [playback, sessions, source] = await Promise.all([
    getLivePlayback(token, PATH),
    getIngestSessions(token, PATH),
    canManage ? getIngestSource(token, PATH) : Promise.resolve(null),
  ]);
  const initialSession = preferredSession(sessions, playback.session_id);
  const highlightsPage = initialSession
    ? await getHighlights(token, PATH, {
        stream_session_id: initialSession.id,
        sort: "date",
        order: "desc",
        limit: 50,
        summary: true,
      })
    : { items: [] };

  return (
    <LiveStudio
      source={source}
      playback={playback}
      sessions={sessions}
      initialSessionId={initialSession?.id ?? null}
      highlights={highlightsPage.items}
      timeZone={me.user.timezone}
    />
  );
}

async function LiveLoadingFallback() {
  const t = await getTranslations("live");
  return (
    <div className="space-y-4" aria-busy aria-label={t("loadingAria")}>
      <Skeleton className="aspect-video rounded-2xl" />
      <Skeleton className="h-40 rounded-3xl" />
    </div>
  );
}

export default async function LivePage() {
  const t = await getTranslations("live");
  const tn = await getTranslations("nav");

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">{t("eyebrow")}</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">{t("title")}</h1>
          <p className="mt-1.5 text-sm text-ink-300">{t("subtitle")}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <ButtonLink href="/guide" variant="secondary" size="sm">
            {tn("guide")}
          </ButtonLink>
          <ButtonLink href="/highlights" variant="secondary" size="sm">
            {tn("highlights")}
          </ButtonLink>
        </div>
      </div>
      <Suspense fallback={<LiveLoadingFallback />}>
        <LiveContent />
      </Suspense>
    </div>
  );
}