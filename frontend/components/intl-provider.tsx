"use client";

import { NextIntlClientProvider } from "next-intl";
import type { AbstractIntlMessages } from "next-intl";
import { useEffect, type ReactNode } from "react";

import { Toaster } from "@/components/ui/toast";

type IntlProviderClientProps = {
  locale: string;
  messages: AbstractIntlMessages;
  children: ReactNode;
};

/** Keeps `<html lang>` in sync once the request locale is known. */
function DocumentLang({ locale }: { locale: string }) {
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);
  return null;
}

export function IntlProviderClient({ locale, messages, children }: IntlProviderClientProps) {
  return (
    <NextIntlClientProvider locale={locale} messages={messages}>
      <DocumentLang locale={locale} />
      {children}
      <Toaster />
    </NextIntlClientProvider>
  );
}
