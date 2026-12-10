"use client";

import { Player } from "@remotion/player";
import { useActionState, useEffect, useMemo, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import {
  renderHighlightAction,
  saveHighlightDefaultStyleAction,
} from "@/app/actions/highlights";
import { HighlightStyleControls } from "@/components/app/highlight-style-controls";
import { ViralHighlight, COMPOSITION } from "@/remotion/ViralHighlight";
import { idleState, type FormState } from "@/lib/form-state";
import {
  DEFAULT_HIGHLIGHT_STYLE,
  HIGHLIGHT_DEFAULT_STYLE_EVENT,
  loadHighlightStyle,
  saveDefaultHighlightStyle,
  saveHighlightStyle,
  styleToPlayerProps,
} from "@/lib/highlight-style";
import { fetchHighlight } from "@/lib/highlights-poll";
import type { Highlight, HighlightStyle } from "@/types/api";
import { buttonClasses } from "@/components/ui/button";
import { Badge, Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { toast, useActionToast } from "@/components/ui/toast";
import { cx, formatDateTime } from "@/lib/format";

function isRenderingStatus(status: string | null | undefined): boolean {
  return status === "queued" || status === "rendering";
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

  const durationInFrames = useMemo(() => {
    const ms = Math.max(1000, playableEndMs - highlight.relative_start_ms);
    return Math.round((ms / 1000) * COMPOSITION.fps);
  }, [playableEndMs, highlight.relative_start_ms]);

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
    if (!src) {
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
  }, [src]);

  useEffect(() => {
    if (highlight.media_available && !src) {
      void loadMedia();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- load once per highlight
  }, [highlight.id]);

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

  const styleProps = styleToPlayerProps(style);

  const player = src ? (
    <Player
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
        ...styleProps,
      }}
      durationInFrames={durationInFrames}
      compositionWidth={COMPOSITION.width}
      compositionHeight={COMPOSITION.height}
      fps={COMPOSITION.fps}
      style={{ width: "100%", aspectRatio: "9 / 16", maxHeight: 560 }}
      controls={!galleryMode}
      clickToPlay={!galleryMode}
      loop
      acknowledgeRemotionLicense
    />
  ) : (
    <div className="flex aspect-[9/16] max-h-[560px] items-center justify-center bg-ink-950">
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
        <div
          className={cx(
            "relative isolate z-0 overflow-hidden rounded-2xl bg-black [contain:paint]",
            styleControl
              ? "mx-auto w-full max-w-sm shrink-0 lg:mx-0"
              : null,
          )}
        >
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
