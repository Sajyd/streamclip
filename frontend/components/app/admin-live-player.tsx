"use client";

import { useTranslations } from "next-intl";
import { useEffect, useState } from "react";

import { LivePlayer } from "@/components/app/live-player";
import { playbackSnapshot } from "@/lib/live-poll";
import { Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import type { LivePlayback } from "@/types/api";

function fetchAdminPlayback(
  liveId: string,
  messages: { sessionExpired: string; unavailable: string },
  signal?: AbortSignal,
): Promise<LivePlayback> {
  return (async () => {
    try {
      const res = await fetch(`/api/live/admin/${encodeURIComponent(liveId)}/playback`, {
        cache: "no-store",
        credentials: "same-origin",
        signal,
      });
      if (!res.ok) {
        return {
          status: "offline",
          session_id: liveId,
          public_id: null,
          title: null,
          rtmp_url: null,
          preview_available: false,
          message: res.status === 401 ? messages.sessionExpired : messages.unavailable,
          stream_key_hint: null,
          preview_token: null,
        };
      }
      return (await res.json()) as LivePlayback;
    } catch {
      return {
        status: "offline",
        session_id: liveId,
        public_id: null,
        title: null,
        rtmp_url: null,
        preview_available: false,
        message: messages.unavailable,
        stream_key_hint: null,
        preview_token: null,
      };
    }
  })();
}

type Props = {
  liveId: string;
  initial: LivePlayback | null;
  streamKeyPublicId: string | null;
  streamKeyHint: string | null;
  rtmpUrl: string | null;
};

export function AdminLivePlayer({
  liveId,
  initial,
  streamKeyPublicId,
  streamKeyHint,
  rtmpUrl,
}: Props) {
  const t = useTranslations("admin");
  const playbackMessages = {
    sessionExpired: t("playerSessionExpired"),
    unavailable: t("playerUnavailable"),
  };
  const [playback, setPlayback] = useState<LivePlayback>(
    initial ?? {
      status: "offline",
      session_id: liveId,
      public_id: streamKeyPublicId,
      title: null,
      rtmp_url: rtmpUrl,
      preview_available: false,
      message: t("playerLoading"),
      stream_key_hint: streamKeyHint,
      preview_token: null,
    },
  );

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    let running = false;
    const tick = async () => {
      if (document.visibilityState === "hidden" || running) return;
      running = true;
      try {
        const next = await fetchAdminPlayback(liveId, playbackMessages, controller.signal);
        if (cancelled) return;
        setPlayback((prev) => (playbackSnapshot(prev) === playbackSnapshot(next) ? prev : next));
      } finally {
        running = false;
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), 5000);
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
  }, [liveId, playbackMessages.sessionExpired, playbackMessages.unavailable]);

  const src =
    playback.preview_available &&
    (playback.status === "live" ||
      playback.status === "starting" ||
      playback.status === "reconnecting")
      ? `/admin/lives/${liveId}/stream/index.m3u8`
      : null;

  const host = playback.rtmp_url ?? rtmpUrl;
  const publicId = playback.public_id ?? streamKeyPublicId;

  return (
    <Card className="space-y-4 p-5">
      <div>
        <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">
          {t("playerEyebrow")}
        </p>
        <CardTitle className="mt-2">{t("playerTitle")}</CardTitle>
        <CardDescription>
          {t("playerDescription")}
          {publicId ? (
            <>
              {" "}
              · {t("playerStream")}{" "}
              <span className="font-mono text-ink-200">{publicId}</span>
              {streamKeyHint ? (
                <span className="font-mono text-ink-500"> (…{streamKeyHint})</span>
              ) : null}
            </>
          ) : null}
          {host ? (
            <>
              {" "}
              · <span className="font-mono text-ink-400">{host}</span>
            </>
          ) : null}
          .
        </CardDescription>
      </div>
      <LivePlayer
        src={src}
        status={playback.status}
        message={
          playback.status === "live"
            ? t("playerLive")
            : playback.status === "reconnecting"
              ? t("playerReconnecting")
              : playback.message || t("playerNoLive")
        }
      />
    </Card>
  );
}