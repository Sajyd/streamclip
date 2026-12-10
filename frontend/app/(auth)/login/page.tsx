import type { Metadata } from "next";
import Link from "next/link";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { loginAction } from "@/app/actions/auth";
import {
  ForgotPasswordLink,
  GoogleSignIn,
  QueryField,
  ReasonNotice,
  RedirectIfSignedIn,
} from "@/components/auth/auth-helpers";
import { Field, Form, SubmitButton } from "@/components/ui/form";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("auth");
  return { title: t("loginTitle") };
}

export default async function LoginPage({ searchParams }: PageProps<"/login">) {
  const t = await getTranslations("auth");

  return (
    <>
      <Suspense fallback={null}>
        <RedirectIfSignedIn />
      </Suspense>
      <h1 className="text-2xl font-semibold tracking-tight text-white">{t("loginTitle")}</h1>
      <p className="mt-2 mb-6 text-sm text-ink-300">{t("loginSubtitle")}</p>
      <Suspense fallback={null}>
        <ReasonNotice searchParams={searchParams} />
      </Suspense>
      <Suspense fallback={null}>
        <GoogleSignIn searchParams={searchParams} acceptTerms={false} />
      </Suspense>
      <Form action={loginAction}>
        <Suspense fallback={null}>
          <QueryField searchParams={searchParams} name="next" kind="path" />
        </Suspense>
        <Field name="email" type="email" label={t("email")} autoComplete="email" required />
        <Field
          name="password"
          type="password"
          label={t("password")}
          autoComplete="current-password"
          required
        />
        <SubmitButton className="w-full" pendingLabel={t("loginPending")}>
          {t("loginSubmit")}
        </SubmitButton>
      </Form>
      <div className="mt-6 flex flex-wrap items-center justify-between gap-3">
        <Suspense fallback={null}>
          <ForgotPasswordLink />
        </Suspense>
        <p className="text-sm text-ink-300">
          {t("noAccount")}{" "}
          <Link href="/register" className="text-brand-300 hover:text-brand-200">
            {t("createAccount")}
          </Link>
        </p>
      </div>
    </>
  );
}