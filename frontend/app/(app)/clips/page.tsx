import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { ClipsLibrary } from "@/components/app/clips-library";
import { Skeleton } from "@/components/ui/primitives";
import { getClips, getSocialAccounts, requireSession } from "@/lib/dal";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("clips");
  return { title: t("metaTitle") };
}

const PATH = "/clips";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function one(value: string | string[] | undefined): string {
  return Array.isArray(value) ? (value[0] ?? "") : (value ?? "");
}

async function ClipsContent({ searchParams }: { searchParams: SearchParams }) {
  const { token, me } = await requireSession(PATH);
  const clipId = one((await searchParams).clip);
  const focusClipId = /^[0-9a-f-]{36}$/i.test(clipId) ? clipId : null;
  const [clips, social] = await Promise.all([
    getClips(token, PATH, focusClipId),
    getSocialAccounts(token, PATH),
  ]);
  const platforms = social.items
    .filter((account) => account.status === "connected")
    .map((account) => account.platform);
  return (
    <ClipsLibrary
      initial={clips}
      timeZone={me.user.timezone}
      platforms={platforms}
      focusClipId={focusClipId}
    />
  );
}

async function ClipsLoadingFallback() {
  const t = await getTranslations("clips");
  return (
    <div aria-busy aria-label={t("loadingAria")}>
      <Skeleton className="h-64 rounded-3xl" />
    </div>
  );
}

export default async function ClipsPage({ searchParams }: { searchParams: SearchParams }) {
  const t = await getTranslations("clips");

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">{t("title")}</h1>
        <p className="mt-1 text-sm text-ink-300">{t("subtitle")}</p>
      </div>
      <Suspense fallback={<ClipsLoadingFallback />}>
        <ClipsContent searchParams={searchParams} />
      </Suspense>
    </div>
  );
}