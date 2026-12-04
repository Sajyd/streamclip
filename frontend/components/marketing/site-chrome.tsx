import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { LanguageSwitcher } from "@/components/language-switcher";
import { ButtonLink } from "@/components/ui/button";
import { Logo } from "@/components/ui/primitives";

export async function SiteHeader() {
  const t = await getTranslations("nav");
  const tc = await getTranslations("common");

  const navigation = [
    { href: "/#fonctionnement", label: t("howItWorks") },
    { href: "/#fonctionnalites", label: t("features") },
    { href: "/#tarifs", label: t("pricing") },
    { href: "/#faq", label: t("faq") },
  ];

  return (
    <header className="sticky top-0 z-40 border-b border-white/5 bg-ink-950/75 shadow-[0_8px_30px_-20px_rgba(0,19,222,0.4)] backdrop-blur-xl">
      <div className="mx-auto flex h-16 w-full max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
        <Link href="/" aria-label={tc("homeAria")} className="shrink-0">
          <Logo />
        </Link>
        <nav aria-label={t("main")} className="hidden items-center gap-1 md:flex">
          {navigation.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className="rounded-lg px-3 py-1.5 text-sm text-ink-300 transition-colors hover:bg-white/5 hover:text-white"
            >
              {item.label}
            </Link>
          ))}
        </nav>
        <div className="flex items-center gap-2">
          <LanguageSwitcher />
          <ButtonLink href="/login" variant="ghost" size="sm">
            {t("login")}
          </ButtonLink>
          <ButtonLink href="/register" size="sm">
            {t("createAccount")}
          </ButtonLink>
        </div>
      </div>
    </header>
  );
}

export async function SiteFooter() {
  const t = await getTranslations("nav");
  const tf = await getTranslations("footer");

  return (
    <footer className="mt-auto border-t border-white/5">
      <div className="mx-auto flex w-full max-w-6xl flex-col gap-8 px-4 py-12 sm:px-6 md:flex-row md:items-start md:justify-between">
        <div>
          <Logo />
          <p className="mt-3 max-w-sm text-sm leading-relaxed text-ink-400">{tf("blurb")}</p>
        </div>
        <div className="flex flex-col items-start gap-4 sm:items-end">
          <LanguageSwitcher />
          <nav aria-label={tf("legalNav")} className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
            <Link href="/legal/conditions" className="text-ink-400 transition-colors hover:text-white">
              {t("terms")}
            </Link>
            <Link
              href="/legal/confidentialite"
              className="text-ink-400 transition-colors hover:text-white"
            >
              {t("privacy")}
            </Link>
            <Link href="/#tarifs" className="text-ink-400 transition-colors hover:text-white">
              {t("pricing")}
            </Link>
          </nav>
        </div>
      </div>
    </footer>
  );
}
