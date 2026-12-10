import Link from "next/link";
import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { connection } from "next/server";

import { buttonClasses } from "@/components/ui/button";
import { ToastOnMount, type ToastTone } from "@/components/ui/toast";
import { getPublicInfo } from "@/lib/dal";
import { readSession, safeNextPath } from "@/lib/session";

type SearchParams = Promise<Record<string, string | string[] | undefined>>;

function first(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

/** Visitors who already have a session skip the sign-in pages. */
export async function RedirectIfSignedIn() {
  const { access, refresh } = await readSession();
  if (access || refresh) {
    redirect("/dashboard");
  }
  return null;
}

/** Hidden form field carrying a value from the URL (a token, a destination). */
export async function QueryField({
  searchParams,
  name,
  kind = "text",
}: {
  searchParams: SearchParams;
  name: string;
  kind?: "text" | "path";
}) {
  const raw = first((await searchParams)[name]);
  const value = kind === "path" ? safeNextPath(raw) : (raw ?? "");
  return <input type="hidden" name={name} value={value} />;
}

const REASON_KEYS: Record<string, { tone: ToastTone; key: string }> = {
  expired: { tone: "info", key: "reasonExpired" },
  suspended: { tone: "error", key: "reasonSuspended" },
  "password-reset": { tone: "success", key: "reasonPasswordReset" },
  "signed-out": { tone: "success", key: "reasonSignedOut" },
  "google-terms": { tone: "info", key: "reasonGoogleTerms" },
  "google-denied": { tone: "info", key: "reasonGoogleDenied" },
  "google-failed": { tone: "error", key: "reasonGoogleFailed" },
  "google-unavailable": { tone: "error", key: "reasonGoogleUnavailable" },
};

export async function ReasonNotice({ searchParams }: { searchParams: SearchParams }) {
  const reasonKey = REASON_KEYS[first((await searchParams).reason) ?? ""];
  if (!reasonKey) {
    return null;
  }
  const t = await getTranslations("auth");
  return <ToastOnMount tone={reasonKey.tone} message={t(reasonKey.key)} />;
}

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden>
      <path
        fill="#4285F4"
        d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z"
      />
      <path
        fill="#34A853"
        d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.7H.96v2.33A9 9 0 0 0 9 18z"
      />
      <path
        fill="#FBBC05"
        d="M3.97 10.72A5.4 5.4 0 0 1 3.68 9c0-.6.1-1.18.29-1.72V4.95H.96A9 9 0 0 0 0 9c0 1.45.35 2.82.96 4.05l3.01-2.33z"
      />
      <path
        fill="#EA4335"
        d="M9 3.58c1.32 0 2.5.45 3.44 1.35l2.58-2.59C13.46.89 11.43 0 9 0A9 9 0 0 0 .96 4.95l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58z"
      />
    </svg>
  );
}

/** Continuer avec Google. Hidden when the API has no Google OAuth client. */
export async function GoogleSignIn({
  acceptTerms,
  searchParams,
}: {
  acceptTerms: boolean;
  searchParams?: SearchParams;
}) {
  const info = await getPublicInfo();
  if (!info?.meta.capabilities.google_login) {
    return null;
  }
  const t = await getTranslations("auth");
  const raw = searchParams ? first((await searchParams).next) : undefined;
  const next = raw ? safeNextPath(raw, "") : "";
  const params = new URLSearchParams();
  if (acceptTerms) params.set("accept_terms", "1");
  if (next) params.set("next", next);
  const query = params.size ? `?${params}` : "";

  return (
    <div className="mb-6">
      <a
        href={`/auth/google/start${query}`}
        className={buttonClasses({ variant: "secondary", className: "w-full" })}
      >
        <GoogleMark />
        {t("continueWithGoogle")}
      </a>
      {acceptTerms ? (
        <p className="mt-3 text-xs leading-5 text-ink-400">
          {t("googleTermsPrefix")}{" "}
          <Link href="/legal/conditions" className="text-brand-300 hover:text-brand-200">
            {t("acceptTermsTerms")}
          </Link>{" "}
          {t("acceptTermsMiddle")}{" "}
          <Link href="/legal/confidentialite" className="text-brand-300 hover:text-brand-200">
            {t("acceptTermsPrivacy")}
          </Link>
          .
        </p>
      ) : null}
      <div className="mt-6 flex items-center gap-3 text-xs tracking-wide text-ink-500 uppercase">
        <span className="h-px flex-1 bg-white/10" />
        {t("orEmail")}
        <span className="h-px flex-1 bg-white/10" />
      </div>
    </div>
  );
}

/** Password recovery needs e-mail delivery: the link only shows when it works. */
export async function ForgotPasswordLink() {
  await connection();
  const t = await getTranslations("auth");
  const info = await getPublicInfo();
  if (!info?.meta.capabilities.email_delivery) {
    return null;
  }
  return (
    <Link href="/forgot-password" className="text-sm text-brand-300 hover:text-brand-200">
      {t("forgotPassword")}
    </Link>
  );
}