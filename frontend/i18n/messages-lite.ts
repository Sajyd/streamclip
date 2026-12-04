import { isLocale, type Locale } from "./config";

/** Tiny message map for places that cannot call next-intl (route handlers, client polls). */
const LITE = {
  fr: {
    sessionExpired: "Session expirée",
    previewUnavailable: "Aperçu indisponible",
    apiUnavailable: "Le service est momentanément indisponible. Réessayez dans un instant.",
    fieldMissing: "Ce champ est obligatoire.",
    fieldTooShort: "Cette valeur est trop courte.",
    fieldTooLong: "Cette valeur est trop longue.",
    fieldExtra: "Ce champ n'est pas accepté.",
  },
  en: {
    sessionExpired: "Session expired",
    previewUnavailable: "Preview unavailable",
    apiUnavailable: "The service is temporarily unavailable. Try again in a moment.",
    fieldMissing: "This field is required.",
    fieldTooShort: "This value is too short.",
    fieldTooLong: "This value is too long.",
    fieldExtra: "This field is not accepted.",
  },
} as const;

export type LiteKey = keyof (typeof LITE)["fr"];

export function liteMessage(locale: string | null | undefined, key: LiteKey): string {
  const resolved: Locale = isLocale(locale) ? locale : "fr";
  return LITE[resolved][key];
}

export function localeFromDocumentCookie(): Locale {
  if (typeof document === "undefined") return "fr";
  const match = document.cookie.match(/(?:^|; )NEXT_LOCALE=([^;]*)/);
  const value = match?.[1] ? decodeURIComponent(match[1]) : null;
  return isLocale(value) ? value : "fr";
}
