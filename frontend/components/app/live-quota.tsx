"use client";

import { useEffect, useState } from "react";

import { QuotaSummary } from "@/components/app/billing-widgets";
import { fetchBillingOverview } from "@/lib/billing-poll";
import type { BillingOverview } from "@/types/api";

function quotaSnapshot(overview: BillingOverview): string {
  const { quota } = overview;
  return [
    overview.status,
    overview.is_paid,
    overview.payment_failed,
    overview.cancel_at_period_end,
    overview.plan.name,
    quota.consumed_seconds,
    quota.remaining_seconds,
    quota.warning,
    quota.exhausted,
  ].join("|");
}

type Props = {
  overview: BillingOverview;
  timeZone: string;
  pollMs?: number;
};

export function LiveQuota({ overview, timeZone, pollMs = 5000 }: Props) {
  const [current, setCurrent] = useState(overview);

  useEffect(() => {
    setCurrent(overview);
  }, [overview]);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();
    let running = false;
    const tick = async () => {
      if (document.visibilityState === "hidden" || running) return;
      running = true;
      try {
        const next = await fetchBillingOverview(controller.signal);
        if (cancelled || !next) return;
        setCurrent((prev) => (quotaSnapshot(prev) === quotaSnapshot(next) ? prev : next));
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

  return <QuotaSummary overview={current} timeZone={timeZone} />;
}
