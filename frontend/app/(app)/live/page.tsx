import type { Metadata } from "next";
import { Suspense } from "react";

import { IngestSourceForm } from "@/components/app/ingest-credentials";
import { LiveMonitor } from "@/components/app/live-monitor";
import { ButtonLink } from "@/components/ui/button";
import { Card, CardDescription, CardTitle, Skeleton } from "@/components/ui/primitives";
import { getHighlights, getIngestSource, getLivePlayback, requireSession } from "@/lib/dal";

export const metadata: Metadata = { title: "Live" };

const PATH = "/live";

async function LiveContent() {
  const { token, me } = await requireSession(PATH);
  if (!me.capabilities.ingest_keys) {
    return (
      <p className="text-sm text-ink-300">
        L&apos;aperçu live n&apos;est pas disponible sur cet environnement.
      </p>
    );
  }
  const canManage = me.organization.role === "owner" || me.organization.role === "admin";
  const playback = await getLivePlayback(token, PATH);
  const [highlightsPage, source] = await Promise.all([
    getHighlights(token, PATH, {
      ...(playback.session_id ? { stream_session_id: playback.session_id } : {}),
      sort: "date",
      order: "desc",
      limit: 50,
    }),
    canManage ? getIngestSource(token, PATH) : Promise.resolve(null),
  ]);
  const scoped = highlightsPage.items;

  return (
    <div className="space-y-6">
      <LiveMonitor
        initialPlayback={playback}
        initialHighlights={scoped}
        hlsBase="/live/stream"
        pollHighlights
        timeZone={me.user.timezone}
      />
      {source ? (
        <Card>
          <CardTitle>Réglages du live</CardTitle>
          <CardDescription>
            Collez l&apos;URL complète du live (ex. https://www.twitch.tv/…) — la plateforme
            est détectée automatiquement. On tire la vidéo depuis l&apos;URL ; RTMP reste optionnel.
          </CardDescription>
          <div className="mt-5">
            <IngestSourceForm source={source} />
          </div>
        </Card>
      ) : null}
    </div>
  );
}

export default function LivePage() {
  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">Live</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">
            Suivi en direct
          </h1>
          <p className="mt-1.5 text-sm text-ink-300">
            Visualisez votre diffusion et les moments forts détectés en temps réel.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <ButtonLink href="/guide" variant="secondary" size="sm">
            Guide
          </ButtonLink>
          <ButtonLink href="/highlights" variant="secondary" size="sm">
            Highlights
          </ButtonLink>
        </div>
      </div>
      <Suspense
        fallback={
          <div className="space-y-4" aria-busy aria-label="Chargement du live">
            <Skeleton className="aspect-video rounded-2xl" />
            <Skeleton className="h-40 rounded-3xl" />
          </div>
        }
      >
        <LiveContent />
      </Suspense>
    </div>
  );
}
