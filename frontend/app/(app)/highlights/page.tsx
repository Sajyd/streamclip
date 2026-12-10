import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { highlightMediaUrlAction } from "@/app/actions/highlights";
import { HighlightsBrowser } from "@/components/app/highlights-browser";
import { Skeleton } from "@/components/ui/primitives";
import {
  getBillingOverview,
  getHighlights,
  getIngestSessions,
  requireSession,
} from "@/lib/dal";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("highlights");
  return { title: t("metaTitle") };
}

const PATH = "/highlights";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  return Array.isArray(value) ? (value[0] ?? "") : (value ?? "");
}

async function HighlightsContent({ searchParams }: { searchParams: SearchParams }) {
  const { token, me } = await requireSession(PATH);
  const query = await searchParams;
  const liveFilter = one(query.live);
  const liveId = /^[0-9a-f-]{36}$/i.test(liveFilter) ? liveFilter : null;

  const [highlights, overview, sessions] = await Promise.all([
    getHighlights(token, PATH, {
      sort: "date",
      order: "desc",
      limit: 12,
      summary: true,
      ...(liveId ? { stream_session_id: liveId } : {}),
    }),
    getBillingOverview(token, PATH),
    me.capabilities.ingest_keys
      ? getIngestSessions(token, PATH)
      : Promise.resolve([]),
  ]);
  return (
    <HighlightsBrowser
      initial={highlights}
      sessions={sessions}
      mediaUrlAction={highlightMediaUrlAction}
      showWatermark={!overview.is_paid}
      timeZone={me.user.timezone}
      initialLiveId={liveId}
    />
  );
}

async function HighlightsLoadingFallback() {
  const t = await getTranslations("highlights");
  return (
    <div aria-busy aria-label={t("loadingAria")}>
      <Skeleton className="h-96 rounded-3xl" />
    </div>
  );
}

export default async function HighlightsPage({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("highlights");

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">{t("title")}</h1>
        <p className="mt-1 text-sm text-ink-300">{t("subtitle")}</p>
      </div>
      <Suspense fallback={<HighlightsLoadingFallback />}>
        <HighlightsContent searchParams={searchParams} />
      </Suspense>
    </div>
  );
}