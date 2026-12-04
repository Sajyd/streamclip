import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";

import { forgotPasswordAction } from "@/app/actions/auth";
import { Field, Form, SubmitButton } from "@/components/ui/form";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("auth");
  return { title: t("forgotTitle") };
}

export default async function ForgotPasswordPage() {
  const t = await getTranslations("auth");

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight text-white">{t("forgotTitle")}</h1>
      <p className="mt-2 mb-6 text-sm text-ink-300">{t("forgotSubtitle")}</p>
      <Form action={forgotPasswordAction}>
        <Field name="email" type="email" label={t("email")} autoComplete="email" required />
        <SubmitButton className="w-full" pendingLabel={t("forgotPending")}>
          {t("forgotSubmit")}
        </SubmitButton>
      </Form>
      <p className="mt-6 text-sm text-ink-300">
        <Link href="/login" className="text-brand-300 hover:text-brand-200">
          {t("backToLogin")}
        </Link>
      </p>
    </>
  );
}
