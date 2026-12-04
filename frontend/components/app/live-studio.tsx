"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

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
  const t = useTranslations("liveUi");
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
          <CardTitle>{t("liveSettingsTitle")}</CardTitle>
          <CardDescription>
            {t("liveSettingsDesc")}
            {multi ? t("liveSettingsMulti", { max: source.max_slots }) : null}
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