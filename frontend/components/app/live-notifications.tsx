"use client";

import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";

import { markNotificationsReadAction } from "@/app/actions/account";
import { Form, SubmitButton } from "@/components/ui/form";
import { Card, CardDescription, CardTitle } from "@/components/ui/primitives";
import { toast, type ToastTone } from "@/components/ui/toast";
import { cx, formatDateTime } from "@/lib/format";
import { fetchNotifications } from "@/lib/notifications-poll";
import type { Notification, NotificationList } from "@/types/api";

const SEVERITY_DOT: Record<Notification["severity"], string> = {
  info: "bg-brand-400",
  success: "bg-ok-400",
  warning: "bg-warn-400",
  error: "bg-danger-400",
};

type Props = {
  notifications: NotificationList;
  timeZone: string;
  pollMs?: number;
};

const TOAST_TONE: Record<Notification["severity"], ToastTone> = {
  info: "info",
  success: "success",
  warning: "info",
  error: "error",
};

function notificationHref(notification: Notification): string | null {
  const data = notification.data ?? {};
  if (notification.kind === "clip.ready" || notification.kind === "clip.failed") {
    return "/clips";
  }
  const highlightId = typeof data.highlight_id === "string" ? data.highlight_id : null;
  if (notification.kind === "highlight.detected" && highlightId) {
    return `/highlights/${highlightId}`;
  }
  const liveId = typeof data.stream_session_id === "string" ? data.stream_session_id : null;
  if (liveId && /^[0-9a-f-]{36}$/i.test(liveId)) {
    return `/live/${liveId}`;
  }
  return null;
}

export function LiveNotifications({ notifications, timeZone, pollMs = 5000 }: Props) {
  const t = useTranslations("liveUi");
  const [current, setCurrent] = useState(notifications);
  const seen = useRef<Set<string> | null>(null);

  useEffect(() => {
    setCurrent(notifications);
  }, [notifications]);

  useEffect(() => {
    if (seen.current === null) {
      seen.current = new Set(current.items.map((item) => item.id));
      return;
    }
    for (const item of current.items) {
      if (seen.current.has(item.id)) continue;
      seen.current.add(item.id);
      toast(item.title, TOAST_TONE[item.severity]);
    }
  }, [current.items]);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    let running = false;
    const tick = async () => {
      if (document.visibilityState === "hidden" || running) return;
      running = true;
      try {
        const next = await fetchNotifications(controller.signal);
        if (cancelled || !next) return;
        setCurrent((prev) => {
          if (
            prev.unread_count === next.unread_count &&
            prev.items.length === next.items.length &&
            prev.items.every(
              (item, index) =>
                item.id === next.items[index]?.id &&
                item.read_at === next.items[index]?.read_at &&
                item.title === next.items[index]?.title,
            )
          ) {
            return prev;
          }
          return next;
        });
      } finally {
        running = false;
      }
    };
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

  return (
    <Card className="flex h-full flex-col">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">
            {t("activityEyebrow")}
          </p>
          <CardTitle className="mt-2">{t("notificationsTitle")}</CardTitle>
          <CardDescription>
            {current.unread_count > 0
              ? t("unreadCount", { count: current.unread_count })
              : t("allCaughtUp")}
          </CardDescription>
        </div>
        {current.unread_count > 0 ? (
          <Form action={markNotificationsReadAction} className="space-y-0">
            <SubmitButton variant="ghost" size="sm">
              {t("markAllRead")}
            </SubmitButton>
          </Form>
        ) : null}
      </div>
      {current.items.length === 0 ? (
        <p className="mt-6 text-sm text-ink-400">{t("noNotifications")}</p>
      ) : (
        <ul className="mt-4 max-h-56 flex-1 divide-y divide-white/5 overflow-y-auto">
          {current.items.slice(0, 6).map((notification) => {
            const href = notificationHref(notification);
            const body = (
              <>
                <p
                  className={cx(
                    "text-sm",
                    notification.read_at ? "text-ink-200" : "font-medium text-white",
                  )}
                >
                  {notification.title}
                </p>
                <p className="mt-0.5 line-clamp-2 text-sm leading-relaxed text-ink-300">
                  {notification.body}
                </p>
                <p className="mt-1 text-xs text-ink-500">
                  {formatDateTime(notification.created_at, timeZone)}
                  {href ? ` · ${t("open")}` : null}
                </p>
              </>
            );
            return (
              <li key={notification.id} className="flex gap-3 py-3 first:pt-1">
                <span
                  aria-hidden
                  className={cx(
                    "mt-1.5 size-2 shrink-0 rounded-full",
                    notification.read_at ? "bg-ink-600" : SEVERITY_DOT[notification.severity],
                  )}
                />
                <div className="min-w-0 flex-1">
                  {href ? (
                    <a href={href} className="block rounded-lg hover:bg-white/[0.03]">
                      {body}
                    </a>
                  ) : (
                    body
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      )}
    </Card>
  );
}
