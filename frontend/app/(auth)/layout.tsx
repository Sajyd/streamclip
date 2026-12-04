import Link from "next/link";
import { getTranslations } from "next-intl/server";
import type { ReactNode } from "react";

import { LanguageSwitcher } from "@/components/language-switcher";
import { Logo } from "@/components/ui/primitives";

export default async function AuthLayout({ children }: { children: ReactNode }) {
  const t = await getTranslations("nav");
  const tc = await getTranslations("common");

  return (
    <div className="flex min-h-full flex-1 flex-col items-center justify-center px-4 py-12">
      <LanguageSwitcher className="mb-4" />
      <Link href="/" aria-label={tc("homeAria")} className="mb-8">
        <Logo className="text-lg" />
      </Link>
      <main className="surface w-full max-w-md p-6 sm:p-8">{children}</main>
      <p className="mt-6 text-center text-xs text-ink-500">
        <Link href="/legal/conditions" className="hover:text-ink-300">
          {t("terms")}
        </Link>
        {" · "}
        <Link href="/legal/confidentialite" className="hover:text-ink-300">
          {t("privacy")}
        </Link>
      </p>
    </div>
  );
}