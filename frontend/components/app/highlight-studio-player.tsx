"use client";

import { Player, type PlayerRef } from "@remotion/player";
import { useEffect, useRef } from "react";

import { styleToPlayerProps } from "@/lib/highlight-style";
import { COMPOSITION, ViralHighlight } from "@/remotion/ViralHighlight";
import type { Highlight, HighlightStyle } from "@/types/api";

type Props = {
  highlight: Highlight;
  src: string;
  playableEndMs: number;
  showWatermark: boolean;
  style: HighlightStyle;
};

/** One interactive composition. Lists never mount this — it decodes the clip. */
export function HighlightStudioPlayer({
  highlight,
  src,
  playableEndMs,
  showWatermark,
  style,
}: Props) {
  const playerRef = useRef<PlayerRef>(null);
  const durationInFrames = Math.max(
    1,
    Math.round(
      (Math.max(1000, playableEndMs - highlight.relative_start_ms) / 1000) * COMPOSITION.fps,
    ),
  );

  useEffect(() => {
    const onVis = () => {
      if (document.visibilityState === "hidden") playerRef.current?.pause();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, []);

  return (
    <Player
      ref={playerRef}
      component={ViralHighlight}
      inputProps={{
        src,
        relativeStartMs: highlight.relative_start_ms,
        relativeEndMs: playableEndMs,
        words: highlight.words,
        camera: highlight.camera,
        title: highlight.title,
        layoutMode: highlight.layout_mode ?? (highlight.camera.detected ? "dual" : "full"),
        showWatermark,
        // Keep the decorative blur on the rendered file, not in the tab.
        blurBackdrop: false,
        ...styleToPlayerProps(style),
      }}
      durationInFrames={durationInFrames}
      compositionWidth={COMPOSITION.width}
      compositionHeight={COMPOSITION.height}
      fps={COMPOSITION.fps}
      style={{ width: "min(100%, calc(min(560px, 75svh) * 9 / 16))", aspectRatio: "9 / 16" }}
      controls
      clickToPlay
      loop
      acknowledgeRemotionLicense
    />
  );
}
