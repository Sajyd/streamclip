"use client";

import { useEffect, useRef } from "react";

import { fetchLivePlayback } from "@/lib/live-poll";

/**
 * When a Streamlink URL is configured, keep asking the API to boot the spot.
 * The box itself pings the platform and only marks the session live when the
 * stream is online — same dashboard preview path as RTMP.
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
        if (
          playback.status === "live" ||
          playback.status === "reconnecting" ||
          playback.status === "starting"
        ) {
          return;
        }
        await fetch("/api/live/resolve", {
          method: "POST",
          cache: "no-store",
          credentials: "same-origin",
          signal: controller.signal,
        });
      } catch {
        // Transient — next tick retries.
      } finally {
        inFlight.current = false;
      }
    };

    void kick();
    const timer = window.setInterval(() => void kick(), 12_000);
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
