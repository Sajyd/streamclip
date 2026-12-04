import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { registerAction } from "@/app/actions/auth";
import { RedirectIfSignedIn } from "@/components/auth/auth-helpers";
import { Checkbox, Field, Form, SubmitButton } from "@/components/ui/form";
import { PASSWORD_MIN_LENGTH } from "@/lib/constants";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("auth");
  return { title: t("registerTitle") };
}

export default async function RegisterPage() {
  const t = await getTranslations("auth");

  return (
    <>
      <Suspense fallback={null}>
        <RedirectIfSignedIn />
      </Suspense>
      <h1 className="text-2xl font-semibold tracking-tight text-white">{t("registerTitle")}</h1>
      <p className="mt-2 mb-6 text-sm text-ink-300">{t("registerSubtitle")}</p>
      <Form action={registerAction}>
        <Field
          name="display_name"
          label={t("displayName")}
          autoComplete="nickname"
          maxLength={120}
          hint={t("displayNameHint")}
        />
        <Field name="email" type="email" label={t("email")} autoComplete="email" required />
        <Field
          name="password"
          type="password"
          label={t("password")}
          autoComplete="new-password"
          minLength={PASSWORD_MIN_LENGTH}
          required
          hint={t("passwordHint", { min: PASSWORD_MIN_LENGTH })}
        />
        <Checkbox name="accept_terms" required>
          {t("acceptTermsPrefix")}{" "}
          <Link href="/legal/conditions" className="text-brand-300 hover:text-brand-200">
            {t("acceptTermsTerms")}
          </Link>{" "}
          {t("acceptTermsMiddle")}{" "}
          <Link href="/legal/confidentialite" className="text-brand-300 hover:text-brand-200">
            {t("acceptTermsPrivacy")}
          </Link>
          .
        </Checkbox>
        <SubmitButton className="w-full" pendingLabel={t("registerPending")}>
          {t("registerSubmit")}
        </SubmitButton>
      </Form>
      <p className="mt-6 text-sm text-ink-300">
        {t("haveAccount")}{" "}
        <Link href="/login" className="text-brand-300 hover:text-brand-200">
          {t("signInLink")}
        </Link>
      </p>
    </>
  );
}