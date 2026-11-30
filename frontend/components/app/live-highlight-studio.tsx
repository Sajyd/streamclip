"use client";

import { useEffect, useState } from "react";

import { HighlightPlayer } from "@/components/app/highlight-player";
import { HighlightStyleControls } from "@/components/app/highlight-style-controls";
import { Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import {
  DEFAULT_HIGHLIGHT_STYLE,
  loadHighlightStyle,
  saveHighlightStyle,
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
  const [style, setStyle] = useState<HighlightStyle>(DEFAULT_HIGHLIGHT_STYLE);

  useEffect(() => {
    setStyle(loadHighlightStyle(liveId));
  }, [liveId]);

  function updateStyle(next: HighlightStyle) {
    setStyle(next);
    saveHighlightStyle(next, liveId);
  }

  return (
    <div className="space-y-6">
      <Card>
        <CardTitle>Style d’export</CardTitle>
        <CardDescription className="mt-2">
          Ces réglages s’appliquent à l’aperçu et à l’export des highlights de ce live :
          police, couleurs, animation, position des sous-titres, cadrage et échelle.
        </CardDescription>
        <div className="mt-5">
          <HighlightStyleControls value={style} onChange={updateStyle} />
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
              initialStyle={style}
              styleControl={false}
              showLiveLink={false}
            />
          ))}
        </div>
      )}
    </div>
  );
}
