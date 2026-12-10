"use client";

import { Player, type PlayerRef } from "@remotion/player";
import { useEffect, useRef, useState } from "react";
import { prefetch } from "remotion";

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
  const [mediaSrc, setMediaSrc] = useState<string | null>(null);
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

  // One download of the segment. The muted videos and the audio tag both play this copy.
  useEffect(() => {
    let cancelled = false;
    setMediaSrc(null);
    const loaded = prefetch(src, { method: "blob-url", contentType: "video/mp4", logLevel: "warn" });
    void loaded.waitUntilDone().then(
      (url) => {
        if (!cancelled) setMediaSrc(url);
      },
      () => {
        if (!cancelled) setMediaSrc(src);
      },
    );
    return () => {
      cancelled = true;
      loaded.free();
    };
  }, [src]);

  if (!mediaSrc) {
    return <div className="aspect-[9/16] w-full bg-ink-950" />;
  }

  return (
    <Player
      ref={playerRef}
      component={ViralHighlight}
      inputProps={{
        src: mediaSrc,
        relativeStartMs: highlight.relative_start_ms,
        relativeEndMs: playableEndMs,
        words: highlight.words,
        camera: highlight.camera,
        title: highlight.title,
        layoutMode: highlight.layout_mode ?? (highlight.camera.detected ? "dual" : "full"),
        showWatermark,
        blurBackdrop: true,
        ...styleToPlayerProps(style),
      }}
      durationInFrames={durationInFrames}
      compositionWidth={COMPOSITION.width}
      compositionHeight={COMPOSITION.height}
      fps={COMPOSITION.fps}
      style={{ width: "100%" }}
      controls
      clickToPlay
      loop
      // A dedicated <audio> for the clip. The shared tags start on a silent clip.
      numberOfSharedAudioTags={0}
      acknowledgeRemotionLicense
    />
  );
}
