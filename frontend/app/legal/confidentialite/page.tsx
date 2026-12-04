import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";

import { LegalPage, LegalSection, PublisherIdentity, publisher } from "@/components/legal/legal-page";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("legal.privacy");
  return { title: t("metaTitle"), description: t("metaDescription") };
}

export default async function PrivacyPage() {
  const t = await getTranslations("legal.privacy");
  const s2Items = t.raw("s2Items") as string[];
  const s3Items = t.raw("s3Items") as string[];
  const s4Items = t.raw("s4Items") as string[];
  const s5Items = t.raw("s5Items") as string[];
  const s6Items = t.raw("s6Items") as string[];

  return (
    <LegalPage title={t("title")} updated={t("updated")}>
      <LegalSection title={t("s1Title")}>
        <PublisherIdentity />
      </LegalSection>

      <LegalSection title={t("s2Title")}>
        <ul>
          {s2Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <p>{t("s2Footer")}</p>
      </LegalSection>

      <LegalSection title={t("s3Title")}>
        <ul>
          {s3Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <p>{t("s3Footer")}</p>
      </LegalSection>

      <LegalSection title={t("s4Title")}>
        <ul>
          {s4Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </LegalSection>

      <LegalSection title={t("s5Title")}>
        <p>{t("s5Intro")}</p>
        <ul>
          {s5Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
        <p>
          {publisher.contact ? t("s5ContactPrefix", { email: publisher.contact }) : ""}
          {t("s5Cnil")}
        </p>
      </LegalSection>

      <LegalSection title={t("s6Title")}>
        <ul>
          {s6Items.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </LegalSection>
    </LegalPage>
  );
}