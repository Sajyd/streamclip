import { cookies, headers } from "next/headers";
import { getRequestConfig } from "next-intl/server";

import { LOCALE_COOKIE, isLocale, resolveLocale, type Locale } from "./config";

async function loadMessages(locale: Locale) {
  switch (locale) {
    case "en":
      return (await import("../messages/en.json")).default;
    case "fr":
    default:
      return (await import("../messages/fr.json")).default;
  }
}

export default getRequestConfig(async () => {
  const store = await cookies();
  const hdrs = await headers();
  const locale = resolveLocale({
    cookie: store.get(LOCALE_COOKIE)?.value,
    acceptLanguage: hdrs.get("accept-language"),
    country: hdrs.get("x-vercel-ip-country"),
  });

  return {
    locale: isLocale(locale) ? locale : "fr",
    messages: await loadMessages(locale),
  };
});
