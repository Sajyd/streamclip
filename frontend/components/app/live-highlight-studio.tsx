"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import {
  getHighlightDefaultStyleAction,
  saveHighlightDefaultStyleAction,
} from "@/app/actions/highlights";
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
  const saveTimer = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const remote = await getHighlightDefaultStyleAction();
      if (cancelled) return;
      if (remote?.saved) {
        saveDefaultHighlightStyle(remote.style, liveId);
        setDefaultStyle(remote.style);
        return;
      }
      const local = loadDefaultHighlightStyle(liveId);
      setDefaultStyle(local);
      if (JSON.stringify(local) !== JSON.stringify(DEFAULT_HIGHLIGHT_STYLE)) {
        await saveHighlightDefaultStyleAction(local);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [liveId]);

  function updateDefaultStyle(next: HighlightStyle) {
    setDefaultStyle(next);
    saveDefaultHighlightStyle(next, liveId);
    if (saveTimer.current != null) window.clearTimeout(saveTimer.current);
    saveTimer.current = window.setTimeout(() => {
      void saveHighlightDefaultStyleAction(next);
    }, 400);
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