"use client";

import { useTranslations } from "next-intl";
import { useEffect } from "react";

import { buttonClasses } from "@/components/ui/button";

export default function AppError({ error, retry }: { error: unknown; retry: () => void }) {
  const t = useTranslations("errors");
  const tc = useTranslations("common");

  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <div className="mx-auto max-w-xl py-16 text-center">
      <h1 className="text-2xl font-semibold tracking-tight text-white">{t("appLoadTitle")}</h1>
      <p className="mt-3 text-ink-300">{t("appLoadBody")}</p>
      <button type="button" onClick={() => retry()} className={buttonClasses({ className: "mt-8" })}>
        {tc("retry")}
      </button>
    </div>
  );
}