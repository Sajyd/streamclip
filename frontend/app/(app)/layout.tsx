import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { Suspense, type ReactNode } from "react";

import { logoutAction } from "@/app/actions/auth";
import { AppNav } from "@/components/app/app-nav";
import { LanguageSwitcher } from "@/components/language-switcher";
import { buttonClasses } from "@/components/ui/button";
import { Logo, Skeleton } from "@/components/ui/primitives";
import { loadSession } from "@/lib/dal";

async function UserMenu() {
  const session = await loadSession();
  if (session.status !== "authenticated") {
    // The page itself redirects to sign-in or to the session refresh.
    return null;
  }
  const tNav = await getTranslations("nav");
  const { user, organization } = session.me;
  return (
    <div className="flex shrink-0 items-center gap-2 sm:gap-3">
      {user.platform_role === "user" ? null : (
        <a
          href="/admin"
          className="hidden rounded-lg px-2.5 py-1.5 text-sm text-ink-300 transition-colors hover:bg-white/5 hover:text-white lg:inline"
        >
          {tNav("admin")}
        </a>
      )}
      <LanguageSwitcher />
      <div className="hidden min-w-0 text-right leading-tight lg:block">
        <p className="max-w-36 truncate text-sm font-medium text-white xl:max-w-48">
          {user.display_name || user.email}
        </p>
        <p className="max-w-36 truncate text-xs text-ink-400 xl:max-w-48">{organization.name}</p>
      </div>
      <form action={logoutAction}>
        <button
          type="submit"
          className={buttonClasses({
            variant: "secondary",
            size: "sm",
            className: "relative z-10 min-h-11 touch-manipulation px-3 sm:px-3.5",
          })}
        >
          {tNav("logout")}
        </button>
      </form>
    </div>
  );
}

/** Session read must sit under Suspense so the layout shell can prerender. */
async function OnboardingGate({ children }: { children: ReactNode }) {
  const session = await loadSession();
  if (session.status === "authenticated" && !session.me.onboarding.completed) {
    redirect("/onboarding");
  }
  return children;
}

async function AppHeaderBrand() {
  const tc = await getTranslations("common");
  return (
    <a href="/dashboard" aria-label={tc("dashboardAria")} className="shrink-0">
      <Logo />
    </a>
  );
}

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <div className="page-glow flex min-h-full flex-1 flex-col">
      <header className="sticky top-0 z-[195] isolate border-b border-white/5 bg-ink-950/95 shadow-[0_8px_30px_-20px_rgba(0,19,222,0.4)]">
        <div className="mx-auto flex min-h-16 w-full max-w-6xl items-center justify-between gap-3 px-4 py-2 sm:gap-4 sm:px-6">
          <Suspense fallback={<Skeleton className="h-8 w-28" />}>
            <AppHeaderBrand />
          </Suspense>
          <div className="relative z-30 hidden min-w-0 flex-1 justify-center xl:flex">
            <Suspense fallback={<Skeleton className="h-8 w-64" />}>
              <AppNav />
            </Suspense>
          </div>
          <Suspense fallback={<Skeleton className="h-8 w-28" />}>
            <UserMenu />
          </Suspense>
        </div>
        <div className="relative z-30 border-t border-white/5 xl:hidden">
          <div className="mx-auto max-w-6xl px-4 py-2 sm:px-6">
            <Suspense fallback={<Skeleton className="h-8 w-full" />}>
              <AppNav />
            </Suspense>
          </div>
        </div>
      </header>
      <main className="relative z-0 mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6 sm:py-10">
        <Suspense fallback={<Skeleton className="h-64 w-full" />}>
          <OnboardingGate>{children}</OnboardingGate>
        </Suspense>
      </main>
    </div>
  );
}