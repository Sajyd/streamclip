import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import Link from "next/link";

import { LegalPage, LegalSection, PublisherIdentity } from "@/components/legal/legal-page";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("legal.terms");
  return { title: t("metaTitle"), description: t("metaDescription") };
}

export default async function TermsPage() {
  const t = await getTranslations("legal.terms");
  const s2Paragraphs = t.raw("s2Paragraphs") as string[];
  const s3Items = t.raw("s3Items") as string[];
  const s4Items = t.raw("s4Items") as string[];
  const s5Items = t.raw("s5Items") as string[];
  const s6Items = t.raw("s6Items") as string[];
  const s7Paragraphs = t.raw("s7Paragraphs") as string[];

  return (
    <LegalPage title={t("title")} updated={t("updated")}>
      <LegalSection title={t("s1Title")}>
        <PublisherIdentity />
      </LegalSection>

      <LegalSection title={t("s2Title")}>
        {s2Paragraphs.map((paragraph) => (
          <p key={paragraph}>{paragraph}</p>
        ))}
      </LegalSection>

      <LegalSection title={t("s3Title")}>
        <ul>
          {s3Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </LegalSection>

      <LegalSection title={t("s4Title")}>
        <ul>
          <li>
            {t("s4Item1Prefix")}
            <Link href="/#tarifs">{t("pricingLink")}</Link>
            {t("s4Item1Suffix")}
          </li>
          {s4Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </LegalSection>

      <LegalSection title={t("s5Title")}>
        <ul>
          {s5Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </LegalSection>

      <LegalSection title={t("s6Title")}>
        <ul>
          {s6Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <p>{t("s6Footer")}</p>
      </LegalSection>

      <LegalSection title={t("s7Title")}>
        {s7Paragraphs.map((paragraph) => (
          <p key={paragraph}>{paragraph}</p>
        ))}
      </LegalSection>

      <LegalSection title={t("s8Title")}>
        <p>
          {t("s8BeforePrivacy")}
          <Link href="/legal/confidentialite">{t("privacyLink")}</Link>
          {t("s8AfterPrivacy")}
        </p>
      </LegalSection>

      <LegalSection title={t("s9Title")}>
        <p>{t("s9Paragraph")}</p>
      </LegalSection>
    </LegalPage>
  );
}