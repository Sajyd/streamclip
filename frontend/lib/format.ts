// Display helpers. Every date is rendered in an explicit time zone so that the
// server and the browser always produce the same text.

import { defaultLocale, intlLocale, type Locale } from "@/i18n/config";

const DEFAULT_TIME_ZONE = "Europe/Paris";

export function cx(...classes: (string | false | null | undefined)[]): string {
  return classes.filter(Boolean).join(" ");
}

export function formatPrice(
  cents: number,
  currency: string,
  locale: Locale = defaultLocale,
): string {
  return new Intl.NumberFormat(intlLocale(locale), {
    style: "currency",
    currency: currency.toUpperCase(),
    minimumFractionDigits: cents % 100 === 0 ? 0 : 2,
  }).format(cents / 100);
}

/** 3600 -> "1 h", 5400 -> "1 h 30", 600 -> "10 min". */
export function formatDuration(seconds: number): string {
  const totalMinutes = Math.max(0, Math.floor(seconds / 60));
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes % 60;
  if (hours === 0) {
    return `${minutes} min`;
  }
  return minutes === 0 ? `${hours} h` : `${hours} h ${String(minutes).padStart(2, "0")}`;
}

export function formatHours(seconds: number, locale: Locale = defaultLocale): string {
  const hours = seconds / 3600;
  return `${new Intl.NumberFormat(intlLocale(locale), { maximumFractionDigits: 1 }).format(hours)} h`;
}

export function formatDate(
  value: string,
  timeZone: string = DEFAULT_TIME_ZONE,
  locale: Locale = defaultLocale,
): string {
  return new Intl.DateTimeFormat(intlLocale(locale), {
    dateStyle: "long",
    timeZone: safeZone(timeZone),
  }).format(new Date(value));
}

export function formatDateTime(
  value: string,
  timeZone: string = DEFAULT_TIME_ZONE,
  locale: Locale = defaultLocale,
): string {
  return new Intl.DateTimeFormat(intlLocale(locale), {
    dateStyle: "medium",
    timeStyle: "short",
    timeZone: safeZone(timeZone),
  }).format(new Date(value));
}

export function formatBytes(bytes: number, locale: Locale = defaultLocale): string {
  const tag = intlLocale(locale);
  if (bytes < 1024) {
    return locale === "en" ? `${bytes} B` : `${bytes} o`;
  }
  const units = locale === "en" ? (["KB", "MB", "GB"] as const) : (["Ko", "Mo", "Go"] as const);
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${new Intl.NumberFormat(tag, { maximumFractionDigits: 1 }).format(value)} ${units[unit]}`;
}

function safeZone(timeZone: string): string {
  try {
    new Intl.DateTimeFormat("en-US", { timeZone });
    return timeZone;
  } catch {
    return DEFAULT_TIME_ZONE;
  }
}

/** Short, human description of a browser from its user agent. */
export function describeUserAgent(
  userAgent: string | null,
  locale: Locale = defaultLocale,
): string {
  if (!userAgent) {
    return locale === "en" ? "Unknown device" : "Appareil inconnu";
  }
  const browser =
    /Edg\//.test(userAgent)
      ? "Edge"
      : /Firefox\//.test(userAgent)
        ? "Firefox"
        : /Chrome\//.test(userAgent)
          ? "Chrome"
          : /Safari\//.test(userAgent)
            ? "Safari"
            : locale === "en"
              ? "Browser"
              : "Navigateur";
  const system =
    /iPhone|iPad/.test(userAgent)
      ? "iOS"
      : /Android/.test(userAgent)
        ? "Android"
        : /Mac OS X/.test(userAgent)
          ? "macOS"
          : /Windows/.test(userAgent)
            ? "Windows"
            : /Linux/.test(userAgent)
              ? "Linux"
              : "";
  if (!system) return browser;
  return locale === "en" ? `${browser} on ${system}` : `${browser} sur ${system}`;
}
