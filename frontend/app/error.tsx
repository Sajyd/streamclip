"use client";

import { useTranslations } from "next-intl";
import { useEffect } from "react";

import { buttonClasses } from "@/components/ui/button";

export default function RootError({ error, retry }: { error: unknown; retry: () => void }) {
  const t = useTranslations("errors");

  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main className="mx-auto flex w-full max-w-xl flex-1 flex-col items-center justify-center px-4 py-24 text-center">
      <h1 className="text-3xl font-semibold tracking-tight text-white">{t("errorTitle")}</h1>
      <p className="mt-4 text-ink-300">{t("errorBody")}</p>
      <button type="button" onClick={() => retry()} className={buttonClasses({ className: "mt-8" })}>
        {t("retry")}
      </button>
    </main>
  );
}
