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
  const [playback, highlights, source] = await Promise.all([
    getLivePlayback(token, PATH),
    getHighlights(token, PATH),
    canManage ? getIngestSource(token, PATH) : Promise.resolve(null),
  ]);
  const scoped = playback.session_id
    ? highlights.filter((h) => h.stream_session_id === playback.session_id)
    : highlights;

  const problems =
    source?.slots.flatMap((slot, index) => {
      const lines = [slot.channel_error, slot.chat_error].filter(Boolean);
      return lines.map((line) => `Live ${index + 1} : ${line}`);
    }) ?? [];

  return (
    <div className="space-y-6">
      {problems.length > 0 ? (
        <p role="alert" className="rounded-2xl border border-danger-500/30 bg-danger-500/10 px-4 py-3 text-sm text-danger-400">
          {problems.join(" ")} Corrigez le nom de chaîne ci-dessous.
        </p>
      ) : null}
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
            Le nom de chaîne sert au chat. La vidéo vient d&apos;OBS ou de streamlink.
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
