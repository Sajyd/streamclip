import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Suspense, type ReactNode } from "react";

import { LanguageSwitcher } from "@/components/language-switcher";
import { Logo } from "@/components/ui/primitives";

async function AuthChrome({ children }: { children: ReactNode }) {
  const t = await getTranslations("nav");
  const tc = await getTranslations("common");

  return (
    <div className="flex min-h-full flex-1 flex-col items-center justify-center px-4 py-12">
      <div className="mb-8 flex w-full max-w-md items-center justify-between gap-3">
        <Link href="/" aria-label={tc("homeAria")}>
          <Logo className="text-lg" />
        </Link>
        <LanguageSwitcher />
      </div>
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

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-full flex-1 flex-col items-center justify-center px-4 py-12">
          <Logo className="mb-8 text-lg" />
          <main className="surface w-full max-w-md p-6 sm:p-8">
            <div className="h-40 animate-pulse rounded-xl bg-white/5" />
          </main>
        </div>
      }
    >
      <AuthChrome>{children}</AuthChrome>
    </Suspense>
  );
}
