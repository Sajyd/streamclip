import { redirect } from "next/navigation";
import { Suspense, type ReactNode } from "react";

import { logoutAction } from "@/app/actions/auth";
import { AppNav } from "@/components/app/app-nav";
import { buttonClasses } from "@/components/ui/button";
import { Logo, Skeleton } from "@/components/ui/primitives";
import { loadSession } from "@/lib/dal";

async function UserMenu() {
  const session = await loadSession();
  if (session.status !== "authenticated") {
    // The page itself redirects to sign-in or to the session refresh.
    return null;
  }
  const { user, organization } = session.me;
  return (
    <div className="flex items-center gap-3">
      {user.platform_role === "user" ? null : (
        <a
          href="/admin"
          className="rounded-lg px-2.5 py-1.5 text-sm text-ink-300 transition-colors hover:bg-white/5 hover:text-white"
        >
          Administration
        </a>
      )}
      <div className="hidden text-right leading-tight sm:block">
        <p className="max-w-48 truncate text-sm font-medium text-white">
          {user.display_name || user.email}
        </p>
        <p className="max-w-48 truncate text-xs text-ink-400">{organization.name}</p>
      </div>
      <form action={logoutAction}>
        <button
          type="submit"
          className={buttonClasses({
            variant: "secondary",
            size: "sm",
            className: "relative z-10 min-h-11 min-w-11 touch-manipulation px-3.5",
          })}
        >
          Déconnexion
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

export default function AppLayout({ children }: { children: ReactNode }) {
  return (
    <div className="page-glow flex min-h-full flex-1 flex-col">
      <header className="sticky top-0 z-[80] border-b border-white/5 bg-ink-950/95 shadow-[0_8px_30px_-20px_rgba(0,19,222,0.4)]">
        <div className="mx-auto flex h-16 w-full max-w-6xl items-center justify-between gap-4 px-4 sm:px-6">
          <div className="flex min-w-0 items-center gap-6">
            <a href="/dashboard" aria-label="STREAMCLIP — tableau de bord" className="shrink-0">
              <Logo />
            </a>
            <div className="hidden md:block">
              <Suspense fallback={<Skeleton className="h-8 w-64" />}>
                <AppNav />
              </Suspense>
            </div>
          </div>
          <Suspense fallback={<Skeleton className="h-8 w-28" />}>
            <UserMenu />
          </Suspense>
        </div>
        <div className="border-t border-white/5 px-4 py-2 md:hidden">
          <Suspense fallback={<Skeleton className="h-8 w-full" />}>
            <AppNav />
          </Suspense>
        </div>
      </header>
      <main className="mx-auto w-full max-w-6xl flex-1 px-4 py-8 sm:px-6 sm:py-10">
        <Suspense fallback={<Skeleton className="h-64 w-full" />}>
          <OnboardingGate>{children}</OnboardingGate>
        </Suspense>
      </main>
    </div>
  );
}
