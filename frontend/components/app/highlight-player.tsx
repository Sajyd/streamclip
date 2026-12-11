"use client";

import dynamic from "next/dynamic";
import { useActionState, useEffect, useRef, useState, type CSSProperties } from "react";
import { useTranslations } from "next-intl";

import {
  renderHighlightAction,
  saveHighlightDefaultStyleAction,
} from "@/app/actions/highlights";
import { HighlightStyleControls } from "@/components/app/highlight-style-controls";
import { idleState, type FormState } from "@/lib/form-state";
import {
  DEFAULT_HIGHLIGHT_STYLE,
  HIGHLIGHT_DEFAULT_STYLE_EVENT,
  loadHighlightStyle,
  saveDefaultHighlightStyle,
  saveHighlightStyle,
} from "@/lib/highlight-style";
import { cx } from "@/lib/format";
import { fetchHighlight } from "@/lib/highlights-poll";
import { cameraFrame } from "@/remotion/ViralHighlight";
import type { Highlight, HighlightStyle } from "@/types/api";
import { buttonClasses } from "@/components/ui/button";
import { Badge, Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { toast, useActionToast } from "@/components/ui/toast";
import { formatDateTime } from "@/lib/format";

const HighlightStudioPlayer = dynamic(
  () =>
    import("@/components/app/highlight-studio-player").then((mod) => mod.HighlightStudioPlayer),
  {
    ssr: false,
    loading: () => <div className="aspect-[9/16] w-full bg-ink-950" />,
  },
);

function isRenderingStatus(status: string | null | undefined): boolean {
  return status === "queued" || status === "rendering";
}

type Reaction = "like" | "dislike" | null;

function ThumbIcon({ down = false }: { down?: boolean }) {
  return (
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      className={cx("h-4 w-4", down && "rotate-180")}
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      <path d="M7 11v9" />
      <path d="M7 11h-2.2A1.8 1.8 0 0 0 3 12.8v5.4A1.8 1.8 0 0 0 4.8 20H7" />
      <path d="M7 20h8.2a2 2 0 0 0 1.94-1.52l1.7-6.4A1.6 1.6 0 0 0 17.3 10H14V6.4A2.4 2.4 0 0 0 11.6 4h-.2L7 11" />
    </svg>
  );
}

function previewScale(scale: number): number {
  return Math.max(0.6, Math.min(1.8, scale));
}

/** Same crop as the export, sized against the pane instead of the 1080×1920 frame. */
function previewGameplayStyle(style: HighlightStyle): CSSProperties {
  const scale = previewScale(style.gameplay_scale);
  const shift = `translate(calc(-50% + ${style.gameplay_offset_x}%), calc(-50% + ${style.gameplay_offset_y}%))`;
  if (style.gameplay_fit === "width") {
    return {
      position: "absolute",
      left: "50%",
      top: "50%",
      width: `${100 * scale}%`,
      height: "auto",
      aspectRatio: "16 / 9",
      transform: shift,
      maxWidth: "none",
    };
  }
  return {
    position: "absolute",
    left: "50%",
    top: "50%",
    height: `${100 * scale}%`,
    width: "auto",
    aspectRatio: "16 / 9",
    transform: shift,
    maxWidth: "none",
  };
}

function previewCoverStyle(style: HighlightStyle): CSSProperties {
  const scale = previewScale(style.gameplay_scale);
  return {
    position: "absolute",
    left: "50%",
    top: "50%",
    height: `${100 * scale}%`,
    width: "auto",
    aspectRatio: "16 / 9",
    transform: `translate(calc(-50% + ${style.gameplay_offset_x}%), calc(-50% + ${style.gameplay_offset_y}%))`,
    maxWidth: "none",
  };
}

function StillVideo({
  src,
  startMs,
  style,
}: {
  src: string;
  startMs: number;
  style: CSSProperties;
}) {
  return (
    <video
      src={src}
      muted
      playsInline
      preload="auto"
      style={style}
      onLoadedData={(event) => {
        const start = Math.max(0, startMs) / 1000;
        if (start <= 0.001) return;
        try {
          event.currentTarget.currentTime = start;
        } catch {
          /* Stay on the first decoded frame. */
        }
      }}
    />
  );
}

/** Still of the export layout, only while the card is near the viewport. */
function GalleryPreview({
  highlight,
  style,
  mediaAvailable,
  mediaUrlAction,
  soonLabel,
}: {
  highlight: Highlight;
  style: HighlightStyle;
  mediaAvailable: boolean;
  mediaUrlAction: (id: string) => Promise<{ url?: string; error?: string }>;
  soonLabel: string;
}) {
  const frameRef = useRef<HTMLDivElement>(null);
  const actionRef = useRef(mediaUrlAction);
  const [near, setNear] = useState(false);
  const [src, setSrc] = useState<string | null>(null);
  actionRef.current = mediaUrlAction;

  useEffect(() => {
    const node = frameRef.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      ([entry]) => setNear(Boolean(entry?.isIntersecting)),
      { rootMargin: "160px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!near || !mediaAvailable || src) return;
    let cancelled = false;
    void actionRef.current(highlight.id).then((result) => {
      if (!cancelled && result.url) setSrc(result.url);
    });
    return () => {
      cancelled = true;
    };
  }, [near, mediaAvailable, src, highlight.id]);

  const layout = highlight.layout_mode ?? (highlight.camera.detected ? "dual" : "full");
  const startMs = highlight.relative_start_ms;
  const camera = {
    detected: highlight.camera.detected,
    x: highlight.camera.x,
    y: highlight.camera.y,
  };

  return (
    <div
      ref={frameRef}
      className="aspect-[9/16] w-full overflow-hidden bg-[#010014]"
    >
      {near && src && layout === "dual" ? (
        <div className="flex h-full w-full flex-col gap-[0.4%] p-[0.4%]">
          <div className="relative min-h-0 flex-[1.15] overflow-hidden rounded-[2%]">
            <StillVideo src={src} startMs={startMs} style={previewGameplayStyle(style)} />
          </div>
          <div className="relative min-h-0 flex-[0.85] overflow-hidden rounded-[2%]">
            <StillVideo
              src={src}
              startMs={startMs}
              style={cameraFrame(camera, style.camera_scale, style.camera_offset_x, style.camera_offset_y)}
            />
          </div>
        </div>
      ) : null}
      {near && src && layout === "focus" ? (
        <div className="relative h-full w-full overflow-hidden">
          <StillVideo
            src={src}
            startMs={startMs}
            style={cameraFrame(
              camera.detected ? camera : { detected: true, x: 960, y: 540 },
              style.camera_scale,
              style.camera_offset_x,
              style.camera_offset_y,
              false,
              720,
            )}
          />
        </div>
      ) : null}
      {near && src && layout === "full" ? (
        <div className="relative h-full w-full overflow-hidden">
          <StillVideo src={src} startMs={startMs} style={previewCoverStyle(style)} />
        </div>
      ) : null}
      {near && src ? null : (
        <p className="flex h-full items-center justify-center px-4 text-center text-sm text-ink-400">
          {mediaAvailable ? "\u00a0" : soonLabel}
        </p>
      )}
    </div>
  );
}

type Props = {
  highlight: Highlight;
  mediaUrlAction: (id: string) => Promise<{ url?: string; error?: string }>;
  /** Watermark on free plans only. */
  showWatermark?: boolean;
  /** Show full style controls (detail / live pages). */
  styleControl?: boolean;
  /** Compact link to live (gallery cards). */
  showLiveLink?: boolean;
  timeZone?: string;
  /** Scope for the default style (usually the live id). */
  liveId?: string | null;
};

export function HighlightPlayer({
  highlight,
  mediaUrlAction,
  showWatermark = false,
  styleControl = false,
  showLiveLink = true,
  timeZone = "UTC",
  liveId,
}: Props) {
  const t = useTranslations("highlightsUi");
  const tc = useTranslations("common");
  const sessionId = liveId ?? highlight.stream_session_id;
  const [src, setSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [playableEndMs, setPlayableEndMs] = useState(highlight.relative_end_ms);
  const [style, setStyle] = useState<HighlightStyle>(DEFAULT_HIGHLIGHT_STYLE);
  const [renderState, renderAction, renderPending] = useActionState(
    renderHighlightAction,
    idleState as FormState,
  );
  useActionToast(renderState);
  const [clipStatus, setClipStatus] = useState(highlight.clip_status ?? null);
  const [clipId, setClipId] = useState<string | null>(highlight.clip_id ?? null);
  const [reaction, setReaction] = useState<Reaction>(highlight.reaction ?? null);
  const [reactionPending, setReactionPending] = useState(false);
  const previousStatus = useRef(highlight.clip_status ?? null);
  const detailHref = `/highlights/${highlight.id}`;
  // Gallery cards: hard navigation (plain <a>) — Next Link soft-nav is aborted by
  // dashboard polls. Detail pages keep an interactive Remotion player.
  const galleryMode = !styleControl;

  useEffect(() => {
    setClipStatus(highlight.clip_status ?? null);
    setClipId(highlight.clip_id ?? null);
  }, [highlight.id, highlight.clip_id, highlight.clip_status]);

  useEffect(() => {
    setReaction(highlight.reaction ?? null);
  }, [highlight.id, highlight.reaction]);

  useEffect(() => {
    if (renderState.status === "success") {
      setClipStatus("rendering");
    }
  }, [renderState]);

  useEffect(() => {
    const prev = previousStatus.current;
    previousStatus.current = clipStatus;
    if (!prev || !isRenderingStatus(prev) || prev === clipStatus) return;
    if (clipStatus === "ready") {
      toast(t("renderReady"), "success");
    } else if (clipStatus === "failed") {
      toast(t("renderFailed"), "error");
    }
  }, [clipStatus, t]);

  useEffect(() => {
    if (!isRenderingStatus(clipStatus)) return;
    let cancelled = false;
    const controller = new AbortController();
    const tick = async () => {
      if (document.visibilityState === "hidden") return;
      const next = await fetchHighlight(highlight.id, controller.signal);
      if (cancelled || !next) return;
      setClipStatus(next.clip_status ?? null);
      setClipId(next.clip_id ?? null);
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
  }, [clipStatus, highlight.id]);

  async function vote(next: "like" | "dislike") {
    if (reactionPending) return;
    const desired: Reaction = reaction === next ? null : next;
    const previous = reaction;
    setReaction(desired);
    setReactionPending(true);
    try {
      const res = await fetch(`/api/live/highlights/${highlight.id}/reaction`, {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reaction: desired }),
      });
      if (!res.ok) {
        setReaction(previous);
        toast(t("reactionFailed"), "error");
        return;
      }
      const saved = (await res.json()) as { reaction?: Reaction };
      const value = saved.reaction === "like" || saved.reaction === "dislike" ? saved.reaction : null;
      setReaction(value);
      toast(
        value === "like" ? t("liked") : value === "dislike" ? t("disliked") : t("reactionCleared"),
        "success",
      );
    } catch {
      setReaction(previous);
      toast(t("reactionFailed"), "error");
    } finally {
      setReactionPending(false);
    }
  }

  async function loadMedia() {
    setLoading(true);
    const result = await mediaUrlAction(highlight.id);
    setLoading(false);
    if (result.error || !result.url) {
      toast(result.error || t("mediaUnavailable"), "error");
      return;
    }
    setSrc(result.url);
  }

  useEffect(() => {
    setPlayableEndMs(highlight.relative_end_ms);
  }, [highlight.id, highlight.relative_end_ms]);

  useEffect(() => {
    if (!styleControl || !src) {
      return;
    }
    const video = document.createElement("video");
    video.preload = "metadata";
    video.src = src;
    video.onloadedmetadata = () => {
      const mediaMs = Math.floor(video.duration * 1000);
      if (Number.isFinite(mediaMs) && mediaMs > 0) {
        setPlayableEndMs((end) => Math.min(end, mediaMs));
      }
    };
    return () => {
      video.src = "";
    };
  }, [src, styleControl]);

  useEffect(() => {
    if (!styleControl || !highlight.media_available || src) return;
    void loadMedia();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- load once per highlight
  }, [highlight.id, styleControl]);

  useEffect(() => {
    const apply = () => setStyle(loadHighlightStyle(highlight.id, sessionId));
    apply();
    window.addEventListener(HIGHLIGHT_DEFAULT_STYLE_EVENT, apply);
    return () => window.removeEventListener(HIGHLIGHT_DEFAULT_STYLE_EVENT, apply);
  }, [highlight.id, sessionId]);

  function updateStyle(next: HighlightStyle) {
    setStyle(next);
    saveHighlightStyle(next, highlight.id);
  }

  function saveAsDefault() {
    saveDefaultHighlightStyle(style, sessionId);
    void saveHighlightDefaultStyleAction(style);
    toast(t("styleSavedDefault"), "success");
  }

  const player = galleryMode ? (
    <GalleryPreview
      highlight={highlight}
      style={style}
      mediaAvailable={highlight.media_available}
      mediaUrlAction={mediaUrlAction}
      soonLabel={t("clipSoon")}
    />
  ) : src ? (
    <HighlightStudioPlayer
      highlight={highlight}
      src={src}
      playableEndMs={playableEndMs}
      showWatermark={showWatermark}
      style={style}
    />
  ) : (
    <div className="flex aspect-[9/16] w-full items-center justify-center bg-ink-950">
      {highlight.media_available ? (
        <button
          type="button"
          className={buttonClasses({ variant: "secondary", size: "sm" })}
          disabled={loading}
          onClick={() => void loadMedia()}
        >
          {loading ? tc("loading") : t("loadClip")}
        </button>
      ) : (
        <p className="text-sm text-ink-400">{t("clipSoon")}</p>
      )}
    </div>
  );

  return (
    <Card className="overflow-hidden">
      <div className="space-y-3">
        <div className="grid grid-cols-2 items-start gap-3">
          <div className="min-w-0">
            <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">
              {t("score", { value: Math.round(highlight.score * 100) })}
            </p>
            <CardTitle className="mt-2 break-words">
              <a href={detailHref} className="hover:text-brand-200">
                {highlight.title}
              </a>
            </CardTitle>
            <div className="mt-2 flex items-center gap-1.5">
              <button
                type="button"
                aria-pressed={reaction === "like"}
                aria-label={t("like")}
                title={t("likeHint")}
                disabled={reactionPending}
                onClick={() => void vote("like")}
                className={cx(
                  "inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors",
                  "disabled:cursor-not-allowed disabled:opacity-60",
                  reaction === "like"
                    ? "border-brand-400 bg-brand-500/20 text-brand-200"
                    : "border-white/10 bg-white/[0.03] text-ink-300 hover:border-white/20 hover:text-white",
                )}
              >
                <ThumbIcon />
              </button>
              <button
                type="button"
                aria-pressed={reaction === "dislike"}
                aria-label={t("dislike")}
                title={t("dislikeHint")}
                disabled={reactionPending}
                onClick={() => void vote("dislike")}
                className={cx(
                  "inline-flex h-8 w-8 items-center justify-center rounded-lg border transition-colors",
                  "disabled:cursor-not-allowed disabled:opacity-60",
                  reaction === "dislike"
                    ? "border-danger-500/60 bg-danger-500/15 text-danger-400"
                    : "border-white/10 bg-white/[0.03] text-ink-300 hover:border-white/20 hover:text-white",
                )}
              >
                <ThumbIcon down />
              </button>
            </div>
          </div>
          <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
            <Badge tone="brand">{highlight.category}</Badge>
            {highlight.camera.detected ? <Badge tone="neutral">{t("streamerCam")}</Badge> : null}
            {highlight.triggers?.includes("chat") ? <Badge tone="neutral">{t("chat")}</Badge> : null}
            {highlight.triggers?.includes("audio") ? (
              <Badge tone="neutral">{t("volume")}</Badge>
            ) : null}
            {clipId ? (
              <a
                href={`/clips?clip=${clipId}`}
                className={buttonClasses({ variant: "secondary", size: "sm" })}
              >
                {t("viewClip")}
              </a>
            ) : null}
            {isRenderingStatus(clipStatus) ? (
              <span className="rounded-full bg-brand-500/15 px-3 py-1 text-xs font-medium text-brand-200">
                {t("rendering")}
              </span>
            ) : (
              <form action={renderAction}>
                <input type="hidden" name="highlight_id" value={highlight.id} />
                <input type="hidden" name="gameplay_fit" value={style.gameplay_fit} />
                <input type="hidden" name="style_json" value={JSON.stringify(style)} />
                <button
                  type="submit"
                  disabled={renderPending || !highlight.media_available}
                  className={buttonClasses({ size: "sm" })}
                >
                  {renderPending
                    ? t("submitting")
                    : clipStatus === "failed"
                      ? t("retry")
                      : t("export")}
                </button>
              </form>
            )}
          </div>
        </div>
        <CardDescription className="line-clamp-2">{highlight.description}</CardDescription>
        {highlight.hashtags.length > 0 ? (
          <p className="text-xs text-brand-300">{highlight.hashtags.join(" ")}</p>
        ) : null}
        {showLiveLink ? (
          <p className="text-xs text-ink-500">
            <a
              href={`/live/${highlight.stream_session_id}`}
              className="text-brand-300 hover:text-brand-200"
            >
              {highlight.live_title?.trim() || t("viewLive")}
            </a>
            {" · "}
            {formatDateTime(highlight.created_at, timeZone)}
          </p>
        ) : null}
      </div>

      <div
        className={
          styleControl
            ? "mt-5 flex flex-col gap-5 lg:flex-row lg:items-start"
            : "mt-5"
        }
      >
        <div className="relative isolate z-0 mx-auto w-full max-w-[calc(min(560px,75svh)*9/16)] shrink-0 overflow-hidden rounded-2xl bg-[#010014] [contain:paint]">
          {galleryMode && src ? (
            <a
              href={detailHref}
              className="block touch-manipulation"
              aria-label={t("openTitle", { title: highlight.title })}
            >
              {player}
            </a>
          ) : (
            player
          )}
        </div>

        {styleControl ? (
          <div className="min-w-0 flex-1 border-t border-white/5 pt-5 lg:border-t-0 lg:border-l lg:pt-0 lg:pl-5">
            <HighlightStyleControls
              value={style}
              onChange={updateStyle}
              onSaveAsDefault={saveAsDefault}
            />
          </div>
        ) : null}
      </div>
    </Card>
  );
}
