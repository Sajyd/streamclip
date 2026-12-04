import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { SiteFooter, SiteHeader } from "@/components/marketing/site-chrome";
import { ButtonLink } from "@/components/ui/button";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("errors");
  return { title: t("notFoundTitle") };
}

export default async function NotFound() {
  const t = await getTranslations("errors");

  return (
    <>
      <SiteHeader />
      <main className="mx-auto flex w-full max-w-xl flex-1 flex-col items-center justify-center px-4 py-24 text-center">
        <p className="text-sm font-medium text-brand-300">{t("notFoundCode")}</p>
        <h1 className="mt-2 text-3xl font-semibold tracking-tight text-white">{t("notFoundTitle")}</h1>
        <p className="mt-4 text-ink-300">{t("notFoundBody")}</p>
        <ButtonLink href="/" className="mt-8">
          {t("backHome")}
        </ButtonLink>
      </main>
      <SiteFooter />
    </>
  );
}
