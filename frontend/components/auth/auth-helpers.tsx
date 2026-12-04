import Link from "next/link";
import { redirect } from "next/navigation";
import { getTranslations } from "next-intl/server";
import { connection } from "next/server";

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
};

export async function ReasonNotice({ searchParams }: { searchParams: SearchParams }) {
  const reasonKey = REASON_KEYS[first((await searchParams).reason) ?? ""];
  if (!reasonKey) {
    return null;
  }
  const t = await getTranslations("auth");
  return <ToastOnMount tone={reasonKey.tone} message={t(reasonKey.key)} />;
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