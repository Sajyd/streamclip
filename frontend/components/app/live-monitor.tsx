"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { LivePlayer } from "@/components/app/live-player";
import { Badge, Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { cx, formatDateTime } from "@/lib/format";
import { fetchLiveHighlights, fetchLivePlayback, playbackSnapshot, sessionSlot } from "@/lib/live-poll";
import type { Highlight, LivePlayback } from "@/types/api";

type Toast = { id: string; title: string; score: number };

type Props = {
  initialPlayback: LivePlayback;
  initialHighlights?: Highlight[];
  hlsBase: string;
  /** When true, also poll highlights for the active session. */
  pollHighlights?: boolean;
  timeZone?: string;
  /** Player only — for dashboard grid cards. */
  playerOnly?: boolean;
  showList?: boolean;
  className?: string;
  /** Scope preview to one simultaneous live (plan multi-slot). */
  slot?: number | null;
  /** Highlights and the gallery link stay on this broadcast. */
  highlightSessionId?: string | null;
  /** While true, an on-air session replaces highlightSessionId. */
  followLive?: boolean;
  onLiveSession?: (sessionId: string | null) => void;
};

export function LiveMonitor({
  initialPlayback,
  initialHighlights = [],
  hlsBase,
  pollHighlights = false,
  timeZone = "UTC",
  playerOnly = false,
  showList = true,
  className,
  slot = null,
  highlightSessionId = null,
  followLive = false,
  onLiveSession,
}: Props) {
  const t = useTranslations("liveUi");
  const [playback, setPlayback] = useState(initialPlayback);
  const [highlights, setHighlights] = useState(initialHighlights);
  const [displaySessionId, setDisplaySessionId] = useState<string | null>(highlightSessionId);
  const [toast, setToast] = useState<Toast | null>(null);
  const knownIds = useRef(new Set(initialHighlights.map((h) => h.id)));
  const primed = useRef(true);
  const hydrated = useRef(false);
  const seenScope = useRef<string | null | undefined>(undefined);
  const displayRef = useRef<string | null>(highlightSessionId);

  useEffect(() => {
    if (typeof slot === "number" && sessionSlot(initialPlayback.title) !== slot) {
      setPlayback({
        ...initialPlayback,
        status: "offline",
        session_id: null,
        title: null,
        preview_available: false,
        message: "",
      });
      return;
    }
    setPlayback(initialPlayback);
  }, [initialPlayback, slot]);

  useEffect(() => {
    if (hydrated.current) return;
    hydrated.current = true;
    setHighlights(initialHighlights);
    knownIds.current = new Set(initialHighlights.map((h) => h.id));
    primed.current = true;
  }, [initialHighlights]);

  useEffect(() => {
    if (seenScope.current === undefined) {
      seenScope.current = highlightSessionId;
      setDisplaySessionId(highlightSessionId);
      return;
    }
    if (seenScope.current === highlightSessionId) return;
    seenScope.current = highlightSessionId;
    if (displayRef.current === highlightSessionId) return;
    displayRef.current = highlightSessionId;
    setDisplaySessionId(highlightSessionId);
    knownIds.current = new Set();
    primed.current = false;
    setHighlights([]);
  }, [highlightSessionId]);

  useEffect(() => {
    let cancelled = false;
    let running = false;
    const controller = new AbortController();
    const tick = async () => {
      if (document.visibilityState === "hidden" || running) return;
      running = true;
      try {
        const next = await fetchLivePlayback(controller.signal, slot);
        if (cancelled) return;
        setPlayback((prev) =>
          playbackSnapshot(prev) === playbackSnapshot(next) ? prev : next,
        );
        if (!pollHighlights || playerOnly) return;
        const onAir =
          Boolean(next.session_id) &&
          (slot == null || sessionSlot(next.title) === slot);
        const scopeId = followLive && onAir ? next.session_id : highlightSessionId;
        displayRef.current = scopeId;
        setDisplaySessionId(scopeId);
        if (followLive && onAir && next.session_id) {
          onLiveSession?.(next.session_id);
        }
        const list = scopeId ? await fetchLiveHighlights(scopeId, controller.signal) : [];
        if (cancelled) return;
        setHighlights((prev) => {
          if (
            prev.length === list.length &&
            prev.every(
              (item, index) =>
                item.id === list[index]?.id &&
                item.title === list[index]?.title &&
                item.score === list[index]?.score,
            )
          ) {
            return prev;
          }
          return list;
        });
        if (!primed.current) {
          for (const item of list) knownIds.current.add(item.id);
          primed.current = true;
          return;
        }
        for (const item of list) {
          if (knownIds.current.has(item.id)) continue;
          knownIds.current.add(item.id);
          setToast({ id: item.id, title: item.title, score: item.score });
          window.setTimeout(() => {
            setToast((current) => (current?.id === item.id ? null : current));
          }, 6000);
          break;
        }
      } catch {
        // Keep last known state on transient failures.
      } finally {
        running = false;
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), 4000);
    const onVis = () => {
      if (document.visibilityState === "visible") void tick();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      cancelled = true;
      controller.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [pollHighlights, playerOnly, slot, highlightSessionId, followLive, onLiveSession]);

  // Prefer media playlist; master (index) also works once rewritten by the proxy.
  const src =
    playback.preview_available &&
    (playback.status === "live" ||
      playback.status === "starting" ||
      playback.status === "reconnecting")
      ? `${hlsBase}/index.m3u8`
      : null;

  const sessionHighlights = displaySessionId
    ? highlights.filter((h) => h.stream_session_id === displaySessionId)
    : [];

  const friendlyMessage =
    playback.status === "live"
      ? t("statusLive")
      : playback.status === "reconnecting"
        ? t("statusReconnecting")
        : playback.status === "starting"
          ? t("statusStarting")
          : t("statusOffline");

  if (playerOnly) {
    return (
      <LivePlayer
        className={className}
        fill
        src={src}
        status={playback.status}
        message={friendlyMessage}
      />
    );
  }

  return (
    <div
      className={cx(
        "relative space-y-5 lg:grid lg:grid-cols-[1.4fr_1fr] lg:gap-5 lg:space-y-0",
        className,
      )}
    >
      {toast ? (
        <a
          href={`/highlights/${toast.id}`}
          role="status"
          className="fixed right-4 bottom-4 z-50 max-w-sm rounded-2xl border border-brand-500/40 bg-ink-900/95 px-4 py-3 shadow-xl backdrop-blur transition hover:border-brand-400"
        >
          <p className="text-xs font-medium tracking-[0.14em] text-brand-300 uppercase">
            {t("momentDetected")}
          </p>
          <p className="mt-1 text-sm font-medium text-white">{toast.title}</p>
          <p className="mt-0.5 text-xs text-ink-400">
            {t("openHighlight", { score: Math.round(toast.score * 100) })}
          </p>
        </a>
      ) : null}

      <div className="space-y-3">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">
            {t("liveEyebrow")}
          </p>
          <CardTitle className="mt-2">{t("previewTitle")}</CardTitle>
          <CardDescription>{t("previewDesc")}</CardDescription>
        </div>
        <LivePlayer src={src} status={playback.status} message={friendlyMessage} />
        {displaySessionId ? (
          <p className="text-xs text-ink-500">
            <a
              href={`/live/${displaySessionId}`}
              className="text-brand-300 hover:text-brand-200"
            >
              {t("openLivePage")}
            </a>
          </p>
        ) : null}
      </div>

      {showList ? (
        <Card>
          <div className="flex items-center justify-between gap-3">
            <div>
              <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">
                {t("highlightsEyebrow")}
              </p>
              <CardTitle className="mt-1.5 text-base">
                {t("momentsTitle")}
                {sessionHighlights.length > 0 ? ` (${sessionHighlights.length})` : ""}
              </CardTitle>
            </div>
            {playback.status === "live" ? <Badge tone="ok">{t("realtime")}</Badge> : null}
          </div>
          {sessionHighlights.length === 0 ? (
            <p className="mt-4 text-sm text-ink-400">
              {displaySessionId ? t("momentsEmptyForLive") : t("momentsEmpty")}
            </p>
          ) : (
            <ul className="mt-4 max-h-80 space-y-2 overflow-y-auto">
              {sessionHighlights.map((h) => (
                <li key={h.id}>
                  <a
                    href={`/highlights/${h.id}`}
                    className="block rounded-xl border border-white/5 bg-ink-950/50 px-3 py-2.5 transition hover:border-brand-500/40 hover:bg-ink-900/80"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="text-sm font-medium text-white">{h.title}</p>
                      <Badge tone="brand">{t("score", { value: Math.round(h.score * 100) })}</Badge>
                    </div>
                    <p className="mt-1 text-xs text-ink-500">
                      {Math.round(h.start_ms / 1000)}s → {Math.round(h.end_ms / 1000)}s ·{" "}
                      {formatDateTime(h.created_at, timeZone)}
                    </p>
                  </a>
                </li>
              ))}
            </ul>
          )}
          <p className="mt-4 text-xs text-ink-500">
            <a
              href={displaySessionId ? `/highlights?live=${displaySessionId}` : "/highlights"}
              className="text-brand-300 hover:text-brand-200"
            >
              {t("openGallery")}
            </a>
          </p>
        </Card>
      ) : null}
    </div>
  );
}
