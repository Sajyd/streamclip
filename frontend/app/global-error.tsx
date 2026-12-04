"use client";

import { useMemo } from "react";

import en from "@/messages/en.json";
import fr from "@/messages/fr.json";
import { LOCALE_COOKIE, defaultLocale, isLocale, type Locale } from "@/i18n/config";

function localeFromCookie(): Locale {
  if (typeof document === "undefined") return defaultLocale;
  const match = document.cookie.match(new RegExp(`(?:^|; )${LOCALE_COOKIE}=([^;]*)`));
  const value = match?.[1];
  return isLocale(value) ? value : defaultLocale;
}

const MESSAGES = { fr, en } as const;

// Replaces the root layout when it fails itself: it must render the whole
// document and cannot rely on the application's styles or components.
export default function GlobalError({ retry }: { error: unknown; retry: () => void }) {
  const locale = useMemo(() => localeFromCookie(), []);
  const t = MESSAGES[locale].errors;
  const retryLabel = MESSAGES[locale].common.retry;

  return (
    <html lang={locale}>
      <body
        style={{
          margin: 0,
          minHeight: "100vh",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          justifyContent: "center",
          gap: "1rem",
          padding: "1.5rem",
          textAlign: "center",
          background: "#07070b",
          color: "#f4f4f8",
          fontFamily: "system-ui, sans-serif",
        }}
      >
        <title>{`${t.globalTitle} · STREAMCLIP`}</title>
        <h1 style={{ fontSize: "1.5rem", margin: 0 }}>{t.globalTitle}</h1>
        <p style={{ margin: 0, color: "#a3a3b5" }}>{t.globalBody}</p>
        <button
          type="button"
          onClick={() => retry()}
          style={{
            padding: "0.6rem 1.2rem",
            borderRadius: "0.6rem",
            border: 0,
            background: "#7c5cff",
            color: "#fff",
            fontSize: "0.95rem",
            cursor: "pointer",
          }}
        >
          {retryLabel}
        </button>
      </body>
    </html>
  );
}