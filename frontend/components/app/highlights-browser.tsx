"use client";

import { useCallback, useEffect, useRef, useState, useTransition } from "react";
import { useLocale, useTranslations } from "next-intl";

import {
  getHighlightDefaultStyleAction,
  saveHighlightDefaultStyleAction,
} from "@/app/actions/highlights";
import { HighlightPlayer } from "@/components/app/highlight-player";
import { Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { intlLocale, type Locale } from "@/i18n/config";
import {
  DEFAULT_HIGHLIGHT_STYLE,
  loadDefaultHighlightStyle,
  saveDefaultHighlightStyle,
} from "@/lib/highlight-style";
import type { Highlight, HighlightList, StreamSession } from "@/types/api";

type SortKey = "date" | "score" | "live";
type SortOrder = "asc" | "desc";

type Props = {
  initial: HighlightList;
  sessions: StreamSession[];
  mediaUrlAction: (id: string) => Promise<{ url?: string; error?: string }>;
  showWatermark?: boolean;
  timeZone?: string;
  initialLiveId?: string | null;
};

const PAGE_SIZE = 12;

async function fetchPage(params: {
  q: string;
  liveId: string;
  sort: SortKey;
  order: SortOrder;
  offset: number;
  signal?: AbortSignal;
}): Promise<HighlightList | null> {
  const query = new URLSearchParams();
  query.set("limit", String(PAGE_SIZE));
  query.set("offset", String(params.offset));
  query.set("sort", params.sort);
  query.set("order", params.order);
  if (params.q.trim()) query.set("q", params.q.trim());
  if (params.liveId) query.set("stream_session_id", params.liveId);
  query.set("summary", "1");
  try {
    const res = await fetch(`/api/live/highlights?${query}`, {
      cache: "no-store",
      credentials: "same-origin",
      signal: params.signal,
    });
    if (!res.ok) return null;
    return (await res.json()) as HighlightList;
  } catch {
    return null;
  }
}

function sessionLabel(
  session: StreamSession,
  timeZone: string,
  locale: Locale,
  t: (key: string, values?: Record<string, string | number>) => string,
): string {
  const title = session.title?.trim();
  const when = new Date(session.started_at ?? session.created_at).toLocaleString(
    intlLocale(locale),
    {
      timeZone,
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
    },
  );
  return title ? t("sessionWithTitle", { title, when }) : t("sessionLive", { when });
}

export function HighlightsBrowser({
  initial,
  sessions,
  mediaUrlAction,
  showWatermark = false,
  timeZone = "UTC",
  initialLiveId = null,
}: Props) {
  const t = useTranslations("highlightsUi");
  const tc = useTranslations("common");
  const locale = useLocale() as Locale;
  const [q, setQ] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [liveId, setLiveId] = useState(initialLiveId ?? "");
  const [sort, setSort] = useState<SortKey>("date");
  const [order, setOrder] = useState<SortOrder>("desc");
  const [items, setItems] = useState<Highlight[]>(initial.items);
  const [nextOffset, setNextOffset] = useState<number | null>(initial.next_offset);
  const [total, setTotal] = useState(initial.total);
  const [pending, startTransition] = useTransition();
  const [loadingMore, setLoadingMore] = useState(false);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const requestId = useRef(0);

  useEffect(() => {
    const timer = window.setTimeout(() => setDebouncedQ(q), 300);
    return () => window.clearTimeout(timer);
  }, [q]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      const remote = await getHighlightDefaultStyleAction();
      if (cancelled || !remote) return;
      if (remote.saved) {
        saveDefaultHighlightStyle(remote.style, null);
        return;
      }
      const local = loadDefaultHighlightStyle(null);
      if (JSON.stringify(local) !== JSON.stringify(DEFAULT_HIGHLIGHT_STYLE)) {
        await saveHighlightDefaultStyleAction(local);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const reload = useCallback(() => {
    const id = ++requestId.current;
    const controller = new AbortController();
    startTransition(() => {
      void (async () => {
        const page = await fetchPage({
          q: debouncedQ,
          liveId,
          sort,
          order,
          offset: 0,
          signal: controller.signal,
        });
        if (id !== requestId.current || !page) return;
        setItems(page.items);
        setNextOffset(page.next_offset);
        setTotal(page.total);
      })();
    });
    return () => controller.abort();
  }, [debouncedQ, liveId, sort, order]);

  useEffect(() => {
    return reload();
  }, [reload]);

  const loadMore = useCallback(async () => {
    if (nextOffset == null || loadingMore || pending) return;
    setLoadingMore(true);
    const page = await fetchPage({
      q: debouncedQ,
      liveId,
      sort,
      order,
      offset: nextOffset,
    });
    setLoadingMore(false);
    if (!page) return;
    setItems((prev) => {
      const seen = new Set(prev.map((h) => h.id));
      return [...prev, ...page.items.filter((h) => !seen.has(h.id))];
    });
    setNextOffset(page.next_offset);
    setTotal(page.total);
  }, [nextOffset, loadingMore, pending, debouncedQ, liveId, sort, order]);

  useEffect(() => {
    const node = sentinelRef.current;
    if (!node || nextOffset == null) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) void loadMore();
      },
      { rootMargin: "240px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [loadMore, nextOffset]);

  return (
    <div className="space-y-6">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="block sm:col-span-2">
          <span className="mb-1.5 block text-xs font-medium text-ink-300">{t("search")}</span>
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder={t("searchPlaceholder")}
            className="w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100 placeholder:text-ink-500 hover:border-ink-500"
          />
        </label>
        <label className="block">
          <span className="mb-1.5 block text-xs font-medium text-ink-300">{t("filterLive")}</span>
          <select
            value={liveId}
            onChange={(e) => setLiveId(e.target.value)}
            className="w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100 hover:border-ink-500"
          >
            <option value="">{t("allLives")}</option>
            {sessions.map((session) => (
              <option key={session.id} value={session.id}>
                {sessionLabel(session, timeZone, locale, t)}
              </option>
            ))}
          </select>
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label className="block">
            <span className="mb-1.5 block text-xs font-medium text-ink-300">{t("sortBy")}</span>
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value as SortKey)}
              className="w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100 hover:border-ink-500"
            >
              <option value="date">{t("sortDate")}</option>
              <option value="score">{t("sortScore")}</option>
              <option value="live">{t("sortLive")}</option>
            </select>
          </label>
          <label className="block">
            <span className="mb-1.5 block text-xs font-medium text-ink-300">{t("order")}</span>
            <select
              value={order}
              onChange={(e) => setOrder(e.target.value as SortOrder)}
              className="w-full rounded-lg border border-ink-600 bg-ink-900 px-3 py-2.5 text-sm text-ink-100 hover:border-ink-500"
            >
              <option value="desc">{t("orderDesc")}</option>
              <option value="asc">{t("orderAsc")}</option>
            </select>
          </label>
        </div>
      </div>

      <p className="text-xs text-ink-500">
        {t("highlightCount", { count: total })}
        {pending ? t("updating") : null}
      </p>

      {items.length === 0 ? (
        <Card>
          <CardTitle>{t("noneTitle")}</CardTitle>
          <CardDescription className="mt-2">{t("noneDesc")}</CardDescription>
        </Card>
      ) : (
        <div className="grid gap-6 lg:grid-cols-2">
          {items.map((h) => (
            <HighlightPlayer
              key={h.id}
              highlight={h}
              mediaUrlAction={mediaUrlAction}
              showWatermark={showWatermark}
              timeZone={timeZone}
              showLiveLink
            />
          ))}
        </div>
      )}

      <div ref={sentinelRef} className="h-8" aria-hidden />
      {loadingMore ? <p className="text-center text-sm text-ink-400">{tc("loading")}</p> : null}
      {nextOffset == null && items.length > 0 ? (
        <p className="text-center text-xs text-ink-500">{t("endOfList")}</p>
      ) : null}
    </div>
  );
}
