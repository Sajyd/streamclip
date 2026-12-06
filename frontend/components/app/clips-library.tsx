"use client";

import { useActionState, useEffect, useRef } from "react";
import { useRouter } from "next/navigation";
import { useTranslations } from "next-intl";

import {
  clipDownloadUrlAction,
  publishClipAction,
  type DownloadState,
} from "@/app/actions/clips";
import { TikTokPostForm } from "@/components/app/tiktok-post-form";
import { buttonClasses } from "@/components/ui/button";
import { Badge, Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { toast, useActionToast } from "@/components/ui/toast";
import { idleState, type FormState } from "@/lib/form-state";
import { cx, formatDateTime } from "@/lib/format";
import type { Clip } from "@/types/api";

const CATEGORY_IDS = [
  "funny_story",
  "punchline",
  "debate",
  "revelation",
  "unexpected_reaction",
  "victory",
  "epic_fail",
  "impressive_action",
  "absurd_situation",
  "emotional_moment",
  "performance",
  "interesting_exchange",
  "other",
] as const;

function categoryLabel(category: string, t: (key: string) => string): string {
  if ((CATEGORY_IDS as readonly string[]).includes(category)) {
    return t(`category_${category}`);
  }
  return category;
}

function formatDuration(ms: number | null): string {
  if (!ms || ms <= 0) return "—";
  const total = Math.round(ms / 1000);
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return minutes > 0 ? `${minutes}:${String(seconds).padStart(2, "0")}` : `${seconds}s`;
}

const PLATFORM_LABELS: Record<string, string> = {
  youtube: "YouTube",
  tiktok: "TikTok",
  instagram: "Instagram",
};

function statusLabel(status: string, t: (key: string) => string): string {
  const key = `status_${status}`;
  if (status === "queued" || status === "rendering" || status === "ready" || status === "failed") {
    return t(key);
  }
  return status;
}

function PublishButton({ clipId, platform }: { clipId: string; platform: string }) {
  const t = useTranslations("clipsUi");
  const [state, formAction, pending] = useActionState(publishClipAction, idleState as FormState);
  useActionToast(state);
  return (
    <form action={formAction}>
      <input type="hidden" name="clip_id" value={clipId} />
      <input type="hidden" name="platform" value={platform} />
      <button
        type="submit"
        disabled={pending}
        className={buttonClasses({ variant: "secondary", size: "sm" })}
      >
        {pending
          ? t("sending")
          : t("publishOn", { platform: PLATFORM_LABELS[platform] ?? platform })}
      </button>
    </form>
  );
}

function DownloadButton({ clip }: { clip: Clip }) {
  const t = useTranslations("clipsUi");
  const [state, formAction, pending] = useActionState(
    clipDownloadUrlAction,
    idleState as DownloadState,
  );
  useActionToast(state);

  useEffect(() => {
    if (state.status === "success" && state.url) {
      window.open(state.url, "_blank", "noopener,noreferrer");
    }
  }, [state]);

  if (!clip.download_available) {
    return (
      <span className="text-xs text-ink-500">
        {clip.status === "ready" ? t("fileSoon") : t("preparing")}
      </span>
    );
  }

  return (
    <form action={formAction}>
      <input type="hidden" name="clip_id" value={clip.id} />
      <button type="submit" disabled={pending} className={buttonClasses({ variant: "secondary", size: "sm" })}>
        {pending ? t("preparingDownload") : t("download")}
      </button>
    </form>
  );
}

export function ClipsLibrary({
  clips,
  timeZone,
  platforms = [],
}: {
  clips: Clip[];
  timeZone: string;
  platforms?: string[];
}) {
  const t = useTranslations("clipsUi");
  const router = useRouter();
  const reportedFailures = useRef(new Set<string>());
  const reportedReady = useRef(new Set<string>());
  const knownStatuses = useRef<Map<string, string> | null>(null);
  const rendering = clips.some((clip) => clip.status === "queued" || clip.status === "rendering");

  useEffect(() => {
    if (knownStatuses.current === null) {
      knownStatuses.current = new Map(clips.map((clip) => [clip.id, clip.status]));
      return;
    }
    for (const clip of clips) {
      const previous = knownStatuses.current.get(clip.id);
      knownStatuses.current.set(clip.id, clip.status);
      if (clip.status === "ready" && previous && previous !== "ready") {
        if (reportedReady.current.has(clip.id)) continue;
        reportedReady.current.add(clip.id);
        toast(t("readyToast", { title: clip.title }), "success");
      }
      if (clip.status !== "failed" || !clip.error) continue;
      const key = `${clip.id}:${clip.error}`;
      if (reportedFailures.current.has(key)) continue;
      reportedFailures.current.add(key);
      toast(`${clip.title} : ${clip.error}`, "error");
    }
  }, [clips, t]);

  useEffect(() => {
    if (!rendering) return;
    const timer = window.setInterval(() => router.refresh(), 8000);
    return () => window.clearInterval(timer);
  }, [rendering, router]);

  return (
    <Card>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">
            {t("libraryEyebrow")}
          </p>
          <CardTitle className="mt-2">{t("libraryTitle")}</CardTitle>
          <CardDescription>{t("libraryDesc")}</CardDescription>
        </div>
        <Badge tone={clips.length > 0 ? "brand" : "neutral"}>
          {t("clipCount", { count: clips.length })}
        </Badge>
      </div>

      {clips.length === 0 ? (
        <div className="mt-6 rounded-2xl border border-dashed border-white/10 bg-ink-950/50 px-5 py-8 text-center">
          <p className="text-sm font-medium text-white">{t("emptyTitle")}</p>
          <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-ink-400">
            {t("emptyDesc")}
          </p>
        </div>
      ) : (
        <ul className="mt-6 divide-y divide-white/5">
          {clips.map((clip) => (
            <li
              key={clip.id}
              className="flex flex-wrap items-center justify-between gap-4 py-4 first:pt-2"
            >
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="truncate font-medium text-white">{clip.title}</p>
                  <Badge
                    tone={
                      clip.status === "ready" ? "ok" : clip.status === "failed" ? "danger" : "brand"
                    }
                  >
                    {statusLabel(clip.status, t)}
                  </Badge>
                </div>
                <p className="mt-1 text-sm text-ink-400">
                  {categoryLabel(clip.category, t)}
                  {" · "}
                  {formatDuration(clip.duration_ms)}
                  {" · "}
                  {formatDateTime(clip.created_at, timeZone)}
                </p>
                {clip.description ? (
                  <p className={cx("mt-1 line-clamp-2 text-sm text-ink-300")}>{clip.description}</p>
                ) : null}
              </div>
              <div className="flex shrink-0 flex-col items-end gap-2">
                <DownloadButton clip={clip} />
                {clip.download_available && platforms.includes("tiktok") ? (
                  <TikTokPostForm clipId={clip.id} defaultTitle={clip.title} />
                ) : null}
                {clip.download_available && platforms.length > 0
                  ? platforms
                      .filter((platform) => platform !== "tiktok")
                      .map((platform) => (
                        <PublishButton key={platform} clipId={clip.id} platform={platform} />
                      ))
                  : null}
                {clip.download_available && platforms.length === 0 ? (
                  <p className="max-w-48 text-right text-xs text-ink-500">
                    {t("connectToPublish")}
                  </p>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
