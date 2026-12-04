"use client";

import { useLocale, useTranslations } from "next-intl";
import { useRouter } from "next/navigation";
import { useTransition } from "react";

import { setLocaleAction } from "@/app/actions/locale";
import { cx } from "@/lib/format";
import type { Locale } from "@/i18n/config";

const OPTIONS: { value: Locale; label: string }[] = [
  { value: "fr", label: "FR" },
  { value: "en", label: "EN" },
];

type LanguageSwitcherProps = {
  className?: string;
  size?: "sm" | "md";
};

export function LanguageSwitcher({ className, size = "sm" }: LanguageSwitcherProps) {
  const locale = useLocale() as Locale;
  const t = useTranslations("language");
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  function select(next: Locale) {
    if (next === locale || pending) return;
    startTransition(async () => {
      await setLocaleAction(next);
      router.refresh();
    });
  }

  return (
    <div
      role="group"
      aria-label={t("label")}
      className={cx(
        "inline-flex items-center rounded-lg border border-white/10 bg-ink-950/60 p-0.5",
        pending && "pointer-events-none opacity-70",
        className,
      )}
    >
      {OPTIONS.map((option) => {
        const active = option.value === locale;
        return (
          <button
            key={option.value}
            type="button"
            disabled={pending}
            aria-pressed={active}
            onClick={() => select(option.value)}
            className={cx(
              "rounded-md font-medium tracking-wide transition-colors",
              size === "sm" ? "px-2 py-1 text-xs" : "px-2.5 py-1.5 text-sm",
              active
                ? "bg-white/10 text-white"
                : "text-ink-400 hover:bg-white/5 hover:text-ink-200",
            )}
          >
            {option.label}
          </button>
        );
      })}
    </div>
  );
}
