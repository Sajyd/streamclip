import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { SiteFooter, SiteHeader } from "@/components/marketing/site-chrome";
import { ButtonLink } from "@/components/ui/button";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("errors");
  return { title: t("metadataUnavailable"), robots: { index: false } };
}

export default async function UnavailablePage() {
  const t = await getTranslations("errors");
  const tc = await getTranslations("common");

  return (
    <>
      <SiteHeader />
      <main className="mx-auto flex w-full max-w-xl flex-1 flex-col items-center justify-center px-4 py-24 text-center">
        <h1 className="text-3xl font-semibold tracking-tight text-white">
          {t("serviceUnavailableTitle")}
        </h1>
        <p className="mt-4 text-ink-300">{t("serviceUnavailableBody")}</p>
        <ButtonLink href="/dashboard" className="mt-8">
          {tc("retry")}
        </ButtonLink>
      </main>
      <SiteFooter />
    </>
  );
}