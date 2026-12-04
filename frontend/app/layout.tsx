import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { NextIntlClientProvider } from "next-intl";
import { getLocale, getMessages, getTranslations } from "next-intl/server";

import { Toaster } from "@/components/ui/toast";
import type { Locale } from "@/i18n/config";

import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("metadata");
  const locale = (await getLocale()) as Locale;
  return {
    metadataBase: new URL(process.env.PUBLIC_APP_URL ?? "http://localhost:3000"),
    title: { default: t("titleDefault"), template: "%s · STREAMCLIP" },
    description: t("description"),
    applicationName: "STREAMCLIP",
    openGraph: {
      type: "website",
      locale: locale === "en" ? "en_US" : "fr_FR",
      siteName: "STREAMCLIP",
      title: t("titleDefault"),
      description: t("description"),
    },
  };
}

export const viewport: Viewport = {
  themeColor: "#010014",
  colorScheme: "dark",
};

export default async function RootLayout({ children }: LayoutProps<"/">) {
  const locale = (await getLocale()) as Locale;
  const messages = await getMessages();

  return (
    <html
      lang={locale}
      // Smooth scrolling is for in-page anchors, not for route changes.
      data-scroll-behavior="smooth"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="flex min-h-full flex-col">
        <NextIntlClientProvider locale={locale} messages={messages}>
          {children}
          <Toaster />
        </NextIntlClientProvider>
      </body>
    </html>
  );
}
