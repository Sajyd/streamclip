import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import Link from "next/link";
import { notFound } from "next/navigation";
import { Suspense } from "react";

import { highlightMediaUrlAction } from "@/app/actions/highlights";
import { HighlightPlayer } from "@/components/app/highlight-player";
import { buttonClasses } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/primitives";
import { getBillingOverview, getHighlight, requireSession } from "@/lib/dal";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("highlights");
  return { title: t("detailMetaTitle") };
}

type Props = { params: Promise<{ id: string }> };

async function HighlightDetail({ params }: Props) {
  const { id } = await params;
  if (!/^[0-9a-f-]{36}$/i.test(id)) notFound();
  const path = `/highlights/${id}`;
  const t = await getTranslations("highlights");
  const { token, me } = await requireSession(path);
  const highlight = await getHighlight(token, path, id);
  if (!highlight) notFound();
  const overview = await getBillingOverview(token, path);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-xs font-medium tracking-[0.16em] text-ink-400 uppercase">{t("eyebrow")}</p>
          <h1 className="mt-2 text-2xl font-semibold tracking-tight text-white">{highlight.title}</h1>
          <p className="mt-1 text-sm text-ink-300">{highlight.description}</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Link
            href={`/live/${highlight.stream_session_id}`}
            className={buttonClasses({ variant: "secondary", size: "sm" })}
          >
            {highlight.live_title?.trim() || t("viewLive")}
          </Link>
          <Link href="/highlights" className={buttonClasses({ variant: "secondary", size: "sm" })}>
            {t("allHighlights")}
          </Link>
        </div>
      </div>
      <HighlightPlayer
        highlight={highlight}
        mediaUrlAction={highlightMediaUrlAction}
        showWatermark={!overview.is_paid}
        styleControl
        timeZone={me.user.timezone}
        liveId={highlight.stream_session_id}
      />
    </div>
  );
}

export default function HighlightPage(props: Props) {
  return (
    <Suspense fallback={<Skeleton className="h-96 rounded-3xl" />}>
      <HighlightDetail params={props.params} />
    </Suspense>
  );
}