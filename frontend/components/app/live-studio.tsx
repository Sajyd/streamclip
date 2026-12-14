"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useLocale, useTranslations } from "next-intl";

import { IngestSourceForm } from "@/components/app/ingest-credentials";
import { LiveMonitor } from "@/components/app/live-monitor";
import { Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import type { Locale } from "@/i18n/config";
import { formatDateTime } from "@/lib/format";
import { fetchIngestSessions, preferredSession, sessionSlot, sessionsForSlot } from "@/lib/live-poll";
import type { Highlight, IngestSource, LivePlayback, StreamSession } from "@/types/api";

function liveLabel(
  session: StreamSession,
  multi: boolean,
  timeZone: string,
  locale: Locale,
  liveTab: (n: number) => string,
  withTitle: (title: string, when: string) => string,
  plain: (when: string) => string,
): string {
  const when = formatDateTime(session.started_at ?? session.created_at, timeZone, locale);
  const raw = session.title?.trim();
  const named = raw && !raw.startsWith("slot:") ? raw : null;
  const base = named ? withTitle(named, when) : plain(when);
  return multi ? `${liveTab(sessionSlot(session.title) + 1)} · ${base}` : base;
}

/** Live page: highlights and channel settings follow the same broadcast. */
export function LiveStudio({
  source,
  playback,
  sessions,
  initialSessionId,
  highlights,
  timeZone,
}: {
  source: IngestSource | null;
  playback: LivePlayback;
  sessions: StreamSession[];
  initialSessionId: string | null;
  highlights: Highlight[];
  timeZone: string;
}) {
  const t = useTranslations("liveUi");
  const th = useTranslations("highlightsUi");
  const locale = useLocale() as Locale;
  const multi = Boolean(source && (source.max_slots || 1) > 1);
  const pinned = useRef(false);
  const [sessionList, setSessionList] = useState(sessions);
  const [activeSlot, setActiveSlot] = useState(() => {
    const initial = sessions.find((session) => session.id === initialSessionId);
    return initial ? sessionSlot(initial.title) : 0;
  });
  const [selectedId, setSelectedId] = useState<string | null>(initialSessionId);
  const [followLive, setFollowLive] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const tick = async () => {
      const next = await fetchIngestSessions();
      if (!cancelled && next.length > 0) setSessionList(next);
    };
    const timer = window.setInterval(() => void tick(), 8000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    const pool = multi ? sessionsForSlot(sessionList, activeSlot) : sessionList;
    setSelectedId((current) => {
      if (pinned.current && current && sessionList.some((session) => session.id === current)) {
        return current;
      }
      if (current && pool.some((session) => session.id === current)) {
        if (!pinned.current) {
          const live = pool.find((session) => session.status === "live");
          if (live) return live.id;
        }
        return current;
      }
      if (current && !sessionList.some((session) => session.id === current)) return current;
      return preferredSession(pool)?.id ?? null;
    });
  }, [sessionList, activeSlot, multi]);

  const onLiveSession = useCallback((sessionId: string | null) => {
    if (!sessionId || pinned.current) return;
    setSelectedId(sessionId);
  }, []);

  function chooseSession(id: string) {
    pinned.current = true;
    setFollowLive(false);
    setSelectedId(id);
    const session = sessionList.find((item) => item.id === id);
    if (multi && session) setActiveSlot(sessionSlot(session.title));
  }

  function chooseSlot(index: number) {
    if (!multi || index === activeSlot) return;
    pinned.current = false;
    setFollowLive(true);
    const pool = sessionsForSlot(sessionList, index);
    setSelectedId(preferredSession(pool)?.id ?? null);
    setActiveSlot(index);
  }

  const orderedSessions = sessionsForSlot(sessionList, null);
  const selected = orderedSessions.find((session) => session.id === selectedId) ?? null;
  const label = selected
    ? liveLabel(
        selected,
        multi,
        timeZone,
        locale,
        (n) => t("liveTab", { n }),
        (title, when) => th("sessionWithTitle", { title, when }),
        (when) => th("sessionLive", { when }),
      )
    : null;
  const viewSlot = multi ? (selected ? sessionSlot(selected.title) : activeSlot) : null;

  return (
    <div className="space-y-6">
      <label className="block max-w-md">
        <span className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">
          {t("showingLiveLabel")}
        </span>
        {orderedSessions.length > 1 ? (
          <select
            value={selectedId ?? ""}
            onChange={(event) => chooseSession(event.target.value)}
            className="mt-2 w-full rounded-xl border border-white/10 bg-ink-950/70 px-3 py-2.5 text-sm text-white"
          >
            {selectedId && !orderedSessions.some((session) => session.id === selectedId) ? (
              <option value={selectedId}>{t("liveNow")}</option>
            ) : null}
            {orderedSessions.map((session) => (
              <option key={session.id} value={session.id}>
                {liveLabel(
                  session,
                  multi,
                  timeZone,
                  locale,
                  (n) => t("liveTab", { n }),
                  (title, when) => th("sessionWithTitle", { title, when }),
                  (when) => th("sessionLive", { when }),
                )}
              </option>
            ))}
          </select>
        ) : (
          <p className="mt-1.5 text-sm text-white">{label ?? t("noLiveYet")}</p>
        )}
      </label>

      <LiveMonitor
        initialPlayback={playback}
        initialHighlights={highlights}
        hlsBase="/live/stream"
        pollHighlights
        timeZone={timeZone}
        slot={viewSlot}
        highlightSessionId={selectedId}
        followLive={followLive}
        onLiveSession={onLiveSession}
      />
      {source ? (
        <Card>
          <CardTitle>{t("liveSettingsTitle")}</CardTitle>
          <CardDescription>
            {label ? `${t("settingsMatchLive", { live: label })} ` : null}
            {t("liveSettingsDesc")}
            {multi ? t("liveSettingsMulti", { max: source.max_slots }) : null}
          </CardDescription>
          <div className="mt-5">
            <IngestSourceForm
              source={source}
              activeSlot={multi ? activeSlot : 0}
              onActiveSlotChange={chooseSlot}
            />
          </div>
        </Card>
      ) : null}
    </div>
  );
}
