"use client";

import { useActionState, useEffect, useEffectEvent, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import {
  clipDownloadUrlAction,
  loadClipsPage,
  publishClipAction,
  type ClipQuery,
  type DownloadState,
} from "@/app/actions/clips";
import { PublicationError } from "@/components/app/publication-error";
import { TikTokPostForm } from "@/components/app/tiktok-post-form";
import { buttonClasses } from "@/components/ui/button";
import { Badge, Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { toast, useActionToast } from "@/components/ui/toast";
import { idleState, type FormState } from "@/lib/form-state";
import { formatDateTime } from "@/lib/format";
import { canSubmitPublication, isPublishing } from "@/lib/publications";
import type { Clip, ClipLibrary, ClipPublication } from "@/types/api";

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

const PUBLICATION_LABELS = {
  published: ["publishedOn", "ok"],
  scheduled: ["scheduledOn", "brand"],
  manual_required: ["publishNeedsYou", "warn"],
  failed: ["publishFailed", "danger"],
  canceled: ["publishCanceled", "neutral"],
  draft: ["publishDraft", "neutral"],
} as const;

function PublicationPills({ items }: { items: ClipPublication[] }) {
  const t = useTranslations("clipsUi");
  if (items.length === 0) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {items.map((item) => {
        const label = PLATFORM_LABELS[item.platform] ?? item.platform;
        const [key, tone] = PUBLICATION_LABELS[item.status as keyof typeof PUBLICATION_LABELS]
          ?? ["publishingOn", "brand"];
        const pill = <Badge tone={tone}>{t(key, { platform: label })}</Badge>;
        const problem = item.status === "failed" || item.status === "manual_required";
        return (
          <div key={item.platform} className={problem ? "w-full space-y-1" : undefined}>
            {item.external_url ? (
              <a href={item.external_url} target="_blank" rel="noreferrer" className="hover:underline">
                {pill}
              </a>
            ) : pill}
            {problem && item.last_error ? (
              <PublicationError platform={item.platform} message={item.last_error} />
            ) : null}
          </div>
        );
      })}
    </div>
  );
}

function PublishButton({
  clipId,
  platform,
  onDone,
}: {
  clipId: string;
  platform: string;
  onDone: () => void;
}) {
  const t = useTranslations("clipsUi");
  const [state, formAction, pending] = useActionState(publishClipAction, idleState as FormState);
  useActionToast(state);
  const seen = useRef(false);
  useEffect(() => {
    if (state.status === "success" && !seen.current) {
      seen.current = true;
      onDone();
    }
  }, [onDone, state.status]);
  return (
    <form action={formAction}>
      <input type="hidden" name="clip_id" value={clipId} />
      <input type="hidden" name="platform" value={platform} />
      <button
        type="submit"
        disabled={pending || state.status === "success"}
        className={buttonClasses({ variant: "secondary", size: "sm" })}
      >
        {pending || state.status === "success"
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

const PAGE = 12;

/** Attach the file only while the row is on screen so the list does not keep every decoder. */
function ClipPreview({ src }: { src: string }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState(false);

  useEffect(() => {
    const node = boxRef.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      ([entry]) => setActive(Boolean(entry?.isIntersecting)),
      { rootMargin: "120px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  return (
    <div ref={boxRef} className="aspect-[9/16] w-full bg-black">
      {active ? (
        <video
          src={src}
          controls
          playsInline
          preload="metadata"
          className="size-full bg-black object-contain"
        />
      ) : null}
    </div>
  );
}

export function ClipsLibrary({
  initial,
  timeZone,
  platforms = [],
  focusClipId = null,
}: {
  initial: ClipLibrary;
  timeZone: string;
  platforms?: string[];
  focusClipId?: string | null;
}) {
  const t = useTranslations("clipsUi");
  const [items, setItems] = useState(initial.items);
  const [total, setTotal] = useState(initial.total);
  const [nextOffset, setNextOffset] = useState(initial.next_offset);
  const [lives, setLives] = useState(initial.lives);
  const [q, setQ] = useState("");
  const [live, setLive] = useState("");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [loading, setLoading] = useState(false);
  const sentinel = useRef<HTMLDivElement | null>(null);
  const reportedFailures = useRef(new Set<string>());
  const reportedReady = useRef(new Set<string>());
  const knownStatuses = useRef<Map<string, string> | null>(null);
  const rendering = items.some(
    (clip) =>
      clip.status === "queued" ||
      clip.status === "rendering" ||
      clip.publications?.some((item) => isPublishing(item) || item.status === "scheduled"),
  );

  function currentQuery(offset = 0): ClipQuery {
    return {
      q: q.trim() || undefined,
      live: live || undefined,
      dateFrom: dateFrom || undefined,
      dateTo: dateTo || undefined,
      offset,
      limit: PAGE,
      clip: focusClipId || undefined,
    };
  }

  useEffect(() => {
    if (!focusClipId) return;
    const node = document.getElementById(`clip-${focusClipId}`);
    node?.scrollIntoView({ block: "center" });
  }, [focusClipId, items]);

  async function reload() {
    setLoading(true);
    try {
      const page = await loadClipsPage(currentQuery(0));
      setItems(page.items);
      setTotal(page.total);
      setNextOffset(page.next_offset);
      if (page.lives.length > 0) setLives(page.lives);
    } finally {
      setLoading(false);
    }
  }

  async function loadMore() {
    if (loading || nextOffset == null) return;
    setLoading(true);
    try {
      const page = await loadClipsPage({ ...currentQuery(0), offset: nextOffset });
      setItems((current) => {
        const seen = new Set(current.map((clip) => clip.id));
        return [...current, ...page.items.filter((clip) => !seen.has(clip.id))];
      });
      setTotal(page.total);
      setNextOffset(page.next_offset);
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (knownStatuses.current === null) {
      knownStatuses.current = new Map(items.map((clip) => [clip.id, clip.status]));
      return;
    }
    for (const clip of items) {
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
  }, [items, t]);

  useEffect(() => {
    const node = sentinel.current;
    if (!node || nextOffset == null) return;
    const observer = new IntersectionObserver((entries) => {
      if (entries.some((entry) => entry.isIntersecting)) {
        void loadMore();
      }
    });
    observer.observe(node);
    return () => observer.disconnect();
    // loadMore closes over the current offset and filters.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [nextOffset, q, live, dateFrom, dateTo, loading]);

  const refreshVisible = useEffectEvent(() => {
    if (!loading && document.visibilityState !== "hidden") void reload();
  });

  useEffect(() => {
    if (!rendering) return;
    const timer = window.setInterval(refreshVisible, 8000);
    return () => window.clearInterval(timer);
  }, [rendering]);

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
        <Badge tone={total > 0 ? "brand" : "neutral"}>
          {t("clipCount", { count: total })}
        </Badge>
      </div>

      <form
        className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4"
        onSubmit={(event) => {
          event.preventDefault();
          void reload();
        }}
      >
        <input
          value={q}
          onChange={(event) => setQ(event.target.value)}
          placeholder={t("searchPlaceholder")}
          className="h-11 rounded-xl border border-white/10 bg-ink-950 px-3 text-sm text-white placeholder:text-ink-500 focus:border-brand-400 focus:outline-none"
        />
        <select
          value={live}
          onChange={(event) => setLive(event.target.value)}
          className="h-11 rounded-xl border border-white/10 bg-ink-950 px-3 text-sm text-white focus:border-brand-400 focus:outline-none"
        >
          <option value="">{t("allLives")}</option>
          {lives.map((item) => (
            <option key={item.id} value={item.id}>
              {item.title}
            </option>
          ))}
        </select>
        <input
          type="date"
          value={dateFrom}
          onChange={(event) => setDateFrom(event.target.value)}
          aria-label={t("dateFrom")}
          className="h-11 rounded-xl border border-white/10 bg-ink-950 px-3 text-sm text-white focus:border-brand-400 focus:outline-none"
        />
        <input
          type="date"
          value={dateTo}
          onChange={(event) => setDateTo(event.target.value)}
          aria-label={t("dateTo")}
          className="h-11 rounded-xl border border-white/10 bg-ink-950 px-3 text-sm text-white focus:border-brand-400 focus:outline-none"
        />
        <button type="submit" className={buttonClasses({ variant: "secondary", size: "sm", className: "sm:col-span-2 lg:col-span-4 w-fit" })}>
          {loading ? t("searching") : t("search")}
        </button>
      </form>

      {items.length === 0 ? (
        <div className="mt-6 rounded-2xl border border-dashed border-white/10 bg-ink-950/50 px-5 py-8 text-center">
          <p className="text-sm font-medium text-white">{t("emptyTitle")}</p>
          <p className="mx-auto mt-2 max-w-md text-sm leading-relaxed text-ink-400">
            {t("emptyDesc")}
          </p>
        </div>
      ) : (
        <ul className="mt-6 space-y-4">
          {items.map((clip) => (
            <li
              key={clip.id}
              id={`clip-${clip.id}`}
              className={
                focusClipId === clip.id
                  ? "flex scroll-mt-24 flex-col gap-4 rounded-2xl border border-brand-400 bg-ink-950/40 p-4 ring-2 ring-brand-400/60 sm:flex-row"
                  : "flex flex-col gap-4 rounded-2xl border border-white/10 bg-ink-950/40 p-4 sm:flex-row"
              }
            >
              <div className="mx-auto w-full max-w-[220px] shrink-0 overflow-hidden rounded-xl bg-black sm:mx-0">
                {clip.preview_url ? (
                  <ClipPreview src={clip.preview_url} />
                ) : (
                  <div className="flex aspect-[9/16] items-center justify-center px-3 text-center text-xs text-ink-500">
                    {clip.status === "ready" ? t("fileSoon") : t("preparing")}
                  </div>
                )}
              </div>
              <div className="flex min-w-0 flex-1 flex-col gap-3">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <p className="font-medium break-words text-white">{clip.title}</p>
                      <Badge
                        tone={
                          clip.status === "ready"
                            ? "ok"
                            : clip.status === "failed"
                              ? "danger"
                              : "brand"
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
                      {clip.live_title ? ` · ${clip.live_title}` : ""}
                    </p>
                    <PublicationPills items={clip.publications ?? []} />
                  </div>
                  <div className="flex shrink-0 flex-wrap justify-end gap-2">
                    <DownloadButton clip={clip} />
                    {clip.download_available && platforms.includes("tiktok") &&
                      canSubmitPublication(clip.publications?.find((item) => item.platform === "tiktok")) ? (
                      <TikTokPostForm
                        clipId={clip.id}
                        defaultTitle={clip.title}
                        onDone={() => {
                          void reload();
                        }}
                      />
                    ) : null}
                    {clip.download_available && platforms.length > 0
                      ? platforms
                          .filter((platform) => platform !== "tiktok" &&
                            canSubmitPublication(clip.publications?.find((item) => item.platform === platform)))
                          .map((platform) => (
                            <PublishButton
                              key={platform}
                              clipId={clip.id}
                              platform={platform}
                              onDone={() => {
                                void reload();
                              }}
                            />
                          ))
                      : null}
                    {clip.download_available && platforms.length === 0 ? (
                      <a href="/settings#social" className="max-w-48 text-right text-xs text-brand-300 hover:underline">
                        {t("connectToPublish")}
                      </a>
                    ) : null}
                  </div>
                </div>
                {clip.description ? (
                  <p className="text-sm leading-relaxed whitespace-pre-wrap text-ink-300">
                    {clip.description}
                  </p>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      )}
      <div ref={sentinel} className="h-8" />
      {loading && items.length > 0 ? (
        <p className="text-center text-xs text-ink-500">{t("loadingMore")}</p>
      ) : null}
    </Card>
  );
}
