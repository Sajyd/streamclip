"use client";

import { useEffect, useState } from "react";
import { useTranslations } from "next-intl";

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
  const t = useTranslations("liveUi");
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
        <CardTitle>{t("defaultStyleTitle")}</CardTitle>
        <CardDescription className="mt-2">{t("defaultStyleDesc")}</CardDescription>
        <div className="mt-5">
          <HighlightStyleControls value={defaultStyle} onChange={updateDefaultStyle} />
        </div>
      </Card>

      {highlights.length === 0 ? (
        <Card>
          <CardTitle>{t("noHighlightsLiveTitle")}</CardTitle>
          <CardDescription className="mt-2">{t("noHighlightsLiveDesc")}</CardDescription>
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