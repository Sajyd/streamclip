import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { ButtonLink } from "@/components/ui/button";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("errors");
  return { title: t("metadataNotFound") };
}

/**
 * The app shell already renders its navigation. The root not-found page also
 * includes the marketing header, so a missing app resource would show both.
 */
export default async function AppNotFound() {
  const t = await getTranslations("errors");

  return (
    <div className="mx-auto flex max-w-xl flex-col items-center py-16 text-center">
      <p className="text-sm font-medium text-brand-300">{t("notFoundCode")}</p>
      <h1 className="mt-2 text-2xl font-semibold tracking-tight text-white">{t("notFoundTitle")}</h1>
      <p className="mt-3 text-ink-300">{t("notFoundBody")}</p>
      <ButtonLink href="/dashboard" className="mt-8">
        {t("backDashboard")}
      </ButtonLink>
    </div>
  );
}