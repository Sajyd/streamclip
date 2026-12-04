import type { AbstractIntlMessages } from "next-intl";
import type { ReactNode } from "react";
import { getLocale, getMessages } from "next-intl/server";

import { IntlProviderClient } from "@/components/intl-provider";
import { defaultLocale } from "@/i18n/config";
import frMessages from "@/messages/fr.json";

/** Shown in the static PPR shell while the locale is resolved from the request. */
export function IntlShellFallback() {
  return (
    <IntlProviderClient
      locale={defaultLocale}
      messages={frMessages as unknown as AbstractIntlMessages}
    >
      <div className="flex flex-1 items-center justify-center py-24" aria-busy>
        <div className="size-8 animate-pulse rounded-full bg-white/10" />
      </div>
    </IntlProviderClient>
  );
}

/** Reads cookie / Accept-Language / geo — must sit under `<Suspense>`. */
export async function IntlShell({ children }: { children: ReactNode }) {
  const locale = await getLocale();
  const messages = await getMessages();
  return (
    <IntlProviderClient locale={locale} messages={messages}>
      {children}
    </IntlProviderClient>
  );
}
