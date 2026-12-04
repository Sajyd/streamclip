import { cookies, headers } from "next/headers";

import { LOCALE_COOKIE, resolveLocale, type Locale } from "./config";

/** Resolve the active locale outside of next-intl (route handlers, api client). */
export async function requestLocale(): Promise<Locale> {
  const store = await cookies();
  const hdrs = await headers();
  return resolveLocale({
    cookie: store.get(LOCALE_COOKIE)?.value,
    acceptLanguage: hdrs.get("accept-language"),
    country: hdrs.get("x-vercel-ip-country"),
  });
}
