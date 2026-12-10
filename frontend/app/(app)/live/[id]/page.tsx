import type { Metadata } from "next";
import { getLocale, getTranslations } from "next-intl/server";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";

import { highlightMediaUrlAction } from "@/app/actions/highlights";
import { LiveHighlightStudio } from "@/components/app/live-highlight-studio";
import { buttonClasses } from "@/components/ui/button";
import { Badge, Card, Skeleton } from "@/components/ui/primitives";
import type { Locale } from "@/i18n/config";
import {
  getBillingOverview,
  getHighlights,
  getIngestSession,
  requireSession,
} from "@/lib/dal";
import { formatDateTime, formatDuration } from "@/lib/format";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("live");
  return { title: t("metaTitle") };
}

type Props = { params: Promise<{ id: string }> };

async function LiveDetail({ params }: Props) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) notFound();
  const path = `/live/${id}`;
  const locale = (await getLocale()) as Locale;
  const t = await getTranslations("live");
  const tc = await getTranslations("common");
  const { token, me } = await requireSession(path);
  if (!me.capabilities.ingest_keys) notFound();

  const session = await getIngestSession(token, path, id);
  if (!session) notFound();

  const [highlights, overview] = await Promise.all([
    getHighlights(token, path, {
      stream_session_id: id,
      sort: "date",
      order: "desc",
      limit: 50,
      summary: true,
    }),
    getBillingOverview(token, path),
  ]);

  const timeZone = me.user.timezone;
  const title = session.title?.trim() || t("untitled");
  const emDash = tc("emDash");

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">{t("eyebrow")}</p>
          <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">{title}</h1>
          <p className="mt-1.5 text-sm text-ink-300">{t("detailSubtitle")}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link href="/live" className={buttonClasses({ variant: "secondary", size: "sm" })}>
            {t("backToLive")}
          </Link>
          <Link
            href={`/highlights?live=${id}`}
            className={buttonClasses({ variant: "secondary", size: "sm" })}
          >
            {t("filteredGallery")}
          </Link>
        </div>
      </div>

      <Card className="space-y-3 p-5">
        <div className="flex flex-wrap items-center gap-2">
          <Badge tone={session.status === "live" ? "ok" : "neutral"}>{session.status}</Badge>
          {session.protocol ? (
            <span className="text-xs uppercase text-ink-400">{session.protocol}</span>
          ) : null}
        </div>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1.5 text-sm">
          <dt className="text-ink-400">{t("created")}</dt>
          <dd className="text-ink-100">{formatDateTime(session.created_at, timeZone, locale)}</dd>
          <dt className="text-ink-400">{t("started")}</dt>
          <dd className="text-ink-100">
            {session.started_at ? formatDateTime(session.started_at, timeZone, locale) : emDash}
          </dd>
          <dt className="text-ink-400">{t("ended")}</dt>
          <dd className="text-ink-100">
            {session.ended_at ? formatDateTime(session.ended_at, timeZone, locale) : emDash}
          </dd>
          <dt className="text-ink-400">{t("processed")}</dt>
          <dd className="text-ink-100">
            {formatDuration(Math.floor(session.processed_ms / 1000))} ·{" "}
            {t("clipCount", { count: session.clips_count })} ·{" "}
            {t("highlightCount", { count: highlights.total })}
          </dd>
        </dl>
      </Card>

      <LiveHighlightStudio
        liveId={id}
        highlights={highlights.items}
        mediaUrlAction={highlightMediaUrlAction}
        showWatermark={!overview.is_paid}
        timeZone={timeZone}
      />
    </div>
  );
}

export default function LiveDetailPage(props: Props) {
  return (
    <Suspense
      fallback={
        <div className="space-y-4" aria-busy>
          <Skeleton className="h-40 rounded-3xl" />
          <Skeleton className="h-96 rounded-3xl" />
        </div>
      }
    >
      <LiveDetail params={props.params} />
    </Suspense>
  );
}