"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { saveOnboardingAction } from "@/app/actions/onboarding";
import { Badge } from "@/components/ui/primitives";
import { toast } from "@/components/ui/toast";
import { fetchIngestSessions, sessionSlot } from "@/lib/live-poll";
import type { StreamSession } from "@/types/api";

const LIVE_STATUSES = new Set(["pending", "live"]);
const RECONNECTING_STATUSES = new Set(["interrupted"]);

function forSlot(sessions: StreamSession[], slot: number | null) {
  if (slot == null) return sessions;
  return sessions.filter((session) => sessionSlot(session.title) === slot);
}

function findLive(sessions: StreamSession[]) {
  return sessions.find((session) => LIVE_STATUSES.has(session.status));
}

function findReconnecting(sessions: StreamSession[]) {
  return sessions.find((session) => RECONNECTING_STATUSES.has(session.status));
}

export function LiveDetector({
  sessions: initialSessions,
  onDetected,
  pollMs = 4000,
  persistDetection = true,
  slot = null,
}: {
  sessions: StreamSession[];
  onDetected?: () => void;
  pollMs?: number;
  /** Dashboard is past onboarding — skip the server action that blocks navigation. */
  persistDetection?: boolean;
  /** When set, only this live tab can show “live detected”. */
  slot?: number | null;
}) {
  const t = useTranslations("liveUi");
  const [sessions, setSessions] = useState(initialSessions);
  const announced = useRef(false);
  const scoped = forSlot(sessions, slot);
  const live = findLive(scoped);
  const reconnecting = !live ? findReconnecting(scoped) : undefined;
  const active = live ?? reconnecting;

  useEffect(() => {
    setSessions(initialSessions);
  }, [initialSessions]);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    let running = false;
    const tick = async () => {
      if (document.visibilityState === "hidden" || running) return;
      running = true;
      try {
        const next = await fetchIngestSessions(controller.signal);
        if (cancelled) return;
        setSessions((prev) => {
          if (
            prev.length === next.length &&
            prev.every(
              (session, index) =>
                session.id === next[index]?.id &&
                session.status === next[index]?.status &&
                session.title === next[index]?.title,
            )
          ) {
            return prev;
          }
          return next;
        });
      } catch {
        // Keep last known state on transient failures.
      } finally {
        running = false;
      }
    };
    void tick();
    const timer = window.setInterval(() => void tick(), pollMs);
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
  }, [pollMs]);

  useEffect(() => {
    if (!active || announced.current) return;
    announced.current = true;
    toast(live ? t("toastLiveDetected") : t("toastReconnecting"), "success");
    if (!persistDetection) {
      onDetected?.();
      return;
    }
    void saveOnboardingAction({ live_detected: true, step: "live" }).then(() => {
      onDetected?.();
    });
  }, [active, live, onDetected, persistDetection, t]);

  if (live) {
    return (
      <div className="flex items-center gap-3 rounded-2xl border border-ok-500/40 bg-ok-500/10 px-4 py-3.5">
        <span className="relative flex size-3">
          <span className="absolute inline-flex size-full animate-ping rounded-full bg-ok-400 opacity-60" />
          <span className="relative inline-flex size-3 rounded-full bg-ok-400" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-ok-400">{t("detectedTitle")}</p>
          <p className="text-sm text-ink-200">{t("detectedBody")}</p>
        </div>
        <Badge tone="ok">{t("onAir")}</Badge>
      </div>
    );
  }

  if (reconnecting) {
    return (
      <div className="flex items-center gap-3 rounded-2xl border border-warn-400/40 bg-warn-400/10 px-4 py-3.5">
        <span className="relative flex size-3">
          <span className="absolute inline-flex size-full animate-ping rounded-full bg-warn-400 opacity-60" />
          <span className="relative inline-flex size-3 rounded-full bg-warn-400" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-semibold text-warn-400">{t("reconnectTitle")}</p>
          <p className="text-sm text-ink-200">{t("reconnectBody")}</p>
        </div>
        <Badge tone="warn">{t("reconnectBadge")}</Badge>
      </div>
    );
  }

  return (
    <div className="flex items-center gap-3 rounded-2xl border border-brand-500/30 bg-brand-500/10 px-4 py-3.5">
      <span className="size-3 shrink-0 animate-pulse rounded-full bg-brand-400" />
      <div className="min-w-0">
        <p className="text-sm font-semibold text-brand-200">{t("waitingTitle")}</p>
        <p className="text-sm text-ink-200">{t("waitingBody")}</p>
      </div>
    </div>
  );
}