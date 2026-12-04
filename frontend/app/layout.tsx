import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";
import { getTranslations } from "next-intl/server";
import { Suspense } from "react";

import { IntlShell, IntlShellFallback } from "@/components/intl-shell";
import { defaultLocale } from "@/i18n/config";

import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

export async function generateMetadata(): Promise<Metadata> {
  // Pass an explicit locale so metadata does not read cookies()/headers()
  // during the static generation pass.
  const t = await getTranslations({ locale: defaultLocale, namespace: "metadata" });
  return {
    metadataBase: new URL(process.env.PUBLIC_APP_URL ?? "http://localhost:3000"),
    title: { default: t("titleDefault"), template: "%s · STREAMCLIP" },
    description: t("description"),
    applicationName: "STREAMCLIP",
    openGraph: {
      type: "website",
      locale: "fr_FR",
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

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang={defaultLocale}
      // Smooth scrolling is for in-page anchors, not for route changes.
      data-scroll-behavior="smooth"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
      suppressHydrationWarning
    >
      <body className="flex min-h-full flex-col">
        {/*
          next-intl resolves the locale from cookies()/headers(). With
          cacheComponents that access must be under Suspense so routes can
          still emit a static shell. The fallback must not render `children`
          (those pages also call getTranslations).
        */}
        <Suspense fallback={<IntlShellFallback />}>
          <IntlShell>{children}</IntlShell>
        </Suspense>
      </body>
    </html>
  );
}
