"use client";

import { useEffect, useRef } from "react";

import { fetchLivePlayback } from "@/lib/live-poll";

/**
 * While a Streamlink URL is saved, periodically ask the API to ping the
 * platform (no EC2). The API starts the spot only when the live is on, and
 * stops it when the stream ends. Paste-time sync remains on the URL form.
 */
export function WatchStarter({ enabled }: { enabled: boolean }) {
  const inFlight = useRef(false);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    const controller = new AbortController();

    const kick = async () => {
      if (document.visibilityState === "hidden" || inFlight.current) return;
      inFlight.current = true;
      try {
        const playback = await fetchLivePlayback(controller.signal);
        if (cancelled) return;
        // Still sync when live so an ended stream can be stopped from the tab.
        await fetch("/api/live/watch-sync", {
          method: "POST",
          cache: "no-store",
          credentials: "same-origin",
          signal: controller.signal,
        });
        if (
          playback.status === "live" ||
          playback.status === "reconnecting" ||
          playback.status === "starting"
        ) {
          return;
        }
      } catch {
        // Transient — next tick retries.
      } finally {
        inFlight.current = false;
      }
    };

    void kick();
    // Local tab assist; the server cron covers users who closed the dashboard.
    const timer = window.setInterval(() => void kick(), 60_000);
    const onVis = () => {
      if (document.visibilityState === "visible") void kick();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      cancelled = true;
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [enabled]);

  return null;
}
