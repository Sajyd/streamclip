"use client";

import Hls from "hls.js";
import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { Badge } from "@/components/ui/primitives";
import { toast } from "@/components/ui/toast";
import { cx } from "@/lib/format";

type Props = {
  /** Same-origin playlist, e.g. `/live/stream/index.m3u8`. */
  src: string | null;
  status: string;
  message?: string;
  className?: string;
  /** Stretch to fill the grid cell (dashboard). */
  fill?: boolean;
};

export function LivePlayer({ src, status, message, className, fill = false }: Props) {
  const t = useTranslations("liveUi");
  const videoRef = useRef<HTMLVideoElement>(null);
  const hlsRef = useRef<Hls | null>(null);
  const [playing, setPlaying] = useState(false);
  const [needsGesture, setNeedsGesture] = useState(false);
  const [loading, setLoading] = useState(false);
  const [buffering, setBuffering] = useState(false);

  useEffect(() => {
    const video = videoRef.current;
    if (!video || !src) {
      setPlaying(false);
      setNeedsGesture(false);
      setLoading(false);
      hlsRef.current?.destroy();
      hlsRef.current = null;
      return;
    }

    setNeedsGesture(false);
    setLoading(true);
    setBuffering(false);
    let cancelled = false;
    let hls: Hls | null = null;
    let retryTimer = 0;
    let attempt = 0;
    let netTries = 0;
    let mediaTries = 0;
    let handling = false;

    const onWaiting = () => {
      if (!cancelled) setBuffering(true);
    };
    const onPlaying = () => {
      if (!cancelled) {
        setBuffering(false);
        setPlaying(true);
        setLoading(false);
      }
    };
    video.addEventListener("waiting", onWaiting);
    video.addEventListener("playing", onPlaying);
    video.addEventListener("stalled", onWaiting);

    const tryPlay = async () => {
      if (!video || cancelled) return;
      try {
        video.muted = true;
        video.defaultMuted = true;
        await video.play();
        if (!cancelled) {
          setPlaying(true);
          setNeedsGesture(false);
          setLoading(false);
          setBuffering(false);
        }
      } catch {
        if (!cancelled) {
          setNeedsGesture(true);
          setPlaying(false);
          setLoading(false);
          setBuffering(false);
        }
      }
    };

    const scheduleRetry = () => {
      attempt += 1;
      const delay = Math.min(5000, 800 * 2 ** Math.min(attempt, 3));
      window.clearTimeout(retryTimer);
      retryTimer = window.setTimeout(() => {
        if (!cancelled) attach();
      }, delay);
    };

    let clearNative = () => {};

    const attach = () => {
      if (!video || cancelled) return;
      clearNative();
      hls?.destroy();
      hls = null;
      hlsRef.current = null;
      video.removeAttribute("src");
      setLoading(true);

      if (video.canPlayType("application/vnd.apple.mpegurl")) {
        const onReady = () => void tryPlay();
        const onError = () => scheduleRetry();
        video.addEventListener("loadedmetadata", onReady);
        video.addEventListener("error", onError);
        clearNative = () => {
          video.removeEventListener("loadedmetadata", onReady);
          video.removeEventListener("error", onError);
        };
        video.src = src;
        return;
      }
      if (!Hls.isSupported()) {
        if (!cancelled) {
          toast(t("playbackUnsupported"), "error");
          setPlaying(false);
          setLoading(false);
        }
        return;
      }
      netTries = 0;
      mediaTries = 0;
      hls = new Hls({
        // Demux off the main thread (CSP allows blob workers).
        enableWorker: true,
        capLevelToPlayerSize: true,
        // A deeper buffer and long fragment retries: a slow link waits for the
        // segment instead of skipping ahead (frozen picture, then a time jump).
        // backBufferLength must stay finite — the default is Infinity, so a
        // long live keeps every segment and the tab runs out of memory.
        lowLatencyMode: false,
        liveDurationInfinity: true,
        liveSyncDurationCount: 3,
        liveMaxLatencyDurationCount: 12,
        maxBufferLength: 16,
        maxMaxBufferLength: 28,
        backBufferLength: 20,
        maxBufferHole: 0.5,
        manifestLoadingMaxRetry: 12,
        manifestLoadingRetryDelay: 1000,
        manifestLoadingMaxRetryTimeout: 64000,
        levelLoadingMaxRetry: 12,
        levelLoadingRetryDelay: 1000,
        fragLoadingMaxRetry: 16,
        fragLoadingRetryDelay: 1000,
        fragLoadingMaxRetryTimeout: 90000,
        fragLoadingTimeOut: 30000,
        startFragPrefetch: true,
        xhrSetup: (xhr) => {
          xhr.withCredentials = true;
        },
      });
      hlsRef.current = hls;
      hls.loadSource(src);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        attempt = 0;
        netTries = 0;
        mediaTries = 0;
        void tryPlay();
      });
      hls.on(Hls.Events.ERROR, (_event, data) => {
        if (!data.fatal || cancelled || handling) return;
        const current = hls;
        if (!current) return;
        // A publisher drop resets the live edge. Jump back before tearing
        // the player down; keep retrying for as long as the preview URL exists.
        if (data.type === Hls.ErrorTypes.NETWORK_ERROR && netTries < 4) {
          handling = true;
          netTries += 1;
          window.clearTimeout(retryTimer);
          retryTimer = window.setTimeout(() => {
            handling = false;
            if (!cancelled && hls === current) current.startLoad(-1);
          }, 1000);
          return;
        }
        if (data.type === Hls.ErrorTypes.MEDIA_ERROR && mediaTries < 2) {
          handling = true;
          mediaTries += 1;
          try {
            current.recoverMediaError();
          } catch {
            handling = false;
            current.destroy();
            hls = null;
            hlsRef.current = null;
            scheduleRetry();
            return;
          }
          handling = false;
          return;
        }
        handling = true;
        current.destroy();
        hls = null;
        hlsRef.current = null;
        handling = false;
        scheduleRetry();
      });
    };

    attach();

    const onVis = () => {
      if (cancelled) return;
      const current = hlsRef.current;
      if (document.visibilityState === "hidden") {
        video.pause();
        current?.stopLoad();
        return;
      }
      current?.startLoad(-1);
      void tryPlay();
    };
    document.addEventListener("visibilitychange", onVis);

    return () => {
      cancelled = true;
      document.removeEventListener("visibilitychange", onVis);
      window.clearTimeout(retryTimer);
      video.removeEventListener("waiting", onWaiting);
      video.removeEventListener("playing", onPlaying);
      video.removeEventListener("stalled", onWaiting);
      clearNative();
      hls?.destroy();
      hlsRef.current = null;
      video.removeAttribute("src");
      video.load();
    };
  }, [src, t]);

  async function startPlayback() {
    const video = videoRef.current;
    if (!video) return;
    // If HLS never attached (src arrived late), remount is handled by effect.
    try {
      video.muted = true;
      video.defaultMuted = true;
      await video.play();
      setPlaying(true);
      setNeedsGesture(false);
      setLoading(false);
    } catch {
      setNeedsGesture(true);
    }
  }

  const isLive = status === "live";
  const reconnecting = status === "reconnecting";
  const canPreview = isLive || reconnecting || status === "starting";
  const showOverlay =
    !canPreview || needsGesture || (loading && !playing) || (buffering && playing && canPreview);

  return (
    <div
      className={cx(
        "relative isolate z-0 overflow-hidden rounded-2xl border border-white/10 bg-ink-950 [contain:paint]",
        fill ? "min-h-[16rem]" : null,
        className,
      )}
    >
      <div className="relative aspect-video bg-black">
        <video
          ref={videoRef}
          className="absolute inset-0 size-full object-contain"
          controls
          playsInline
          muted
          autoPlay
          preload="auto"
        />
        <div className="pointer-events-none absolute top-3 left-3 z-10 flex items-center gap-2">
          {isLive ? (
            <Badge tone="danger">
              <span className="mr-1.5 inline-block size-1.5 animate-pulse rounded-full bg-danger-400" />
              {t("badgeLive")}
            </Badge>
          ) : reconnecting ? (
            <Badge tone="warn">{t("badgeReconnecting")}</Badge>
          ) : status === "starting" ? (
            <Badge tone="warn">{t("badgeStarting")}</Badge>
          ) : (
            <Badge tone="neutral">{t("badgeOffline")}</Badge>
          )}
        </div>
        {showOverlay ? (
          <div className="pointer-events-none absolute inset-0 z-20 flex flex-col items-center justify-center gap-3 bg-ink-950/75 px-6 text-center">
            {needsGesture && canPreview ? (
              <button
                type="button"
                className="pointer-events-auto flex flex-col items-center gap-3"
                onClick={() => void startPlayback()}
              >
                <span className="flex size-14 items-center justify-center rounded-full bg-white/15 text-2xl text-white">
                  ▶
                </span>
                <p className="text-sm text-ink-200">{t("tapToPlay")}</p>
              </button>
            ) : (
              <p className="text-sm text-ink-300">
                {buffering && playing && canPreview
                  ? t("loading")
                  : loading && canPreview
                    ? t("connectingPreview")
                    : message ||
                      (canPreview ? t("connectingPreview") : t("waitingBroadcast"))}
              </p>
            )}
          </div>
        ) : null}
      </div>
    </div>
  );
}
