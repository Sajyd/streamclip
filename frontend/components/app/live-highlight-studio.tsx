"use client";

import { useEffect, useState } from "react";

import { HighlightPlayer } from "@/components/app/highlight-player";
import { HighlightStyleControls } from "@/components/app/highlight-style-controls";
import { Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import {
  DEFAULT_HIGHLIGHT_STYLE,
  loadDefaultHighlightStyle,
  saveDefaultHighlightStyle,
} from "@/lib/highlight-style";
import type { Highlight, HighlightStyle } from "@/types/api";

type Props = {
  liveId: string;
  highlights: Highlight[];
  mediaUrlAction: (id: string) => Promise<{ url?: string; error?: string }>;
  showWatermark?: boolean;
  timeZone?: string;
};

export function LiveHighlightStudio({
  liveId,
  highlights,
  mediaUrlAction,
  showWatermark = false,
  timeZone = "UTC",
}: Props) {
  const [defaultStyle, setDefaultStyle] = useState<HighlightStyle>(DEFAULT_HIGHLIGHT_STYLE);

  useEffect(() => {
    setDefaultStyle(loadDefaultHighlightStyle(liveId));
  }, [liveId]);

  function updateDefaultStyle(next: HighlightStyle) {
    setDefaultStyle(next);
    saveDefaultHighlightStyle(next, liveId);
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardTitle>Style par défaut</CardTitle>
        <CardDescription className="mt-2">
          Appliqué aux nouveaux highlights de ce live. Chaque highlight peut ensuite être
          personnalisé individuellement depuis sa page.
        </CardDescription>
        <div className="mt-5">
          <HighlightStyleControls value={defaultStyle} onChange={updateDefaultStyle} />
        </div>
      </Card>

      {highlights.length === 0 ? (
        <Card>
          <CardTitle>Aucun highlight pour ce live</CardTitle>
          <CardDescription className="mt-2">
            Les moments détectés pendant la diffusion apparaîtront ici.
          </CardDescription>
        </Card>
      ) : (
        <div className="grid gap-6 lg:grid-cols-2">
          {highlights.map((h) => (
            <HighlightPlayer
              key={h.id}
              highlight={h}
              mediaUrlAction={mediaUrlAction}
              showWatermark={showWatermark}
              timeZone={timeZone}
              liveId={liveId}
              styleControl={false}
              showLiveLink={false}
            />
          ))}
        </div>
      )}
    </div>
  );
}
