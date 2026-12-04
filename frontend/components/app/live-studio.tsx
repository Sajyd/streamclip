"use client";

import { useState } from "react";

import { IngestSourceForm } from "@/components/app/ingest-credentials";
import { LiveMonitor } from "@/components/app/live-monitor";
import { Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import type { Highlight, IngestSource, LivePlayback } from "@/types/api";

/** Live page: tabbed source form + preview scoped to the selected live. */
export function LiveStudio({
  source,
  playback,
  highlights,
  timeZone,
}: {
  source: IngestSource | null;
  playback: LivePlayback;
  highlights: Highlight[];
  timeZone: string;
}) {
  const [activeSlot, setActiveSlot] = useState(0);
  const multi = Boolean(source && (source.max_slots || 1) > 1);

  return (
    <div className="space-y-6">
      <LiveMonitor
        initialPlayback={playback}
        initialHighlights={highlights}
        hlsBase="/live/stream"
        pollHighlights
        timeZone={timeZone}
        slot={multi ? activeSlot : null}
      />
      {source ? (
        <Card>
          <CardTitle>Réglages du live</CardTitle>
          <CardDescription>
            Collez l&apos;URL complète du live (ex. https://www.twitch.tv/…) — la plateforme
            est détectée automatiquement. On tire la vidéo depuis l&apos;URL ; RTMP reste optionnel.
            {multi
              ? ` Ajoutez jusqu’à ${source.max_slots} lives avec + — chacun a son instance.`
              : null}
          </CardDescription>
          <div className="mt-5">
            <IngestSourceForm
              source={source}
              activeSlot={activeSlot}
              onActiveSlotChange={setActiveSlot}
            />
          </div>
        </Card>
      ) : null}
    </div>
  );
}
