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

async function ClipsContent() {
  const { token, me } = await requireSession(PATH);
  const [clips, social] = await Promise.all([
    getClips(token, PATH),
    getSocialAccounts(token, PATH),
  ]);
  const platforms = social.items
    .filter((account) => account.status === "connected")
    .map((account) => account.platform);
  return <ClipsLibrary initial={clips} timeZone={me.user.timezone} platforms={platforms} />;
}

async function ClipsLoadingFallback() {
  const t = await getTranslations("clips");
  return (
    <div aria-busy aria-label={t("loadingAria")}>
      <Skeleton className="h-64 rounded-3xl" />
    </div>
  );
}

export default async function ClipsPage() {
  const t = await getTranslations("clips");

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-white">{t("title")}</h1>
        <p className="mt-1 text-sm text-ink-300">{t("subtitle")}</p>
      </div>
      <Suspense fallback={<ClipsLoadingFallback />}>
        <ClipsContent />
      </Suspense>
    </div>
  );
}