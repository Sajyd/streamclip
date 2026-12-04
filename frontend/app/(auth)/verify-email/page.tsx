import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { verifyEmailAction } from "@/app/actions/auth";
import { QueryField } from "@/components/auth/auth-helpers";
import { Form, SubmitButton } from "@/components/ui/form";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("auth");
  return { title: t("verifyTitle"), robots: { index: false } };
}

export default async function VerifyEmailPage({ searchParams }: PageProps<"/verify-email">) {
  const t = await getTranslations("auth");

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight text-white">{t("verifyTitle")}</h1>
      <p className="mt-2 mb-6 text-sm text-ink-300">{t("verifySubtitle")}</p>
      {/* Confirmed by an explicit action, not by merely opening the link:
          mail scanners that pre-load links cannot consume the token. */}
      <Form action={verifyEmailAction}>
        <Suspense fallback={null}>
          <QueryField searchParams={searchParams} name="token" />
        </Suspense>
        <SubmitButton className="w-full" pendingLabel={t("verifyPending")}>
          {t("verifySubmit")}
        </SubmitButton>
      </Form>
      <p className="mt-6 text-sm text-ink-300">
        <Link href="/dashboard" className="text-brand-300 hover:text-brand-200">
          {t("goToWorkspace")}
        </Link>
      </p>
    </>
  );
}
