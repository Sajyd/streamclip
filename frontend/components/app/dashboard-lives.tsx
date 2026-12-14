"use client";

import { useState, type ReactNode } from "react";

import { DashboardLiveUrl } from "@/components/app/dashboard-live-url";
import { LiveDetector } from "@/components/app/live-detector";
import { LiveMonitor } from "@/components/app/live-monitor";
import { WatchStarter } from "@/components/app/watch-starter";
import type { IngestSource, LivePlayback, StreamSession } from "@/types/api";

/** Dashboard live strip + slot-scoped player; siblings (quota, etc.) stay outside. */
export function DashboardLives({
  source,
  sessions,
  playback,
  autoPublish,
  children,
}: {
  source: IngestSource | null;
  sessions: StreamSession[];
  playback: LivePlayback;
  /** Connected publish targets for the active live. Null hides the control. */
  autoPublish?: { available: boolean; connected: string[] } | null;
  /** Grid siblings rendered next to the live player (quota, notifications…). */
  children?: ReactNode;
}) {
  const [activeSlot, setActiveSlot] = useState(0);
  const watchEnabled = Boolean(
    source?.slots.some((slot) => slot.mode === "watch" && (slot.channel || slot.stream_url)),
  );
  const multi = Boolean(source && (source.max_slots || 1) > 1);

  return (
    <>
      <div className="space-y-4">
        {source ? (
          <DashboardLiveUrl
            source={source}
            activeSlot={activeSlot}
            onActiveSlotChange={setActiveSlot}
            autoPublish={autoPublish}
          />
        ) : null}
        {watchEnabled ? <WatchStarter enabled /> : null}
        <LiveDetector
          sessions={sessions}
          persistDetection={false}
          slot={multi ? activeSlot : null}
        />
      </div>

      <div className="grid items-stretch gap-5 lg:grid-cols-2">
        <LiveMonitor
          initialPlayback={playback}
          hlsBase="/live/stream"
          playerOnly
          slot={multi ? activeSlot : null}
        />
        {children}
      </div>
    </>
  );
}
