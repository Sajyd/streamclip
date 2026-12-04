import Link from "next/link";
import { getTranslations } from "next-intl/server";
import type { ReactNode } from "react";

import { LanguageSwitcher } from "@/components/language-switcher";
import { Logo } from "@/components/ui/primitives";

export default async function OnboardingLayout({ children }: { children: ReactNode }) {
  const t = await getTranslations("common");
  return (
    <div className="page-glow flex min-h-full flex-1 flex-col">
      <header className="border-b border-white/5 bg-ink-950/70 backdrop-blur-xl">
        <div className="mx-auto flex h-14 w-full max-w-3xl items-center justify-between gap-3 px-4 sm:px-6">
          <Link href="/onboarding" aria-label={t("homeAria")}>
            <Logo />
          </Link>
          <LanguageSwitcher />
        </div>
      </header>
      <main className="mx-auto w-full max-w-3xl flex-1 px-4 py-8 sm:px-6 sm:py-12">{children}</main>
    </div>
  );
}