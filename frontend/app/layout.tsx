import type { Metadata, Viewport } from "next";
import { Geist, Geist_Mono } from "next/font/google";

import { Toaster } from "@/components/ui/toast";

import "./globals.css";

const geistSans = Geist({ variable: "--font-geist-sans", subsets: ["latin"] });
const geistMono = Geist_Mono({ variable: "--font-geist-mono", subsets: ["latin"] });

const description =
  "Collez l’URL de votre live Twitch, YouTube, Kick ou TikTok. STREAMCLIP détecte le direct " +
  "et prépare des clips verticaux sous-titrés pour Shorts, TikTok et Reels — sans OBS.";

export const metadata: Metadata = {
  metadataBase: new URL(process.env.PUBLIC_APP_URL ?? "http://localhost:3000"),
  title: { default: "STREAMCLIP — collez l’URL, récupérez les clips", template: "%s · STREAMCLIP" },
  description,
  applicationName: "STREAMCLIP",
  openGraph: {
    type: "website",
    locale: "fr_FR",
    siteName: "STREAMCLIP",
    title: "STREAMCLIP — collez l’URL, récupérez les clips",
    description,
  },
};

export const viewport: Viewport = {
  themeColor: "#010014",
  colorScheme: "dark",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="fr"
      // Smooth scrolling is for in-page anchors, not for route changes.
      data-scroll-behavior="smooth"
      className={`${geistSans.variable} ${geistMono.variable} h-full antialiased`}
    >
      <body className="flex min-h-full flex-col">
        {children}
        <Toaster />
      </body>
    </html>
  );
}
