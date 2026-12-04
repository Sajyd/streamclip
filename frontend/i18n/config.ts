export const locales = ["fr", "en"] as const;
export type Locale = (typeof locales)[number];

export const defaultLocale: Locale = "fr";

/** Cookie set when the user explicitly picks a language. */
export const LOCALE_COOKIE = "NEXT_LOCALE";

/** ISO countries where French is an official or primary language. */
const FRENCH_COUNTRIES = new Set([
  "FR",
  "BE",
  "LU",
  "MC",
  "SN",
  "CI",
  "ML",
  "BF",
  "NE",
  "TG",
  "BJ",
  "GA",
  "CG",
  "CD",
  "CM",
  "MG",
  "HT",
  "CA",
]);

export function isLocale(value: string | undefined | null): value is Locale {
  return value === "fr" || value === "en";
}

/** Map BCP-47 tags from Accept-Language to a supported locale. */
export function localeFromAcceptLanguage(header: string | null): Locale | null {
  if (!header) return null;
  const candidates = header
    .split(",")
    .map((part) => {
      const [tag, ...params] = part.trim().split(";");
      const q = params.find((p) => p.trim().startsWith("q="));
      const quality = q ? Number(q.trim().slice(2)) : 1;
      return { tag: (tag ?? "").trim().toLowerCase(), quality: Number.isFinite(quality) ? quality : 1 };
    })
    .filter((c) => c.tag)
    .sort((a, b) => b.quality - a.quality);

  for (const { tag } of candidates) {
    if (tag === "*" ) continue;
    if (tag === "fr" || tag.startsWith("fr-")) return "fr";
    if (tag === "en" || tag.startsWith("en-")) return "en";
  }
  return null;
}

/** Prefer cookie, then browser language, then geo country, then default. */
export function resolveLocale(options: {
  cookie?: string | null;
  acceptLanguage?: string | null;
  country?: string | null;
}): Locale {
  if (isLocale(options.cookie)) return options.cookie;

  const fromHeader = localeFromAcceptLanguage(options.acceptLanguage ?? null);
  if (fromHeader) return fromHeader;

  const country = options.country?.trim().toUpperCase() ?? "";
  if (country) {
    return FRENCH_COUNTRIES.has(country) ? "fr" : "en";
  }

  return defaultLocale;
}

export function intlLocale(locale: Locale): string {
  return locale === "en" ? "en-US" : "fr-FR";
}
