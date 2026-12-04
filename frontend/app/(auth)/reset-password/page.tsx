import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { resetPasswordAction } from "@/app/actions/auth";
import { QueryField } from "@/components/auth/auth-helpers";
import { Field, Form, SubmitButton } from "@/components/ui/form";
import { PASSWORD_MIN_LENGTH } from "@/lib/constants";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("auth");
  return { title: t("resetTitle"), robots: { index: false } };
}

export default async function ResetPasswordPage({ searchParams }: PageProps<"/reset-password">) {
  const t = await getTranslations("auth");

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight text-white">{t("resetTitle")}</h1>
      <p className="mt-2 mb-6 text-sm text-ink-300">{t("resetSubtitle")}</p>
      <Form action={resetPasswordAction}>
        <Suspense fallback={null}>
          <QueryField searchParams={searchParams} name="token" />
        </Suspense>
        <Field
          name="password"
          type="password"
          label={t("newPassword")}
          autoComplete="new-password"
          minLength={PASSWORD_MIN_LENGTH}
          required
          hint={t("resetPasswordHint", { min: PASSWORD_MIN_LENGTH })}
        />
        <SubmitButton className="w-full" pendingLabel={t("resetPending")}>
          {t("resetSubmit")}
        </SubmitButton>
      </Form>
      <p className="mt-6 text-sm text-ink-300">
        <Link href="/forgot-password" className="text-brand-300 hover:text-brand-200">
          {t("requestNewLink")}
        </Link>
      </p>
    </>
  );
}
